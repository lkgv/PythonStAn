"""Assemble the ablation presets and export comparable DyPyBench results."""

from __future__ import annotations

import csv
import json
import resource
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field, fields
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Final, Never, TypeAlias

from pythonstan.clients_and_eval import (
    call_graph_client as _cgc,
    failure_taxonomy as _tax,
    type_inference_client as _tic,
)
from pythonstan.clients_and_eval.config import AnalysisConfig, validate_config_invariants
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
from pythonstan.clients_and_eval.external_baseline_adapters import (
    ProjectEvalMetrics as ProjectEvalMetrics,
    _Status,
    adapt_external_baseline_output as adapt_external_baseline_output,
    export_manual_precision_sample_cards as export_manual_precision_sample_cards,
)
from pythonstan.clients_and_eval.failure_taxonomy import review_candidate_coordinates
from pythonstan.clients_and_eval.soundness_diff_guard import SoundnessDiffGuard
from pythonstan.frontend import ast_loader as _ast, clue_extractor as _clues
from pythonstan.frontend.ast_loader import LoadedSourceFile, load_python_ast
from pythonstan.frontend.symbol_index import module_qualname_from_path
from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.errors import FrontendSyntaxIsolationError, TCBInvariantViolationError
from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.gates.symbol_index_gate import SymbolIndexGate
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.intern_table import AtomKind, SlotKind
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.tcb_core.telemetry import InMemoryTelemetryRecorder, StageActivationCounters
from pythonstan.untrusted_llm import budget_and_cache as _bc, live_api_adapter as _live
from pythonstan.untrusted_llm.cert_synth import CertSynthAgent
from pythonstan.untrusted_llm.clue_sanitizer import SanitizedCluePack, sanitize_clue_bundle
from pythonstan.untrusted_llm.galois_strat import GaloisStratAgent
from pythonstan.untrusted_llm.non_pruning_triage import NonPruningTriageBypass
from pythonstan.untrusted_llm.open_seed import OpenSeedAgent
from pythonstan.clients_and_eval.config import AblationPreset
from pythonstan.untrusted_llm.pure_llm_baseline import PureLLMBaselineRunner
from pythonstan.untrusted_llm.ungated_slice_llm import UngatedSliceLLMRunner

_Agents: TypeAlias = tuple[OpenSeedAgent | None, CertSynthAgent | None, GaloisStratAgent | None]
_EdgePairs: TypeAlias = frozenset[tuple[str, str]]
_CALLABLE_ATOMS: Final = frozenset(
    (AtomKind.FUNCTION, AtomKind.BOUND_METHOD, AtomKind.BUILTIN_FUNC, AtomKind.CLASS)
)

@dataclass(slots=True)
class _Run:
    status: _Status = "OK"
    stage_seconds: dict[str, float] = field(default_factory=dict)
    cg_recall: float = 0.0
    type_recall: float = 0.0
    coverage: float = 0.0
    closed_bugs: int = 0
    open_slots: int | None = None
    queried_slots: int | None = None
    activation: StageActivationCounters | None = None
    precision_sample: str | None = None
    precision_inputs: tuple[str, str] | None = None
    measured_sources: dict[str, str] = field(default_factory=dict)
    capture_details: bool = False
    edges: frozenset[_cgc.NormalizedCallEdge] = frozenset()
    types: tuple[_tic.NormalizedTypeRecord, ...] = ()
    anchor_fanouts: dict[str, int] = field(default_factory=dict)
    cert_diag: dict[str, object] | None = None
    triage_diag: dict[str, object] | None = None
@dataclass(slots=True)
class _MeasuredProvider:
    provider: _bc.LLMProviderClient
    seconds: float = 0.0
    def complete(self, req: _bc.LLMRequest) -> _bc.LLMResponse:
        started = perf_counter()
        try:
            return self.provider.complete(req)
        finally:
            self.seconds += perf_counter() - started
class _AuditedSQLiteCache(_bc.SQLiteResponseCache):
    """Track every SQLite cache row read or written during one cell evaluation."""
    def __init__(self, db_path: str) -> None:
        super().__init__(db_path)
        self.used: dict[str, _bc.LLMResponse] = {}
    def get(self, cache_key: str) -> _bc.LLMResponse | None:
        resp = super().get(cache_key)
        if resp is not None:
            self.used[cache_key] = resp
        return resp
    def put(self, cache_key: str, resp: _bc.LLMResponse) -> None:
        super().put(cache_key, resp)
        stored = super().get(cache_key)
        self.used[cache_key] = stored if stored is not None else resp
def fold_constructor_companions(targets: Iterable[str]) -> tuple[str, ...]:
    """Fold X.__init__ and X.__new__ into class target X at the same call site."""
    norm = {_cgc.canonical_call_pair("", t)[1] for t in targets if t}
    return tuple(
        t for t in sorted(norm)
        if not (t.endswith(".__init__") and t[:-9] in norm)
        and not (t.endswith(".__new__") and t[:-8] in norm)
    )
def _merge_activation_counters(
    recorded: StageActivationCounters, direct: StageActivationCounters
) -> StageActivationCounters:
    vals = {f.name: max(getattr(recorded, f.name), getattr(direct, f.name)) for f in fields(direct)}
    return StageActivationCounters(**vals)
def _callable_names(output: SessionOutput, atom_ids: Iterable[int]) -> tuple[str, ...]:
    names: list[str] = []
    for aid in atom_ids:
        atom = output.intern.get_atom(ids.AtomId(aid))
        if atom.kind in _CALLABLE_ATOMS and atom.qualname and not atom.qualname.startswith("$"):
            names.append(atom.qualname)
    return fold_constructor_companions(names)
def _anchor_site_fanout(output: SessionOutput, slot: ids.SlotId, site: StmtId) -> int:
    overlay = output.mode_a_overlays.get(site)
    if overlay is not None:
        projected = _tic.mode_a_call_targets(output, site, (slot,), overlay)
        if projected is not None and projected[0] and (
            folded_ov := fold_constructor_companions(projected[0])
        ):
            return len(folded_ov)
    raw_val = output.pt_solver.get_slot_val(slot)
    coarse = _callable_names(output, raw_val.all_known_atoms())
    cval = output.call_target_refinements.get(site)
    if cval is not None and cval.v_exact and cval.omega_open.issubset(raw_val.omega_open):
        refined = _callable_names(output, cval.v_exact)
        if refined and (not coarse or set(refined).issubset(coarse)):
            return len(refined)
    return len(coarse)
def _collect_anchor_fanouts(output: SessionOutput) -> dict[str, int]:
    fanouts: dict[str, int] = {}
    for idx in range(output.intern.slot_count()):
        slot = ids.SlotId(idx)
        desc = output.intern.get_slot(slot)
        if (
            desc.kind is SlotKind.CALL_TARGET_ANCHOR
            and desc.owner_id >= 0
            and not desc.version_tag
            and (count := _anchor_site_fanout(output, slot, StmtId(desc.owner_id))) > 0
        ):
            fanouts[str(desc.owner_id)] = count
    return fanouts
def measure_sources(
    root: Path, paths: Sequence[str], cfg: AnalysisConfig, query_override: int | None,
    *, digests: dict[str, str] | None = None,
) -> tuple[int, tuple[str, str] | None]:
    """Count discovered lines and commit source bytes and settings for the review pair."""
    fingerprint = sha256() if cfg.preset.value in ("Target-0", "Target-Full") else None
    loc = 0
    for path in map(Path, paths):
        raw = path.read_bytes()
        if fingerprint is not None:
            origin = path.relative_to(root).as_posix().encode()
            fingerprint.update(sha256(origin + b"\0" + raw).digest())
            if digests is not None:
                digests[str(path)] = sha256(raw).hexdigest()
        loc += len(raw.splitlines())
    if fingerprint is None:
        return loc, None
    return loc, (fingerprint.hexdigest(), sha256(repr((cfg, query_override)).encode()).hexdigest())
def _source_pin_changed(path: str) -> Never:
    raise TCBInvariantViolationError(
        "SOURCE_SNAPSHOT_CHANGED", path, "Python source differs from the measured precision input"
    )
def _verify_source_digests(
    measured: dict[str, str], loaded: dict[str, str], loader: Callable[[str, str], object] | None
) -> None:
    for path, expected in measured.items():
        if loaded.get(path) == expected:
            continue
        if path not in loaded and loader is not None:
            raw = Path(path).read_bytes()
            if sha256(raw).hexdigest() == expected:
                with TemporaryDirectory() as scratch:
                    pinned = Path(scratch) / "isolated.py"
                    pinned.write_bytes(raw)
                    try:
                        loader(str(pinned), "")
                    except FrontendSyntaxIsolationError:
                        continue
        _source_pin_changed(path)
def _loaded(
    root: Path, paths: Sequence[str], measured: dict[str, str] | None = None
) -> tuple[LoadedSourceFile, ...]:
    files = []
    for path in paths:
        try:
            files.append(load_python_ast(path, module_qualname_from_path(str(root), path)))
        except FrontendSyntaxIsolationError:
            continue
    if measured:
        _verify_source_digests(
            measured, {f.file_path: f.source_sha256 for f in files}, load_python_ast
        )
    return tuple(files)
def _seed_clues(root: Path, files: Sequence[LoadedSourceFile]) -> SanitizedCluePack:
    clues = [_clues.extract_ast_type_clues(file) for file in files]
    types = tuple(hint for hints, _ in clues for hint in hints)
    cfg_hints = (*_clues.parse_static_config_files(str(root)), *(h for _, hs in clues for h in hs))
    return sanitize_clue_bundle(_clues.UntrustedClueBundle(types, cfg_hints, ""))
def _collect_trusted(
    output: SessionOutput, observed: DynamicTraceBundle, run: _Run, base_hits: _EdgePairs
) -> tuple[_tic.NormalizedTypeRecord, ...] | None:
    recorder = InMemoryTelemetryRecorder()
    for event in output.telemetry_events:
        recorder.record(event)
    times, recorded_act = recorder.export_summary()
    run.activation = _merge_activation_counters(recorded_act, output.activation_counters)
    run.stage_seconds = {stage: elapsed / 1000.0 for stage, elapsed in times.items()}
    if not output.sym_index.scope_ids_in_project():
        run.status = "INCOMPATIBLE"
        return None
    if run.precision_inputs is not None:
        witness = output._publication
        if (
            witness is None
            or witness.solver is not output.pt_solver
            or tuple(run.measured_sources) != witness.snapshot.paths
        ):
            _source_pin_changed(output.project_root)
        _verify_source_digests(run.measured_sources, witness.snapshot.files, witness.snapshot.load)
    run.open_slots, run.queried_slots = _tax.collect_call_anchor_status(output)
    types = (
        _tic.TypeInferenceClient().extract_project_types(output) if (observed.observed_types or run.capture_details) else ()
    )
    graph = _cgc.CallGraphClient()
    edges = graph.extract_call_graph(output)
    report = SoundnessDiffGuard().audit(
        types, edges, graph.caller_open_boundaries(output), observed, baseline_hit_pairs=base_hits
    )
    if run.precision_inputs is not None:
        cards = review_candidate_coordinates(edges, observed.observed_edges, sample_size=100)
        run.precision_sample = json.dumps([*run.precision_inputs, cards])
    if run.capture_details:
        run.edges, run.types, run.anchor_fanouts = edges, types, _collect_anchor_fanouts(output)
    run.cg_recall, run.closed_bugs = report.cg_observed_recall, len(report.closed_bugs)
    return types
def _build_triage_ref_map(edges: _EdgePairs) -> dict[str, frozenset[str]]:
    buckets: dict[str, set[str]] = {}
    for raw_caller, raw_callee in edges:
        norm_caller, norm_callee = _cgc.canonical_call_pair(raw_caller, raw_callee)
        buckets.setdefault(norm_caller, set()).add(norm_callee)
        buckets.setdefault(raw_caller, set()).add(norm_callee)
    return {k: frozenset(v) for k, v in buckets.items()}
def _capture_agent_diags(
    run: _Run, seed: OpenSeedAgent | None, cert: CertSynthAgent | None,
    triage: NonPruningTriageBypass | None, observed: DynamicTraceBundle,
) -> None:
    if not run.capture_details:
        return
    if cert is not None:
        run.cert_diag = {
            "preflight_filtered": cert.preflight_filtered,
            "preflight_rejection_counts": dict(cert.preflight_rejection_counts),
            "first_pass_accepted": cert.first_pass_accepted,
            "cert_repair_rescued": cert.cert_repair_rescued,
            "first_rejection_counts": dict(cert.first_rejection_counts),
            "api_calls_made": cert.api_calls_made,
        }
    if seed is not None:
        ts = (
            triage.summarize_open_sites(_build_triage_ref_map(observed.observed_edges))
            if (triage is not None and observed.observed_edges) else seed.last_triage_summary
        )
        run.triage_diag = {
            "total_open_sites": ts.site_count, "sites_with_candidates": ts.seeded_site_count,
            "top1": ts.mean_top1_score, "top3": ts.mean_top3_score,
            "mean_advisory_score": ts.mean_advisory_score,
        }
def _slice_efficiency(run: _Run) -> tuple[float, float]:
    act, s2 = run.activation, run.stage_seconds.get("Stage2_Local", 0.0)
    if act is None or act.local_slices_executed <= 0:
        return 0.0, 0.0
    ratio = (act.slice_stmts_total / act.local_slices_executed) / act.project_stmts_total if act.project_stmts_total > 0 else 0.0
    return ratio, (s2 * 1000.0) / act.local_slices_executed
def _record_detail_out(
    detail_out: dict[str, object], run: _Run, wait_sec: float, resps: Sequence[_bc.LLMResponse]
) -> None:
    detail_out["live_http_wait_sec"] = wait_sec
    detail_out["llm_cache_keys_used"] = len(resps)
    detail_out["llm_api_cold_sec"] = sum(r.cold_latency_ms for r in resps) / 1000.0
    detail_out["prompt_tokens"] = sum(r.prompt_tokens for r in resps)
    detail_out["completion_tokens"] = sum(r.completion_tokens for r in resps)
    detail_out["all_cache_from_real_api"] = bool(resps) and all(r.from_real_api for r in resps)
    detail_out["edges"], detail_out["types"] = run.edges, run.types
    detail_out["anchor_fanouts"] = run.anchor_fanouts
    detail_out["slice_ratio"], detail_out["per_query_cpu_ms"] = _slice_efficiency(run)
    detail_out["activation_dict"] = asdict(run.activation) if run.activation is not None else {}
    detail_out["certsynth_diagnostics"], detail_out["triage_diagnostics"] = run.cert_diag, run.triage_diag
def _project_metrics(
    project: str, loc: int, cfg: AnalysisConfig, wall_time: float,
    client_time: float, tokens_used: int, run: _Run,
) -> ProjectEvalMetrics:
    summary = json.dumps(asdict(run.activation), sort_keys=True) if run.activation else None
    opened, queried = run.open_slots, run.queried_slots
    return ProjectEvalMetrics(
        project, loc, cfg.preset.value, run.status, wall_time,
        run.stage_seconds.get("Stage1_Global", 0.0), run.stage_seconds.get("Stage2_SMT", 0.0),
        max(run.stage_seconds.get("Stage3_LLM", 0.0), client_time),
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0,
        tokens_used, run.cg_recall, run.type_recall, run.coverage, run.closed_bugs,
        open_port_slots=opened, total_queried_slots=queried,
        open_port_ratio=opened / queried if opened is not None and queried else None,
        llm_token_budget=cfg.llm_token_budget, stage_activation_counters=summary,
        stage2_local_sec=run.stage_seconds.get("Stage2_Local") if run.status == "OK" else None,
        precision_sample=run.precision_sample if run.status == "OK" else None,
    )
class DyPyBenchBatchRunner:
    """Run independent sessions through the same model, metrics, and output schema."""
    def __init__(self, max_refinement_queries: int | None = None) -> None:
        if max_refinement_queries is not None and max_refinement_queries < 0:
            raise ValueError("The refinement cap must be nonnegative")
        self._max_queries = max_refinement_queries
    def run_single_project(
        self, project_root: str, cfg: AnalysisConfig,
        llm_client: _bc.LLMProviderClient | None = None,
        truth: DynamicTraceBundle | None = None, *, detail_out: dict[str, object] | None = None,
        baseline_hit_pairs: _EdgePairs = frozenset(),
    ) -> ProjectEvalMetrics:
        """Evaluate one preset, using graph and type observations only for scoring."""
        validate_config_invariants(cfg)
        started, root = perf_counter(), Path(project_root).resolve()
        budget = _bc.PriorityTokenBudgetLedger(cfg.llm_token_budget)
        if llm_client is None:
            llm_client = _live.create_llm_client_from_config(_live.LLMProviderConfig.from_environment(cfg.llm_model_id))
        measured = _MeasuredProvider(llm_client)
        observed = truth or DynamicTraceBundle(root.name, frozenset(), {}, 0, False)
        receipts = _Run(capture_details=detail_out is not None)
        used_responses: tuple[_bc.LLMResponse, ...] = ()
        loc = 0
        try:
            paths = _ast.discover_project_py_files(str(root))
            loc, receipts.precision_inputs = measure_sources(
                root, paths, cfg, self._max_queries, digests=receipts.measured_sources
            )
            if not paths:
                receipts.status = "INCOMPATIBLE"
            else:
                cache = _AuditedSQLiteCache(cfg.sqlite_cache_path)
                try:
                    self._evaluate(root, paths, cfg, measured, budget, cache, observed, receipts, baseline_hit_pairs)
                    used_responses = tuple(cache.used.values())
                finally:
                    cache.close()
        except TimeoutError:
            receipts.status = "TIMEOUT"
        except MemoryError:
            receipts.status = "OOM"
        except OSError:
            receipts.status = "INCOMPATIBLE"
        if detail_out is not None:
            _record_detail_out(detail_out, receipts, measured.seconds, used_responses)
        return _project_metrics(observed.project_name, loc, cfg, perf_counter() - started, measured.seconds, budget.tokens_used(), receipts)
    def _evaluate(
        self, root: Path, paths: Sequence[str], cfg: AnalysisConfig,
        client: _bc.LLMProviderClient, budget: _bc.PriorityTokenBudgetLedger,
        cache: _bc.SQLiteResponseCache, observed: DynamicTraceBundle, run: _Run,
        base_hits: _EdgePairs = frozenset(),
    ) -> None:
        model = cfg.llm_model_id
        if cfg.is_pure_llm_only:
            picked = self._eval_pure_llm(root, paths, client, budget, cache, model, observed, run)
        elif cfg.preset is AblationPreset.UNGATED_SLICE_LLM:
            picked = self._eval_ungated_slice(root, paths, cfg, client, budget, cache, observed, run, base_hits)
        else:
            picked = self._eval_gated(root, paths, cfg, client, budget, cache, model, observed, run, base_hits)
        if picked is not None:
            run.type_recall, run.coverage = _tic.compute_type_recall_and_coverage(picked, observed.observed_types)
    def _eval_pure_llm(
        self, root: Path, paths: Sequence[str], client: _bc.LLMProviderClient,
        budget: _bc.PriorityTokenBudgetLedger, cache: _bc.SQLiteResponseCache, model: str,
        observed: DynamicTraceBundle, run: _Run,
    ) -> tuple[_tic.NormalizedTypeRecord, ...] | None:
        started, files = perf_counter(), _loaded(root, paths)
        if not files:
            run.status = "INCOMPATIBLE"
            return None
        rows, edges = PureLLMBaselineRunner(client, budget, cache, model).infer_project_directly(files)
        run.stage_seconds["Stage3_LLM"] = perf_counter() - started
        types, edge_set = tuple(_tic.NormalizedTypeRecord(*row, True) for row in rows), frozenset(edges)
        if run.capture_details:
            run.edges, run.types = edge_set, types
        run.cg_recall = _cgc.compute_cg_observed_recall(edge_set, observed.observed_edges)
        return types
    def _eval_gated(
        self, root: Path, paths: Sequence[str], cfg: AnalysisConfig, client: _bc.LLMProviderClient,
        budget: _bc.PriorityTokenBudgetLedger, cache: _bc.SQLiteResponseCache, model: str,
        observed: DynamicTraceBundle, run: _Run, base_hits: _EdgePairs,
    ) -> tuple[_tic.NormalizedTypeRecord, ...] | None:
        clues = _seed_clues(root, _loaded(root, paths, run.measured_sources)) if cfg.enable_open_seed else None
        triage = NonPruningTriageBypass() if clues is not None else None
        seed = OpenSeedAgent(client, budget, cache, SymbolIndexGate(), clues, model, triage=triage) if clues is not None else None
        cert = CertSynthAgent(client, budget, cache, model) if cfg.enable_cert_synth else None
        strat = GaloisStratAgent(client, budget, cache, SoundAbstractionGate(), model) if cfg.enable_galois_strat else None
        output = self._run_trusted(root, cfg, (seed, cert, strat))
        _capture_agent_diags(run, seed, cert, triage, observed)
        return _tic.project_session_output(output, partial(_collect_trusted, observed=observed, run=run, base_hits=base_hits), current=True)
    def _eval_ungated_slice(
        self, root: Path, paths: Sequence[str], cfg: AnalysisConfig, client: _bc.LLMProviderClient,
        budget: _bc.PriorityTokenBudgetLedger, cache: _bc.SQLiteResponseCache, observed: DynamicTraceBundle,
        run: _Run, base_hits: _EdgePairs,
    ) -> tuple[_tic.NormalizedTypeRecord, ...] | None:
        output = self._run_trusted(root, cfg, (None, None, None))
        collect = partial(_collect_trusted, observed=observed, run=run, base_hits=base_hits)
        if (base_types := _tic.project_session_output(output, collect, current=True)) is None:
            return None
        base_types = base_types or _tic.TypeInferenceClient().extract_project_types(output, current=True)
        base_edges = _cgc.CallGraphClient().extract_call_graph(output, current=True)
        files, qcap = _loaded(root, paths, run.measured_sources), (cfg.max_refinement_queries if self._max_queries is None else self._max_queries)
        t_in = tuple((r.module, r.lexical_scope, r.var_location, r.inferred_types, r.has_open_boundary) for r in base_types)
        t0 = perf_counter()
        edge_set, t_out = UngatedSliceLLMRunner(client, budget, cache, cfg.llm_model_id, max_queries=qcap).apply_ungated_overrides(output, files, base_edges, t_in)
        run.stage_seconds["Stage3_LLM"] = perf_counter() - t0
        types = tuple(_tic.NormalizedTypeRecord(*row) for row in t_out)
        if run.capture_details:
            run.edges, run.types = edge_set, types
        run.cg_recall = _cgc.compute_cg_observed_recall(edge_set, observed.observed_edges)
        return types
    def _run_trusted(self, root: Path, cfg: AnalysisConfig, agents: _Agents) -> SessionOutput:
        seed, cert, strat = agents
        queries = self._max_queries
        return DemandDrivenOrchestrator().run_project(
            str(root), enable_global_base=cfg.enable_global_base,
            enable_local_refine=cfg.enable_local_refine, enable_smt=cfg.enable_smt,
            prefer_z3=cfg.prefer_z3, enable_backfill=cfg.enable_backfill,
            max_slice_funcs=cfg.max_slice_funcs, max_slice_stmts=cfg.max_slice_stmts,
            max_local_states=cfg.max_local_states, smt_branch_timeout_ms=cfg.smt_branch_timeout_ms,
            smt_chain_timeout_ms=cfg.smt_chain_timeout_ms,
            max_refinement_queries=cfg.max_refinement_queries if queries is None else queries,
            seed_injector=seed, loop_summarizer=cert, partition_advisor=strat,
            pointer_opts=cfg.pointer, ai_opts=cfg.ai,
        )
    def export_csv_report(self, rows: Sequence[ProjectEvalMetrics], out_csv_path: str) -> None:
        """Write a header and metrics rows using the stable dataclass field order."""
        with Path(out_csv_path).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, [field.name for field in fields(ProjectEvalMetrics)])
            writer.writeheader()
            writer.writerows(asdict(row) for row in rows)
