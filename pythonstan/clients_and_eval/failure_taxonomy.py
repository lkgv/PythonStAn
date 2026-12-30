"""Attribute observed call gaps to independently supplied frontend and solver facts."""

from __future__ import annotations

import json
import random
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from re import fullmatch
from typing import TypeAlias

from pythonstan.clients_and_eval import exit_gate_evaluator as gates
from pythonstan.clients_and_eval.call_graph_client import (
    NormalizedCallEdge,
    accepts_call_refinement,
    canonical_call_pair,
)
from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.orchestrator import SessionOutput

CallPair: TypeAlias = tuple[str, str]

class FailureBucketId(StrEnum):
    """The mandated failure families in attribution precedence order."""

    F1 = "Bucket-F1"
    F2 = "Bucket-F2"
    F3 = "Bucket-F3"
    F4 = "Bucket-F4"
    F5 = "Bucket-F5"
    F6 = "Bucket-F6"
    F7 = "Bucket-F7"

class GapSignal(StrEnum):
    """Positive observations only. Missing signals leave the question open."""

    FRONTEND_RESIDUAL = "frontend_residual"
    ZERO_REACHABLE_CONTEXTS = "zero_reachable_contexts"
    OOP_SITE = "oop_site"
    RECEIVER_BOTTOM = "receiver_bottom"
    INHERITED_MEMBER_BOTTOM = "inherited_member_bottom"
    ARGUMENT_OR_WRAPPER = "argument_or_wrapper"
    CONTAINER_OR_PROTOCOL = "container_or_protocol"
    CROSS_MODULE = "cross_module"
    IMPORT_OR_REFLECTION = "import_or_reflection"
    UNRELATED_SUMMARY_TYPES = "unrelated_summary_types"
    OPEN_GLOBAL_SLOT = "open_global_slot"
    QUERY_SKIPPED = "query_skipped"
    SLICE_TRUNCATED = "slice_truncated"
    MODULE_UNSEALED = "module_unsealed"
    MODE_B_BLOCKED = "mode_b_blocked"
    CERTIFICATE_REJECTED = "certificate_rejected"

class GapKind(StrEnum):
    """Observed misses and hypotheses requiring precision review."""

    MISSING = "missing_observed"
    CANDIDATE = "unobserved_polymorphic_candidate"

@dataclass(frozen=True, slots=True)
class CallSite:
    """Callees tied to one IR statement, rather than just one source line."""

    caller: str
    line: int
    statement_id: int
    callees: tuple[str, ...]

@dataclass(frozen=True, slots=True)
class GapAttribution:
    """A deduplicated edge gap and its strongest established evidence."""

    caller: str
    callee: str
    kind: GapKind
    bucket: FailureBucketId | None
    signals: tuple[GapSignal, ...]
    line: int | None = None
    statement_id: int | None = None
    candidate_count: int | None = None

@dataclass(frozen=True, slots=True)
class BucketCounts:
    """Observed recall loss and separate unobserved candidate counts."""

    bucket: FailureBucketId
    missing: int
    percent_of_missing: float
    candidates: int

@dataclass(frozen=True, slots=True)
class GapAttributionReport:
    """Reproducible attributions against one project's observed pair inventory."""

    observed_pairs: int
    matched_observed_pairs: int
    pycg_only_observed: tuple[CallPair, ...]
    gaps: tuple[GapAttribution, ...]
    counts: tuple[BucketCounts, ...]
    unclassified_missing: int
    unclassified_candidates: int


_S = GapSignal
_B = FailureBucketId
_FRONTEND = frozenset({_S.FRONTEND_RESIDUAL, _S.ZERO_REACHABLE_CONTEXTS})
_OOP_BOTTOM = frozenset({_S.RECEIVER_BOTTOM, _S.INHERITED_MEMBER_BOTTOM})
_REFINEMENT_BLOCKS = frozenset({
    _S.QUERY_SKIPPED, _S.SLICE_TRUNCATED, _S.MODULE_UNSEALED,
    _S.MODE_B_BLOCKED, _S.CERTIFICATE_REJECTED,
})

def _first_bucket(
    signals: frozenset[GapSignal], candidate_count: int | None
) -> FailureBucketId | None:
    tests = (
        (_B.F1, bool(signals & _FRONTEND)),
        (_B.F2, _S.OOP_SITE in signals and bool(signals & _OOP_BOTTOM)),
        (_B.F3, _S.ARGUMENT_OR_WRAPPER in signals),
        (_B.F4, _S.CONTAINER_OR_PROTOCOL in signals),
        (_B.F5, {_S.CROSS_MODULE, _S.IMPORT_OR_REFLECTION} <= signals),
        (
            _B.F6,
            candidate_count is not None
            and (candidate_count > 5 or _S.UNRELATED_SUMMARY_TYPES in signals),
        ),
        (_B.F7, _S.OPEN_GLOBAL_SLOT in signals and bool(signals & _REFINEMENT_BLOCKS)),
    )
    return next((bucket for bucket, verified in tests if verified), None)

def _normalize(pairs: Iterable[CallPair]) -> set[CallPair]:
    return {canonical_call_pair(caller, callee) for caller, callee in pairs}

def _merged_sites(sites: Iterable[CallSite]) -> Iterable[CallSite]:
    grouped: dict[tuple[str, int, int], set[str]] = defaultdict(set)
    for site in sites:
        caller, _ = canonical_call_pair(site.caller, "")
        grouped[caller, site.line, site.statement_id].update(
            callee for _, callee in _normalize((caller, target) for target in site.callees)
        )
    for key, callees in sorted(grouped.items()):
        yield CallSite(*key, tuple(sorted(callees)))

def _candidates(
    sites: Iterable[CallSite], observed: set[CallPair]
) -> Iterable[tuple[CallPair, CallSite]]:
    for site in sites:
        if len(site.callees) > 1:
            for callee in site.callees:
                pair = site.caller, callee
                if pair not in observed:
                    yield pair, site

def review_candidate_coordinates(
    edges: Iterable[NormalizedCallEdge],
    observed: Iterable[CallPair],
    sample_size: int | None = None,
    seed: int = 42,
) -> list[tuple[str, int, str]]:
    """Find unobserved hypotheses at polymorphic source lines for manual review."""
    grouped: dict[tuple[str, int], set[str]] = defaultdict(set)
    for edge in edges:
        caller, callee = canonical_call_pair(edge.caller_scope, edge.callee_qualname)
        grouped[caller, edge.callsite_line].add(callee)
    sites = (
        CallSite(caller, line, 0, tuple(callees)) for (caller, line), callees in grouped.items()
    )
    population = sorted(
        (site.caller, site.line, callee)
        for (_, callee), site in _candidates(sites, _normalize(observed))
    )
    if sample_size is None:
        return population
    return random.Random(seed).sample(population, min(max(0, sample_size), len(population)))

def _gap(
    pair: CallPair, kind: GapKind, signals: frozenset[GapSignal], site: CallSite | None = None
) -> GapAttribution:
    count = None if site is None else len(site.callees)
    line, statement = (None, None) if site is None else (site.line, site.statement_id)
    return GapAttribution(
        *pair, kind, _first_bucket(signals, count),
        tuple(sorted(signals)),
        line,
        statement,
        count,
    )

def classify_project_gaps(
    observed_edges: Iterable[CallPair],
    static_edges: Iterable[CallPair],
    *,
    pycg_observed_hits: Iterable[CallPair] = (),
    edge_evidence: Mapping[CallPair, frozenset[GapSignal]] | None = None,
    call_sites: Iterable[CallSite] = (),
    residual_callers: Iterable[str] = (),
) -> GapAttributionReport:
    """Classify observed misses and unobserved candidates using established facts."""
    observed = _normalize(observed_edges)
    static = _normalize(static_edges)
    residual = {caller for caller, _ in _normalize((name, "") for name in residual_callers)}
    evidence: dict[CallPair, set[GapSignal]] = defaultdict(set)
    for pair, signals in (edge_evidence or {}).items():
        evidence[canonical_call_pair(*pair)].update(signals)
    sites = tuple(_merged_sites(call_sites))
    static.update((site.caller, callee) for site in sites for callee in site.callees)
    missing = observed - static

    def signals_for(pair: CallPair) -> frozenset[GapSignal]:
        known = frozenset(evidence.get(pair, ()))
        return known | {_S.FRONTEND_RESIDUAL} if pair[0] in residual else known

    misses = tuple(_gap(pair, GapKind.MISSING, signals_for(pair)) for pair in sorted(missing))
    candidates = tuple(
        _gap(pair, GapKind.CANDIDATE, signals_for(pair), site)
        for pair, site in _candidates(sites, observed)
    )
    return _report(observed, missing, _normalize(pycg_observed_hits), misses, candidates)

def _report(
    observed: set[CallPair],
    missing: set[CallPair],
    pycg_hits: set[CallPair],
    misses: tuple[GapAttribution, ...],
    candidates: tuple[GapAttribution, ...],
) -> GapAttributionReport:
    counts = []
    for bucket in FailureBucketId:
        lost = sum(gap.bucket == bucket for gap in misses)
        candidates_in_bucket = sum(gap.bucket == bucket for gap in candidates)
        percent = 100 * lost / len(misses) if misses else 0.0
        counts.append(BucketCounts(bucket, lost, percent, candidates_in_bucket))
    return GapAttributionReport(
        len(observed),
        len(observed) - len(missing),
        tuple(sorted(pycg_hits & missing)),
        misses + candidates,
        tuple(counts),
        sum(g.bucket is None for g in misses),
        sum(g.bucket is None for g in candidates),
    )


_CallCoordinate: TypeAlias = tuple[str, int]
_CallCapable = (
    ir.IRCallStmt, ir.IRClassDef, ops.IROpStmt,
    ir.IRLoadAttr, ir.IRLoadSubscr,
    ir.IRStoreAttr, ir.IRStoreSubscr,
)

def _session_scopes(session: SessionOutput) -> Iterable[ir.IRScopeUnit]:
    return map(session.sym_index.get_scope_unit, session.sym_index.scope_ids_in_project())

def collect_call_anchor_status(session: SessionOutput) -> tuple[int, int]:
    """Count open call targets in the same unversioned census across analysis modes."""
    evidence = {site: [value] for site, value in session.call_target_refinements.items()}
    pending: set[StmtId] = set()
    opened = total = 0
    for desc, value in _call_anchor_values(session, evidence):
        total += 1
        if not value.v_exact or not value.is_closed_exact():
            opened += 1
            site = StmtId(desc.owner_id)
            if value.v_exact and site in evidence and desc == ids.make_call_target_slot_desc(site):
                pending.add(site)
    return opened - _closed_source_calls(session, pending, evidence), total

def _call_anchor_values(
    session: SessionOutput, evidence: dict[StmtId, list[ProductLatticeVal]]
) -> Iterable[tuple[ids.SlotDescriptor, ProductLatticeVal]]:
    """Keep contextual evidence for the selected sites without adding it to the census."""
    for index in range(session.intern.slot_count()):
        slot = ids.SlotId(index)
        desc = session.intern.get_slot(slot)
        if desc.kind is not ids.SlotKind.CALL_TARGET_ANCHOR or desc.owner_id < 0:
            continue
        values = evidence.get(StmtId(desc.owner_id))
        if not desc.version_tag or values is not None:
            value = session.pt_solver.get_slot_val(slot)
            if values is not None:
                values.append(value)
            if not desc.version_tag:
                yield desc, value

def _closed_source_calls(
    session: SessionOutput, pending: set[StmtId], evidence: dict[StmtId, list[ProductLatticeVal]]
) -> int:
    if not pending:
        return 0
    eligible: dict[StmtId, bool] = {}
    for scope in _session_scopes(session):
        for stmt in scope.stmts:
            site = stmt.stmt_id
            if site in pending:
                eligible[site] = site not in eligible and isinstance(stmt, ir.IRCallStmt)
    closed = 0
    for site, unique_call in eligible.items():
        if unique_call:
            values = evidence[site]
            kinds = (
                session.intern.get_atom(ids.AtomId(identity)).kind
                for value in values
                for identity in value.all_known_atoms()
            )
            closed += int(accepts_call_refinement(values[0], kinds))
    return closed

def collect_session_gap_evidence(
    session: SessionOutput, static_edges: Iterable[NormalizedCallEdge]
) -> tuple[tuple[str, ...], tuple[CallSite, ...]]:
    """Recover file residuals and unambiguous statement locations from a real run."""
    residual_files = {item.file_path for item in session.syntax_residuals}
    callers: set[str] = set()
    anchors: dict[_CallCoordinate, list[int]] = defaultdict(list)
    for scope in _session_scopes(session):
        name, _ = canonical_call_pair(scope.qualname, "")
        if scope.file_path in residual_files:
            callers.add(name)
        for statement in scope.stmts:
            if isinstance(statement, _CallCapable):
                anchors[name, statement.span.start_line].append(statement.stmt_id)
    return tuple(sorted(callers)), _sites_at_known_coordinates(anchors, static_edges)

def _sites_at_known_coordinates(
    anchors: Mapping[_CallCoordinate, list[int]], static_edges: Iterable[NormalizedCallEdge]
) -> tuple[CallSite, ...]:
    sites = []
    for edge in static_edges:
        caller, callee = canonical_call_pair(edge.caller_scope, edge.callee_qualname)
        site = anchors.get((caller, edge.callsite_line), [])
        if len(site) == 1 and edge.callsite_line > 0:
            sites.append(CallSite(caller, edge.callsite_line, site[0], (callee,)))
    return tuple(_merged_sites(sites))

def _recorded_object(value: object) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError("Invalid recorded evidence object")
    return {str(key): item for key, item in value.items()}

def _checked_recorded_worker(
    root: Path, row: Mapping[str, str], worker: Mapping[str, object], read: gates.GateReader,
) -> None:
    project, preset = row["deployment_id"], row["preset"]
    if (str(worker.get("project_id")), worker.get("preset")) != (project, preset):
        raise ValueError(f"Recorded worker coordinate mismatch for p{project}/{preset}")
    # Only report tokens become names for stored worker outputs.
    if not project.isdecimal() or preset not in {item.value for item in AblationPreset}:
        raise ValueError("Invalid recorded worker project or preset")
    result = worker.get("returncode")
    if type(result) is not int:
        raise ValueError(f"Invalid recorded worker return code for p{project}/{preset}")
    artifact = root / "workers" / f"p{project}-{preset}.json"
    if not artifact.is_file() or not artifact.with_suffix(".log").is_file():
        raise ValueError(f"Missing recorded worker artifacts: {artifact}")
    if result == 0:
        if gates.read_gate_worker_json(artifact, read) != row:
            raise ValueError(f"Recorded worker differs from cohort row: {artifact}")
    elif row["status"] != ("TIMEOUT" if result in {124, 137} else "INCOMPATIBLE"):
        raise ValueError(f"Recorded worker status mismatch: {artifact}")

def verify_recorded_cohort(
    repo: Path, manifest: Path, cohort: Path, *,
    execution_sha256: str | None = None, revision: str | None = None,
    read: gates.GateReader = gates.read_gate_bytes,
) -> list[dict[str, str]]:
    """Validate the original evidence and consume the exact execution bytes supplied."""
    execution_path = cohort.with_name("execution.json")
    receipt = _recorded_object(gates.read_gate_json(execution_path, execution_sha256, read=read))
    if revision is not None and receipt.get("revision") != revision:
        raise ValueError("Recorded execution revision differs from the current checkout")
    fixture = read(repo / "benchmark/fixtures/dypybench_recorded_llm_v2.json")
    enrolled = sha256(read(manifest)).hexdigest()
    expected = {
        "kind": "offline_source_authored", "staged_manifest_sha256": enrolled,
        "runtime_truth_used": False, "live_provider_called": False,
    }
    if _recorded_object(json.loads(fixture)).get("provenance") != expected:
        raise ValueError("Recorded fixture provenance does not match the staged PASS manifest")
    content = read(cohort)
    pins = {
        "provider": "recorded-v2", "dataset_manifest_sha256": enrolled,
        "fixture_sha256": sha256(fixture).hexdigest(),
        "cohort_sha256": sha256(content).hexdigest(),
    }
    if any(receipt.get(key) != value for key, value in pins.items()):
        raise ValueError("Recorded cohort provenance or artifact hash mismatch")
    preset = build_preset_config(AblationPreset.TARGET_FULL)
    profile = {
        "workers": 8, "wall_limit_seconds": 240, "address_space_bytes_per_worker": 2 << 30,
        "max_refinement_queries": preset.max_refinement_queries,
    }
    if receipt.get("profile") != profile:
        raise ValueError("Recorded cohort execution differs from the fixed verification profile")
    rows = gates.read_gate_csv(cohort, content=content)
    workers = receipt["workers"]
    if not isinstance(workers, list):
        raise ValueError("Recorded worker evidence must be an ordered array")
    for row, worker in zip(rows, workers, strict=True):
        _checked_recorded_worker(cohort.parent, row, _recorded_object(worker), read)
    if Counter(row["status"] for row in rows) != receipt.get("observed_statuses"):
        raise ValueError("Recorded status summary differs from the cohort")
    return rows

def _precision_sample(value: str, execution_pin: str, project: int) -> tuple[str, set[str]]:
    match json.loads(value):
        case [str() as source, str() as config, list() as cards] if all(
            fullmatch("[0-9a-f]{64}", pin) for pin in (source, config)
        ):
            identities = set()
            for card in cards:
                match card:
                    case [str(), int() as line, str()] if type(line) is int and line > 0:
                        material = json.dumps([execution_pin, project, card])
                        identities.add(sha256(material.encode()).hexdigest())
                    case _:
                        raise ValueError("Invalid paired precision card")
            if len(identities) == len(cards):
                return source, identities
    raise ValueError("Invalid paired precision sample")

def paired_precision_card_ids(
    rows: Iterable[Mapping[str, str]], projects: Collection[int], execution_pin: str,
) -> dict[str, set[str]]:
    """Bind both worker arms via IDs hashing [execution SHA-256, integer project ID, card]."""
    arms = ("Target-0", "Target-Full")
    pairs = {
        (row["preset"], int(row["deployment_id"])): sample
        for row in rows if row["preset"] in arms and row["status"] == "OK"
        if (sample := row.get("precision_sample"))
    }
    if not projects or pairs.keys() != {(arm, project) for arm in arms for project in projects}:
        return {}
    baseline_ids: set[str] = set()
    full_ids: set[str] = set()
    for project in projects:
        source, baseline = _precision_sample(pairs["Target-0", project], execution_pin, project)
        compared, full = _precision_sample(pairs["Target-Full", project], execution_pin, project)
        if source != compared:
            raise ValueError("Inconsistent paired precision source identity")
        baseline_ids.update(baseline)
        full_ids.update(full)
    return {"Target-0": baseline_ids, "Target-Full": full_ids}
