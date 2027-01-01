"""Evaluate paired family decisions only after the entire wave has returned."""

from __future__ import annotations

import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from fractions import Fraction
from pathlib import Path

from scripts.s3 import agile_family as q, agile_outcomes, agile_votes, live_ledger
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.s3_tables import emit, read

m = q.meter
p = q.p
CONTROLS = ("native", "source", "original", "hash")
ARMS = ("primary", *CONTROLS, "mirror", "agree", "exhaustive")


def spec(name):
    assert name in q.PANEL
    return m.PUB / f"scale3_agile_{name}.json"


def output(name):
    assert name in q.PANEL
    return m.PUB / f"scale3_agile_{name}_record.json"


def retrieve(name):
    path = spec(name)
    seal = p.sha(path.read_bytes())
    plan = read(path)
    jobs = m.load_series(name, seal)
    panels = read(m.HOME / (name + ".menus.json"))
    assert q.stable(panels) == plan["menus"]
    assert plan["producer"] == p.sha(Path(q.__file__).read_bytes())
    assert plan["source_reader"] == p.sha(Path(q.base.__file__).read_bytes())
    assert plan["system"] == p.sha(q.SYSTEM.encode())
    registry = {r["group"]: r for r in panels}
    payments = agile_votes.read_payments(seal)
    assert len(registry) * 2 == len(payments) == len(jobs)
    votes = defaultdict(dict)
    costs = []
    for info, job in zip(plan["requests"], jobs, strict=True):
        key = info["request"]
        entry = payments[key]
        e = live_ledger.audit_envelope(entry, key)
        assert entry["reserved"] == info["hold"] and entry["label"] == job["label"]
        if e:
            assert (
                entry["peak"]
                == p.cost(entry["hit"], entry["input"] - entry["hit"], entry["output"])
                <= info["hold"]
            )
            assert 0 <= entry["estimated"] <= entry["peak"]
        cost = live_ledger.line(entry, info, e)
        group = info["group"]
        row = registry[group]
        opts = q.ranked(row, "hash")
        order = opts[::-1] if info["reverse"] else opts
        data = q.json.loads(job["messages"][1]["content"])
        lookup = {c["id"]: i for i, c in zip(range(len(opts)), data["candidates"], strict=True)}
        assert [q.proposal(o) for o in order] == [
            (a["receiver"], a["method"]) for a in data["candidates"]
        ]
        assert info["commitment"] == q.stable([q.proposal(o) for o in order])
        assert info["size"] == len(order) and data["budget"] == info["budget"] == q.cap(len(order))
        answer = (
            q.parse(e["content"], len(opts))
            if e and e["status"] == "ok" and e["finish_reason"] == "stop"
            else None
        )
        key = "mirror" if info["reverse"] else "primary"
        assert key not in votes[group]
        votes[group][key] = [opts.index(order[lookup[z]]) for z in answer or []]
        costs.append(
            dict(
                **cost,
                group=group,
                presentation=key,
                valid=int(answer is not None),
                picked=len(answer or []),
            )
        )
    assert all(set(x) == {"primary", "mirror"} for x in votes.values())
    return seal, plan, registry, dict(votes), costs


def score(name, base, folder, probes):
    seal, _plan, registry, votes, costs = retrieve(name)
    panels = {}
    for uid in q.PANEL[name]:
        relevant = [r for r in registry.values() if r["uid"] == uid]
        if not relevant:
            continue
        gt, expr, old, labels = agile_outcomes.reference_ids(base, uid, folder)
        paths = read(probes / f"probe_strict648_{uid}_replay.json")
        assert paths["uid"] == uid and paths["method"] == "replay"
        delivered = {(q.canonical(r[1]), q.canonical(r[2])) for r in paths["rows"]}
        for row in relevant:
            group = row["group"]
            options = q.ranked(row, "hash")
            seen = set()
            rows = []
            for choice in options:
                pair = q.canonical(row["scope"]), q.canonical(choice["target"])
                assert pair not in old["exported"] and pair not in seen
                seen.add(pair)
                rows.append(
                    dict(
                        pair=digest(["family-proposal", uid, *pair])[:24],
                        observed=pair in gt,
                        earlier=pair in delivered,
                        aligned=(pair[0], *row["span"], pair[1]) in expr,
                    )
                )
            rankings = {k: [options.index(c) for c in q.ranked(row, k)] for k in CONTROLS}
            panels[group] = dict(
                uid=uid,
                labels=labels,
                layout=digest([row["scope"], row["span"]]),
                replay=digest(paths),
                options=rows,
                ranks=rankings,
                **votes[group],
            )
    print("scored groups", len(panels), flush=True)
    threshold = max(int(c["attempt"]) for c in costs)
    with closing(sqlite3.connect(m.DB.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        previous = db.execute(
            "select sum(coalesce(peak,reserved)) from attempts where id<=?", (threshold,)
        ).fetchone()[0]
    data = dict(
        wave=name,
        seal=seal,
        groups=panels,
        costs=costs,
        through=threshold,
        inclusive=m.INHERITED + previous,
    )
    check(data)
    use(output(name), data)


def check(data):
    path = spec(data["wave"])
    assert p.sha(path.read_bytes()) == data["seal"]
    plan = read(path)
    calls = data["costs"]
    assert len(data["groups"]) * 2 == len(calls) == len(plan["requests"])
    assert data["inclusive"] <= m.bank.LIMIT
    assert max(int(c["attempt"]) for c in calls) == data["through"]
    assert len({c["attempt"] for c in calls}) == len(calls)
    truth = {}
    for request, receipt in zip(plan["requests"], calls, strict=True):
        assert receipt["request"] == request["request"]
        group = request["group"]
        assert receipt["group"] == group
        x = data["groups"][group]
        assert x["uid"] == request["uid"] == int(receipt["uid"])
        n = len(x["options"])
        assert n == request["size"]
        for k in CONTROLS:
            assert sorted(x["ranks"][k]) == list(range(n))
        assert x["ranks"]["hash"] == list(range(n))
        kind = "mirror" if request["reverse"] else "primary"
        choices = x[kind]
        assert receipt["presentation"] == kind and receipt["picked"] == len(choices)
        assert not choices or receipt["valid"]
        assert len(choices) == len(set(choices)) <= q.cap(n)
        assert set(choices) <= set(range(n))
        assert (
            int(receipt["estimate"])
            <= int(receipt["peak"])
            <= int(receipt["held"])
            == request["hold"]
        )
        for option in x["options"]:
            key = option["pair"]
            fact = (option["observed"], option["earlier"])
            assert truth.setdefault(key, fact) == fact
    return data


def sample(x, arm):
    if arm == "exhaustive":
        return list(range(len(x["options"])))
    if arm == "agree":
        return [j for j in x["primary"] if j in x["mirror"]]
    if arm in CONTROLS:
        return x["ranks"][arm][: len(x["primary"])]
    return x[arm]


def panel(groups, arm, first=False):
    result = set()
    truth = set()
    earlier = set()
    aligned = set()
    picked = sites = site_hits = 0
    for x in groups.values():
        ids = sample(x, arm)
        selected = ids[:1] if first else ids
        sites += bool(selected)
        for j in selected:
            t = x["options"][j]
            pair = t["pair"]
            picked += 1
            result.add(pair)
            if t["observed"]:
                truth.add(pair)
                site_hits += 1
            if t["earlier"]:
                earlier.add(pair)
            if t["aligned"]:
                aligned.add(pair)
    assert aligned <= truth
    return (
        dict(
            sites=sites,
            picks=picked,
            pairs=len(result),
            observed=len(truth),
            site_hits=site_hits,
            aligned=len(aligned),
            new=len(result - earlier),
            new_hits=len(truth - earlier),
        ),
        truth,
        truth - earlier,
    )


def chance(groups):
    # Distinct union expectation for uniform matched counts sampled without replacement per site.
    absent = defaultdict(lambda: Fraction(1))
    hit = set()
    for x in groups.values():
        n = len(x["options"])
        k = len(x["primary"])
        for y in x["options"]:
            absent[y["pair"]] *= Fraction(n - k, n)
            if y["observed"]:
                hit.add(y["pair"])
    return dict(
        pairs=round(float(sum(1 - v for v in absent.values())), 4),
        observed=round(float(sum(1 - absent[y] for y in hit)), 4),
    )


def summarize(groups):
    records = []
    for scope in ["pooled", *map(str, sorted({x["uid"] for x in groups.values()}))]:
        focus = {g: x for g, x in groups.items() if scope == "pooled" or str(x["uid"]) == scope}
        for first in (False, True):
            _, base, extra = panel(focus, "primary", first)
            for arm in ARMS:
                if first and arm == "exhaustive":
                    continue
                row, hits, new = panel(focus, arm, first)
                records.append(
                    dict(
                        scope=scope,
                        first=int(first),
                        arm=arm,
                        **row,
                        only_primary=len(base - hits),
                        only_other=len(hits - base),
                        incremental_only_primary=len(extra - new),
                        incremental_only_other=len(new - extra),
                    )
                )
    return records


def sensitivity(groups):
    count = Counter()
    for x in groups.values():
        first = x["primary"][:1]
        second = x["mirror"][:1]
        count["groups"] += 1
        count["stable_sets"] += set(x["primary"]) == set(x["mirror"])
        count["stable_first"] += first == second
        count["responded_both"] += bool(first and second)
        count["paired_first"] += bool(first and first == second)
        count["chose_first"] += first == [0]
        count["chose_first_reverse"] += second == [len(x["options"]) - 1]
        count["picked"] += bool(first)
        k = x["ranks"]["native"][0]
        count["same_as_first_native"] += first == [k]
        if any(y["observed"] for y in x["options"]) and not x["options"][k]["observed"]:
            count["available_wrong"] += 1
            count["taken_wrong"] += bool(first)
            count["rescued"] += bool(first and x["options"][first[0]]["observed"])
    return dict(count)


def tables(name, make):
    data = check(read(output(name)))
    emit("agile_" + name + "_cost", data["costs"], make)
    groups = data["groups"]
    records = summarize(groups)
    emit("agile_" + name + "_outcomes", records, make)
    print("inclusive", p.money(data["inclusive"]), "matched random", chance(groups))
    print(sensitivity(groups))
    for r in records[: len(ARMS)]:
        print(
            r["arm"], r["picks"], r["pairs"], r["observed"], r["aligned"], r["new"], r["new_hits"]
        )


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or not args or args[0] not in q.PANEL:
        raise SystemExit("Use WAVE [--build STAGING TYPE_FOLDER PROBES]")
    series = args[0]
    if len(args) == 5 and args[1] == "--build":
        score(series, *map(Path, args[2:]))
    else:
        assert len(args) == 1
    tables(series, len(args) > 1)
