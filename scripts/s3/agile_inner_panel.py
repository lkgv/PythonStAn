"""Nested-scope request ledger and transport. No observation reader."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import (
    agile_family,
    agile_frontier as f,
    agile_inner as inner,
    agile_menu,
    agile_queries as base,
    agile_routing as routes,
    agile_votes,
    live_ledger,
)

m = inner.meter
p = inner.p
SPEC = m.PUB / "scale3_agile_inner.json"
DOC = "SCALE3_AGILE_INNER_PLAN.md"


def dependencies():
    return {
        Path(z.__file__).name: p.sha(Path(z.__file__).read_bytes())
        for z in (agile_family, f, inner, agile_menu, base, routes, sys.modules[__name__])
    }


def files(root, probes):
    source = root / "prototypes" / "nested2"
    units = [
        source / n for n in ("nested_branch.py", "witness_inner_v31.py", "witness_lexical_v31.py")
    ]
    units.extend(
        (
            root / "prototypes/admission3/witness_family_v31.py",
            root / "family_menu.py",
            probes / "native641.py",
            probes / "ir634.py",
        )
    )
    return {a.name: p.sha(a.read_bytes()) for a in units}


def distinct(selected):
    """Keep the first identical payload in the precomputed hash permutation."""
    shown = {}
    for row, job, item in selected:
        key = f.stable(job["messages"])
        if key in shown:
            assert row["uid"] == shown[key]["uid"]
            assert row["group"] != shown[key]["group"]
            continue
        shown[key] = row
        yield row, job, item


def gather(stage, root, probes):
    enumerator = files(root, probes)
    menus = root / "menus" / "inner-n2"
    entries, selected = inner.gather(stage, menus, inner.meter.bank.UIDS)
    primary = {}
    for entry in entries:
        u = entry["uid"]
        raw = inner.read_menu(u, menus)
        meta = m.read(root / "nested_trial" / "n2" / f"{u}.json")
        assert meta["uid"] == u and meta["tag"] == "n2"
        assert meta["menu_sha256"] == p.sha((menus / f"inner_{u}.json").read_bytes())
        assert meta["inner_sha256"] == enumerator["witness_inner_v31.py"]
        assert meta["lex_sha256"] == enumerator["witness_lexical_v31.py"]
        assert entry["universe"] == f.stable(raw)
        entry["enumeration"] = meta["enumeration"]
        entry["prior"] = meta["source_sha256"]
        for r in raw:
            primary[u, r["id"]] = r["static"]
    rows = []
    jobs = []
    info = []
    for row, job, item in distinct(selected):
        assert inner.package(row, job["messages"][1]["content"]) == (job, item)
        order = inner.ordered(row, "hash")
        nominal = primary[row["uid"], row["site"]]
        (ix,) = [i for i, c in enumerate(order) if c["cls"] == nominal]
        rows.append(dict(row, native=ix))
        jobs.append(job)
        info.append(item)
    assert len({f.stable(j["messages"]) for j in jobs}) == len(jobs) > 0
    for entry in entries:
        member = [r for r in rows if r["uid"] == entry["uid"]]
        entry["dispatched"] = len(member)
        entry["distinct_options"] = sum(len(r["choices"]) for r in member)
        entry["repeated"] = entry["retained"] - len(member)
        assert 0 <= entry["repeated"] <= entry["retained"]
    return entries, enumerator, rows, jobs, info


def seal(stage, root, probes):
    entries, kit, rows, jobs, requests = gather(stage, root, probes)
    doc = dict(
        series=inner.NAME,
        salt=inner.SALT,
        previous=m.C_BILL,
        ceiling=m.bank.LIMIT,
        model=p.MODEL,
        kit=p.DIGEST,
        limit=m.MAX_OUT,
        transport=p.sha(Path(m.__file__).read_bytes()),
        protocol_file=DOC,
        protocol=p.sha((m.PUB / DOC).read_bytes()),
        system=p.sha(inner.SYSTEM.encode()),
        enumerators=kit,
        producers=dependencies(),
        sources=entries,
        menus=f.stable(rows),
        requests=requests,
    )
    payload = (p.canonical(doc) + "\n").encode()
    stamp = p.sha(payload)
    for suffix, data in ((".json", jobs), (".menus.json", rows)):
        base.immutable(m.HOME / (inner.NAME + suffix), (p.canonical(data) + "\n").encode())
    base.immutable(SPEC, payload)
    base.immutable(m.HOME / (inner.NAME + ".sha256"), (stamp + "\n").encode())
    assert m.load_series(inner.NAME, stamp) == jobs
    print(inner.NAME, "sealed", len(rows), sum(len(r["choices"]) for r in rows), stamp, flush=True)


def locked():
    plan = m.read(SPEC)
    assert plan["producers"] == dependencies() and plan["system"] == p.sha(inner.SYSTEM.encode())
    stamp = p.sha(SPEC.read_bytes())
    jobs = m.load_series(inner.NAME, stamp)
    members = m.read(m.HOME / "inner.menus.json")
    assert f.stable(members) == plan["menus"]
    for job, row, req in zip(jobs, members, plan["requests"], strict=True):
        text = job["messages"][1]["content"]
        clean = dict(row)
        index = clean.pop("native")
        assert type(index) is int and 0 <= index < len(clean["choices"])
        assert inner.package(clean, text) == (job, req)
        cards = json.loads(text)["candidates"]
        assert [(o["id"], o["receiver_class"], o["dispatch"]) for o in cards] == [
            (f"C{i + 1}", c["cls"], c["target"]) for i, c in enumerate(inner.ordered(clean, "hash"))
        ]
    return stamp, plan, members, jobs


def decision(rows, answers):
    assignment = routes.schedule(rows, answers)
    for g, r in rows.items():
        width = len(assignment[g]["model"])
        order = [r["native"]] + [i for i in routes.rank(r, "static") if i != r["native"]]
        assert len(order) == len(r["choices"]) and len(set(order)) == len(order)
        assignment[g]["native"] = order[:width]
        assignment[g]["native_first"] = order[:1]
    return assignment


def receipts():
    stamp, plan, members, jobs = locked()
    payments = agile_votes.read_payments(stamp)
    assert len(members) == len(payments) and all(
        e["status"] != "pending" for e in payments.values()
    )
    ballots = {}
    costs = []
    for r, j, k in zip(members, jobs, plan["requests"], strict=True):
        key = k["request"]
        item = payments[key]
        assert item["reserved"] == k["hold"] and item["label"] == j["label"]
        receipt = live_ledger.audit_envelope(item, key)
        if receipt:
            assert (
                item["peak"]
                == p.cost(item["hit"], item["input"] - item["hit"], item["output"])
                <= k["hold"]
            )
            assert 0 <= item["estimated"] <= item["peak"]
        data = (
            inner.parse(receipt["content"], k["size"])
            if receipt and receipt["status"] == "ok" and receipt["finish_reason"] == "stop"
            else None
        )
        ballots[r["group"]] = data
        costs.append(
            dict(
                **live_ledger.line(item, k, receipt),
                group=r["group"],
                valid=int(data is not None),
                choices=k["size"],
                picked=len(data or []),
                shape=r["kind"],
            )
        )
    rows = {r["group"]: r for r in members}
    return (
        stamp,
        rows,
        ballots,
        decision(rows, ballots),
        sorted(costs, key=lambda e: int(e["attempt"])),
    )


def save(root):
    from scripts.v31.fp_prepare import use
    from scripts.v31.s3_tables import emit

    stamp, rows, _votes, assigned, costs = receipts()
    emit("agile_inner_cost", costs, True)
    for arm in routes.ARMS:
        dirs = routes.directions(rows, assigned, arm)
        for u in m.bank.UIDS:
            use(
                root / f"{arm}.{u}.json",
                dict(uid=u, plan=stamp, arm=arm, directions=dirs.get(u, [])),
            )
    print(
        len(costs),
        Counter(r["status"] for r in costs),
        Counter(r["finish"] for r in costs),
        sum(r["valid"] for r in costs),
        sum(r["picked"] for r in costs),
        p.money(sum(int(r["peak"]) for r in costs)),
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    if len(sys.argv) == 5 and sys.argv[1] == "--seal":
        seal(*map(Path, sys.argv[2:]))
    elif sys.argv[1:] == ["--check"]:
        print(locked()[0])
    elif len(sys.argv) == 3 and sys.argv[1] == "--directions":
        save(Path(sys.argv[2]))
    else:
        raise SystemExit("Use --seal STAGE REPLAY PROBES, --check or --directions DEST")
