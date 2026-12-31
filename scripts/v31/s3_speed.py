"""Profile the same two transfer settings, using an immutable signed policy."""
from __future__ import annotations

from collections import Counter
from contextlib import ExitStack
from dataclasses import replace
from functools import wraps
from pathlib import Path
import sys
import time
from unittest.mock import patch

from pythonstan.tcb_core import orchestrator as core
from pythonstan.tcb_core.backfill import producer_backfill as backfill
from pythonstan.tcb_core.gates import package_class_v31
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver
from scripts.v31.fp_directory import MASK
from scripts.v31.fp_matrix import calculate
from scripts.v31.fp_package_trial import commitments, configuration
from scripts.v31.fp_pairs import check
from scripts.v31.input_audit import require_tree
from scripts.v31.native import write


def clock(mod, key, costs, freq):
    method = getattr(mod, key)
    origin = time.process_time()

    @wraps(method)
    def f(*args, **kwargs):
        start = time.process_time_ns()
        try:
            value = method(*args, **kwargs)
            return tuple(value) if key == "writes" else value
        finally:
            freq[key] += 1
            elapsed = time.process_time_ns() - start
            costs[key] += elapsed
            if key == "_eval_slice" and elapsed >= 1_000_000_000:
                _, request, cut, *_ = args
                print("large", freq[key], request.scope_id, request.stmt_id, cut.total_ir_stmts,
                      len(cut.included_scopes), cut.is_truncated, round(elapsed/1e9, 2), flush=True)
            elif key == "solve_to_fixpoint":
                print("global", freq[key], round(elapsed/1e9, 2), flush=True)
            if key == "_eval_slice" and (freq[key] == 1 or freq[key] % 25 == 0):
                print(key, freq[key], round(costs[key]/1e9, 2),
                      round(time.process_time()-origin, 2), flush=True)
    return patch.object(mod, key, f)


def run(path, uid, policy, packages, sync, timed, compact=False):
    root = MASK / str(uid)
    assert not path.exists() and policy in ("L", "P0")
    require_tree(uid, root)
    cfg, *rest = configuration(root, uid, "full", policy, packages)
    budgets = ((25, 4000), (8, 640), (4, 256), (2, 128), (1, 128))
    funcs, statements = budgets[compact]
    cfg = replace(cfg, max_slice_funcs=funcs, max_slice_stmts=statements)
    p = replace(cfg.pointer, batch_additive_backfills=sync, enforce_slice_bounds=bool(compact))
    selected = (replace(cfg, pointer=p), *rest)
    cost, freq, flags = Counter(), Counter(), {}

    def project(out, edges):
        for e in out.telemetry_events:
            if e.event_name == "additive_rounds":
                flags.update(e.counters)
        return commitments(out, edges)

    with ExitStack() as stack:
        if timed:
            for obj, key in ((core, "_frontend"), (core, "_global"), (core, "_refine"),
                             (core, "_contracts"), (backfill, "settle_additive_backfills"),
                             (core._RefinementPass, "_eval_slice"), (package_class_v31, "writes"),
                             (IncrementalPointsToSolver, "solve_to_fixpoint")):
                stack.enter_context(clock(obj, key, cost, freq))
        row = calculate(root, uid, policy, selected, project=project)
    check(row)
    flags["oversize"] = row["events"].get("oversize_root", 0)
    assert row["settled"] and not row["exhausted"]
    row["calibration"] = dict(packages=packages, sync=sync, ns=cost, calls=freq, flags=flags,
                              funcs=cfg.max_slice_funcs, stmts=cfg.max_slice_stmts, strict=bool(compact))
    write(path, row)
    print(uid, policy, packages, sync, row["cpu_ns"]/1e9, row["solver_s"],
          row["domain"]["inserted"], row["local_budget"]["visited"], flags, flush=True)
    print(dict(freq), {k: round(v/1e9, 3) for k, v in cost.items()}, flush=True)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (7, 8) or any(k not in ("0", "1") for k in sys.argv[4:7]):
        raise SystemExit("Provide boolean settings before an optional slice envelope.")
    if len(sys.argv) == 8 and sys.argv[7] not in ("0", "1", "2", "3", "4"):
        raise SystemExit("Provide OUTPUT UID POLICY PACKAGE BATCH CLOCK [COMPACT].")
    run(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], *(k == "1" for k in sys.argv[4:7]),
        int(sys.argv[7]) if len(sys.argv) == 8 else 0)
