"""Prospective signature decoding at Scale-3 settings on the unchanged 160 cases.

The signed amendments have already been checked against the exact strings in the
original displayed menus. Run each fresh baseline before guided comparisons.
"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
import json
import sys
from unittest.mock import patch

from scripts.v31 import fp_decorator_trial as matched, fp_micro_interventions as baseline
from scripts.v31.fp_joint_config import trace
from scripts.v31.fp_matrix import calculate
from scripts.v31.s3_schedule import FUNCS, STMT_LIMIT, Schedule, universe
from scripts.v31.s3_solve import solver_clock

GROUP = "scale"


def configure(root, arm, uid, recipe, changes):
    cfg, seed, advisor, meta = _configure(root, arm, uid, recipe, changes)
    plan = cfg.pointer.fixpoint
    if plan is not None:
        plan = replace(plan, independent_stages=True, package_classes=True, decorated_seeds=True)
    opts = replace(cfg.pointer, fixpoint=plan, separate_decorator_returns=True,
                   batch_additive_backfills=True, enforce_slice_bounds=True)
    return replace(cfg, pointer=opts, max_slice_funcs=FUNCS, max_slice_stmts=STMT_LIMIT), seed, advisor, meta


def measure(root, uid, arm, config, *, roots, project):
    schedule = None
    phases = []
    if arm != "B":
        path = baseline.ROOT / GROUP / "original/B" / (uid + ".json")
        row = json.loads(path.read_bytes())
        assert row["uid"] == uid and row["arm"] == "B"
        schedule = Schedule(row["projection"]["universe"], 200, config[2].roles if config[2] else {})

    def checked(out, edges):
        item = project(out, edges)
        if arm == "B":
            item["universe"] = universe(out.pt_solver)
        return item

    with solver_clock() as times, trace(phases), (schedule.bind() if schedule else nullcontext()):
        record = calculate(root, uid, arm, config, roots=roots, project=checked)
    solver_time, = times
    record.update(solver_cpu_ns=solver_time, phases=phases)
    if schedule:
        record["schedule"] = schedule.receipt(record)
    return record


_configure = baseline.configuration


def run(arm, selected):
    with patch.object(matched, "TREATMENT", GROUP), patch.object(
        baseline, "configuration", configure
    ), patch.object(baseline, "calculate", measure):
        matched.run(arm, selected)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or len(sys.argv) < 2:
        raise RuntimeError("Use ARM [CASE...] with CPython 3.12 and assertions")
    run(sys.argv[1], set(sys.argv[2:]))
