"""Evaluate the recovered solver before inspecting labels. Keeps complete, audit-ready rows."""

import ast
import hashlib
import json
import time
from dataclasses import asdict
from pathlib import Path
from types import MappingProxyType

from benchmark.pydysem import evaluate_pydysem as dyn

from pythonstan.clients_and_eval import state_inclusion_auditor as sia
from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.clients_and_eval.config import AblationPreset, AnalysisConfig
from pythonstan.clients_and_eval.dypybench_runner import DyPyBenchBatchRunner
from pythonstan.clients_and_eval.masked_type_evaluator import _AnnotationStripper
from pythonstan.clients_and_eval.three_valued_reachability_client import (
    classify_three_valued_reachability,
    discover_unified_entry_roots,
)
from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "artifacts/v31"
DEV = (15, 17, 23, 28, 41, 46)
NAMES = MappingProxyType(
    {15: "PyJWT", 17: "DiskCache", 23: "Arrow", 28: "WTForms", 41: "Furl", 46: "Mezzanine"}
)


def write(p, obj):
    p.parent.mkdir(exist_ok=True, parents=True)
    tmp = p.with_suffix(".part")
    tmp.write_text(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n")
    tmp.replace(p)


def canonical(name):
    return name.replace(":", ".").removesuffix(".<module>").removeprefix("src.")


def pairs(edges):
    return {(canonical(u), canonical(v)) for u, v, *_ in edges}


def is_test(name):
    return any(
        x in {"tests", "test", "testing", "conftest"}
        or x.startswith("test_")
        or x.endswith(("_test", "_tests"))
        for x in name.split(".")
    )


def truth_for(uid):
    if uid in (23, 41, 46):
        d = json.loads((ROOT / f"_llm_tuning_workspace/traces/{uid}.json").read_text())
        return pairs([(k.rsplit(":", 1)[0], v) for k, vs in d["sites"].items() for v in vs]), {}
    d = json.loads((ROOT / f"inputs/pilot/p{uid}_tdyn.json").read_text())
    return pairs(d["edges"]), {tuple(k[:3]): frozenset(k[3]) for k in d["types"]}


def mask(uid):
    inp = ROOT / f"inputs/projects/{uid}"
    out = ROOT / f"runs/v31/masked/{uid}"
    files = {}
    for p in sorted(inp.rglob("*.py")):
        rel = p.relative_to(inp)
        tree = ast.parse(p.read_bytes())
        q = out / rel
        q.parent.mkdir(parents=True, exist_ok=True)
        new = ast.unparse(ast.fix_missing_locations(_AnnotationStripper().visit(tree))) + "\n"
        assert dyn.count_ast_annotations(ast.parse(new)) == 0
        if not q.is_file() or q.read_bytes() != new.encode():
            temp = q.with_suffix(".masked")
            temp.write_text(new)
            temp.replace(q)
        files[str(rel)] = hashlib.sha256(new.encode()).hexdigest()
    assert files and len(files) == len(list(out.rglob("*.py")))
    write(ART / f"stage0/source/{uid}.json", files)
    return out


def graph_rows(edges):
    return sorted(
        {
            (*canonical_call_pair(e.caller_scope, e.callee_qualname), e.callsite_line, e.provenance)
            for e in edges
        }
    )


def solve(path, preset, agents=(None, None, None), cfg=None, *, refinement_cpu_ms=None):
    cfg = cfg or AnalysisConfig.from_preset(AblationPreset(preset))
    start = time.perf_counter()
    if refinement_cpu_ms is None:
        output = DyPyBenchBatchRunner()._run_trusted(path, cfg, agents)
    else:
        from scripts.v31.deadlines import budgeted

        output = budgeted(path, cfg, agents, refinement_cpu_ms)
    duration = time.perf_counter() - start
    edges = CallGraphClient().extract_call_graph(output, current=True)
    records = TypeInferenceClient().extract_project_types(output, current=True)
    solver = output.pt_solver
    result = dict(
        solver_s=round(duration, 6),
        elapsed_s=round(time.perf_counter() - start, 6),
        edges=graph_rows(edges),
        raw=graph_rows(solver.call_edges()),
        types=sorted(
            (r.module, r.lexical_scope, r.var_location, r.inferred_types, r.has_open_boundary)
            for r in records
        ),
        exhausted=bool(solver._budget_exhausted),
        settled=solver.settled_publication() is not None,
        activation=asdict(output.activation_counters),
        preset=preset,
    )
    return result, output, edges, records


def _inclusion_failures(records, output, truth):
    vals = sia._index_records(records)
    mro = sia.build_project_mro_map(output)
    failures = []
    for coord, ts in sorted(truth.items()):
        pred, op = vals.get(coord, ((), True))
        if pred and not op:
            missed = [
                t
                for t in sorted(sia._clean_types(ts))
                if not any(
                    sia.issubtype_or_concretizes(t, a, mro, bidirectional_declared=False)
                    for a in pred
                )
            ]
            if missed:
                failures.append(dict(site=coord, truth=sorted(ts), missed=missed, closed_pred=pred))
    return failures


def audit(result, output, edges, records, truth, label, executed, decoy, roots):
    inc = sia.audit_state_inclusion(records, truth, source_label=label, output=output)
    result["inclusion"] = asdict(inc)
    failures = _inclusion_failures(records, output, truth)
    assert len(failures) == inc.certified_closed_violations
    result["closed_failures"] = failures
    if executed and roots:
        rep, verdicts = classify_three_valued_reachability(
            output, edges, roots, executed, eval_universe=executed | decoy, verify_negatives=False
        )
        result["r10"] = dict(
            executed=len(executed),
            silences=rep.false_silence_count,
            decoys=len(decoy),
            false_silences=sorted(
                f for f in executed if f in verdicts and verdicts[f].name == "CERTIFIED_UNREACHABLE"
            ),
            selectivity=rep.certified_unreachable_selectivity,
        )


def micro(preset, cases=None):
    dest = ART / "stage0" / preset / "micro"
    for case in cases or dyn.discover_pydysem_cases():
        p = dest / (case.case_id + ".json")
        with dyn.isolated_case_workspace(case) as w:
            assert not (w / "ground_truth.json").exists()
            result, out, edges, types = solve(w, preset)
            result["score"] = asdict(dyn.score_callgraph_predictions(case, pairs(result["edges"])))
            executed = frozenset(v for u, v in pairs(case.exact_call_edges))
            decoys = frozenset(v for u, v in pairs(case.decoy_edges)) - executed
            audit(
                result,
                out,
                edges,
                types,
                case.sidecar_ground_truth,
                case.case_id,
                executed,
                decoys,
                frozenset((case.entry_module, case.entry_module + "." + case.entry_func)),
            )
            write(p, result)
            print(
                case.case_id,
                result["score"]["tp"],
                result["score"]["fp"],
                result["score"]["fn"],
                flush=True,
            )


def macro(uid, preset):
    path = mask(uid)
    result, out, edges, types = solve(path, preset)
    obs, truth = truth_for(uid)
    executed = frozenset(v for _, v in obs)
    roots = frozenset(u for u, _ in obs if u not in executed)
    audit(result, out, edges, types, truth, NAMES[uid], executed, frozenset(), roots)
    result["obs_reach_roots"] = len(roots)
    static_roots = discover_unified_entry_roots(out)
    universe = frozenset([u for e in obs for u in e])
    rep, verdicts = classify_three_valued_reachability(
        out, edges, static_roots, universe, verify_negatives=False
    )
    result["unified_roots"] = sorted(static_roots)
    result["unified_native_r10"] = asdict(rep)
    result["unified_false_silences"] = sorted(
        f for f in universe if f in verdicts and verdicts[f].name == "CERTIFIED_UNREACHABLE"
    )
    result["unified_verdicts"] = {k: v.name for k, v in verdicts.items()}
    result["observed_pairs"] = len(obs)
    result["matched_pairs"] = len(obs & pairs(result["edges"]))
    write(ART / f"stage0/{preset}/macro/{uid}.json", result)
    print(
        NAMES[uid],
        preset,
        result["solver_s"],
        len(pairs(result["edges"])),
        result["matched_pairs"],
        len(obs),
        len(result["closed_failures"]),
        rep.false_silence_count,
        flush=True,
    )


if __name__ == "__main__":
    import sys

    if sys.argv[1] == "micro":
        micro(sys.argv[2])
    else:
        macro(int(sys.argv[1]), sys.argv[2])
