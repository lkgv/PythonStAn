"""Disjoint continuation of the residual dispatch experiment. No outcome inputs."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import agile_frontier as f, agile_routing as policy

p = f.p
m = f.meter
PREVIOUS = m.PUB / "scale3_agile_frontier.json"
DIGEST = "d60b5e4b9a7c67f303a7203f1190d3b2b8c30d1d3d13312f5c0d65f4dc767fb2"
DOC = "SCALE3_AGILE_EXTENSION_PLAN.md"
DEST = m.PUB / "scale3_agile_extension.json"
SLICE = 448
SALT = "residual-remainder-01"


def representatives(rows):
    bins = {}
    for r in rows:
        key = r["uid"], r["scope"], r["kind"], r["token"] or str(r["span"])
        bins.setdefault(key, []).append(r)
    return {
        r["group"]: r
        for group in bins.values()
        if (r := min(group, key=lambda t: f.stable([f.SALT, "within", t["group"]])))
    }


def split(rows, first):
    reps = representatives(rows)
    assert set(first) <= set(reps) and all(first[g] == reps[g] for g in first)
    return sorted(
        (v for k, v in reps.items() if k not in first),
        key=lambda t: f.stable([SALT, "queue", t["group"]]),
    )


def message_key(job):
    return f.stable(job["messages"])


def name(i):
    assert type(i) is int and 0 <= i < 100
    return f"carry{i:02d}"


def job_for(row, text, series):
    job, info = f.package(row, text)
    job["label"] = job["label"].replace("d_frontier.", "d_" + series + ".")
    return job, dict(info, request=m.bank.signature(job), hold=m.price(job))


def ingest(stage, root):
    assert p.sha(PREVIOUS.read_bytes()) == DIGEST
    plan = m.read(PREVIOUS)
    assert plan["producers"] == f.producers()
    assert plan["controls"] == p.sha(Path(policy.__file__).read_bytes())
    assert plan["system"] == p.sha(f.SYSTEM.encode())
    assert all(p.sha((root / n).read_bytes()) == h for n, h in plan["enumerators"].items())
    assert tuple(z["uid"] for z in plan["sources"]) == m.bank.UIDS
    rows = []
    cards = {}
    for src in plan["sources"]:
        uid = src["uid"]
        file = root / f"census774_{uid}.json"
        raw = m.read(file)
        assert raw["uid"] == uid and f.stable(raw["groups"]) == src["universe"]
        assert raw["before"] == src["before"]
        cards[uid] = card = f.Card(f.base.identity(uid, stage))
        assert card.d.digest == src["masked"]
        blocks = [row for group in raw["groups"].values() if (row := card.pack(uid, group))]
        assert f.stable(blocks) == src["screened"]
        rows.extend(blocks)
        print("checked", uid, len(blocks), flush=True)
    primary = {r["group"]: r for r in f.sample(rows)}
    initial = m.read(m.HOME / "frontier.menus.json")
    assert f.stable(initial) == plan["menus"] and all(primary[r["group"]] == r for r in initial)
    return cards, rows, primary


def prepare(stage, root, save=False):
    cards, rows, first = ingest(stage, root)
    blocked = {message_key(t) for t in m.load_series(f.NAME, DIGEST)}
    remaining = split(rows, first)
    allowed = []
    denied = Counter()
    for i, r in enumerate(remaining):
        series = name(len(allowed) // SLICE)
        try:
            job, info = job_for(r, cards[r["uid"]].render(r), series)
        except ValueError:
            denied["content_or_size"] += 1
            continue
        h = message_key(job)
        if h in blocked:
            denied["repeat"] += 1
            continue
        blocked.add(h)
        allowed.append((r, job, info))
        if i % 250 == 0:
            print("rendered", i, len(allowed), flush=True)
    assert len(allowed) + sum(denied.values()) == len(remaining)
    requests = [info for r, job, info in allowed]
    assert len(requests) == len({r["request"] for r in requests})
    digest = {
        "frontier": DIGEST,
        "salt": SALT,
        "doc": DOC,
        "screened": len(rows),
        "excluded": len(first),
        "remaining": len(remaining),
        "skipped": dict(denied),
        "producers": f.producers(),
        "controls": p.sha(Path(policy.__file__).read_bytes()),
        "producer": p.sha(Path(__file__).read_bytes()),
        "system": p.sha(f.SYSTEM.encode()),
        "model": p.MODEL,
        "limit": m.MAX_OUT,
        "kit": p.DIGEST,
        "transport": p.sha(Path(m.__file__).read_bytes()),
        "protocol_file": DOC,
        "protocol": p.sha((m.PUB / DOC).read_bytes()),
        "previous": m.C_BILL,
        "ceiling": m.bank.LIMIT,
        "width": SLICE,
    }
    sheets = {}
    for j in range(0, len(allowed), SLICE):
        series = name(j // SLICE)
        members, jobs, panel = map(list, zip(*allowed[j : j + SLICE], strict=True))
        plan = dict(digest, series=series, menus=f.stable(members), requests=panel)
        payload = (p.canonical(plan) + "\n").encode()
        stamp = p.sha(payload)
        if save:
            for suffix, body in ((".json", jobs), (".menus.json", members)):
                f.base.immutable(m.HOME / (series + suffix), (p.canonical(body) + "\n").encode())
            f.base.immutable(m.PUB / f"scale3_agile_{series}.json", payload)
            f.base.immutable(m.HOME / (series + ".sha256"), (stamp + "\n").encode())
            assert m.load_series(series, stamp) == jobs
        sheets[series] = dict(
            plan=stamp, count=len(members), candidates=sum(r["size"] for r in panel)
        )
        print(series, stamp, len(members), flush=True)
    result = dict(
        digest,
        shards=sheets,
        requests=f.stable(requests),
        sites=len(allowed),
        candidates=sum(r["size"] for r in requests),
        kinds=dict(Counter(r["shape"] for r in requests)),
        projects=dict(Counter(str(r["uid"]) for r in requests)),
    )
    if save:
        f.base.immutable(DEST, (p.canonical(result) + "\n").encode())
    print(
        "prepared",
        result["sites"],
        result["candidates"],
        result["kinds"],
        result["projects"],
        dict(denied),
    )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4 or sys.argv[1] not in ("--seal", "--inspect"):
        raise SystemExit("Use --seal or --inspect followed by STAGING and SOURCE")
    prepare(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[1] == "--seal")
