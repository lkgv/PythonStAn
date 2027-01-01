"""Assemble frozen routing decisions. Only complete panels can be decoded.
No observation loaders. Batch boundaries never affect the allocation policy.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import (
    agile_extension_votes as ext,
    agile_inner_panel as inner,
    agile_routing as rules,
)
from scripts.v31.fp_prepare import use
from scripts.v31.s3_tables import emit

m = ext.m
p = ext.p
f = ext.f
EXTRA = ("native", "native_first")


def source(panel):
    if panel == "inner":
        manifest = m.read(inner.SPEC)
        assert manifest["protocol"] == p.sha((m.PUB / inner.DOC).read_bytes())
        assert manifest["producers"] == inner.dependencies()
        assert manifest["system"] == p.sha(inner.inner.SYSTEM.encode())
        assert manifest["series"] == panel
        assert manifest["transport"] == p.sha(Path(m.__file__).read_bytes())
        assert manifest["limit"] == m.MAX_OUT and manifest["model"] == p.MODEL
        assert manifest["ceiling"] == m.bank.LIMIT and manifest["kit"] == p.DIGEST
        assert sum(x["dispatched"] for x in manifest["sources"]) == len(manifest["requests"])
        return p.sha(inner.SPEC.read_bytes()), manifest["requests"], [panel]
    if panel != "extension":
        raise ValueError("Unknown development panel")
    doc, entries = ext.manifest()
    return p.sha(ext.x.DEST.read_bytes()), entries, list(doc["shards"])


def arms(panel):
    if panel == "extension":
        return rules.ARMS
    if panel == "inner":
        return (*rules.ARMS, *EXTRA)
    raise ValueError("Unknown development panel")


def fetch(panel):
    key, entries, batches = source(panel)
    if panel == "inner":
        stamp, rows, votes, assignment, costs = inner.receipts()
        assert stamp == key
        emit("agile_inner_cost", costs, False)
    else:
        doc, _ = ext.manifest()
        rows = {}
        votes = {}
        costs = []
        for name in batches:
            members, replies, deployed = ext.batch(doc, name)
            emit("agile_" + name + "_cost", deployed, False)
            assert not (votes.keys() & replies.keys())
            votes.update(replies)
            rows.update((r["group"], r) for r in members)
            costs.extend(deployed)
        assert len(entries) == len(rows) == len(votes) == len(costs)
        assignment = rules.schedule(rows, votes)
    assert set(assignment) == set(votes) == set(rows) == {e["group"] for e in entries}
    assert len(entries) == len(rows) == len({e["request"] for e in costs})
    assert {e["request"] for e in costs} == {e["request"] for e in entries}
    for uid in m.bank.UIDS:
        counts = Counter()
        for k, r in rows.items():
            if r["uid"] != uid:
                continue
            assert set(assignment[k]) == set(arms(panel))
            counts.update({a: len(v) for a, v in assignment[k].items()})
        for a in ("allocate", "scatter", *rules.CONTROLS):
            assert counts[a] == counts["model"]
    return key, rows, votes, assignment, costs


def destinations(rows, allocation, arm):
    if arm not in EXTRA:
        return rules.directions(rows, allocation, arm)
    remapped = {k: {"first": a[arm]} for k, a in allocation.items()}
    return rules.directions(rows, remapped, "first")


def export(panel, dest):
    key, rows, votes, assignment, costs = fetch(panel)
    hashes = {}
    for arm in arms(panel):
        records = destinations(rows, assignment, arm)
        for uid in m.bank.UIDS:
            data = dict(uid=uid, plan=key, arm=arm, directions=records.get(uid, []))
            path = dest / f"{arm}.{uid}.json"
            use(path, data)
            hashes[path.name] = p.sha(path.read_bytes())
    summary = dict(
        plan=key,
        menus=len(rows),
        requests=len(costs),
        valid=sum(v is not None for v in votes.values()),
        nominated=sum(len(t["model"]) for t in assignment.values()),
        decisions=f.stable(assignment),
        receipts=f.stable(costs),
        files=hashes,
    )
    use(dest / "control.json", summary)
    print(
        panel,
        summary["requests"],
        summary["valid"],
        summary["nominated"],
        summary["decisions"],
        flush=True,
    )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4 or sys.argv[1] != "--directions":
        raise SystemExit("Use --directions PANEL PRIVATE_FOLDER")
    export(sys.argv[2], Path(sys.argv[3]))
