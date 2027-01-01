"""Rebuild all unscored routes, then join previously sealed expression measurements."""

from __future__ import annotations

import csv
import sys

from scripts.s3 import agile_routed_results as extension, agile_rule_votes as a
from scripts.v31.s3_tables import emit, read

d = a.d
z = a.z
f = d.f
m = d.m
U = m.bank.UIDS


def tables():
    record = read(a.OUT)
    seed = read(d.DEST)
    assert record["plan"] == d.p.sha(d.DEST.read_bytes())
    assert record["invoices"] == d.p.sha(a.COST.read_bytes())
    assert record["source"] == seed["profiles"]
    assert record["extension"] == seed["extension"] == d.p.sha(d.ext.x.DEST.read_bytes())
    with a.COST.open() as fobj:
        costs = list(csv.DictReader(fobj))
    charges = {(int(r["uid"]), r["role"]): r for r in costs}
    inputs = read(extension.record("extension"))
    extension.validate("extension", inputs)
    assert inputs["plan"] == record["extension"]
    decisions = inputs["decisions"]
    profiles = []
    for g, i, x in record["features"]:
        row = decisions[g]
        c = row["choices"][i]
        profiles.append(
            dict(
                uid=row["uid"],
                group=g,
                index=i,
                pair=c["identity"],
                x=x,
                tie=c["tie"],
                rank=c["score"],
                original=c["original"],
            )
        )
    assert f.stable(profiles) == seed["profiles"]
    jobs, manifest = d.plan_for(profiles)
    assert manifest == seed
    assert len(record["ballots"]) == len(charges) == len(costs) == len(jobs) == 108
    cards = {}
    for b, req in zip(record["ballots"], seed["requests"], strict=True):
        uid, role, rule = b
        assert (uid, role) == (req["uid"], req["role"]) and (uid, role) not in cards
        cost = charges[uid, role]
        assert cost["request"] == req["request"] and int(cost["held"]) == req["hold"]
        assert int(cost["valid"]) == int(rule is not None)
        if rule is not None:
            assert cost["finish"] == "stop" and d.parse(d.p.canonical(rule)) == rule
        cards[uid, role] = rule
    votes = {g: r["answers"] for g, r in decisions.items()}
    schedules = a.assign(profiles, votes, cards, decisions)
    assert f.stable(schedules) == record["routes"]
    return costs, record, decisions, schedules


def measured(sites, route, scope):
    if scope not in ("all", "increment", "residual"):
        raise ValueError("scope")
    out = {k: set() for k in ("distinct", "retained", "hits", "aligned", "primary")}
    for g, i in route:
        row = sites[g]
        c = row["choices"][i]
        item = (row["uid"], c["identity"])
        out["distinct"].add(item)
        if scope != "all" and c["old"]:
            continue
        if scope == "residual" and c["earlier"]:
            continue
        out["retained"].add(item)
        if c["seen"]:
            out["hits"].add(item)
        for name in ("aligned", "primary"):
            if c[name]:
                out[name].add(item)
    assert out["aligned"] <= out["hits"] <= out["retained"] <= out["distinct"]
    assert out["primary"] <= out["hits"]
    return out


def stats(rows, schedules, policies=z.NAMES):
    for panel, projects in (
        ("All9", U),
        ("Scale3", U[:3]),
        ("Dev6", U[3:]),
        *((f"p{u}", (u,)) for u in U),
    ):
        for part in z.BUDGETS:
            choices = {
                name: [seat for u in projects for seat in schedules[f"{name}.{u}.{part}"]]
                for name in policies
            }
            assert len({len(v) for v in choices.values()}) == 1
            for scope in ("all", "increment", "residual"):
                groups = {name: measured(rows, picks, scope) for name, picks in choices.items()}
                t = groups["consensus"]
                for name, metrics in groups.items():
                    diffs = {}
                    for k in ("hits", "aligned", "primary"):
                        diffs[k + "_gained"] = len(t[k] - metrics[k])
                        diffs[k + "_lost"] = len(metrics[k] - t[k])
                    selections = choices[name]
                    yield dict(
                        panel=panel,
                        quarter=part,
                        scope=scope,
                        policy=name,
                        picks=len(selections),
                        menus=len({g for g, _ in selections}),
                        repeated=len(selections) - len(metrics["distinct"]),
                        **{k: len(v) for k, v in metrics.items()},
                        **diffs,
                    )


def verify(data):
    index = {(x["panel"], x["quarter"], x["scope"], x["policy"]): x for x in data}
    assert len(index) == len(data) == 12 * 4 * 3 * 31
    for quarter in z.BUDGETS:
        for name in z.NAMES:
            for scope in ("all", "increment", "residual"):
                keys = quarter, scope, name
                t = index["All9", *keys]
                for k in list(t)[4:]:
                    assert t[k] == sum(index[f"p{u}", *keys][k] for u in U)
                if name == "consensus":
                    continue
                for k in ("hits", "aligned", "primary"):
                    c = index["All9", quarter, scope, "consensus"]
                    assert c[k] == t[k] + t[k + "_gained"] - t[k + "_lost"]
    return index


def build(save):
    pct, state, rows, routes = tables()
    records = list(stats(rows, routes))
    index = verify(records)
    emit("agile_designs_totals", records, save)
    print("valid", sum(int(r["valid"]) for r in pct), "stages", state["stages"])
    for tag in z.BUILTIN:
        r = index["All9", 4, "residual", tag]
        print(
            tag,
            *(
                r[k]
                for k in (
                    "picks",
                    "retained",
                    "hits",
                    "aligned",
                    "primary",
                    "hits_gained",
                    "hits_lost",
                )
            ),
        )
    return index, pct, state


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in (["--build"], ["--check"]):
        raise SystemExit("Use --build or --check")
    build(sys.argv[1] == "--build")
