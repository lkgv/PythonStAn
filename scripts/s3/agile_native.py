"""Compare independent fresh native runs and their signed C controls.

Only the scoring process is allowed to read the observations.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

from scripts.s3 import agile_snapshot as snapshot
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.s3_extract import identities
from scripts.v31.s3_freeze import checksum
from scripts.v31.s3_graph import filtered, panels
from scripts.v31.s3_tables import UIDS, emit, read
from scripts.v31.s3_type_scores import reference

STUDIES = {"C": "s6c", "Matched": "s6pm", "Guided": "s6p"}
CORE = ("exported", "joint", "exact")
FIELDS = (*CORE, "raw", "linked")
METRICS = (
    "labels",
    "closed",
    "closed_sites",
    "singleton",
    "targets",
    "known",
    "false_silences",
    "dead",
    "raw_flags",
    "residual",
    "expression_labels",
    "expression_raw",
    "expression_closed",
    "negatives",
    "escaped_open",
)
FIXED = (
    "types",
    "queries",
    "selection",
    "attempts",
    "admissions",
    "role_scopes",
    "routing",
    "source_sha256",
    "queries_sha256",
    "selection_sha256",
    "roles_sha256",
)
# Native structural contract extensions may alter these outputs. The input
# plan, all closed coordinates, site decisions and the flag sets stay fixed.
# Paired policies on the same extension must reproduce *all* these digests.
SETTLED = frozenset({"types", "attempts", "admissions", "routing"})
VIEWS = ("Production", "All")
SUBSETS = {"pilot": (15, 41, 39), "nine": tuple(UIDS)}


def paths(base, tag, u, mode="full"):
    assert mode in ("full", "library")
    rel = f"{mode}/{u}/L_200.json"
    return base / tag / rel, base / (tag + "_proof") / rel


def named(subset):
    assert subset in SUBSETS
    return snapshot.PUB / f"scale3_agile_native_{subset}.json"


def pair(uid, key):
    return digest(["native-positive-01", uid, *key])[:24]


def produced(work):
    # New variants may add independently checked events after the basic transfer.
    return sum(
        work.get(k, 0)
        for k in (
            "accepted",
            "registry_events",
            "tuple_events",
            "alias_events",
            "operator_emitted",
            "terminal_added",
        )
    )


def witness(row, base, tag, uid, source, *, nested=False):
    if tag == "s6c":
        return {}, None, {}
    data = row["projection"]["witness"]
    if nested:
        proof = read(base / (tag + "_receipts") / row["mode"] / str(uid) / "L.json")
        version = tag
    else:
        proof = read(base / (tag + "_receipts") / f"{uid}.json")
        version = tag.removesuffix("l") if row["mode"] == "library" else tag
    assert row["version"] == version and source == row["source"]
    assert digest(proof) == data["hash"]
    work = data["cpu_counts"]
    if nested:
        assert produced(work) >= len(proof)
    else:
        assert work["accepted"] >= len(proof)
    by = defaultdict(list)
    raw = {(canonical(u), canonical(v), line, status) for u, v, line, status in row["raw"]}
    for stmt, u, v, line, status, evt in proof:
        key = canonical(u), canonical(v)
        assert (*key, line, status) in raw
        assert stmt == evt["site"]
        trail = evt["proof"]
        rooted = trail["anchor"] is not None and evt["receiver"]["ident"] is not None
        assert status == ("Exact" if rooted else "HeuristicSeed")
        if rooted:
            assert trail["request"] is None
        by[key].append(
            dict(
                stmt=stmt,
                op=evt["operation"],
                request=trail["request"] is not None,
                positive=rooted,
                line=line,
            )
        )
    return (
        by,
        dict(
            proof=data["hash"],
            approval=digest(data["approved"]),
            queries=row["new_queries"],
            events=len(proof),
        ),
        data["cpu_counts"],
    )


def change(uid, old, new, by, gt, expr, layout):
    # Preserve original set comparisons even for a callee already exported in another stratum.
    add = {k: new[k] - old[k] for k in FIELDS}
    lost = {k: old[k] - new[k] for k in FIELDS}
    keys = set().union(*add.values(), *lost.values())
    out = {}
    for key in sorted(keys):
        rec = by.get(key, [])
        ident = pair(uid, key)
        assert ident not in out
        flags = {k: int(key in add[k]) - int(key in lost[k]) for k in FIELDS}
        matching = [
            e for e in rec if e["stmt"] in layout and (key[0], *layout[e["stmt"]], key[-1]) in expr
        ]
        out[ident] = dict(
            **flags,
            hit=key in gt,
            positive=any(e["positive"] for e in rec),
            directed=any(e["request"] for e in rec),
            aligned=bool(matching),
            kinds=sorted({e["op"] for e in rec}),
        )
    return out


def mono_loss(first, row, pri, act):
    """Keep original singleton counts. Certify every plan-independent loss."""
    old, new = (set(record["sites"]["mono"]) for record in (pri, act))
    assert new <= old
    lost = old - new
    if not lost:
        return []
    proof = []
    before, after = [
        {s["stmt"]: s for s in r["projection"]["sites"] if s["stmt"] in lost} for r in (first, row)
    ]
    for stmt in sorted(lost):
        ref, now = before[stmt], after[stmt]
        assert ref["closed"] and now["closed"] and ref["mono"] and not now["mono"]
        assert len(ref["exact"]) == 1 and not ref["heuristic"]
        assert ref["exact"] == now["exact"] == now["heuristic"]
        assert (ref["scope"], ref["span"]) == (now["scope"], now["span"])
        proof.append(digest([stmt, ref["scope"], ref["span"], ref["exact"]]))
    return proof


def check_mono(now, old):
    lost = now.get("duplicate_mono", [])
    assert all(len(key) == 64 for key in lost)
    assert len(set(lost)) == len(lost)
    assert old["stats"]["singleton"] == now["stats"]["singleton"] + len(lost)


def collect(base, folder, uid, source, mode="full", *, studies=None, enrich=None):
    assert mode in ("full", "library")
    parent = read(base / f"s6c/full/{uid}/B_200.json")
    obs = reference(base, uid, mode, parent["projection"]["shape"]["mro"], folder)
    labels = identities(obs["trace"]["both"])
    first = read(paths(base, "s6c", uid, mode)[0])
    fixed = {k: digest(first[k]) for k in FIXED}
    initial = read(paths(base, "s6c", uid, mode)[1])
    active = ("Production",) if mode == "library" else VIEWS
    before = {view: panels(first, uid, view) for view in active}
    results = {}
    for arm, tag in (studies or STUDIES).items():
        if studies is None and mode == "library" and tag != "s6c":
            tag += "l"
        p, q = paths(base, tag, uid, mode)
        row = read(p)
        proof = read(q)
        assert row["mode"] == mode and digest(row) == proof["receipt"]
        physical = studies is not None and tag.startswith(("s6x", "s6n"))
        observed_fixed = {k: digest(row[k]) for k in FIXED}
        changed = {k for k in FIXED if fixed[k] != observed_fixed[k]}
        assert not changed or (physical and changed <= SETTLED), (uid, tag, changed)
        assert proof["label_order"] == digest(sorted(labels)) == initial["label_order"]
        assert (
            proof["coordinate_order"] == digest(sorted(obs["types"])) == initial["coordinate_order"]
        )
        custom = studies is not None and tag != "s6c"
        by, cert, work = witness(
            row, base, tag, uid, source[tag] if custom else source, nested=custom
        )
        layout = {s["stmt"]: s["span"] for s in row["projection"]["sites"]}
        views = {}
        for view in active:
            act = proof["views"][view]
            pri = initial["views"][view]
            for k in ("closed", "flags", "resolved", "audit"):
                if k != "audit" or not physical:
                    assert pri[k] == act[k], (uid, tag, k)
            for k in ("layout", "closed"):
                assert pri["sites"][k] == act["sites"][k], (uid, tag, k)
            lost = mono_loss(first, row, pri, act)
            now = panels(row, uid, view)
            gold = filtered(uid, view, labels)
            expr = filtered(uid, view, obs["expression"])
            values = act["values"]
            for k in FIELDS:
                assert len(now[k]) == values[k]
                assert sorted(labels[t] for t in now[k] & gold) == act["hits"][k]
            counts = {
                k: values[k] for k in (*METRICS, *FIELDS, *(name + "_hits" for name in FIELDS))
            }
            bits = change(uid, before[view], now, by, gold, expr, layout)
            views[view] = dict(
                stats=counts,
                delta=bits,
                audit=act["audit"],
                closed=digest(act["closed"]),
                alarm=digest(act["flags"]),
                negative=digest(act["negatives"]),
                resolved=digest(act["resolved"]),
                **({"duplicate_mono": lost} if lost else {}),
            )
        results[arm] = dict(
            receipt=proof["receipt"],
            check=checksum(q),
            fixed=observed_fixed,
            views=views,
            certificate=cert,
            costs=dict(
                cpu_ns=row["cpu_ns"],
                wall_s=row["elapsed_s"],
                exhausted=row["exhausted"],
                pass_counters=work,
            ),
        )
        if enrich and custom:
            enrich(results[arm], row, tag)
    print("collected", uid, flush=True)
    return dict(
        project=uid,
        labels=initial["label_order"],
        coordinates=initial["coordinate_order"],
        treatments=results,
    )


def record(base, folder, subset):
    path = named(subset)
    source = snapshot.check()
    rows = [collect(base, folder, u, source) for u in SUBSETS[subset]]
    result = dict(
        plan=checksum(snapshot.PUB / "SCALE3_AGILE_NATIVE_PLAN.md"),
        overlay=checksum(snapshot.FILE),
        subset=subset,
        source=source,
        panels=rows,
    )
    verify(result)
    use(path, result)


def verify(data):
    which = data["subset"]
    assert data["source"] == read(snapshot.FILE)["sources"] and data["overlay"] == checksum(
        snapshot.FILE
    )
    assert data["plan"] == checksum(snapshot.PUB / "SCALE3_AGILE_NATIVE_PLAN.md")
    assert tuple(p["project"] for p in data["panels"]) == SUBSETS[which]
    for rec in data["panels"]:
        arms = rec["treatments"]
        assert set(arms) == set(STUDIES)
        prior = arms["C"]
        for field in ("directions", "checks_requested"):
            assert all(
                arms[a]["costs"]["pass_counters"].get(field, 0)
                == arms["Guided"]["costs"]["pass_counters"].get(field, 0)
                for a in ("Matched", "Guided")
            )
        for view in ("Production",) if data.get("mode") == "library" else VIEWS:
            old = prior["views"][view]
            truth = {}
            for arm, cell in arms.items():
                assert cell["fixed"] == prior["fixed"]
                now = cell["views"][view]
                check_mono(now, old)
                for k in ("audit", "closed", "resolved", "alarm"):
                    assert now[k] == old[k]
                delta = now["delta"]
                if arm == "C":
                    assert not delta
                for name, x in delta.items():
                    assert truth.setdefault(name, x["hit"]) == x["hit"]
                    assert len(name) == 24 and all(x[k] in (-1, 0, 1) for k in FIELDS)
                    if x["joint"] == 1:
                        assert x["positive"]
                for k in FIELDS:
                    assert now["stats"][k] - old["stats"][k] == sum(x[k] for x in delta.values())
                    h = k + "_hits"
                    assert now["stats"][h] - old["stats"][h] == sum(
                        x[k] for x in delta.values() if x["hit"]
                    )
                for k in (
                    "labels",
                    "closed",
                    "closed_sites",
                    "dead",
                    "residual",
                    "raw_flags",
                    "expression_labels",
                ):
                    assert now["stats"][k] == old["stats"][k]
                assert now["stats"]["joint_hits"] <= min(
                    now["stats"]["exact_hits"], now["stats"]["raw_hits"]
                )
    return data


def tables(data, build, *, library=False):
    assert library == (data.get("mode") == "library")
    which = data["subset"] + ("_library" if library else "")
    totals = []
    pairs = []
    cpu = []
    for rec in data["panels"]:
        for label in STUDIES:
            t = rec["treatments"][label]
            uid = rec["project"]
            costs = t["costs"]
            more = costs["pass_counters"]
            cpu.append(
                dict(
                    uid=uid,
                    arm=label,
                    cpu_ns=costs["cpu_ns"],
                    wall_s=costs["wall_s"],
                    exhausted=int(costs["exhausted"]),
                    **{
                        "extra_" + k: more.get(k, 0)
                        for k in (
                            "checks",
                            "checks_requested",
                            "directions",
                            "accepted",
                            "possible",
                            "binding_failed",
                            "argument_checks",
                            "updates",
                            "width_limit",
                            "depth_limit",
                            "exhausted",
                            "cpu_ns",
                        )
                    },
                )
            )
            for view in ("Production",) if library else VIEWS:
                unit = t["views"][view]
                totals.append(dict(uid=uid, arm=label, view=view, **unit["stats"]))
                for k, v in sorted(unit["delta"].items()):
                    pairs.append(
                        dict(
                            uid=uid,
                            arm=label,
                            view=view,
                            pair=k,
                            observed=int(v["hit"]),
                            **{f: v[f] for f in FIELDS},
                            directed=int(v["directed"]),
                            positive=int(v["positive"]),
                            aligned=int(v["aligned"]),
                            operations="|".join(v["kinds"]),
                        )
                    )
    for label, rows in (("totals", totals), ("deltas", pairs), ("costs", cpu)):
        emit("agile_native_" + which + "_" + label, rows, build)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    args = sys.argv[1:]
    if not args:
        raise SystemExit("Use pilot or nine [--build STAGING TYPE_FOLDER]")
    which = args[0]
    if len(args) == 4 and args[1] == "--build":
        record(Path(args[2]), Path(args[3]), which)
    else:
        assert len(args) == 1
    tables(verify(read(named(which))), len(args) > 1)
