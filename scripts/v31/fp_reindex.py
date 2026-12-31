"""Re-index physical instruction IDs after frontend changes without retagging a source key."""
from __future__ import annotations

import json

from scripts.v31.fp_dev_alignment import statements
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_library import library
from scripts.v31.input_audit import require_tree
from scripts.v31.native import DEV, write


def reindex(uid, mode):
    mask = MASK / str(uid)
    require_tree(uid, mask)
    root = mask if mode == "full" else library(uid, mask)
    current, _ = statements(root)
    old = json.loads((WORK / "coordinates71" / mode / f"{uid}.json").read_text())
    fresh = {}
    seen = set()
    for name, info in old.items():
        key = tuple(info["span"])
        latest = sorted(current.get(key, ()))
        assert not seen.intersection(latest) and len(latest) == len(set(latest))
        seen.update(latest)
        fresh[name] = dict(info, instructions=latest)
    assert all(dict(row, instructions=old[k]["instructions"]) == old[k] for k, row in fresh.items())
    write(WORK / "coordinates80" / mode / f"{uid}.json", fresh)
    print(uid, mode, len(fresh), sum(old[k] != v for k, v in fresh.items()),
          len(seen), digest(old), digest(fresh), flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    for variant in ("library", "full"):
        for project in DEV:
            reindex(project, variant)
