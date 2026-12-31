"""Freeze the production candidate universe using only the initial, unassisted graph."""
from __future__ import annotations

import ast
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
import sys

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.fixpoint_prompts import compact
from scripts.v31.fp_directory import Directory, read
from scripts.v31.fp_domain import digest
from scripts.v31.fp_obligations import ScopeBook
from scripts.v31.fp_prepare import use
from scripts.v31.native import DEV
from scripts.v31.s3_panel import base_edges, driver, inputs
from scripts.v31.s3_sources import PANEL


def composite(c):
    match c.node.func:
        case ast.Attribute(value=ast.Attribute(value=ast.Name())):
            return True
    return False


def _summary(d, edges, usable):
    return Counter(edges=len(edges), production_edges=len(usable), scopes=len(d.prod.defs),
                      tickets=len(d.policy), roles=sum(len(x) for x, _ in d.batches(limit=len(d.policy))),
                      calls=len(d.index.calls), open=len(d.open),
                      alternatives=sum(len(t.choices) > 1 for t in d.open.values()),
                      two_hop=sum(composite(t.site) for t in d.open.values()),
                      total_hops=sum(composite(c) for c in d.prod.calls.values()))


def blind(base, uid):
    assert uid in PANEL
    edges = base_edges(base, uid)
    usable = [e for e in edges if not any(driver(uid, name) for name in e[:2])]
    d = Directory(inputs(base, uid, "library"), usable)
    assert d.index.digest == d.prod.digest
    assert not any(driver(uid, fn.module) for fn in d.prod.defs.values())
    data = d.snapshot()
    summary = _summary(d, edges, usable)
    print(uid, "inventory", dict(summary), flush=True)
    tasks = [asdict(t) for t in ScopeBook(d.prod).tasks(panel=True)]
    full = Lens(inputs(base, uid), non_test=False)
    for t in d.open.values():
        other = full.calls.get(t.key)
        assert other and ast.dump(other.node, include_attributes=True) == ast.dump(
            t.site.node, include_attributes=True
        )
    rec = dict(directory=data, full=full.digest, base=digest(edges),
               production=digest(usable), summary=summary, tasks=tasks)
    use(base / "plans" / f"inventory-{uid}.json", rec)
    print(uid, "contracts", Counter(t["kind"] for t in tasks), digest(rec), flush=True)


def get(base, uid, mode="library"):
    if uid in DEV:
        return read(uid)
    assert uid in PANEL
    rec = json.loads((base / "plans" / f"inventory-{uid}.json").read_bytes())
    snap = rec["directory"]
    d = Directory(inputs(base, uid, "library"), (), snap)
    assert compact(d.snapshot()) == compact(snap)
    if mode == "full":
        # Keep production offers and static priorities fixed, then bind live full-tree IR.
        d.index = Lens(inputs(base, uid), non_test=False)
        assert d.index.digest == rec["full"] and all(t.key in d.index.calls for t in d.open.values())
    return d


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 3:
        raise SystemExit("Supply a private staging directory and development project IDs.")
    for item in sys.argv[2:]:
        blind(Path(sys.argv[1]), int(item))
