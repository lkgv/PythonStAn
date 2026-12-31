"""Run one arm in separate program sessions, on source and entry metadata alone."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.fp_directory import WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_matrix import MAIN, calculate, controls
from scripts.v31.input_audit import files
from scripts.v31.micro_base import anchors
from scripts.v31.native import dyn, write

MICRO = WORK / "micro"


def source_only(root):
    assert not any(p.name in {"ground_truth.json", "_spec.json"} for p in root.rglob("*"))
    assert all(Path(f).suffix == ".py" for f in files(root))


def fresh_output(out, _):
    return dict(anchors=anchors(out))


def record(root, entry, arm, uid, folder=MICRO):
    source_only(root)
    roots = frozenset((entry[0], ".".join(entry)))
    if arm in ("B", "U"):
        config = controls(arm)
    else:
        from scripts.v31.fp_micro_plan import micro_config
        config = micro_config(root, arm, uid, folder)
    rec = calculate(root, uid, arm, config, roots=roots, project=fresh_output)
    assert rec["source_sha256"] == digest(files(root))
    rec.update(entry=entry)
    write(folder / arm / f"{uid}.json", rec)
    return rec


def run(arm, folder, start=0, stop=160):
    assert arm in MAIN
    cases = dyn.discover_pydysem_cases()
    assert len(cases) == len({c.case_id for c in cases}) == 160
    for i, case in enumerate(cases):
        if not start <= i < stop:
            continue
        uid = case.case_id
        entry = (case.entry_module, case.entry_func)
        dst = folder / arm / f"{uid}.json"
        with dyn.isolated_case_workspace(case) as root:
            if dst.exists():
                rec = json.loads(dst.read_text())
                assert tuple(rec["entry"]) == entry and rec["source_sha256"] == digest(files(root))
                assert rec["arm"] == arm and rec["uid"] == uid
            else:
                rec = record(root, entry, arm, uid, folder)
        print(i, arm, uid, rec["settled"], rec["exhausted"], rec["solver_s"],
              rec["domain"]["inserted"], flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Use CPython 3.12 with assertions")
    run(sys.argv[1], WORK / sys.argv[2], *map(int, sys.argv[3:]))
