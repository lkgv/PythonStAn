"""Explicit research-session entry point. No hook, global mode or solver callback."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from scripts.s3.coupled9.trialdriver.schedule import Schedule, universe
from scripts.s3.coupled9.trialdriver.session import _run_experiment
from scripts.s3.coupled9.trialdriver.signatures import digest

from pythonstan.tcb_core import orchestrator as native


def source_identity(path):
    """Same file identity as scripts.v31.input_audit.files plus fp_domain.digest."""
    root = Path(path)
    if not root.is_dir() or root.is_symlink():
        raise ValueError("invalid project root")
    files = {}
    for p in root.rglob("*"):
        if p.is_symlink():
            raise ValueError("linked input")
        if p.is_file() and p.suffix == ".py":
            files[p.relative_to(root).as_posix()] = sha256(p.read_bytes()).hexdigest()
    if not files:
        raise ValueError("empty project")
    return digest(files)


def configuration(cfg, agents):
    seed, loop, advisor = agents
    return native.SessionConfiguration(
        cfg.enable_global_base,
        cfg.enable_local_refine,
        cfg.enable_smt,
        cfg.prefer_z3,
        cfg.enable_backfill,
        cfg.max_slice_funcs,
        cfg.max_slice_stmts,
        cfg.max_local_states,
        cfg.smt_branch_timeout_ms,
        cfg.smt_chain_timeout_ms,
        cfg.max_refinement_queries,
        seed,
        loop,
        advisor,
        cfg.pointer,
        cfg.ai,
    )


def budget(output):
    """Preserve deadlines.counters including the ordered deferred statement list."""
    rows = [e.counters for e in output.telemetry_events if e.event_name == "refinement_budget"]
    if not rows:
        return None
    if len(rows) != 1:
        raise ValueError("ambiguous local budget")
    values = {k: v for k, v in rows[0] if k != "deferred_stmt"}
    values["deferred_stmt"] = [v for k, v in rows[0] if k == "deferred_stmt"]
    assert values["visited"] + values["deferred"] == values["scheduled"]
    return values


@dataclass(frozen=True, slots=True)
class _Cell:
    arm: str
    schedule: Schedule


@dataclass(frozen=True, slots=True)
class ResearchRun:
    """Process-local measurement only. Never treat ablation values as evidence."""

    arm: str
    output: object
    schedule: Schedule
    source_sha256: str

    @property
    def domain(self):
        return self.output.pt_solver.admissions

    def receipt(self):
        solver = self.output.pt_solver
        if solver._budget_exhausted or not solver.settled_publication():
            raise ValueError("unsettled global publication")
        local = budget(self.output)
        if local is None:
            raise ValueError("expected local budget event")
        events = {e.event_name for e in self.output.telemetry_events}
        if "oversize_root" in events:
            raise ValueError("unexpected oversize root")
        row = dict(events={k: True for k in events}, local_budget=local)
        detail = self.schedule.receipt(row)
        if detail["deadline"] != local["deferred"] or len(detail["plan"]) != local["scheduled"]:
            raise ValueError("inconsistent native budget")
        return dict(
            arm=self.arm,
            source_sha256=self.source_sha256,
            research_only=True,
            counterfactual=self.domain.merged,
            domain=self.domain.receipt(self.output),
            schedule=detail,
            local_budget=local,
            attempts=self.domain.attempts,
            admissions=self.domain.admitted,
        )


def control_record(root, output):
    """Build only the structural baseline fields consumed by run_cell."""
    if Path(output.project_root).resolve() != Path(root).resolve():
        raise ValueError("unrelated baseline")
    return dict(
        source_sha256=source_identity(root),
        projection=dict(universe=universe(output.pt_solver)),
    )


def run_cell(root, arm, cfg, agents, baseline, *, refinement_cpu_ms=3_600_000):
    """Run P0/L/C0/CL or an explicit split control, with a fixed signed B roster.

    Supply an upstream trusted analysis configuration. This function has no
    model transport, historical directory loader or fallback seed generator.
    """
    if not __debug__ or threading.current_thread() is not threading.main_thread():
        raise RuntimeError("dedicated main-thread research session required")
    if type(arm) is not str or arm not in (
        "U",
        "P0",
        "L",
        "C0",
        "CL",
        "-A",
        "-V",
        "-O",
        "shared",
        "first",
        "refill",
        "Allocate",
        "Lottery",
        "Neutral",
    ):
        raise ValueError("unknown research arm")
    if type(refinement_cpu_ms) is not int or refinement_cpu_ms <= 0:
        raise ValueError("a positive local CPU deadline is required")
    config = configuration(cfg, agents)
    if not config.enable_global_base or not config.enable_local_refine:
        raise ValueError("controlled cells require global and local phases")
    if arm in ("C0", "CL"):
        plan = config.pointer_opts.fixpoint
        if config.seed_injector is None or not plan or not plan.split_provenance:
            raise ValueError("ablation needs the native split plan and an explicit seed boundary")
    if source_identity(root) != baseline["source_sha256"]:
        raise ValueError("baseline source mismatch")
    roster = baseline["projection"]["universe"]
    advisor = config.partition_advisor
    roles = advisor.roles if advisor else {}
    board = _Cell(arm, Schedule(roster, cfg.max_refinement_queries, roles))
    output = _run_experiment(board, str(root), config=config, refinement_cpu_ms=refinement_cpu_ms)
    if source_identity(root) != baseline["source_sha256"]:
        raise ValueError("source changed during run")
    return ResearchRun(arm, output, board.schedule, baseline["source_sha256"])
