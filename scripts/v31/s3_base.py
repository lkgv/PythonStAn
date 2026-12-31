"""Obtain an unassisted, masked call graph before preparing any requests."""
import json
from pathlib import Path
import sys
import time

from scripts.v31.fp_directory import MASK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_matrix import controls
from scripts.v31.input_audit import files
from scripts.v31.native import solve, write
from scripts.v31.s3_sources import PANEL


def run(base, uid):
    assert uid in PANEL
    src = MASK / str(uid)
    output = base / "base" / f"{uid}.json"
    assert not output.exists()
    cfg, _, _, _ = controls("B")
    fp = digest(files(src))
    start = time.process_time()
    row, out, edges, records = solve(src, "B", cfg=cfg)
    s = out.pt_solver
    row.update(cpu_s=time.process_time()-start, source_sha256=fp, uid=uid, arm="B", accepted=[],
               scopes=len(s._scopes), statements=sum(len(u.stmts) for u in s._scopes.values()))
    assert row["settled"] and not row["exhausted"] and digest(files(src)) == fp
    write(output, row)
    print(uid, row["statements"], len(row["edges"]), row["cpu_s"], row["solver_s"], flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Use CPython 3.12 with assertions.")
    run(Path(sys.argv[1]), int(sys.argv[2]))
