"""Restored Target-1B with the v2 call-anchor router. No gold information enters the solver."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from benchmark.pydysem.evaluate_pydysem import (
    aggregate_case_scores,
    discover_pydysem_cases,
    isolated_case_workspace,
    score_callgraph_predictions,
)

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.clients_and_eval.config import AblationPreset, AnalysisConfig
from pythonstan.clients_and_eval.dypybench_runner import DyPyBenchBatchRunner
from pythonstan.clients_and_eval.three_valued_reachability_client import (
    classify_three_valued_reachability,
)
from pythonstan.untrusted_llm.routed_seed import RoutedSeed


def analyze(root, *, static=True, cap=128):
    injector = RoutedSeed(limit=cap) if static else None
    start = perf_counter()
    output = DyPyBenchBatchRunner()._run_trusted(
        root, AnalysisConfig.from_preset(AblationPreset("Target-1B")), (injector, None, None)
    )
    edges = CallGraphClient().extract_call_graph(output, current=True)
    rows = sorted(
        {
            (*canonical_call_pair(e.caller_scope, e.callee_qualname), e.callsite_line, e.provenance)
            for e in edges
        }
    )
    receipt = dict(
        rows=rows,
        seconds=round(perf_counter() - start, 6),
        applied=output.activation_counters.open_seed_accepted,
        routing=dict(injector.stats) if injector else {},
        selections=injector.decisions if injector else [],
        exhausted=bool(output.pt_solver._budget_exhausted),
    )
    return receipt, output, edges


def measure(cases, static):
    scores = []
    details = {}
    for case in cases:
        with isolated_case_workspace(case) as w:
            res, output, edges = analyze(w, static=static)
            pred = {(a, b) for a, b, *_ in res["rows"]}
            # Gold is first used after the analyzer has returned its complete prediction.
            score = score_callgraph_predictions(case, pred)
            scores.append(score)
            live = frozenset(canonical_call_pair(a, b)[1] for a, b in case.exact_call_edges)
            decoy = frozenset(canonical_call_pair(a, b)[1] for a, b in case.decoy_edges) - live
            roots = frozenset((case.entry_module, case.entry_module + "." + case.entry_func))
            r, _ = classify_three_valued_reachability(
                output, edges, roots, live, eval_universe=live | decoy
            )
            details[case.case_id] = dict(res, score=asdict(score), silences=r.false_silence_count)
    return dict(
        label="routed_static" if static else "Target-1B",
        summary=asdict(aggregate_case_scores("ALL", scores)),
        silences=sum(x["silences"] for x in details.values()),
        applied=sum(x["applied"] for x in details.values()),
        details=details,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--arm", choices=["base", "routed"], default="routed")
    parser.add_argument("--project", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cap", type=int, default=128)
    args = parser.parse_args()
    if args.project:
        res = analyze(args.project.resolve(), static=args.arm == "routed", cap=args.cap)[0]
    else:
        res = measure(discover_pydysem_cases(), args.arm == "routed")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, sort_keys=True) + "\n")
    print({k: v for k, v in res.items() if k not in {"rows", "details", "selections"}})


if __name__ == "__main__":
    main()
