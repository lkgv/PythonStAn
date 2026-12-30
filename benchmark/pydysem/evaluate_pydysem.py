"""Discovery, sys.setprofile validation, zero-leakage staging, Target-Hop/Whole-Case scoring, McNemar test, and types_sidecar evaluation for PyDySem-2.0."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
import json
from math import comb
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import MappingProxyType
from typing import Final

from benchmark.pydysem.case_symbols import CaseSymbolTable, build_case_symbol_table, normalize_case_edge
from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.clients_and_eval.dynamic_truth_tracer import normalize_runtime_frame_scope
from pythonstan.clients_and_eval.masked_type_evaluator import (
    MaskedAnnotationBenchmark,
    evaluate_masked_type_predictions,
)
from pythonstan.clients_and_eval.type_inference_client import (
    NormalizedTypeRecord,
    canonical_runtime_type_name,
)

CATEGORY_EXPECTED_COUNTS: Final = MappingProxyType(
    {"D1": 18, "D2": 20, "D3": 18, "D4": 18, "D5": 20, "D6": 20, "D7": 24, "D8": 22}
)
CLOSED_WORLD_CATEGORIES: Final = ("D1", "D2", "D3", "D4", "D5", "D6")
TOTAL_EXPECTED_CASES: Final = 160
ANCHOR_EXPECTED_CASES: Final = 24
CORE_2HOP_EXPECTED_CASES: Final = 136
MIN_SIDECAR_TYPE_SITES: Final = 450
GROUND_TRUTH_FILENAME: Final = "ground_truth.json"

_PROFILE_RUNNER: Final = r"""
import importlib, json, opcode, os, sys, threading
from functools import lru_cache

root = os.path.realpath(os.environ["PYDYSEM_CASE_ROOT"])
entry_mod = os.environ["PYDYSEM_ENTRY_MODULE"]
entry_fn = os.environ["PYDYSEM_ENTRY_FUNC"]
args_json = json.loads(os.environ["PYDYSEM_TRIGGER_ARGS"])
out_path = os.environ["PYDYSEM_TRACE_OUT"]

edges, var_types = set(), set()
main_tid = threading.get_ident()
last_thread_spawn_caller = [None]
CO_NEWLOCALS = 0x02
COMPS = {"<listcomp>", "<dictcomp>", "<setcomp>", "<genexpr>"}
RET_OPS = (opcode.opmap.get("RETURN_VALUE", -1), opcode.opmap.get("RETURN_CONST", -2))

# Case files and the package root remain immutable for this one trigger. Avoid
# resolving every component of the same filename for every Python call event.
@lru_cache(maxsize=2048)
def project_path(fn):
    if not fn or fn.startswith("<"):
        return None
    real = os.path.realpath(fn)
    return real if os.path.commonpath((root, real)) == root else None

def frame_site(frame):
    real = project_path(frame.f_code.co_filename)
    return (real, frame.f_code.co_qualname) if real is not None else None

def nearest_project_caller(frame):
    cur = frame.f_back
    steps = 0
    while cur is not None and steps < 12:
        site = frame_site(cur)
        if site is not None:
            return site
        cur = cur.f_back
        steps += 1
    return None

def type_label(val):
    if val is None:
        return "NoneType"
    vt = type(val)
    return f"{type.__getattribute__(vt, '__module__')}.{type.__getattribute__(vt, '__qualname__')}"

def snapshot_locals(frame, site):
    for k, v in tuple(frame.f_locals.items()):
        if k.isidentifier() and not k.startswith("_"):
            var_types.add((*site, k, type_label(v)))

def profiler(frame, event, arg):
    if event == "call" and frame.f_code.co_name in ("to_thread", "run_in_executor"):
        ps = nearest_project_caller(frame)
        if ps is not None:
            last_thread_spawn_caller[0] = ps
    site = frame_site(frame)
    if site is None:
        return
    is_mod = frame.f_code.co_name == "<module>"
    if not is_mod and not (frame.f_code.co_flags & CO_NEWLOCALS):
        return
    if event == "call":
        csite = nearest_project_caller(frame) or (last_thread_spawn_caller[0] if threading.get_ident() != main_tid else None)
        if csite is not None and frame.f_code.co_name not in COMPS and not is_mod:
            edges.add((*csite, *site))
        if not is_mod:
            snapshot_locals(frame, site)
    elif event == "return" and not is_mod:
        snapshot_locals(frame, site)
        code_b, idx = frame.f_code.co_code, frame.f_lasti
        if 0 <= idx < len(code_b) and code_b[idx] in RET_OPS and frame.f_code.co_name not in COMPS:
            var_types.add((*site, "<return>", type_label(arg)))

sys.path.insert(0, root)
threading.setprofile(profiler)
sys.setprofile(profiler)
try:
    ret_val = getattr(importlib.import_module(entry_mod), entry_fn)(*args_json)
finally:
    sys.setprofile(None)
    threading.setprofile(None)

with open(out_path, "w", encoding="utf-8") as fh:
    json.dump({"ret": ret_val, "edges": sorted(edges), "types": sorted(var_types)}, fh)
"""


@dataclass(frozen=True, slots=True)
class PyDySemCase:
    """Complete ground-truth specification for one PyDySem-2.0 micro-benchmark package."""

    schema_version: str
    case_id: str
    category: str
    tier: str
    provenance_project: str
    category_dir: str
    case_dir: Path
    is_closed_world: bool
    entry_module: str
    entry_func: str
    expected_return: object
    feasible_triggers: tuple[Mapping[str, object], ...]
    target_dynamic_edges: tuple[tuple[str, str], ...]
    auxiliary_edges: tuple[tuple[str, str], ...]
    decoy_edges: tuple[tuple[str, str], ...]
    types_sidecar: tuple[Mapping[str, object], ...]

    @property
    def exact_call_edges(self) -> tuple[tuple[str, str], ...]:
        """All observed runtime call edges (target_dynamic_edges | auxiliary_edges)."""
        return (*self.target_dynamic_edges, *self.auxiliary_edges)

    @property
    def sidecar_ground_truth(self) -> dict[tuple[str, str, str], frozenset[str]]:
        """Sidecar unannotated type sites keyed by (module, scope, var)."""
        out: dict[tuple[str, str, str], frozenset[str]] = {}
        for row in self.types_sidecar:
            coord = (str(row["module"]), str(row["scope"]), str(row["var"]))
            raw_t = row["types"]
            ts = frozenset(
                canonical_runtime_type_name(str(t))
                for t in (raw_t if isinstance(raw_t, Iterable) and not isinstance(raw_t, (str, bytes)) else ())
            )
            if ts:
                out[coord] = ts
        return out


@dataclass(frozen=True, slots=True)
class CaseValidationReport:
    """Subprocess dynamic trace and static zero-annotation verification outcome for one case."""

    case_id: str
    category: str
    tier: str
    passed: bool
    loc: int
    annotation_count: int
    sidecar_sites: int
    observed_edges: tuple[tuple[str, str], ...]
    target_edges: tuple[tuple[str, str], ...]
    errors: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SuiteValidationSummary:
    """Aggregate validation summary across the 160-case PyDySem-2.0 suite."""

    total_cases: int
    anchor_cases: int
    core_2hop_cases: int
    category_counts: Mapping[str, int]
    all_passed: bool
    failed_cases: tuple[CaseValidationReport, ...]
    total_loc: int
    total_target_edges: int
    total_annotation_count: int
    total_sidecar_sites: int


@dataclass(frozen=True, slots=True)
class CaseCGScore:
    """Target-Hop primary metrics + Whole-Case auxiliary metrics on one PyDySem-2.0 case."""

    case_id: str
    category: str
    tier: str
    is_closed_world: bool
    tp: int
    fp: int
    fn: int
    decoy_fp: int
    wild_caller_fp: int
    exact_pass: bool
    precision_pct: float
    recall_pct: float
    f1_pct: float
    tp_edges: tuple[tuple[str, str], ...]
    fp_edges: tuple[tuple[str, str], ...]
    fn_edges: tuple[tuple[str, str], ...]
    whole_tp: int
    whole_fp: int
    whole_fn: int
    whole_precision_pct: float
    whole_recall_pct: float
    whole_f1_pct: float


@dataclass(frozen=True, slots=True)
class CategoryCGScore:
    """Aggregated Target-Hop and Whole-Case score across a category, tier, or full suite."""

    category: str
    num_cases: int
    exact_pass_cases: int
    exact_pass_pct: float
    tp: int
    fp: int
    fn: int
    decoy_fp: int
    wild_caller_fp: int
    precision_pct: float
    recall_pct: float
    f1_pct: float
    closed_world_fn: int
    whole_tp: int
    whole_fp: int
    whole_fn: int
    whole_precision_pct: float
    whole_recall_pct: float
    whole_f1_pct: float


@dataclass(frozen=True, slots=True)
class SuiteCGScore:
    """Complete per-category, per-tier (anchor vs core_2hop), and overall PyDySem-2.0 report."""

    overall: CategoryCGScore
    anchor_tier: CategoryCGScore
    core_2hop_tier: CategoryCGScore
    closed_world_d1_d6: CategoryCGScore
    by_category: Mapping[str, CategoryCGScore]
    by_case: Mapping[str, CaseCGScore]


def _resolve_cases_dir(root: str | Path | None) -> Path:
    base = Path(__file__).resolve().parent if root is None else Path(root).resolve()
    if (base / "cases").is_dir():
        return base / "cases"
    if (base / "benchmark" / "pydysem" / "cases").is_dir():
        return base / "benchmark" / "pydysem" / "cases"
    return base


def _pairs(raw_seq: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw_seq, Sequence):
        return ()
    return tuple((str(p[0]), str(p[1])) for p in raw_seq)  # type: ignore[index]


def _load_case(gt_path: Path) -> PyDySemCase:
    raw = json.loads(gt_path.read_text(encoding="utf-8"))
    case_dir = gt_path.parent
    triggers = raw.get("feasible_triggers") or [{"args": [], "env": {}}]
    return PyDySemCase(
        schema_version=str(raw.get("schema_version", "pydysem_v2")),
        case_id=str(raw["case_id"]),
        category=str(raw["category"]),
        tier=str(raw["tier"]),
        provenance_project=str(raw.get("provenance_project", "stdlib")),
        category_dir=case_dir.parent.name,
        case_dir=case_dir,
        is_closed_world=bool(raw["is_closed_world"]),
        entry_module=str(raw["entry_module"]),
        entry_func=str(raw["entry_func"]),
        expected_return=raw.get("expected_return"),
        feasible_triggers=tuple(triggers),
        target_dynamic_edges=_pairs(raw["target_dynamic_edges"]),
        auxiliary_edges=_pairs(raw.get("auxiliary_edges", ())),
        decoy_edges=_pairs(raw["decoy_edges"]),
        types_sidecar=tuple(raw.get("types_sidecar", ())),
    )


def discover_pydysem_cases(root: str | Path | None = None) -> list[PyDySemCase]:
    """Discover all PyDySem-2.0 cases in deterministic (category, case_id) order."""
    cases_dir = _resolve_cases_dir(root)
    if not cases_dir.is_dir():
        return []
    found = [_load_case(gt) for gt in sorted(cases_dir.glob(f"*/*/{GROUND_TRUTH_FILENAME}"))]
    return sorted(found, key=lambda c: (c.category, c.case_id))


def stage_clean_case_project(case: PyDySemCase, dst_dir: str | Path) -> Path:
    """Copy a case package without ground_truth.json to guarantee zero-leakage evaluation."""
    target = Path(dst_dir).resolve()
    shutil.copytree(
        case.case_dir,
        target,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(GROUND_TRUTH_FILENAME, "_spec.json", "__pycache__", "*.pyc"),
    )
    return target


@contextmanager
def isolated_case_workspace(case: PyDySemCase) -> Iterator[Path]:
    """Yield a temporary zero-leakage workspace directory with ground_truth.json excluded."""
    with tempfile.TemporaryDirectory(prefix=f"pydysem-{case.case_id}-") as tmp:
        yield stage_clean_case_project(case, Path(tmp) / case.case_id)


def _format_frame_qualname(mod: str, scope: str) -> str:
    return mod if scope == "<module>" else f"{mod}.{scope}"


def count_ast_annotations(tree: ast.AST) -> int:
    """Count all PEP-484 inline annotations (AnnAssign, arg.annotation, returns) in an AST."""
    cnt = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign):
            cnt += 1
        elif isinstance(node, ast.arg) and node.annotation is not None:
            cnt += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
            cnt += 1
    return cnt


def trace_case_execution(
    case: PyDySemCase,
    *,
    table: CaseSymbolTable | None = None,
    timeout_sec: int = 15,
) -> tuple[list[object], frozenset[tuple[str, str]], dict[tuple[str, str, str], frozenset[str]], tuple[str, ...]]:
    """Run all feasible triggers of a case in isolated subprocesses under sys.setprofile."""
    sym_table = build_case_symbol_table(case.case_dir) if table is None else table
    obs_edges: set[tuple[str, str]] = set()
    obs_types: dict[tuple[str, str, str], set[str]] = {}
    returns: list[object] = []
    errors: list[str] = []

    with tempfile.TemporaryDirectory(prefix="pydysem-trace-") as tmp:
        tmp_dir = Path(tmp)
        runner = tmp_dir / "_runner.py"
        runner.write_text(_PROFILE_RUNNER, encoding="utf-8")
        for idx, trig in enumerate(case.feasible_triggers):
            out_file = tmp_dir / f"trace_{idx}.json"
            env = _build_trigger_env(case, trig, out_file)
            proc = subprocess.run(
                [sys.executable, str(runner)],
                cwd=case.case_dir,
                env=env,
                timeout=timeout_sec,
                check=False,
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0 or not out_file.is_file():
                errors.append(f"trigger[{idx}] rc={proc.returncode}: {proc.stderr.strip()[:240]}")
                continue
            payload = json.loads(out_file.read_text(encoding="utf-8"))
            returns.append(payload.get("ret"))
            _ingest_trace_payload(case.case_dir, sym_table, payload, obs_edges, obs_types)

    return returns, frozenset(obs_edges), {k: frozenset(v) for k, v in obs_types.items()}, tuple(errors)


def _build_trigger_env(case: PyDySemCase, trig: Mapping[str, object], out_file: Path) -> dict[str, str]:
    env = os.environ.copy()
    raw_env = trig.get("env")
    if isinstance(raw_env, Mapping):
        for k, v in raw_env.items():
            env[str(k)] = str(v)
    raw_args = trig.get("args")
    args_list = list(raw_args) if isinstance(raw_args, Iterable) and not isinstance(raw_args, (str, bytes)) else []
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYDYSEM_CASE_ROOT"] = str(case.case_dir.resolve())
    env["PYDYSEM_ENTRY_MODULE"] = case.entry_module
    env["PYDYSEM_ENTRY_FUNC"] = case.entry_func
    env["PYDYSEM_TRIGGER_ARGS"] = json.dumps(args_list)
    env["PYDYSEM_TRACE_OUT"] = str(out_file)
    return env


def _ingest_trace_payload(
    case_dir: Path,
    table: CaseSymbolTable,
    payload: Mapping[str, object],
    obs_edges: set[tuple[str, str]],
    obs_types: dict[tuple[str, str, str], set[str]],
) -> None:
    root_str = str(case_dir.resolve())
    raw_edges = payload.get("edges")
    for item in raw_edges if isinstance(raw_edges, Sequence) else ():
        c_fp, c_qn, t_fp, t_qn = (str(item[0]), str(item[1]), str(item[2]), str(item[3]))  # type: ignore[index]
        c_norm = normalize_runtime_frame_scope(root_str, c_fp, c_qn)
        t_norm = normalize_runtime_frame_scope(root_str, t_fp, t_qn)
        if c_norm is not None and t_norm is not None:
            pair = normalize_case_edge(table, _format_frame_qualname(*c_norm), _format_frame_qualname(*t_norm))
            if pair is not None and pair[0] != pair[1]:
                obs_edges.add(pair)
    raw_types = payload.get("types")
    for item in raw_types if isinstance(raw_types, Sequence) else ():
        fp, qn, var_name, t_label = (str(item[0]), str(item[1]), str(item[2]), str(item[3]))  # type: ignore[index]
        norm = normalize_runtime_frame_scope(root_str, fp, qn)
        if norm is not None:
            obs_types.setdefault((*norm, var_name), set()).add(canonical_runtime_type_name(t_label))


def _validate_single_case(case: PyDySemCase) -> CaseValidationReport:
    errs: list[str] = []
    table = build_case_symbol_table(case.case_dir)
    ann_cnt = sum(count_ast_annotations(lf.ast_tree) for lf in table.loaded_files)
    if ann_cnt != 0:
        errs.append(f"Expected 0 inline annotations, found {ann_cnt}")
    if case.case_id != case.case_dir.name:
        errs.append(f"case_id {case.case_id!r} != folder {case.case_dir.name!r}")
    if case.tier not in ("anchor", "core_2hop"):
        errs.append(f"Invalid tier {case.tier!r}")
    if not case.target_dynamic_edges:
        errs.append("Empty target_dynamic_edges")
    if not case.decoy_edges:
        errs.append("Empty decoy_edges")

    norm_targets: set[tuple[str, str]] = set()
    for u, v in case.target_dynamic_edges:
        folded = normalize_case_edge(table, u, v)
        if folded is None:
            errs.append(f"Target edge {(u, v)!r} outside project callables")
        else:
            norm_targets.add(folded)

    norm_decoys: set[tuple[str, str]] = set()
    for u, v in case.decoy_edges:
        folded_d = normalize_case_edge(table, u, v)
        if folded_d is None:
            errs.append(f"Decoy edge {(u, v)!r} outside project callables")
        else:
            norm_decoys.add(folded_d)

    rets, obs_edges, obs_types, trace_errs = trace_case_execution(case, table=table)
    errs.extend(trace_errs)
    if not trace_errs:
        if not rets or rets[0] != case.expected_return:
            errs.append(f"expected_return={case.expected_return!r}, actual={rets!r}")
        if not norm_targets.issubset(obs_edges):
            errs.append(f"Target edges not executed: {sorted(norm_targets - obs_edges)}")
        if norm_decoys & obs_edges:
            errs.append(f"Decoy edges executed at runtime: {sorted(norm_decoys & obs_edges)}")
        for coord, exp_t in case.sidecar_ground_truth.items():
            act_t = obs_types.get(coord, frozenset())
            if not exp_t.issubset(act_t):
                errs.append(f"Sidecar type mismatch at {coord}: expected {sorted(exp_t)}, got {sorted(act_t)}")

    return CaseValidationReport(
        case_id=case.case_id,
        category=case.category,
        tier=case.tier,
        passed=not errs,
        loc=table.total_loc,
        annotation_count=ann_cnt,
        sidecar_sites=len(case.sidecar_ground_truth),
        observed_edges=tuple(sorted(obs_edges)),
        target_edges=tuple(sorted(norm_targets)),
        errors=tuple(errs),
    )


def validate_all_cases(
    root: str | Path | None = None,
    *,
    max_workers: int = 8,
    raise_on_error: bool = True,
) -> SuiteValidationSummary:
    """Validate all 160 PyDySem-2.0 cases via zero-annotation AST audit and sys.setprofile."""
    cases = discover_pydysem_cases(root)
    cat_counts = {cat: sum(1 for c in cases if c.category == cat) for cat in CATEGORY_EXPECTED_COUNTS}
    anchor_cnt = sum(1 for c in cases if c.tier == "anchor")
    core_cnt = sum(1 for c in cases if c.tier == "core_2hop")
    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        reports = tuple(pool.map(_validate_single_case, cases))
    failed = tuple(r for r in reports if not r.passed)
    tot_ann = sum(r.annotation_count for r in reports)
    tot_sidecar = sum(r.sidecar_sites for r in reports)
    counts_ok = (
        len(cases) == TOTAL_EXPECTED_CASES
        and anchor_cnt == ANCHOR_EXPECTED_CASES
        and core_cnt == CORE_2HOP_EXPECTED_CASES
        and cat_counts == dict(CATEGORY_EXPECTED_COUNTS)
        and tot_ann == 0
        and tot_sidecar >= MIN_SIDECAR_TYPE_SITES
    )
    summary = SuiteValidationSummary(
        total_cases=len(cases),
        anchor_cases=anchor_cnt,
        core_2hop_cases=core_cnt,
        category_counts=cat_counts,
        all_passed=counts_ok and not failed,
        failed_cases=failed,
        total_loc=sum(r.loc for r in reports),
        total_target_edges=sum(len(r.target_edges) for r in reports),
        total_annotation_count=tot_ann,
        total_sidecar_sites=tot_sidecar,
    )
    if raise_on_error and not summary.all_passed:
        details = [f"counts={cat_counts}, anchor={anchor_cnt}, ann={tot_ann}, sidecar={tot_sidecar}"]
        details.extend(f"{r.case_id}: {'; '.join(r.errors)}" for r in failed[:10])
        raise ValueError("PyDySem-2.0 validation failed: " + " | ".join(details))
    return summary


def _prf_pct(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    prec = (100.0 * tp / (tp + fp)) if (tp + fp) > 0 else (100.0 if fn == 0 else 0.0)
    rec = (100.0 * tp / (tp + fn)) if (tp + fn) > 0 else 100.0
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0.0 else 0.0
    return round(prec, 4), round(rec, 4), round(f1, 4)


def score_callgraph_predictions(
    case: PyDySemCase,
    predicted_pairs: Iterable[tuple[str, str]],
    *,
    table: CaseSymbolTable | None = None,
) -> CaseCGScore:
    """Score predicted call edges under Target-Hop (primary) and Whole-Case (auxiliary) formulas."""
    sym_table = build_case_symbol_table(case.case_dir) if table is None else table
    e_target = {
        norm
        for u, v in case.target_dynamic_edges
        if (norm := normalize_case_edge(sym_table, u, v)) is not None and norm[0] != norm[1]
    }
    e_aux = {
        norm
        for u, v in case.auxiliary_edges
        if (norm := normalize_case_edge(sym_table, u, v)) is not None and norm[0] != norm[1]
    }
    e_decoy = {
        norm
        for u, v in case.decoy_edges
        if (norm := normalize_case_edge(sym_table, u, v)) is not None and norm[0] != norm[1]
    }
    e_pred = {
        norm
        for u, v in predicted_pairs
        if (norm := normalize_case_edge(sym_table, u, v)) is not None and norm[0] != norm[1]
    }
    target_callers = {u for u, _ in e_target}
    e_truth_all = e_target | e_aux

    tp_set = e_pred & e_target
    fn_set = e_target - e_pred
    decoy_hit_set = e_pred & e_decoy
    wild_caller_set = {
        edge for edge in (e_pred - e_truth_all - e_decoy) if edge[0] in target_callers
    }
    fp_set = decoy_hit_set | wild_caller_set

    prec, rec, f1 = _prf_pct(len(tp_set), len(fp_set), len(fn_set))
    exact_ok = (len(fn_set) == 0) and (len(fp_set) == 0) and (len(decoy_hit_set) == 0)

    w_tp = len(e_pred & e_truth_all)
    w_fp = len(e_pred - e_truth_all)
    w_fn = len(e_truth_all - e_pred)
    w_p, w_r, w_f1 = _prf_pct(w_tp, w_fp, w_fn)

    return CaseCGScore(
        case_id=case.case_id,
        category=case.category,
        tier=case.tier,
        is_closed_world=case.is_closed_world,
        tp=len(tp_set),
        fp=len(fp_set),
        fn=len(fn_set),
        decoy_fp=len(decoy_hit_set),
        wild_caller_fp=len(wild_caller_set),
        exact_pass=exact_ok,
        precision_pct=prec,
        recall_pct=rec,
        f1_pct=f1,
        tp_edges=tuple(sorted(tp_set)),
        fp_edges=tuple(sorted(fp_set)),
        fn_edges=tuple(sorted(fn_set)),
        whole_tp=w_tp,
        whole_fp=w_fp,
        whole_fn=w_fn,
        whole_precision_pct=w_p,
        whole_recall_pct=w_r,
        whole_f1_pct=w_f1,
    )


def aggregate_case_scores(label: str, scores: Sequence[CaseCGScore]) -> CategoryCGScore:
    """Aggregate CaseCGScore records across any subset (category, tier, or full 160-case suite)."""
    n = len(scores)
    ex_cnt = sum(1 for s in scores if s.exact_pass)
    ex_pct = round(100.0 * ex_cnt / n, 4) if n > 0 else 0.0
    tp = sum(s.tp for s in scores)
    fp = sum(s.fp for s in scores)
    fn = sum(s.fn for s in scores)
    dfp = sum(s.decoy_fp for s in scores)
    wfp = sum(s.wild_caller_fp for s in scores)
    cw_fn = sum(s.fn for s in scores if s.is_closed_world)
    prec, rec, f1 = _prf_pct(tp, fp, fn)

    wtp = sum(s.whole_tp for s in scores)
    wfp_all = sum(s.whole_fp for s in scores)
    wfn = sum(s.whole_fn for s in scores)
    wp, wr, wf1 = _prf_pct(wtp, wfp_all, wfn)
    return CategoryCGScore(
        category=label,
        num_cases=n,
        exact_pass_cases=ex_cnt,
        exact_pass_pct=ex_pct,
        tp=tp,
        fp=fp,
        fn=fn,
        decoy_fp=dfp,
        wild_caller_fp=wfp,
        precision_pct=prec,
        recall_pct=rec,
        f1_pct=f1,
        closed_world_fn=cw_fn,
        whole_tp=wtp,
        whole_fp=wfp_all,
        whole_fn=wfn,
        whole_precision_pct=wp,
        whole_recall_pct=wr,
        whole_f1_pct=wf1,
    )


def score_suite(
    predictions_by_case: Mapping[str, Iterable[tuple[str, str]]],
    root: str | Path | None = None,
) -> SuiteCGScore:
    """Compute per-category (D1..D8), anchor/core_2hop tier, D1-D6 closed-world, and overall scores."""
    cases = discover_pydysem_cases(root)
    by_case = {c.case_id: score_callgraph_predictions(c, predictions_by_case.get(c.case_id, ())) for c in cases}
    all_scores = tuple(by_case.values())
    by_cat = {
        cat: aggregate_case_scores(cat, [s for s in all_scores if s.category == cat])
        for cat in CATEGORY_EXPECTED_COUNTS
    }
    anchors = aggregate_case_scores("ANCHOR_24", [s for s in all_scores if s.tier == "anchor"])
    cores = aggregate_case_scores("CORE_2HOP_136", [s for s in all_scores if s.tier == "core_2hop"])
    cw_d1_d6 = aggregate_case_scores("CLOSED_D1_D6", [s for s in all_scores if s.category in CLOSED_WORLD_CATEGORIES])
    return SuiteCGScore(
        overall=aggregate_case_scores("ALL", all_scores),
        anchor_tier=anchors,
        core_2hop_tier=cores,
        closed_world_d1_d6=cw_d1_d6,
        by_category=by_cat,
        by_case=by_case,
    )


def exact_mcnemar_test(
    better: SuiteCGScore,
    baseline: SuiteCGScore,
) -> dict[str, float | int]:
    """Two-sided exact binomial McNemar test on Exact Case Pass across all paired cases."""
    b_wins = 0
    a_wins = 0
    for cid, sc_a in better.by_case.items():
        sc_b = baseline.by_case.get(cid)
        if sc_b is None:
            continue
        if sc_a.exact_pass and not sc_b.exact_pass:
            a_wins += 1
        elif sc_b.exact_pass and not sc_a.exact_pass:
            b_wins += 1
    n = a_wins + b_wins
    if n == 0:
        return {"better_only_wins": 0, "baseline_only_wins": 0, "discordant_n": 0, "p_value": 1.0}
    k = min(a_wins, b_wins)
    tail = sum(comb(n, i) for i in range(k + 1)) / (2**n)
    p_val = min(1.0, 2.0 * tail)
    return {
        "better_only_wins": a_wins,
        "baseline_only_wins": b_wins,
        "discordant_n": n,
        "p_value": round(p_val, 12),
    }


def evaluate_sidecar_types_for_case(
    case: PyDySemCase,
    predicted_records: Sequence[NormalizedTypeRecord | Mapping[str, object]],
    *,
    table: CaseSymbolTable | None = None,
) -> dict[str, float | bool]:
    """Evaluate zero-annotation type predictions against `case.types_sidecar`."""
    sym_table = build_case_symbol_table(case.case_dir) if table is None else table
    ann_cnt = sum(count_ast_annotations(lf.ast_tree) for lf in sym_table.loaded_files)
    gt = case.sidecar_ground_truth
    if not gt:
        return {"evaluated_sites": 0.0, "zero_annotation_leakage_verified": ann_cnt == 0}
    bench = MaskedAnnotationBenchmark(sym_table.loaded_files, gt, len(gt))
    metrics = dict(evaluate_masked_type_predictions(predicted_records, bench))  # type: ignore[arg-type]
    metrics["zero_annotation_leakage_verified"] = ann_cnt == 0
    return metrics
