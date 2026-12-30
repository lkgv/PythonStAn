"""Reconstructed controls with a common solver budget. Does not import a model backend."""

import argparse
import json
from dataclasses import asdict, replace
from pathlib import Path
from time import perf_counter

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.config import AblationPreset, AnalysisConfig
from pythonstan.clients_and_eval.dypybench_runner import DyPyBenchBatchRunner
from pythonstan.tcb_core.gates.policy_v3 import PolicyAdvisor
from pythonstan.tcb_core.options import TracePartitionMode
from pythonstan.untrusted_llm.routed_seed import RoutedSeed
from pythonstan.untrusted_llm.schedule_v3 import tickets


def configuration(arm, limit):
    if arm not in {"B", "U", "H", "AVO"} or limit < 0:
        raise ValueError("Unknown arm or cap")
    cfg = AnalysisConfig.from_preset(AblationPreset("Target-0" if arm == "B" else "Target-1B"))
    mode = {"B": TracePartitionMode.UNPARTITIONED, "U": TracePartitionMode.UNIFORM_FULL}.get(
        arm, TracePartitionMode.GALOIS_STRAT_GUIDED
    )
    return replace(
        cfg,
        max_refinement_queries=0 if arm == "B" else limit,
        enable_backfill=arm != "B",
        enable_local_refine=arm != "B",
        enable_smt=arm != "B",
        ai=replace(cfg.ai, trace_partition_mode=mode),
    )


def _selected(roles, decisions):
    if not isinstance(decisions, dict):
        raise ValueError("AVO requires recorded decisions")
    roles.update({q: v for q, v in decisions["roles"].items() if q in roles})
    selected = {(r["scope"], r["line"], r["stmt"]): r["choice"] for r in decisions["seeds"]}
    return selected


def solve(root, arm, limit=200, decisions=None):
    plan = tickets(root)
    roles = {r.scope: r.role for r in plan}
    selected = None
    if arm == "AVO":
        selected = _selected(roles, decisions)
    advisor = PolicyAdvisor(roles) if arm in {"H", "AVO"} else None
    injector = RoutedSeed(selected, limit=limit, fallback=True) if advisor else None
    cfg = configuration(arm, limit)
    t0 = perf_counter()
    out = DyPyBenchBatchRunner()._run_trusted(root, cfg, (injector, None, advisor))
    edges = CallGraphClient().extract_call_graph(out, current=True)
    return dict(
        arm=arm,
        elapsed_s=perf_counter() - t0,
        query_limit=cfg.max_refinement_queries,
        partition=dict(advisor.counts) if advisor else {},
        unary={r.scope: r.unary for r in plan if r.unary},
        activation=asdict(out.activation_counters),
        budget_exhausted=out.pt_solver._budget_exhausted,
        edges=sorted(
            {(e.caller_scope, e.callee_qualname, e.callsite_line, e.provenance) for e in edges}
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("project", type=Path)
    p.add_argument("--arm", choices=("B", "U", "H", "AVO"), required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--decisions", type=Path)
    p.add_argument("--limit", type=int, default=200)
    a = p.parse_args()
    result = solve(
        a.project.resolve(),
        a.arm,
        a.limit,
        json.loads(a.decisions.read_text()) if a.decisions else None,
    )
    a.out.parent.mkdir(exist_ok=True, parents=True)
    a.out.write_text(json.dumps(result, sort_keys=True) + "\n")
    print(a.arm, len(result["edges"]), result["partition"], len(result["unary"]))
