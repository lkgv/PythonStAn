"""Recheck fresh Study D native solves and their paired export sets.

All dynamic identities and source-expression joins stay with the scorer.
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

from scripts.s3 import (
    agile_coupled as coupled,
    agile_library,
    agile_native as a,
    agile_positions as positions,
    agile_variants as v,
)
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.s3_tables import emit, read

GROUPS = {
    "integrated": ("s6t",),
    "accessors": ("s6tl", "s6vl"),
    "nested": ("s6n",),
    "coupled": ("s6x",),
}


def named(group):
    assert group in GROUPS
    return v.P / f"scale3_agile_panel_{group}.json"


def plan(group, data):
    if group == "coupled":
        lock = coupled.audit(read(coupled.FILE))
        jobs = {"s6x": {"lock": lock}}
    else:
        jobs = {key: data["runs"][key] for key in GROUPS[group]}
    modes = {mode for spec in jobs.values() for u, mode, t in spec["lock"]["cells"]}
    assert len(modes) == 1
    cells = [
        (u, t, spec["lock"]["source"])
        for spec in jobs.values()
        for u, m, t in spec["lock"]["cells"]
    ]
    ids = list(dict.fromkeys(u for u, _, _ in cells))
    arms = dict((t, s) for _, t, s in cells)
    assert len(set(cells)) == len(cells) == len(arms) * len(ids)
    assert {(u, t, s) for u in ids for t, s in arms.items()} == set(cells)
    return modes.pop(), ids, arms


def location(stage, work, u, mode):
    if mode == "full":
        return positions.layout(stage, work, u)
    tape = read(work / f"pilot_s6vln_{u}_library.json")
    parent = read(a.paths(stage, "s6vln", u, mode)[0])
    assert tape["uid"] == u and tape["mode"] == "library" and tape["source"] == parent["source"]
    assert tape["raw"] == parent["raw"] and tape["edges"] == parent["edges"]
    owners = {s: canonical(k) for s, k, *_ in tape["scopes"]}
    return {int(i): (owners[s], *p) for i, (s, op, p) in tape["stmts"].items()}


def enrich(stage, u, mode, points, expr, result, row, tag):
    for r in row["projection"]["sites"]:
        assert points[r["stmt"]] == (canonical(r["scope"]), *r["span"])
    events = read(stage / (tag + "_receipts") / mode / str(u) / "L.json")
    matches = positions.match(points, expr, row["edges"], events)
    span = {a.pair(u, k): sorted(v) for k, v in matches.items()}
    steps = defaultdict(set)
    for _, c, t, _line, _status, e in events:
        path = e["proof"]["path"]
        if path:
            steps[a.pair(u, (canonical(c), canonical(t)))].add(path[0]["operation"])
    for view in result["views"].values():
        for key, change in view["delta"].items():
            change["expression"] = span.get(key, [])
            change["first"] = sorted(steps[key])
    more = row["projection"]["supplemental"]
    result["offers"] = row["offers"]
    result["owners"] = dict(Counter(x["kind"] for x in more["owners"]))
    result["checks"] = more["checks"]
    result["source"] = row["source"]
    if tag in coupled.LABELS:
        from scripts.s3 import agile_paths_audit

        result["details"] = agile_paths_audit.evidence(row, events, points, expr, tag, u)


def build(group, stage, folder, work, gold):
    data = read(v.SPEC)
    units = v.restore(data)
    if group == "coupled":
        coupled.restore(read(coupled.FILE), units["s6n"])
    mode, ids, arms = plan(group, data)
    panels = []
    for uid in ids:
        points = location(stage, work, uid, mode)
        expr, stats = positions.gold(stage, gold, uid)

        def attach(result, row, tag, *, uid=uid, points=points, expr=expr):
            enrich(stage, uid, mode, points, expr, result, row, tag)

        studies = {"C": "s6c", **{k: k for k in arms}}
        record = a.collect(stage, folder, uid, arms, mode, studies=studies, enrich=attach)
        record.update(
            mapping=digest(sorted(points.items())),
            reference=digest(sorted(expr)),
            coverage=dict(stats),
        )
        if mode == "library":
            lib = agile_library.verify()
            sub = next(r for r in lib["panels"] if r["project"] == uid)
            for name in ("labels", "coordinates"):
                assert record[name] == sub[name]
            measures = record["treatments"]
            assert measures["C"] == sub["treatments"]["C"]
            for key, name in (("s6pml", "Matched"), ("s6pl", "Guided")):
                measures[key] = sub["treatments"][name]
        panels.append(record)
    results = dict(group=group, mode=mode, source=v.checksum(v.SPEC), panels=panels)
    if group == "coupled":
        results["design"] = v.checksum(coupled.FILE)
    verify(results)
    use(named(group), results)


def verify_view(tag, cell, baseline, unit, check, arms):
    for k in ("closed", "audit", "resolved", "alarm"):
        if k != "audit" or not tag.startswith(("s6n", "s6x")):
            assert cell[k] == baseline[k]
    a.check_mono(cell, baseline)
    s = cell["stats"]
    p = baseline["stats"]
    for k in (
        "closed",
        "closed_sites",
        "labels",
        "dead",
        "residual",
        "raw_flags",
    ):
        assert s[k] == p[k]
    diff = cell["delta"]
    if tag == "C":
        assert not diff
    for key, x in diff.items():
        assert len(key) == 24 and check.setdefault(key, x["hit"]) == x["hit"]
        assert all(x[k] in (-1, 0, 1) for k in a.FIELDS)
        if x["joint"] > 0:
            assert x["positive"] or unit.get("owners")
        if tag in arms:
            assert set(x["expression"]) in (
                set(),
                {"span"},
                {"span", "same"},
                {"span", "same", "exact"},
            )
            if "exact" in x["expression"]:
                assert x["positive"]
    for k in a.FIELDS:
        assert s[k] - p[k] == sum(x[k] for x in diff.values())
        assert s[k + "_hits"] - p[k + "_hits"] == sum(x[k] for x in diff.values() if x["hit"])
    assert s["joint_hits"] <= min(s["exact_hits"], s["raw_hits"], s["exported_hits"])


def check_offers(treatments, target, matched, disabled, complete, width):
    head = treatments[target]["offers"]
    assert len(head) == width
    assert all(treatments[k]["offers"] == head for k in matched)
    assert treatments[disabled]["offers"] == [*head[:-1], 0]
    all_choices = treatments[complete]["offers"]
    assert (
        len(all_choices) == width and all_choices[:-1] == head[:-1] and all_choices[-1] >= head[-1]
    )


def check_snapshot(group, tag, arms, unit, core, c):
    if group in ("nested", "coupled") and tag in arms:
        assert unit["fixed"] == core["fixed"]
        assert set(unit["fixed"]) == set(c["fixed"]) == set(a.FIXED)
        for k in set(a.FIXED) - a.SETTLED:
            assert unit["fixed"][k] == c["fixed"][k]
        for view, result in unit["views"].items():
            assert result["audit"] == core["views"][view]["audit"]
    else:
        assert unit["fixed"] == c["fixed"]


def verify(results):
    group = results["group"]
    assert results["source"] == v.checksum(v.SPEC)
    if group == "coupled":
        assert results["design"] == v.checksum(coupled.FILE)
    mode, ids, arms = plan(group, read(v.SPEC))
    assert mode == results["mode"]
    assert [r["project"] for r in results["panels"]] == ids
    for record in results["panels"]:
        treatments = record["treatments"]
        expected = {"C", *arms}
        if mode == "library":
            expected.update(("s6pl", "s6pml"))
        assert set(treatments) == expected
        c = treatments["C"]
        check = {}
        core = treatments[next(iter(arms))]
        for tag, unit in treatments.items():
            check_snapshot(group, tag, arms, unit, core, c)
            if tag in arms:
                assert unit["source"] == arms[tag]
                assert all(type(n) is int and n >= 0 for n in unit["offers"])
                assert a.produced(unit["costs"]["pass_counters"]) >= unit["certificate"]["events"]
            assert set(unit["views"]) == set(c["views"])
            for view, cell in unit["views"].items():
                verify_view(tag, cell, c["views"][view], unit, check, arms)
        if group == "nested":
            check_offers(treatments, "s6ng", ("s6ns", "s6na"), "s6nz", "s6nx", 4)
        if group == "coupled":
            check_offers(treatments, "s6xg", ("s6xa", "s6xm", "s6xk"), "s6xd", "s6xe", 5)
            assert treatments["s6xz"]["offers"] == [0] * 5
            from scripts.s3 import agile_paths_audit

            for tag in coupled.LABELS:
                agile_paths_audit.check(treatments[tag], tag)
        if group == "integrated":
            assert (
                treatments["s6t"]["offers"]
                == treatments["s6tm"]["offers"]
                == treatments["s6ta"]["offers"]
                == treatments["s6ts"]["offers"]
            )
        if group == "accessors":
            assert all(
                treatments[k]["offers"] == treatments["s6tlg"]["offers"]
                for k in ("s6tlm", "s6vlg", "s6vlm")
            )
            assert treatments["s6vln"]["offers"] == treatments["s6tln"]["offers"] == [0]
    return results


def paired(one, two, k):
    left, right = [cell["delta"] for cell in (one, two)]
    gains = set()
    losses = set()
    for key in set(left) | set(right):
        a1 = left.get(key, {})
        b1 = right.get(key, {})
        delta = b1.get(k, 0) - a1.get(k, 0)
        assert delta in (0, 1, -1)
        if not (a1 or b1)["hit"]:
            continue
        if delta == 1:
            gains.add(key)
        if delta == -1:
            losses.add(key)
    col = k + "_hits"
    assert two["stats"][col] - one["stats"][col] == len(gains) - len(losses)
    return gains, losses


def tables(results, write):
    group = results["group"]
    cpu, stats, pairs = [], [], []
    for rec in results["panels"]:
        uid = rec["project"]
        units = rec["treatments"]
        for name in sorted(units):
            cell = units[name]
            w = cell["costs"]
            m = w["pass_counters"]
            cpu.append(
                dict(
                    project=uid,
                    arm=name,
                    cpu_ns=w["cpu_ns"],
                    wall_s=w["wall_s"],
                    exhausted=int(w["exhausted"]),
                    proposals=sum(cell.get("offers", [])) if "offers" in cell else "",
                    **{
                        k: m.get(k, 0)
                        for k in (
                            "directions",
                            "checks",
                            "checks_requested",
                            "accepted",
                            "binding_failed",
                            "access_accepted",
                            "access_checks",
                            "accessor_checks",
                            "accessor_emitted",
                        )
                    },
                    local_ns=m.get("cpu_ns", 0),
                    local_exhausted=m.get("exhausted", 0),
                )
            )
            for view, r in cell["views"].items():
                stats.append(dict(project=uid, arm=name, view=view, **r["stats"]))
        for left, right in combinations(sorted(units), 2):
            for view, x in units[left]["views"].items():
                y = units[right]["views"][view]
                for k in a.CORE:
                    gain, lost = paired(x, y, k)
                    pairs.append(
                        dict(
                            project=uid,
                            view=view,
                            first=left,
                            second=right,
                            graph=k,
                            gained=len(gain),
                            lost=len(lost),
                            net=len(gain) - len(lost),
                        )
                    )
    for name, rows in (("costs", cpu), ("totals", stats), ("deltas", pairs)):
        emit(f"agile_panel_{group}_{name}", rows, write)


def main(args):
    group = args[0]
    if len(args) == 6 and args[1] == "--build":
        build(group, *map(Path, args[2:]))
    elif len(args) != 1:
        raise ValueError("Use GROUP [--build STAGE LEXICAL CAPTURES POSITIONS]")
    tables(verify(read(named(group))), len(args) > 1)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    main(sys.argv[1:])
