"""One fresh, offline treatment at a time. Do not import any dynamic panel here."""
from __future__ import annotations

from contextlib import nullcontext, contextmanager
from unittest.mock import patch
from dataclasses import replace
from functools import partial
from types import MappingProxyType
import json
from pathlib import Path
import sys
import time

from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.tcb_core.options import ContractKind
from scripts.v31 import fp_policy
from scripts.v31.fp_domain import digest
from scripts.v31.fp_joint_config import trace, METERS, CLOCKS
from scripts.v31.fp_matrix import COLLAPSED, MAIN, calculate, controls
from scripts.v31.fp_pairs import check
from scripts.v31.input_audit import files
from scripts.v31.native import DEV, write
from scripts.v31.s3_decisions import tasks
from scripts.v31.s3_directory import get
from scripts.v31.s3_panel import inputs
from scripts.v31.s3_project import measure
from scripts.v31.s3_schedule import CAPS, FUNCS, STMT_LIMIT, Schedule
from scripts.v31.s3_sources import PANEL

ALTS = MappingProxyType({"NoV": "-V", "Uniform": "L", "Shared": "shared", "Scan": "L"})
SCHEDULERS = ("Uniform", "-A", "L")


def filename(base, tag, mode, uid, arm, k):
    assert uid in DEV + PANEL and k in CAPS
    assert tag.isidentifier() and mode in ("full", "library")
    assert arm in MAIN or arm in ALTS
    return base / tag / mode / str(uid) / f"{arm}_{k}.json"


def guided(base, uid, arm, label, root, mode):
    library = mode == "library"
    if library and uid in DEV:
        saved = json.loads(fp_policy.LOCK.read_text())[str(uid)]["directory"]
        d = fp_policy.Directory(root, (), dict(saved, full=saved["production"]))
        assert d.index.digest == d.prod.digest == saved["production"]
    else:
        d = get(base, uid, mode)
    rows, votes = tasks(base, uid, arm not in ("P0", "C0"))
    cfg, seed, advisor, meta = fp_policy.build(d, arm, rows, votes, library=library)
    enabled = label != "NoV"
    plan = replace(cfg.pointer.fixpoint, stage_one=enabled, independent_stages=True,
                   package_classes=enabled, decorated_seeds=True,
                   enumerate_property_calls=label == "Scan")
    if label == "Scan":
        # Exact pairing to L except for candidate generation at the property gate.
        # Retain the same seed roster, roles and unrelated contract directions.
        key = ContractKind.PROPERTY
        plan = replace(plan, queries=tuple(q for q in plan.queries if q.kind is not key))
        rest = [q for q in meta["queries"] if q[1] != key.value]
        meta.update(offered_queries_sha256=meta["queries_sha256"], queries=rest, queries_sha256=digest(rest))
    if label == "Uniform":
        cfg = replace(cfg, ai=controls("U")[0].ai)
        plan = replace(plan, roles=())
        advisor = None
        meta.update(roles_sha256=digest([]), native_roles={}, ballots={})
    if not enabled:
        assert not plan.queries
        meta["stage_one"] = False
    return replace(cfg, pointer=replace(cfg.pointer, fixpoint=plan)), seed, advisor, meta


def config(base, uid, label, root, mode):
    arm = ALTS.get(label, label)
    if arm in ("B", "U"):
        values = controls(arm)
    else:
        values = guided(base, uid, arm, label, root, mode)
    cfg, seed, advisor, meta = values
    p = replace(cfg.pointer, external_library_callers=mode == "library",
                separate_decorator_returns=True, literal_methodcaller=True,
                expand_starred_generators=True, batch_additive_backfills=True, enforce_slice_bounds=True)
    cfg = replace(cfg, pointer=p, max_slice_stmts=STMT_LIMIT, max_slice_funcs=FUNCS)
    scan = bool(p.fixpoint and p.fixpoint.enumerate_property_calls)
    assert scan == (label == "Scan")
    meta.update(label=label, mode=mode, policy=arm, slice_limit=[FUNCS, STMT_LIMIT],
                exhaustive_property=scan)
    return cfg, seed, advisor, meta


def _accounting(row):
    for k in METERS + CLOCKS:
        assert row[k] >= 0 and row[k] == sum(phase[k] for phase in row["phases"])
    assert row["property_candidates_attempted"] == (
        row["property_candidates_refused"] + row["property_candidates_admitted"])
    assert row["property_cpu_ns"] <= row["contracts_cpu_ns"] <= row["solver_cpu_ns"]
    if row["label"] in ("-V", "P0", "Scan", "NoV"):
        assert not row["property_directed_attempts"]
    if row["label"] == "Scan":
        assert row["uid"] in PANEL and row["k"] == 200 and row["property_cpu_ns"]


def validate(row):
    _accounting(row)
    if row["label"] == "NoV":
        assert not row["stage_one"] and not row["dispatch"]["owned"] and not row["queries"]
        assert not row["phases"] or not any(p["property"]["owners"] for p in row["phases"])
        check(dict(row, stage_one=True))
    else:
        check(row)
    if row["arm"] == "B":
        return
    budget = row["local_budget"]
    plan = row["schedule"]
    assert len(plan["plan"]) == budget["scheduled"]
    assert plan["deadline"] == budget["deferred"]
    assert plan["total"] == plan["eligible"] + plan["oversize"]


@contextmanager
def solver_clock():
    times = []
    original = DemandDrivenOrchestrator.run_project

    def measure_run(*args, **kwargs):
        start = time.process_time_ns()
        out = original(*args, **kwargs)
        times.append(time.process_time_ns() - start)
        return out

    with patch.object(DemandDrivenOrchestrator, "run_project", measure_run):
        yield times


def run(base, tag, uid, mode, label, k):
    output = filename(base, tag, mode, uid, label, k)
    from scripts.v31.s3_design import manifest
    assert f"{uid}:{mode}:{label}:{k}" in manifest() and not output.exists()
    start = time.process_time_ns()
    root = inputs(base, uid, mode)
    chosen = config(base, uid, label, root, mode)
    arm = chosen[3]["policy"]
    schedule = None
    if arm != "B":
        baseline = json.loads(filename(base, tag, mode, uid, "B", 200).read_bytes())
        assert baseline["source_sha256"] == digest(files(root))
        roles = chosen[2].roles if chosen[2] else {}
        schedule = Schedule(baseline["projection"]["universe"], k, roles)
        cfg, seed, advisor, meta = chosen
        chosen = replace(cfg, max_refinement_queries=k), seed, advisor, dict(meta, refinement_cap=k)
    obs = partial(measure, merged=arm in COLLAPSED, baseline=arm == "B")
    phases = []
    print("begin", uid, mode, label, k, flush=True)
    with solver_clock() as clock, trace(phases), (schedule.bind() if schedule else nullcontext()):
        row = calculate(root, uid, arm, chosen, project=obs)
    row.update({key: sum(p[key] for p in phases) for key in METERS + CLOCKS})
    solver_cpu_ns, = clock
    assert 0 < solver_cpu_ns <= row["cpu_ns"]
    row.update(phases=phases, solver_cpu_ns=solver_cpu_ns, k=k, schedule=schedule.receipt(row) if schedule else None,
               process_ns=time.process_time_ns()-start)
    validate(row)
    write(output, row)
    rank = row["schedule"] or row["projection"]["universe"]
    print("end", uid, mode, label, k, round(row["cpu_ns"]/1e9, 4), row["solver_s"],
          len(row["edges"]), rank.get("available", rank.get("eligible")), rank["oversize"],
          row["domain"]["inserted"], len(row["dispatch"]["supported"]), flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or len(sys.argv) != 7:
        raise SystemExit("Require 3.12 and assertions. Use STAGING TAG UID MODE LABEL K")
    run(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4], sys.argv[5], int(sys.argv[6]))
