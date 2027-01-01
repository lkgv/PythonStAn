"""Offline joins for the two S6D10 panels. No payments or solver access."""

from __future__ import annotations

import csv
import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import agile_frontier_results as old, agile_routed as routing
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.s3_tables import emit, read

f = old.f
p = f.p
m = f.meter
PUB = m.PUB


def record(panel):
    routing.arms(panel)
    return PUB / f"scale3_agile_{panel}_record.json"


def invoices(names):
    return {n: p.sha((PUB / f"scale3_agile_{n}_cost.csv").read_bytes()) for n in names}


def corpus(probes, other, u):
    a = probes / f"probe_strict648_{u}_replay.json"
    b = other / "advice735" / f"{u}.json"
    first, second = read(a), read(b)
    assert first["uid"] == second["uid"] == u
    assert first["method"] == "replay"
    prior = {(canonical(v[1]), canonical(v[2])) for v in first["rows"]}
    family = {(canonical(v[2]), canonical(v[5])) for v in second["arms"]["all"]["accepted"]}
    return prior | family, dict(
        receiver=p.sha(a.read_bytes()),
        family=p.sha(b.read_bytes()),
        combined=digest(sorted(prior | family)),
    )


def produce(panel, base, folder, positions, probes, other, directions):
    stamp, rows, votes, assigned, costs = routing.fetch(panel)
    locked, entries, batches = routing.source(panel)
    assert stamp == locked
    controls = read(directions / "control.json")
    assert controls["plan"] == stamp and controls["decisions"] == f.stable(assigned)
    assert controls["receipts"] == f.stable(costs)
    for name, expected in controls["files"].items():
        assert Path(name).name == name
        assert p.sha((directions / name).read_bytes()) == expected
    decisions = {}
    audit = {}
    for u in m.bank.UIDS:
        local = [r for r in rows.values() if r["uid"] == u]
        if not local:
            continue
        gold, expr, prior, labels = old.score.reference_ids(base, u, folder)
        coordinates, counter = old.pos.gold(base, positions, u)
        replay, metadata = corpus(probes, other, u)
        audit[str(u)] = dict(
            labels=labels,
            original=digest(sorted(coordinates)),
            expressions=digest(sorted(expr)),
            counter=dict(counter),
            **metadata,
        )
        for r in local:
            key = r["group"]
            caller = canonical(r["scope"])
            cards = []
            for opt in f.ordered(r, "hash"):
                target = canonical(opt["target"])
                pair = caller, target
                where = (caller, *r["span"], target)
                cards.append(
                    dict(
                        identity=digest(["residual", u, *pair])[:32],
                        seen=pair in gold,
                        aligned=where in coordinates and pair in gold,
                        primary=where in expr and pair in gold,
                        old=pair in prior["exported"],
                        earlier=pair in replay,
                        score=opt["rank"],
                        original=opt["original"],
                        tie=f.tie(r, opt),
                    )
                )
            decisions[key] = dict(
                uid=u,
                group=key,
                kind=r["kind"],
                answers=votes[key],
                choices=cards,
                assignment=assigned[key],
            )
            if panel == "inner":
                decisions[key]["native"] = r["native"]
        print("scored", panel, u, len(local), flush=True)
    assert len(decisions) == len(rows) == len(entries)
    rec = dict(
        panel=panel,
        plan=stamp,
        costs=invoices(batches),
        inputs=audit,
        decisions=decisions,
        assignments=f.stable(assigned),
    )
    validate(panel, rec)
    use(record(panel), rec)


def validate(panel, rec):
    stamp, entries, names = routing.source(panel)
    assert rec["panel"] == panel and rec["plan"] == stamp and rec["costs"] == invoices(names)
    costs = []
    for name in names:
        file = PUB / f"scale3_agile_{name}_cost.csv"
        with file.open(newline="") as stream:
            part = list(csv.DictReader(stream))
        expected = read(PUB / f"scale3_agile_{name}.json")["requests"]
        assert {r["request"] for r in expected} == {r["request"] for r in part}
        costs.extend(part)
    assert len(costs) == len({r["attempt"] for r in costs}) == len(entries)
    rows = rec["decisions"]
    assert set(rec["inputs"]) == {str(r["uid"]) for r in entries}
    assert f.stable({k: r["assignment"] for k, r in rows.items()}) == rec["assignments"]
    old.verify_choices(entries, rows, costs, native=panel == "inner")
    seen = {}
    for row in rows.values():
        for candidate in row["choices"]:
            key = row["uid"], candidate["identity"]
            flag = candidate["earlier"]
            assert type(flag) is bool and flag == seen.setdefault(key, flag)
    return costs


def collect(rows, arm, scope):
    if scope not in ("total", "increment", "residual"):
        raise ValueError("Invalid comparison")
    items = {}
    for r in rows:
        for ix in r["assignment"][arm]:
            c = r["choices"][ix]
            if scope != "total" and c["old"]:
                continue
            if scope == "residual" and c["earlier"]:
                continue
            key = r["uid"], c["identity"]
            v = items.setdefault(key, Counter())
            for k in ("seen", "aligned", "primary"):
                v[k] += c[k]
    return items


def totals(rows, arms, scope):
    by = {a: collect(rows, a, scope) for a in arms}
    reference = old.pairs(by["model"], "seen")
    for arm, items in by.items():
        flags = [r["assignment"][arm] for r in rows]
        seen = old.pairs(items, "seen")
        aligned = old.pairs(items, "aligned")
        assert aligned <= seen
        yield dict(
            policy=arm,
            menus=len(rows),
            used=sum(map(bool, flags)),
            picks=sum(map(len, flags)),
            pairs=len(items),
            observed=len(seen),
            aligned=len(aligned),
            primary=len(old.pairs(items, "primary")),
            model_only=len(reference - seen),
            control_only=len(seen - reference),
            net=len(reference) - len(seen),
        )


def union(rows):
    pilot = read(old.RESULT)
    old.validate(pilot)
    prior = list(pilot["decisions"].values())
    assert {r["group"] for r in prior}.isdisjoint(r["group"] for r in rows)
    for arm in old.rules.ARMS:
        a, b = old.bag(prior, arm), old.bag(rows, arm)
        x, y = old.pairs(a, "seen"), old.pairs(b, "seen")
        assert x & b.keys() == y & a.keys()
        yield dict(
            policy=arm,
            old=len(a),
            extension=len(b),
            shared=len(a.keys() & b.keys()),
            pairs=len(a.keys() | b.keys()),
            pilot_hits=len(x),
            extension_hits=len(y),
            common_hits=len(x & y),
            combined=len(x | y),
            aligned=len(old.pairs(a, "aligned") | old.pairs(b, "aligned")),
        )


def tables(panel, save):
    rec = read(record(panel))
    costs = validate(panel, rec)
    rows = list(rec["decisions"].values())
    parts = {
        "All9": rows,
        "Scale3": [r for r in rows if r["uid"] in m.bank.UIDS[:3]],
        "Dev6": [r for r in rows if r["uid"] in m.bank.UIDS[3:]],
    }
    parts.update({f"p{u}": [r for r in rows if r["uid"] == u] for u in m.bank.UIDS})
    parts.update({k: [r for r in rows if r["kind"] == k] for k in f.QUOTA})
    parts.update(
        {
            "one": [r for r in rows if len(r["choices"]) == 1],
            "multi": [r for r in rows if len(r["choices"]) > 1],
        }
    )
    arms = routing.arms(panel)
    summaries = [
        dict(panel=n, scope=scope, **stats)
        for scope in ("increment", "total", "residual")
        for n, local in parts.items()
        for stats in totals(local, arms, scope)
    ]
    emit(f"agile_{panel}_totals", summaries, save)
    if panel == "extension":
        emit("agile_extension_combined", list(union(rows)), save)
    return summaries, costs, rows


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (2, 9):
        raise SystemExit("Use PANEL [--build STAGING TYPES POSITIONS PROBES SECONDARY DIRECTIONS]")
    panel = sys.argv[1]
    if len(sys.argv) > 2:
        assert sys.argv[2] == "--build"
        produce(panel, *map(Path, sys.argv[3:]))
    results, costs, _ = tables(panel, len(sys.argv) > 2)
    for r in results:
        if r["panel"] == "All9" and r["scope"] != "total":
            print(
                r["scope"],
                r["policy"],
                r["picks"],
                r["pairs"],
                r["observed"],
                r["aligned"],
                r["net"],
            )
