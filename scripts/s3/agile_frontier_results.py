"""Separated outcome join after all residual-dispatch decisions have been fixed."""

from __future__ import annotations

import csv
import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import agile_frontier_votes as v, agile_outcomes as score, agile_positions as pos
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.s3_tables import emit, read

f = v.f
m = f.meter
rules = v.controls
PUB = m.PUB
RESULT = PUB / "scale3_agile_frontier_record.json"
COST = PUB / "scale3_agile_frontier_cost.csv"


def produce(base, folder, positions):
    stamp, _, rows, votes, cost = v.fetch()
    assignment = rules.schedule(rows, votes)
    emit("agile_frontier_cost", cost, False)
    record = {}
    audit = {}
    for u in m.bank.UIDS:
        relevant = [r for r in rows.values() if r["uid"] == u]
        if not relevant:
            continue
        gold, expr, prior, labels = score.reference_ids(base, u, folder)
        direct, meta = pos.gold(base, positions, u)
        audit[str(u)] = dict(
            labels=labels,
            expressions=digest(sorted(expr)),
            original=digest(sorted(direct)),
            counter=dict(meta),
        )
        for row in relevant:
            key = row["group"]
            out = []
            candidates = f.ordered(row, "hash")
            caller = canonical(row["scope"])
            for opt in candidates:
                target = canonical(opt["target"])
                pair = caller, target
                where = (caller, *row["span"], target)
                out.append(
                    dict(
                        identity=digest(["residual", u, *pair])[:32],
                        seen=pair in gold,
                        aligned=where in direct and pair in gold,
                        primary=where in expr and pair in gold,
                        old=pair in prior["exported"],
                        score=opt["rank"],
                        original=opt["original"],
                        tie=f.tie(row, opt),
                    )
                )
            record[key] = dict(
                uid=u,
                group=key,
                kind=row["kind"],
                answers=votes[key],
                choices=out,
                assignment=assignment[key],
            )
        print("scored", u, len(relevant), flush=True)
    assert set(record) == set(rows)
    data = dict(plan=stamp, inputs=audit, decisions=record, cost=f.p.sha(COST.read_bytes()))
    validate(data)
    use(RESULT, data)


def validate(data):
    assert data["plan"] == f.p.sha(v.SPEC.read_bytes())
    assert data["cost"] == f.p.sha(COST.read_bytes())
    doc = read(v.SPEC)
    entries = doc["requests"]
    with COST.open(newline="") as stream:
        costs = list(csv.DictReader(stream))
    return verify_choices(entries, data["decisions"], costs)


def verify_choices(entries, rows, costs, *, native=False):
    """Replay controls from public commitments. Native preference is a separate control."""
    active = (*rules.ARMS, "native", "native_first") if native else rules.ARMS
    lookup = {r["group"]: r for r in entries}
    assert len(lookup) == len(rows) == len(entries)
    evidence = {}
    for key, r in rows.items():
        req = lookup[key]
        assert r["uid"] == req["uid"] and r["kind"] == req["shape"]
        c = r["choices"]
        n = len(c)
        assert r["group"] == key and n == req["size"]
        assert len({t["identity"] for t in c}) == n
        assert [t["tie"] for t in c] == sorted(t["tie"] for t in c)
        assert set(t["original"] for t in c) == set(range(n))
        for t in c:
            k = r["uid"], t["identity"]
            facts = t["seen"], t["old"]
            assert facts == evidence.setdefault(k, facts)
            assert t["seen"] or not (t["aligned"] or t["primary"])
        choices = r["assignment"]
        assert set(choices) == set(active)
        picks = r["answers"] or []
        assert choices["model"] == [i for i, b in picks]
        assert all(b in ("usage", "producer") for i, b in picks)
        assert choices["producer"] == [i for i, b in picks if b == "producer"]
        width = len(picks)
        assert width <= min(2, n)
        original = sorted(range(n), key=lambda i: c[i]["original"])
        ordered = sorted(original, key=lambda i: -c[i]["score"])
        assert choices["static"] == ordered[:width] and choices["first"] == ordered[:1]
        assert choices["original"] == original[:width]
        assert choices["hash"] == list(range(width)) and choices["all"] == list(range(n))
        if native:
            top = r["native"]
            assert type(top) is int and 0 <= top < n
            assert choices["native_first"] == [top]
            assert choices["native"] == ([top] + [i for i in ordered if i != top])[:width]
        for arm in active:
            assert all(type(i) is int for i in choices[arm])
            assert len(set(choices[arm])) == len(choices[arm]) and set(choices[arm]) <= set(
                range(n)
            )
    for u in m.bank.UIDS:
        rr = {k: r for k, r in rows.items() if r["uid"] == u}
        amount = sum(len(r["assignment"]["model"]) for r in rr.values())
        for arm in ("allocate", "scatter"):
            ranks = [
                (-c["score"], c["original"], c["tie"], key, i)
                for key, r in rr.items()
                for i, c in enumerate(r["choices"])
            ]
            expected = {k: [] for k in rr}
            placed = 0
            for a in sorted(ranks, key=None if arm == "allocate" else lambda a: a[2]):
                if placed == amount:
                    break
                _, _, _, k, i = a
                if len(expected[k]) < 2:
                    expected[k].append(i)
                    placed += 1
            assert placed == amount and all(
                r["assignment"][arm] == expected[k] for k, r in rr.items()
            )
    assert len(costs) == len(lookup) == len({s["group"] for s in costs})
    for s in costs:
        k = s["group"]
        assert s["request"] == lookup[k]["request"]
        assert int(s["uid"]) == rows[k]["uid"] and int(s["held"]) == lookup[k]["hold"]
        assert int(s["choices"]) == lookup[k]["size"]
        assert int(s["picked"]) == len(rows[k]["assignment"]["model"])
        assert bool(int(s["valid"])) == (rows[k]["answers"] is not None)
    return costs


def bag(rows, arm):
    candidates = {}
    for r in rows:
        for i in r["assignment"][arm]:
            t = r["choices"][i]
            if t["old"]:
                continue
            k = r["uid"], t["identity"]
            combined = candidates.setdefault(k, Counter())
            for field in ("seen", "aligned", "primary"):
                combined[field] += t[field]
    return candidates


def pairs(items, attr):
    return {k for k, v in items.items() if v[attr]}


def totals(rows):
    by = {k: bag(rows, k) for k in rules.ARMS}
    reference = pairs(by["model"], "seen")
    for arm, items in by.items():
        choices = [r["assignment"][arm] for r in rows]
        observed = pairs(items, "seen")
        yield dict(
            policy=arm,
            menus=len(rows),
            used=sum(map(bool, choices)),
            picks=sum(map(len, choices)),
            pairs=len(items),
            observed=len(observed),
            aligned=len(pairs(items, "aligned")),
            primary=len(pairs(items, "primary")),
            model_only=len(reference - observed),
            control_only=len(observed - reference),
            net=len(reference) - len(observed),
        )


def tables(save):
    data = read(RESULT)
    costs = validate(data)
    rows = list(data["decisions"].values())
    partitions = {
        "All9": rows,
        "Scale3": [r for r in rows if r["uid"] in m.bank.UIDS[:3]],
        "Dev6": [r for r in rows if r["uid"] in m.bank.UIDS[3:]],
    }
    partitions.update({f"p{u}": [r for r in rows if r["uid"] == u] for u in m.bank.UIDS})
    partitions.update({kind: [r for r in rows if r["kind"] == kind] for kind in f.QUOTA})
    partitions.update(
        {
            "one": [r for r in rows if len(r["choices"]) == 1],
            "multi": [r for r in rows if len(r["choices"]) > 1],
        }
    )
    results = [
        dict(panel=panel, **r) for panel, subset in partitions.items() for r in totals(subset)
    ]
    emit("agile_frontier_totals", results, save)
    return results, costs, rows


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (1, 5):
        raise SystemExit("Use --build STAGING TYPES POSITIONS")
    if len(sys.argv) > 1:
        assert sys.argv[1] == "--build"
        produce(*map(Path, sys.argv[2:]))
    data, _, _ = tables(len(sys.argv) > 1)
    for row in data[: len(rules.ARMS)]:
        print(
            row["policy"], row["picks"], row["pairs"], row["observed"], row["aligned"], row["net"]
        )
