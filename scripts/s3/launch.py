"""Full-build input adapter for the S2R experiment, without a solver change.

The library and full builds parse identical production bytes independently.
Use the registered Directory restoration to bind tickets to the full call
objects. A syntactically similar call from another snapshot remains invalid.
"""
from __future__ import annotations

import ast
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
from unittest.mock import patch

from scripts.v31 import fp_policy, s3_collect, s3_solve
from scripts.v31.fp_directory import restore
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import DEV
from scripts.v31.native_report import PUB
from scripts.v31.s3_commitments import LOCK
from scripts.v31.s3_directory import get
from scripts.v31.s3_sources import PANEL


def identity(call):
    h = call.host
    return (call.site, h.module, h.owner, h.name, call.kind, call.requested, call.receiver, call.extended,
            ast.dump(call.node, include_attributes=True))


def bind(directory):
    """The original library menu, weights, priority, symbol and location must agree."""
    before = directory.snapshot()
    previous = directory.open
    current = {}
    for ticket in restore(directory.index, before):
        old = previous[ticket.ident]
        assert identity(old.site) == identity(ticket.site)
        assert old == replace(ticket, site=old.site)
        assert ticket.site is directory.index.calls[old.key]
        assert ticket.ident not in current
        current[ticket.ident] = ticket
    assert list(previous) == list(current)
    directory.open = current
    assert directory.snapshot() == before
    return directory


def prepared(base, uid, mode="library"):
    d = get(base, uid, mode)
    if uid in PANEL and mode == "full":
        d = bind(d)
    assert all(t.site is d.index.calls[t.key] for t in d.open.values())
    return d


def audit(base, uid):
    assert uid in PANEL
    d = get(base, uid, "full")
    plan = json.loads((base / f"plans/inventory-{uid}.json").read_bytes())
    original = plan["directory"]
    assert d.index.digest == plan["full"] and d.prod.digest == original["production"]
    assert digest(d.snapshot()) == digest(dict(original, full=plan["full"]))
    n = sum(t.site is not d.index.calls[t.key] for t in d.open.values())
    original_plan = list(fp_policy.selections(d, "P0", {}, False))
    rows = [identity(item.call) for item in original_plan]
    assert len(original_plan) == len(d.open) == n
    bind(d)
    current = list(fp_policy.selections(d, "P0", {}, False))
    assert rows == [identity(item.call) for item in current]
    assert [r.targets for r in original_plan] == [r.targets for r in current]
    tasks, votes = s3_solve.tasks(base, uid, False)
    _, seed, _, meta = fp_policy.build(d, "P0", tasks, votes)
    assert len(seed.plan) == len(rows)
    assert meta["selection"] == [(r.call.site, r.targets, r.reason) for r in original_plan]
    proof = dict(uid=uid, full=d.index.digest, library=d.prod.digest, offers=n, rebound=len(seed.plan),
                 syntax=digest(rows), static_plan=meta["selection_sha256"], inventory=digest(original),
                 registered=digest(json.loads((base / f"plans/requests-{uid}.json").read_bytes())))
    use(base / "alignment" / f"{uid}.json", proof)
    print("verified", uid, n, digest(proof), flush=True)


def verify(details):
    lock = json.loads(LOCK.read_bytes())
    assert details["lock"] == digest(lock)
    assert details["adapter"] == sha256(Path(__file__).read_bytes()).hexdigest()
    assert len(details["projects"]) == 3
    for record, uid, planned in zip(details["projects"], PANEL, lock["projects"][:3], strict=True):
        assert record["uid"] == uid == planned["uid"]
        assert record["offers"] == record["rebound"] == planned["counts"]["seeds"]
        assert record["library"] == planned["source"] and record["registered"] == planned["digest"]
        assert all(len(record[key]) == 64 for key in ("syntax", "full", "inventory", "static_plan"))
    print("checked", sum(p["rebound"] for p in details["projects"]), "full-build tickets")


def receipt(base=None):
    path = PUB / "scale3_alignment_adapter.json"
    if base:
        details = dict(adapter=sha256(Path(__file__).read_bytes()).hexdigest(),
                       lock=digest(json.loads(LOCK.read_bytes())),
                       projects=[json.loads((base / f"alignment/{u}.json").read_bytes()) for u in PANEL])
        verify(details)
        use(path, details)
    verify(json.loads(path.read_bytes()))


def launch(base, tag, name):
    uid, mode, label, _ = name.split(":")
    assert int(uid) in PANEL + DEV
    if int(uid) in PANEL and mode == "full" and label not in ("B", "U"):
        proof = json.loads((base / f"alignment/{uid}.json").read_bytes())
        assert proof["uid"] == int(uid) and proof["rebound"] == proof["offers"]
    with patch.object(s3_solve, "get", prepared):
        s3_collect.batch(base, tag, name)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise ValueError("Use Python 3.12 with assertions")
    args = sys.argv[1:]
    if not args:
        receipt()
    elif args[0] == "--audit":
        audit(Path(args[1]), int(args[2]))
    elif args[0] == "--build":
        receipt(Path(args[1]))
    else:
        launch(Path(args[0]), args[1], args[2])
