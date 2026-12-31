"""Audit staged program files, including data outside the historical Python digest."""
from __future__ import annotations

import json
import sys
from dataclasses import asdict
from hashlib import sha256

from pythonstan.frontend.config_cues_v31 import cues
from scripts.v31.fp_domain import digest
from scripts.v31.fp_micro_scores import RESULT
from scripts.v31.input_audit import files
from scripts.v31.native import dyn, write

OUTPUT = RESULT.with_name("body_inputs.json")


def snapshot(root):
    py = files(root)
    data = {}
    for p in root.rglob("*"):
        assert not p.is_symlink() and p.name not in ("ground_truth.json", "_spec.json")
        if p.is_file() and p.suffix != ".py":
            assert p.suffix in {".json", ".toml", ".ini", ".yaml", ".cfg"}
            data[p.relative_to(root).as_posix()] = sha256(p.read_bytes()).hexdigest()
    hints = [asdict(c) for c in cues(root.iterdir())]
    return dict(source=digest(py), python=len(py), data=data, count=len(hints),
                cue_hash=digest(hints), tree=digest({**py, **data}))


def audit():
    result = {}
    old = json.loads(RESULT.read_text())
    for case, row in zip(dyn.discover_pydysem_cases(), old, strict=True):
        uid = case.case_id
        assert uid == row["uid"] and uid not in result
        with dyn.isolated_case_workspace(case) as path:
            item = snapshot(path)
        for record in row["arms"].values():
            assert item["source"] == record["work"]["pair"]["source"]
        result[uid] = item
    assert len(result) == 160
    return result


def check(record):
    items = audit()
    if record:
        write(OUTPUT, items)
    assert items == json.loads(OUTPUT.read_text())
    print("Programs, Python, resources, cues", len(items),
          sum(r["python"] for r in items.values()),
          sum(len(r["data"]) for r in items.values()), sum(r["count"] for r in items.values()))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use assertions and no arguments for verification")
    check(bool(sys.argv[1:]))
