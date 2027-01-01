"""Settle design jobs and freeze schedules before joining any dynamic evidence."""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path
from time import process_time_ns

from scripts.s3 import agile_designs as d, agile_portfolio as z, agile_routed as r
from scripts.v31.fp_prepare import use
from scripts.v31.s3_tables import emit, read

p = d.p
f = d.f
m = d.m
PUB = m.PUB
OUT = PUB / "scale3_agile_designs_fixed.json"
COST = PUB / "scale3_agile_designs_cost.csv"


def load_plan(profiles):
    key = p.sha(d.DEST.read_bytes())
    jobs, manifest = d.plan_for(profiles)
    assert manifest == read(d.DEST)
    assert jobs == m.load_series(d.NAME, key)
    return key, jobs, manifest


def collect(profiles):
    key, jobs, manifest = load_plan(profiles)
    v = d.ext.v
    entries = v.agile_votes.read_payments(key)
    assert len(entries) == len(jobs) == 108
    ballots = []
    by = {}
    paid = []
    for info, j in zip(manifest["requests"], jobs, strict=True):
        token = info["request"]
        t = entries[token]
        assert t["status"] != "pending"
        assert t["reserved"] == info["hold"] and j["label"] == t["label"]
        e = v.live_ledger.audit_envelope(t, token)
        if e:
            assert t["peak"] == p.cost(t["hit"], t["input"] - t["hit"], t["output"]) <= info["hold"]
        ans = (
            d.parse(e["content"])
            if e and e["status"] == "ok" and e["finish_reason"] == "stop"
            else None
        )
        a = (info["uid"], info["role"])
        assert a not in by
        by[a] = ans
        paid.append(dict(**v.live_ledger.line(t, info, e), role=a[1], valid=int(ans is not None)))
        ballots.append([*a, ans])
    return key, by, ballots, sorted(paid, key=lambda v: int(v["attempt"]))


def assign(profiles, votes, designs, reference):
    data = {}
    for u, name, level, route in z.schedule(profiles, votes, designs):
        key = f"{name}.{u}.{level}"
        assert key not in data and len(route) == len(set(route))
        if level == 4 and name in ("allocate", "semantic"):
            control = "model" if name == "semantic" else name
            targets = {
                (g, i)
                for g, t in reference.items()
                if t["uid"] == u
                for i in t["assignment"][control]
            }
            assert set(route) == targets
        data[key] = route
    assert len(data) == len(m.bank.UIDS) * len(z.NAMES) * len(z.BUDGETS)
    return data


def public_reference(rows, assigned):
    return {k: dict(uid=row["uid"], assignment=assigned[k]) for k, row in rows.items()}


def freeze(folder):
    assert not (PUB / "scale3_agile_extension_record.json").exists()
    started = process_time_ns()
    profiles = d.anonymous()
    assert profiles == read(m.HOME / (d.NAME + ".features.json"))
    collective = process_time_ns()
    key, cards, ballots, paid = collect(profiles)
    emit("agile_designs_cost", paid, not COST.exists())
    loaded = process_time_ns()
    extension, rows, votes, assigned, _ = r.fetch("extension")
    t0 = process_time_ns()
    directions = assign(profiles, votes, cards, public_reference(rows, assigned))
    time = process_time_ns()
    session = dict(
        plan=key,
        extension=extension,
        source=f.stable(profiles),
        ballots=ballots,
        features=[[v["group"], v["index"], v["x"]] for v in profiles],
        invoices=p.sha(COST.read_bytes()),
        routes=f.stable(directions),
        stages=dict(
            profiles=collective - started,
            designs=loaded - collective,
            receipts=t0 - loaded,
            policies=time - t0,
        ),
    )
    if OUT.exists():
        old = read(OUT)
        session["stages"] = old["stages"]
    use(folder / "schedule.json", directions)
    for name in ("consensus", "remove_votes", "consensus_static", "fixed"):
        for uid in m.bank.UIDS:
            chosen = defaultdict(list)
            for g, i in directions[f"{name}.{uid}.4"]:
                chosen[g].append(i)
            items = []
            for g in sorted(chosen, key=lambda key: r.rules.cost_order(key, rows[key])):
                row = rows[g]
                assert row["uid"] == uid
                menu = f.ordered(row, "hash")
                targets = [menu[i]["name"] for i in chosen[g]]
                assert 1 <= len(targets) == len(set(targets)) <= 2
                items.append([row["scope"], row["span"], row["mode"], targets])
            use(folder / f"{name}.{uid}.json", dict(uid=uid, plan=key, arm=name, directions=items))
    use(OUT, session)
    print(
        "frozen",
        len(paid),
        Counter(x["valid"] for x in paid),
        len(directions),
        session["routes"],
        flush=True,
    )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3 or sys.argv[1] != "--freeze":
        raise SystemExit("Use --freeze OUTDIR")
    freeze(Path(sys.argv[2]))
