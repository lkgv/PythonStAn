"""Run the demand-driven analysis pipeline with isolated session state."""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from hashlib import sha256
from itertools import chain
from pathlib import Path
from time import perf_counter_ns, process_time_ns
from types import MethodType
from typing import TypeGuard

from pythonstan.frontend import ast_loader, clue_extractor as clues, ir_cfg_builder, tac_lowering
from pythonstan.frontend.closure_and_scope_binder import load_lexically_validated_source
from pythonstan.frontend.entry_discovery import discover_entry_roots
from pythonstan.frontend.global_tamper_indexer import GlobalTamperIndexer
from pythonstan.frontend.symbol_index import (
    ProjectSymbolIndex,
    module_qualname_from_path,
    resolve_relative_qualname,
)
from pythonstan.graph.cfg_model import (
    ControlFlowGraph,
    ScopeId,
    SourceSpan,
    StmtId,
    extract_ast_span as extract_ast_span,
)
from pythonstan.tcb_core import (
    errors,
    ir_nodes as ir,
    options,
    protocols,
    slice_telemetry_collector,
    telemetry as tm,
)
from pythonstan.tcb_core.backfill import demand_producer_worklist as worklist, producer_backfill as backfill
from pythonstan.tcb_core.backfill.closed_entry_overlay import collect_closed_entry_refinements
from pythonstan.tcb_core.backfill.producer_backfill import CallConsumerPublication
from pythonstan.tcb_core.gates.seed_admission_v31 import apply_proposals
from pythonstan.tcb_core.gates.fixpoint_v31 import AdmittedContracts
from pythonstan.tcb_core.local_refine.transfer_stdlib_protocols import make_loop_step_replayer
from pythonstan.tcb_core.gates.inductive_proof_gate import InductiveProofGate
from pythonstan.tcb_core.global_base import fast_path as routing, incremental_solver, library_surface_v31
from pythonstan.tcb_core.global_base.constraint_builder import ConservativeConstraintBuilder
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as lattice
from pythonstan.tcb_core.local_refine import (
    backward_slicer as slicing,
    interproc_slice_runner,
    local_state,
    transfer_engine,
)
from pythonstan.tcb_core.session_attr_window import (
    _augmented_attribute_observations,
    _authored_observations,
    _fixed_unpack_observations,
    _is_guided_observation_site,
    _observation_owner,
    _ObservationOwner,
    _ObservationQuery,
    _ObservationSignature as _ObservationSignature,
    _ordinary_observation,
)
from pythonstan.tcb_core.session_models import (
    FrontendSyntaxResidual as FrontendSyntaxResidual,
    _check_compiled_cfgs,
    _check_read_cfgs as _check_read_cfgs,
    _owned_backfills,
    _Publication,
    _read_current,
    _Redirect as _Redirect,
    _Redirects,
    _Refinements,
    _Result,
    _revoke_changed_sources,
    _same_redirect as _same_redirect,
    _unavailable_publication as _unavailable_publication,
)
from pythonstan.tcb_core.session_refinement import (
    _refinable_symbols,
    _NOOP,
    _abort_changed_graph,
    _accept_redirect as _accept_redirect,
    _active_redirect as _active_redirect,
    _backfill,
    _backfill_evidence_changed,
    _MissingReplayRead,
    _ProofReads,
    _Prune,
    _ReadKey,
    _ReadValue,
    _Refinement,
    _smt_callbacks,
    _SmtTraffic,
    _Telemetry,
)
from pythonstan.tcb_core.slice_telemetry_collector import (
    SliceTelemetryCollector as SliceTelemetryCollector,
    SourceSnapshot,
)
from pythonstan.tcb_core.smt_seal import multi_hop_encoder, qf_ufidl_z3 as qf_ufidl_z3
from pythonstan.tcb_core.telemetry import StageActivationCounters
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs

SessionConfiguration = protocols.SessionConfiguration
_DEFAULT_POINTER_OPTIONS = options.PointerAnalysisOptions()
_Val = lattice.ProductLatticeVal
_RefineResult = tuple[_Refinements, tuple[backfill.BackfillRecord, ...], CallConsumerPublication]
_SYNTAX_RESIDUAL = "$opaque_SyntaxResidual_"


@dataclass(frozen=True, slots=True)
class SessionOutput:
    """Captured evidence and telemetry, with the original mutable graph solver."""

    project_root: str
    intern: ids.SessionInternTable
    norm: lattice.ConstantQuotientNormalizer
    sym_index: ProjectSymbolIndex
    tamper_indexer: GlobalTamperIndexer
    pt_solver: incremental_solver.IncrementalPointsToSolver
    clue_bundle: clues.UntrustedClueBundle
    refined_queries: ImmutableMap[StmtId, lattice.ProductLatticeVal]
    backfill_records: tuple[backfill.BackfillRecord, ...]
    telemetry_events: tuple[tm.TelemetryEvent, ...]
    syntax_residuals: tuple[FrontendSyntaxResidual, ...] = ()
    activation_counters: StageActivationCounters = field(default_factory=StageActivationCounters)
    call_target_refinements: _Refinements = field(default_factory=ImmutableMap.empty)
    mode_a_overlays: backfill.ModeAOverlays = field(default_factory=ImmutableMap.empty)
    _publication: _Publication | None = field(default=None, kw_only=True, repr=False, compare=False)

    def read_current(self, consume: Callable[[SessionOutput], _Result]) -> _Result:
        """Consume one settled graph revision, retiring stale redirects before a coarse read."""
        return _read_current(self, consume)


class AnalysisSession:
    """Own the mutable collaborators of one analysis session."""

    def __init__(
        self,
        scopes: Sequence[ir.IRScopeUnit] = (),
        cfgs: Sequence[ControlFlowGraph] = (),
        *,
        pointer_opts: options.PointerAnalysisOptions = _DEFAULT_POINTER_OPTIONS,
        module_trees: Mapping[ScopeId, ast.Module] | None = None,
    ) -> None:
        """Initialize indices before constructing the points-to solver."""
        intern = self.intern = ids.SessionInternTable()
        self.module_trees = module_trees
        self.residual_ports: dict[str, tuple[ids.PortId, ...]] = {}
        self.entry_point_discovery = pointer_opts.entry_point_discovery
        self.norm = lattice.ConstantQuotientNormalizer(intern, pointer_opts.max_const_quotient_k)
        self.sym_index = ProjectSymbolIndex()
        self._compiled_cfgs = tuple(cfgs)
        self.sym_index.register_module_units(
            scopes, self._compiled_cfgs, intern, module_trees=module_trees
        )
        self.sym_index.finalize_reexports()
        self.tamper_indexer = GlobalTamperIndexer()
        self.tamper_indexer.ingest_initial_scopes(scopes)
        self.backfill_sealed_modules: set[str] = set()
        self.pt_solver = incremental_solver.IncrementalPointsToSolver(
            intern, self.norm, self.sym_index, self.tamper_indexer, options=pointer_opts
        )
        if isinstance(module_trees, transfer_engine.FrontendModuleSources):
            library_surface_v31.install(self.pt_solver, module_trees)
        self.owned_redirects: _Redirects = {}
        self.contract_snapshot: SourceSnapshot | None = None

def _opaque_stmt(node: ast.AST, location: tuple[StmtId, SourceSpan], kind: str) -> ir.IRCallStmt:
    names = {part.id for part in ast.walk(node) if isinstance(part, ast.Name)}
    operands = tuple((part, False) for part in sorted(names))
    return ir.IRCallStmt(*location, None, _SYNTAX_RESIDUAL + kind, operands, ())

def _syntax_residuals(
    session: AnalysisSession, scopes: list[ir.IRScopeUnit], metrics: _Telemetry
) -> tuple[FrontendSyntaxResidual, ...]:
    records = []
    for scope in scopes:
        for stmt in scope.stmts:
            if not isinstance(stmt, ir.IRCallStmt):
                continue
            if (kind := stmt.func_var.removeprefix(_SYNTAX_RESIDUAL)) == stmt.func_var:
                continue
            port = ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, stmt.stmt_id)
            pid = session.intern.intern_port(port)
            item = FrontendSyntaxResidual(scope.file_path, scope.qualname, stmt.span, kind, pid)
            records.append(item)
            name = f"UNSUPPORTED_SYNTAX:{scope.module_qualname}"
            metrics.record(tm.TelemetryEvent("Frontend", name, tm.TelemetryLevel.WARN, 0.0))
    return tuple(records)


_DYNAMIC_LOOKUP = frozenset({"builtins.__import__", "importlib.import_module"})
_DYNAMIC_ACCESS = _DYNAMIC_LOOKUP | {"builtins.eval", "builtins.exec", "sys.modules"}

def _source_imports(
    nodes: Sequence[ast.AST], module: str, package: bool
) -> Iterator[tuple[str, str]]:
    for node in nodes:
        if isinstance(node, ast.Import):
            for name in node.names:
                bound = name.asname or name.name.partition(".")[0]
                yield bound, name.name
        elif isinstance(node, ast.ImportFrom):
            source = resolve_relative_qualname(module, package, node.module, node.level)
            if source:
                for name in node.names:
                    yield name.asname or name.name, f"{source}.{name.name}"

def _dynamic_aliases(imports: Sequence[tuple[str, str]]) -> dict[str, set[str]]:
    aliases: dict[str, set[str]] = defaultdict(set)
    for local, qualified in imports:
        aliases[local].add(qualified)
        if qualified.startswith(f"{local}."):
            aliases[local].add(local)
    for name in ("__import__", "eval", "exec"):
        aliases[name].add(f"builtins.{name}")
    return aliases

def _dynamic_target(access: str, call: ast.Call | None) -> str:
    if access in _DYNAMIC_LOOKUP and call is not None and not call.keywords:
        match call.args:
            case [ast.Constant(value=str() as module)] if not module.startswith("."):
                return module
    return "*"

def _dynamic_imports(nodes: Sequence[ast.AST], imports: Sequence[tuple[str, str]]) -> set[str]:
    """An opaque module-table access may connect to every project module."""
    aliases = _dynamic_aliases(imports)
    direct_calls = {node.func: node for node in nodes if isinstance(node, ast.Call)}
    names: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            possible = aliases[node.id]
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            possible = {f"{root}.{node.attr}" for root in aliases[node.value.id]}
        else:
            continue
        names.update(
            _dynamic_target(access, direct_calls.get(node)) for access in possible & _DYNAMIC_ACCESS
        )
    return names

def _dependency_targets(unit: ir.IRScopeUnit, tree: ast.Module, modules: set[str]) -> set[str]:
    nodes = tuple(ast.walk(tree))
    package = Path(unit.file_path).name == "__init__.py"
    imports = tuple(_source_imports(nodes, unit.module_qualname, package))
    dynamic = _dynamic_imports(nodes, imports)
    if "*" in dynamic:
        return modules
    targets = set()
    for name in chain((source for _, source in imports), dynamic):
        while name:
            if name in modules:
                targets.add(name)
            name = name.rpartition(".")[0]
    return targets

def _module_dependencies(
    units: Sequence[ir.IRScopeUnit], trees: Mapping[ScopeId, ast.Module] | None
) -> dict[str, set[str]]:
    modules = {unit.module_qualname for unit in units}
    edges: dict[str, set[str]] = {name: set() for name in modules}
    for unit in units:
        tree = trees.get(unit.scope_id) if trees is not None else None
        if tree is not None:
            name = unit.module_qualname
            for target in _dependency_targets(unit, tree, modules) - {name}:
                # Importers observe exports and can also change a provider's mutable state.
                edges[name].add(target)
                edges[target].add(name)
    return edges

def _affected_component(root: str, edges: Mapping[str, set[str]]) -> set[str]:
    component, pending = {root}, [root]
    while pending:
        new = edges[pending.pop()] - component
        pending.extend(new)
        component.update(new)
    return component

def _residual_cone(
    units: Sequence[ir.IRScopeUnit],
    trees: Mapping[ScopeId, ast.Module] | None,
    residuals: Sequence[FrontendSyntaxResidual],
) -> dict[str, tuple[ids.PortId, ...]]:
    if not residuals:
        return {}
    edges = _module_dependencies(units, trees)
    owner = {(unit.file_path, unit.qualname): unit.module_qualname for unit in units}
    origins: dict[str, set[ids.PortId]] = defaultdict(set)
    for record in residuals:
        module = owner[record.file_path, record.scope_qualname]
        origins[module].add(ids.PortId(record.fallback_port_id))
    result: dict[str, tuple[ids.PortId, ...]] = {}
    for root in origins:
        if root in result:
            continue
        component = _affected_component(root, edges)
        ports = tuple(sorted(set().union(*(origins.get(name, ()) for name in component))))
        result.update(dict.fromkeys(component, ports))
    return result


@dataclass(frozen=True, slots=True)
class _ResidualOwners:
    scopes: Mapping[ScopeId, str]
    statements: Mapping[StmtId, str]
    cells: Mapping[int, str]
    modules: frozenset[str]

    def module_for(self, slot: ids.SlotDescriptor, intern: ids.SessionInternTable) -> str:
        kind, owner = slot.kind, slot.owner_id
        match kind:
            case ids.SlotKind.VAR | ids.SlotKind.PARAM | ids.SlotKind.RET:
                return self.scopes.get(ScopeId(owner), "")
            case (
                ids.SlotKind.PRODUCER_ANCHOR
                | ids.SlotKind.CALL_TARGET_ANCHOR
                | ids.SlotKind.VERSIONED_PROD
            ):
                return self.statements.get(StmtId(owner), "")
            case ids.SlotKind.CELL | ids.SlotKind.CLOSURE_CELL:
                return self.cells.get(owner, "")
            case (
                ids.SlotKind.FIELD_CONST
                | ids.SlotKind.FIELD_ANY
                | ids.SlotKind.TUPLE_IDX
                | ids.SlotKind.DICT_IDENTITY_KEY
            ):
                if 0 <= owner < intern.atom_count():
                    return self.heap_module(intern.get_atom(ids.AtomId(owner)))
        return ""

    def heap_module(self, atom: ids.AtomDescriptor) -> str:
        if atom.alloc_stmt_id is not None and atom.alloc_stmt_id in self.statements:
            return self.statements[atom.alloc_stmt_id]
        module = atom.qualname
        while module and module not in self.modules:
            module = module.rpartition(".")[0]
        return module

def _residual_slot_owners(units: Sequence[ir.IRScopeUnit]) -> _ResidualOwners:
    return _ResidualOwners(
        {unit.scope_id: unit.module_qualname for unit in units},
        {stmt.stmt_id: unit.module_qualname for unit in units for stmt in unit.stmts},
        {cell: unit.module_qualname for unit in units for _, cell in unit.cell_bindings},
        frozenset(unit.module_qualname for unit in units),
    )

def _inject_residual_ports(session: AnalysisSession, units: Sequence[ir.IRScopeUnit]) -> None:
    affected, intern, solver = session.residual_ports, session.intern, session.pt_solver
    if not affected:
        return
    owners = _residual_slot_owners(units)
    port_groups = set(affected.values())
    project_ports: tuple[ids.PortId, ...] = ()
    if len(affected) == len(owners.modules) and len(port_groups) == 1:
        (project_ports,) = port_groups
    boundaries = {port: _Val.from_open_port(port) for port in chain.from_iterable(port_groups)}
    for index in range(intern.slot_count()):
        slot = ids.SlotId(index)
        ports = project_ports or affected.get(owners.module_for(intern.get_slot(slot), intern), ())
        for port in ports:
            solver.add_base_fact(slot, boundaries[port])

def _frontend(
    root: str,
    metrics: _Telemetry,
    pointer_opts: options.PointerAnalysisOptions = _DEFAULT_POINTER_OPTIONS,
    ai_opts: options.AbstractInterpOptions | None = None,
) -> tuple[
    AnalysisSession, clues.UntrustedClueBundle, SourceSnapshot, tuple[FrontendSyntaxResidual, ...]
]:
    started = perf_counter_ns()
    scopes: list[ir.IRScopeUnit] = []
    cfgs: list[ControlFlowGraph] = []
    hints: list[clues.TypeHintClue] = []
    module_trees: dict[ScopeId, ast.Module] = {}
    config = list(clues.parse_static_config_files(root))
    discover = partial(ast_loader.discover_project_py_files, root)
    snapshot = SourceSnapshot(discover=discover, load=load_lexically_validated_source)
    builder = ir_cfg_builder.IRAndCFGBuilder(_opaque_stmt, typed_context_protocol=True)
    for path in snapshot.paths:
        module = module_qualname_from_path(root, path)
        try:
            loaded = load_lexically_validated_source(path, module)
        except errors.FrontendSyntaxIsolationError as exc:
            event = f"{exc.code}:{module}"
            metrics.record(tm.TelemetryEvent("Frontend", event, tm.TelemetryLevel.WARN, 0.0))
            continue
        ast_hints, ast_config = clues.extract_ast_type_clues(loaded)
        hints.extend(ast_hints)
        config.extend(ast_config)
        tac = tac_lowering.TACLoweringPass(path, options=ai_opts).lower_module(loaded.ast_tree)
        units, graphs = builder.build_module(path, module, loaded.source_code, tac)
        module_trees[units[0].scope_id] = loaded.ast_tree
        scopes.extend(units)
        cfgs.extend(graphs)
        snapshot.record(module, path, loaded.source_sha256)
    payload = tuple(hints), tuple(config)
    bundle = clues.UntrustedClueBundle(*payload, sha256(repr(payload).encode("utf-8")).hexdigest())
    originals = transfer_engine.FrontendModuleSources(module_trees, scopes)
    session = AnalysisSession(scopes, cfgs, pointer_opts=pointer_opts, module_trees=originals)
    residuals = _syntax_residuals(session, scopes, metrics)
    session.residual_ports = _residual_cone(scopes, originals, residuals)
    n_stmts = sum(len(s.stmts) for s in scopes)
    counters = (
        ("total_py_files_discovered", len(snapshot.paths)), ("project_stmts_total", n_stmts),
        ("syntax_valid_files_loaded", len(module_trees)), ("syntax_residual_stmts", len(residuals)),
    )
    tm.emit_metric_safe(metrics, "Frontend", "load_and_lower", started, counters)
    return session, bundle, snapshot, residuals

def _seed(
    session: AnalysisSession, injector: protocols.GatedSeedInjector, metrics: _Telemetry
) -> int:
    start = perf_counter_ns()
    session._compiled_cfgs = tuple(sorted(session._compiled_cfgs, key=lambda g: g.scope_id))
    engine, intern = session.pt_solver, session.intern
    open_slots = routing.collect_prioritized_seed_sites(engine, intern)
    allowed = {slot for slot, _, _ in open_slots}
    receipts = tuple(injector.propose_verified_seeds(open_slots, session.sym_index, intern, session.norm))
    _check_compiled_cfgs(session.sym_index, session._compiled_cfgs)
    applied = apply_proposals(session, receipts, allowed, metrics)
    tm.emit_metric_safe(
        metrics, "Stage3_LLM", "seed_proposals", start, (("open_seed_accepted", applied),)
    )
    return applied


_NATIVE_TIMED_BRANCH = multi_hop_encoder._TimedPruner.__call__
_NATIVE_BIND_BRANCH = multi_hop_encoder._TimedPruner.bind_guard_scope
_NATIVE_ENCODE_BRANCH = multi_hop_encoder.MultiHopFeasibilityEncoder.is_branch_prunable
_NATIVE_PROVE_PREFIX = transfer_engine._Flow._prove_live_guard


_SliceAnchor = tuple[ScopeId, StmtId, ids.SlotId]

def _observation_owners(
    session: AnalysisSession,
    wanted: set[StmtId],
    *,
    guided: bool,
    wide_calls: bool = False,
    fixed_subscripts: bool = False,
    fixed_augmented_loads: bool = False,
) -> dict[StmtId, _ObservationOwner | None]:
    symbols = session.sym_index
    units = tuple(map(symbols.get_scope_unit, symbols.scope_ids_in_project()))
    authored = _authored_observations(
        session.module_trees, units, guided=guided, fixed_subscripts=fixed_subscripts
    )
    augmented = _augmented_attribute_observations(session.module_trees, units) if guided else set()
    requested = [
        (unit.scope_id, stmt) for unit in units for stmt in unit.stmts if stmt.stmt_id in wanted
    ]
    unpack = (
        _fixed_unpack_observations(session.module_trees, units, requested, authored)
        if guided and fixed_subscripts
        else set()
    )
    guided_reads = augmented | unpack
    owners: dict[StmtId, _ObservationOwner | None] = {}
    for scope, stmt in requested:
        eligible = (
            _is_guided_observation_site(stmt, authored, guided_reads)
            if guided
            else _ordinary_observation(stmt, authored)
        )
        unique = stmt.stmt_id not in owners and eligible
        owners[stmt.stmt_id] = (
            _observation_owner(
                scope,
                stmt,
                augmented,
                wide_calls=guided and wide_calls,
                fixed_subscripts=fixed_subscripts,
                fixed_augmented_loads=fixed_augmented_loads,
            )
            if unique
            else None
        )
    return owners

def _observation_queries(
    session: AnalysisSession,
    queries: tuple[routing.QuerySpec, ...],
    revision: object | None,
    *,
    guided: bool = False,
    wide_calls: bool = False,
    attribute_donors_only: bool = False,
) -> dict[ScopeId, dict[StmtId, _ObservationQuery]]:
    intern = session.intern
    owners = _observation_owners(
        session,
        {query.stmt_id for query in queries},
        guided=guided,
        wide_calls=wide_calls,
        fixed_subscripts=attribute_donors_only,
        fixed_augmented_loads=attribute_donors_only,
    )
    pending: dict[ScopeId, dict[StmtId, _ObservationQuery]] = {}
    for query in queries:
        site = _observation_route(query, owners.get(query.stmt_id), intern, revision)
        if site is not None and (not attribute_donors_only or _fixed_observation_site(site.owner)):
            pending.setdefault(query.scope_id, {})[query.stmt_id] = site
    return {
        scope: sites
        for scope, sites in pending.items()
        if len(sites) > 1 and _has_observation_donor(sites.values(), attribute_donors_only)
    }

def _fixed_observation_site(site: _ObservationOwner) -> bool:
    return (
        site.can_capture or site.wide_call or site.fixed_subscript or site.authored_augmented_load
    )

def _has_observation_donor(sites: Collection[_ObservationQuery], attribute_only: bool) -> bool:
    return any(site.owner.can_capture for site in sites) or (
        not attribute_only and sum(site.owner.wide_call for site in sites) > 1
    )

def _observation_route(
    query: routing.QuerySpec,
    owner: _ObservationOwner | None,
    intern: ids.SessionInternTable,
    revision: object | None,
) -> _ObservationQuery | None:
    if (
        owner is not None
        and owner.scope_id == query.scope_id
        and query.routing_revision is revision
        and query.target_kind is routing.QueryTargetKind.VALUE
        and query.obs_kind is routing.QueryObsKind.RUNTIME_TYPE
        and 0 <= query.target_slot < intern.slot_count()
        and intern.get_slot(query.target_slot) == ids.make_anchor_slot_desc(query.stmt_id)
    ):
        return _ObservationQuery(query, owner)
    return None


@dataclass(frozen=True, slots=True)
class _AttributeCapture:
    cut: slicing.BackwardSlice
    graph: ControlFlowGraph
    reads: _ProofReads
    observations: transfer_engine.AttributeObservations
    smt_calls: int

def _recorded_values_current(
    observed: Mapping[_ReadKey, _ReadValue], lookup: Callable[[_ReadKey], _ReadValue]
) -> bool:
    return all(lookup(key) == value for key, value in observed.items())

def _live_reader(reader: _ProofReads, provider: protocols.PointsToGraphView) -> bool:
    return type(reader) is _ProofReads and not reader.frozen and reader.view is provider

def _interned_counts(intern: ids.SessionInternTable) -> tuple[int, int, int]:
    return intern.slot_count(), intern.atom_count(), len(intern._ports)

def _direct_boundary(site: StmtId) -> ids.OpenBoundaryPort:
    return ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, site)


@dataclass(frozen=True, slots=True)
class _StandaloneObservation:
    view: slicing.ASTDirectGraphView
    owners: Mapping[StmtId, ScopeId]
    sources: slice_telemetry_collector.SliceSourceEvidence

    def matches_session(self, session: AnalysisSession) -> bool:
        return (
            type(self.view) is slicing.ASTDirectGraphView
            and self.view._symbols is session.sym_index
            and self.view._intern is session.intern
            and self.owners is session.sym_index.statement_owner_snapshot()
        )

    def _registered(self, reader: _ProofReads) -> bool:
        intern = self.view._intern
        size = intern.slot_count()
        if any(not 0 <= slot < size for slot in chain(reader.slots, reader.producers)):
            return False
        for slot in reader.slots:
            desc = intern.get_slot(slot)
            site = StmtId(desc.owner_id) if desc.kind is ids.SlotKind.PRODUCER_ANCHOR else StmtId(0)
            if _direct_boundary(site) not in intern._port_map:
                return False
        return True

    def verifies(self, reader: _ProofReads, ports: tuple[ids.PortId, ...]) -> bool:
        if not self._registered(reader):
            return False
        # Previously read anchors and their source bindings have already been interned.
        view = self.view
        before = _interned_counts(view._intern)
        return (
            _recorded_values_current(reader.slots, view.get_slot_val)
            and _recorded_values_current(reader.producers, view.incoming_producers)
            and _recorded_values_current(reader.callers, view.callers_of_scope)
            and _recorded_values_current(reader.closure, view.is_all_callers_closed)
            and all(
                not value.omega_open.contains(port)
                for value in reader.slots.values()
                for port in ports
            )
            and before == _interned_counts(view._intern)
        )


@dataclass(frozen=True, slots=True)
class _GuidedObservation:
    pruner: multi_hop_encoder._TimedPruner
    backend: protocols.QFUFIDLSolverBackend
    fixed_proof_attribute: bool = False

    def bound_to(
        self, pruner: _Prune, scope: ScopeId, metrics: _Telemetry
    ) -> TypeGuard[multi_hop_encoder._TimedPruner]:
        return (
            type(pruner) is multi_hop_encoder._TimedPruner
            and pruner.encoder is self.pruner.encoder
            and pruner.metrics is metrics is self.pruner.metrics
            and pruner.timeout_ms == self.pruner.timeout_ms
            and pruner.frame is not None
            and pruner.frame[0] == scope
            and _native_branch_methods(pruner)
        )

def _native_branch_methods(pruner: multi_hop_encoder._TimedPruner) -> bool:
    method = pruner.encoder.is_branch_prunable
    return (
        type(pruner).__call__ is _NATIVE_TIMED_BRANCH
        and type(pruner).bind_guard_scope is _NATIVE_BIND_BRANCH
        and transfer_engine._Flow._prove_live_guard is _NATIVE_PROVE_PREFIX
        and type(method) is MethodType
        and method.__self__ is pruner.encoder
        and method.__func__ is _NATIVE_ENCODE_BRANCH
    )

def _deferred_branch_operand() -> local_state.LocalExecState:
    raise transfer_engine.GuidedBranchReplayUnavailable("The branch needs its original local state")

def _private_branch_events(
    pruner: multi_hop_encoder._TimedPruner,
    checks: tuple[transfer_engine.GuidedBranchCheck, ...],
) -> tuple[tm.TelemetryEvent, ...] | None:
    recorder = tm.InMemoryTelemetryRecorder()
    native = replace(pruner, metrics=recorder)
    operand = multi_hop_encoder.DeferredBranchState(_deferred_branch_operand)
    for check in checks:
        if native(check.jump, check.polarity, operand):
            return None
    return recorder.events()


@dataclass(slots=True)
class _AttributeWindow:
    """Share a local observation only within the original routed publication."""

    session: AnalysisSession
    interpreter: transfer_engine.LocalAbstractInterpreter
    snapshot: SourceSnapshot
    sources: slice_telemetry_collector.SliceSourceEvidence
    metrics: _Telemetry
    revision: object | None
    epoch: int
    traffic: _SmtTraffic
    sites: dict[ScopeId, dict[StmtId, _ObservationQuery]]
    standalone: _StandaloneObservation | None = None
    guided: _GuidedObservation | None = None
    capture: _AttributeCapture | None = None
    issued: tuple[_ProofReads, _ProofReads] | None = None
    wide_capture: _AttributeCapture | None = None
    pending_wide: tuple[routing.QuerySpec, _AttributeCapture] | None = None

    def _current(self) -> bool:
        session = self.session
        if session.tamper_indexer.current_epoch() != self.epoch:
            return False
        if self.standalone is not None:
            return _StandaloneObservation.matches_session(self.standalone, session)
        return (
            self.revision is not None and session.pt_solver.settled_publication() is self.revision
        )

    def _verify_provider(
        self,
        primary: protocols.PointsToGraphView,
        current: protocols.PointsToGraphView,
        ports: tuple[ids.PortId, ...],
    ) -> bool:
        readers = self.issued
        if readers is None or readers[0] is not primary or readers[1] is not current:
            return False
        standalone = self.standalone
        provider = self.session.pt_solver if standalone is None else standalone.view
        if not self._current() or not all(_live_reader(reader, provider) for reader in readers):
            return False
        if standalone is not None:
            verified = all(
                _StandaloneObservation.verifies(standalone, reader, ports) for reader in readers
            )
        else:
            verified = not ports or self._separate_ports(readers, ports)
        return verified and self._current()

    def _separate_ports(
        self, readers: tuple[_ProofReads, _ProofReads], ports: tuple[ids.PortId, ...]
    ) -> bool:
        solver = self.session.pt_solver
        size = self.session.intern.slot_count()
        # Numeric facts can precede slot registration without changing the graph token.
        unregistered = {slot for reader in readers for slot in reader.slots if not 0 <= slot < size}
        slots = chain(map(ids.SlotId, range(size)), sorted(unregistered))
        return all(
            not any(value.omega_open.contains(port) for port in ports)
            for value in map(solver.get_slot_val, slots)
        )

    def _sources_current(self, cut: slicing.BackwardSlice) -> bool:
        if self.standalone is not None:
            return (
                self.standalone.sources.changed_sources(self.session.sym_index, self.snapshot)
                is None
            )
        pending = slice_telemetry_collector.SliceSourceEvidence()
        symbols = self.session.sym_index
        pending.add_cut(cut, symbols, frozenset())
        return (
            self.sources.changed_sources(symbols, self.snapshot) is None
            and pending.changed_sources(symbols, self.snapshot) is None
        )

    def _project(
        self,
        capture: _AttributeCapture,
        query: routing.QuerySpec,
        cut: slicing.BackwardSlice,
        reads: _ProofReads,
    ) -> transfer_engine.SliceRefinementSummary | None:
        if (
            self.standalone is not None
            and _direct_boundary(query.stmt_id) not in self.session.intern._port_map
        ):
            return None
        self.issued = capture.reads, reads
        try:
            summary = self.interpreter.project_attribute_observation(
                capture.observations,
                cut,
                query.target_slot,
                reads,
                accept=partial(self._can_publish, capture, query, cut, reads),
            )
        finally:
            self.issued = None
        if summary is None:
            return None
        counters = (
            ("source_stmt_id", capture.cut.root_query_stmt),
            ("target_stmt_id", query.stmt_id),
        )
        # The transaction's enclosing Stage2 measurement already includes projection time.
        self.metrics.record(
            tm.TelemetryEvent(
                "Stage2_Local", "attribute_projection", tm.TelemetryLevel.INFO, 0.0, counters
            )
        )
        return summary

    def _guided_current(
        self, capture: _AttributeCapture, cut: slicing.BackwardSlice, reads: _ProofReads
    ) -> bool:
        return (
            (self.capture is capture or self.wide_capture is capture)
            and self.issued is not None
            and self.issued[0] is capture.reads
            and self.issued[1] is reads
            and _live_reader(reads, self.session.pt_solver)
            and self._guided_capture_current(capture, cut)
        )

    def _guided_capture_current(
        self, capture: _AttributeCapture, cut: slicing.BackwardSlice
    ) -> bool:
        guided = self.guided
        return (
            guided is not None
            and self.traffic.backend is guided.backend
            and self.traffic.calls == capture.smt_calls
            and _native_guided_pruner(guided.pruner, self.session, self.metrics, self.traffic)
            and self._current()
            and self._sources_current(cut)
        )

    def _wide_donor_current(self, capture: _AttributeCapture) -> bool:
        return (
            _live_reader(capture.reads, self.session.pt_solver)
            and self._guided_capture_current(capture, capture.cut)
            and self.wide_capture is capture
        )

    def _publish_wide_donor(
        self,
        query: routing.QuerySpec,
        amendments: tuple[backfill.BackfillRecord, ...],
        revision: object | None,
        accepted: bool,
    ) -> None:
        pending = self.pending_wide
        if pending is None:
            return
        donor, capture = pending
        if (
            donor is query
            and accepted
            and not amendments
            and revision is self.revision
            and _live_reader(capture.reads, self.session.pt_solver)
            and self._guided_capture_current(capture, capture.cut)
            and self.pending_wide is pending
        ):
            self.wide_capture = capture
        self.pending_wide = None

    def _stage_branches(
        self,
        capture: _AttributeCapture,
        cut: slicing.BackwardSlice,
        reads: _ProofReads,
        pruner: _Prune,
        checks: tuple[transfer_engine.GuidedBranchCheck, ...],
        sink: tm.TelemetrySink,
    ) -> tuple[tm.TelemetryEvent, ...] | None:
        guided = self.guided
        if (
            guided is None
            or not guided.bound_to(pruner, cut.root_scope_id, self.metrics)
            or sink is not self.metrics
            or not self._guided_current(capture, cut, reads)
        ):
            return None
        events = _private_branch_events(pruner, checks)
        return events if self._guided_current(capture, cut, reads) else None

    def _guided_accept(
        self,
        capture: _AttributeCapture,
        query: routing.QuerySpec,
        cut: slicing.BackwardSlice,
        reads: _ProofReads,
        summary: transfer_engine.SliceRefinementSummary,
    ) -> bool:
        return self._guided_current(capture, cut, reads) and self._can_publish(
            capture, query, cut, reads, summary
        )

    def _evaluate_guided(
        self,
        capture: _AttributeCapture,
        query: routing.QuerySpec,
        cut: slicing.BackwardSlice,
        reads: _ProofReads,
        cold: partial[transfer_engine.SliceRefinementSummary],
    ) -> tuple[transfer_engine.SliceRefinementSummary, bool]:
        reuse = transfer_engine.GuidedAttributeReuse(
            capture.observations,
            partial(self._guided_accept, capture, query, cut, reads),
            stage_branches=partial(self._stage_branches, capture, cut, reads),
            donor_current=(
                partial(self._wide_donor_current, capture) if self.wide_capture is capture else None
            ),
        )
        self.issued = capture.reads, reads
        try:
            summary = cold(guided_attribute_reuse=reuse)
        finally:
            self.issued = None
        return summary, reuse.source_site is not None

    def _can_publish(
        self,
        capture: _AttributeCapture,
        query: routing.QuerySpec,
        cut: slicing.BackwardSlice,
        reads: _ProofReads,
        summary: transfer_engine.SliceRefinementSummary,
    ) -> bool:
        target = summary.target_slot_val
        return (
            not summary.hit_state_watchdog
            and summary.verified_loop_proposals == 0
            and summary.applied_partition is None
            and not summary.source_inventory
            and not summary.dict_store_commits
            and summary.dict_read_argument is None
            and not target.omega_open.is_empty()
            and (
                self.standalone is not None
                or target.v_exact.issubset(reads.get_slot_val(query.target_slot).v_exact)
            )
            and self.traffic.calls == capture.smt_calls
            and self._sources_current(cut)
        )

    def evaluate(
        self,
        query: routing.QuerySpec,
        cut: slicing.BackwardSlice,
        reads: _ProofReads,
        cold: partial[transfer_engine.SliceRefinementSummary],
    ) -> tuple[transfer_engine.SliceRefinementSummary, bool]:
        if self.issued is not None or self.pending_wide is not None:
            self.issued = None
            self.capture = None
            self.pending_wide = None
            self.wide_capture = None
            return cold(), False
        capture = self.capture
        if capture is not None and capture.cut.root_scope_id != query.scope_id:
            self.capture = capture = None
        sites = self.sites.get(query.scope_id)
        if (
            sites is None
            or (site := sites.get(query.stmt_id)) is None
            or not self._eligible(query, cut, site)
        ):
            return cold(), False
        graph = self.session.sym_index.get_cfg(query.scope_id)
        if len(cut.included_scopes) > 1 or self._fixed_proof_attribute():
            return self._evaluate_published(query, cut, graph, reads, sites, cold)
        return self._evaluate_narrow(query, cut, graph, reads, site, frozenset(sites), cold)

    def _fixed_proof_attribute(self) -> bool:
        return self.guided is not None and self.guided.fixed_proof_attribute

    def _evaluate_narrow(
        self,
        query: routing.QuerySpec,
        cut: slicing.BackwardSlice,
        graph: ControlFlowGraph,
        reads: _ProofReads,
        site: _ObservationQuery,
        sites: frozenset[StmtId],
        cold: partial[transfer_engine.SliceRefinementSummary],
    ) -> tuple[transfer_engine.SliceRefinementSummary, bool]:
        capture = self.capture
        if capture is not None and self._matches(capture, cut, graph):
            if self.guided is not None:
                return self._evaluate_guided(capture, query, cut, reads, cold)
            if (summary := self._project(capture, query, cut, reads)) is not None:
                return summary, True
        # Only the ordinary attribute worklist certifies alternate partition inputs.
        if not site.owner.can_capture:
            return cold(), False
        return self._capture(cut, graph, reads, sites, cold), False

    def _evaluate_published(
        self,
        query: routing.QuerySpec,
        cut: slicing.BackwardSlice,
        graph: ControlFlowGraph,
        reads: _ProofReads,
        sites: Mapping[StmtId, _ObservationQuery],
        cold: partial[transfer_engine.SliceRefinementSummary],
    ) -> tuple[transfer_engine.SliceRefinementSummary, bool]:
        capture = self.wide_capture
        if (
            capture is not None
            and self._matches(capture, cut, graph)
            and self._wide_donor_current(capture)
        ):
            return self._evaluate_guided(capture, query, cut, reads, cold)
        if self._fixed_proof_attribute():
            if not sites[query.stmt_id].owner.can_capture:
                return cold(), False
            candidates = frozenset(sites)
        else:
            candidates = frozenset(stmt for stmt, site in sites.items() if site.owner.wide_call)
        return self._capture(cut, graph, reads, candidates, cold, publication_query=query), False

    def _capture(
        self,
        cut: slicing.BackwardSlice,
        graph: ControlFlowGraph,
        reads: _ProofReads,
        sites: frozenset[StmtId],
        cold: partial[transfer_engine.SliceRefinementSummary],
        *,
        publication_query: routing.QuerySpec | None = None,
    ) -> transfer_engine.SliceRefinementSummary:
        fixed_proof = self._fixed_proof_attribute()
        observations = transfer_engine.AttributeObservations(
            sites,
            self._verify_provider,
            capture_guided_branches=self.guided is not None,
            allow_wide_call=publication_query is not None and not fixed_proof,
            allow_fixed_proof_attribute=fixed_proof,
            allow_fixed_proof_calls=fixed_proof,
            allow_fixed_proof_subscripts=fixed_proof,
        )
        calls = self.traffic.calls
        issued = self.issued = reads, reads
        try:
            summary = cold(attribute_observations=observations)
            retained = self.issued is issued
        finally:
            self.issued = None
        capture = None
        if self.traffic.calls == calls and self._current() and self._sources_current(cut):
            capture = _AttributeCapture(cut, graph, reads, observations, calls)
        if publication_query is None:
            self.capture = capture
        elif capture is not None and retained and observations._ready is not None:
            self.pending_wide = publication_query, capture
        return summary

    def _eligible(
        self,
        query: routing.QuerySpec,
        cut: slicing.BackwardSlice,
        site: _ObservationQuery,
    ) -> bool:
        return (
            site.query is query
            and not cut.is_truncated
            and cut.root_scope_id == query.scope_id
            and cut.root_query_stmt == query.stmt_id
            and self._supports_cut(cut, site)
            and self._current()
            and self._sources_current(cut)
        )

    def _supports_cut(self, cut: slicing.BackwardSlice, site: _ObservationQuery) -> bool:
        if cut.included_scopes == (site.query.scope_id,):
            return True
        return (
            site.owner.wide_call
            and self.guided is not None
            and not self.guided.fixed_proof_attribute
            and len(cut.included_scopes) > 1
        )

    def _matches(
        self, capture: _AttributeCapture, cut: slicing.BackwardSlice, graph: ControlFlowGraph
    ) -> bool:
        root = capture.cut.root_query_stmt
        return (
            cut.root_query_stmt != root
            and capture.graph is graph
            and self.traffic.calls == capture.smt_calls
            and replace(cut, root_query_stmt=root) == capture.cut
        )


@dataclass(slots=True)
class _RefinementPass:
    """The original and replay evaluators share one pending publication."""

    session: AnalysisSession
    opts: _Refinement
    snapshot: SourceSnapshot
    metrics: _Telemetry
    slicer: slicing.MethodSafeBackwardSlicer
    interpret: partial[transfer_engine.SliceRefinementSummary]
    verify_loop: interproc_slice_runner.LoopVerifier | None
    expected: object | None = None
    sources: slice_telemetry_collector.SliceSourceEvidence = field(
        default_factory=slice_telemetry_collector.SliceSourceEvidence
    )
    records: list[backfill.BackfillRecord] = field(default_factory=list)
    attributes: _AttributeWindow | None = None
    bridge: worklist.DeterministicProtocolBridge | None = None
    additions: backfill.AdditiveRound | None = None
    executed: int = 0
    visited_queries: int = 0
    slice_stmts: int = 0
    watchdog_hits: int = 0

    def _standalone_observation(
        self, view: protocols.PointsToGraphView
    ) -> _StandaloneObservation | None:
        opts, session = self.opts, self.session
        if (
            type(view) is not slicing.ASTDirectGraphView
            or opts.settings.enable_global_base
            or opts.settings.enable_smt
            or opts.settings.can_backfill
            or opts.replay is not None
            or opts.prune is not None
            or opts.chain is not None
            or view._symbols is not session.sym_index
            or view._intern is not session.intern
        ):
            return None
        owners = session.sym_index.statement_owner_snapshot()
        if owners is None:
            return None
        sources = slice_telemetry_collector.SliceSourceEvidence(set(self.snapshot.hashes))
        return _StandaloneObservation(view, owners, sources)

    def _prepare_attributes(
        self,
        queries: tuple[routing.QuerySpec, ...],
        view: protocols.PointsToGraphView,
        interpreter: transfer_engine.LocalAbstractInterpreter,
    ) -> None:
        session, opts, revision = self.session, self.opts, self.expected
        if (
            type(session.sym_index) is not ProjectSymbolIndex
            or self.metrics.sink is not _NOOP
            or opts.traffic is None
        ):
            return
        guided = _guided_observation(session, opts, self.metrics, self.verify_loop)
        if guided is None and _requires_guided_window(opts, self.verify_loop):
            return
        standalone = self._standalone_observation(view) if revision is None else None
        if standalone is None and not _current_global_observation(
            session, view, revision, opts.traffic
        ):
            return
        sites = _observation_queries(
            session, queries, revision, guided=guided is not None,
            wide_calls=opts.settings.can_backfill,
            attribute_donors_only=guided is not None and guided.fixed_proof_attribute,
        )
        if sites:
            self.attributes = _AttributeWindow(
                session, interpreter, self.snapshot, self.sources, self.metrics, revision,
                session.tamper_indexer.current_epoch(), opts.traffic, sites,
                standalone=standalone, guided=guided,
            )

    def _cut(self, anchor: _SliceAnchor, view: protocols.PointsToGraphView) -> slicing.BackwardSlice:
        max_f, max_s = self.opts.settings.slice_budget
        budget = (max_f, max_s) if max_s >= 100_000 else (min(15, max_f), min(2500, max_s))
        return self.slicer.extract_slice(*anchor, self.session.sym_index, view, self.session.intern, *budget)

    def _check_publication(self) -> None:
        if self.opts.replay is not None and _backfill_evidence_changed(self.session.pt_solver, self.expected, self.records):
            _abort_changed_graph(self.session, self.snapshot, self.records, self.sources)

    def _partition_is_current(self, revision: object | None, epoch: int) -> bool:
        session = self.session
        return (
            revision is not None and session.pt_solver.settled_publication() is revision
            and session.tamper_indexer.current_epoch() == epoch
            and self.sources.changed_sources(session.sym_index, self.snapshot) is None
        )

    def _replay(
        self, query: routing.QuerySpec, summary: transfer_engine.SliceRefinementSummary,
        reads: _ProofReads, trial: object | None, proof_epoch: int,
    ) -> bool:
        if (replay := self.opts.replay) is None or trial is None:
            return False
        anchor = (query.scope_id, query.stmt_id, query.target_slot)
        still_current = partial(self._partition_is_current, self.session.pt_solver.settled_publication(), proof_epoch)
        partition = None if summary.applied_partition is None else transfer_engine.PartitionReplay(summary.applied_partition, still_current)
        reads.frozen = True
        try:
            fresh = self._cut(anchor, reads)
            checked = self.interpret(fresh, anchor[2], pt_view=reads, branch_pruner=replay(), partition_replay=partition)
            if self.bridge is not None:
                checked, _ = self.bridge.augment_query_summary(query, checked, reads)
        except (_MissingReplayRead, transfer_engine.PartitionReplayUnavailable):
            return False
        self.sources.add_cut(fresh, self.session.sym_index, checked.source_inventory)
        return not checked.hit_state_watchdog and checked.target_slot_val == summary.target_slot_val and (partition is None or still_current())

    def _eval_slice(
        self, query: routing.QuerySpec, cut: slicing.BackwardSlice,
        reads: _ProofReads | None, checked_view: protocols.PointsToGraphView,
    ) -> tuple[slicing.BackwardSlice, transfer_engine.SliceRefinementSummary, tuple[ids.SlotId, _Val] | None]:
        opts = self.opts
        cold = partial(
            self.interpret, cut, query.target_slot, pt_view=checked_view, branch_pruner=opts.prune,
            check_chain=opts.chain, loop_summarizer=opts.settings.loop_summarizer,
            partition_advisor=opts.partition, check_loop_inv_fn=self.verify_loop, telemetry=self.metrics,
        )
        t0 = process_time_ns()
        summary, projected = (
            self.attributes.evaluate(query, cut, reads, cold)
            if self.attributes is not None and reads is not None else (cold(), False)
        )
        cap_ns = 5_000_000_000 if (opts.partition is not None or self.verify_loop is not None) else 1_500_000_000
        cut = replace(cut, is_truncated=True) if process_time_ns() - t0 > cap_ns else cut
        summary, upstream = self.bridge.augment_query_summary(query, summary, checked_view) if self.bridge is not None else (summary, None)
        cold_run = int(not projected)
        self.executed, self.slice_stmts = self.executed + cold_run, self.slice_stmts + cut.total_ir_stmts * cold_run
        self.watchdog_hits += int(not projected and summary.hit_state_watchdog)
        return cut, summary, upstream

    def _release(self) -> None:
        if self.additions is None or not self.additions.pending:
            return
        self._check_publication()
        if self.sources.changed_sources(self.session.sym_index, self.snapshot) is not None:
            _abort_changed_graph(self.session, self.snapshot, self.records, self.sources)
        solver = self.session.pt_solver
        self.additions.release(solver)
        self.expected = solver.settled_publication() if self.opts.replay is not None else None

    def _run_query(self, query: routing.QuerySpec, view: protocols.PointsToGraphView) -> tuple[transfer_engine.SliceRefinementSummary, bool]:
        try:
            return self._attempt(query, view)
        except backfill.SettlementRequired:
            # A narrowing candidate is recomputed in full against the new revision.
            self._release()
            return self._attempt(query, view)

    def _attempt(self, query: routing.QuerySpec, view: protocols.PointsToGraphView) -> tuple[transfer_engine.SliceRefinementSummary, bool]:
        self._check_publication()
        opts, session = self.opts, self.session
        reads = _ProofReads(view) if opts.replay is not None or self.attributes is not None else None
        checked_view = view if reads is None else reads
        proof_epoch = session.tamper_indexer.current_epoch()
        cut = self._cut((query.scope_id, query.stmt_id, query.target_slot), checked_view)
        if session.pt_solver._options.enforce_slice_bounds and cut.root_scope_id not in cut.included_scopes:
            # The slicer rejected the root itself. Do not interpret its entire CFG
            # anyway, publish a replacement or allow downstream cluster reuse.
            counts = (("scope", int(query.scope_id)), ("site", int(query.stmt_id)))
            self.metrics.record(tm.TelemetryEvent("Stage2_Local", "oversize_root", tm.TelemetryLevel.INFO, 0.0, counts))
            empty = transfer_engine.SliceRefinementSummary(_Val.bottom(), frozenset(), ImmutableMap.empty(), (), True, False)
            return empty, False
        cut, summary, upstream = self._eval_slice(query, cut, reads, checked_view)
        scopes = self.sources.add_cut(cut, session.sym_index, summary.source_inventory)
        self._check_publication()
        if not opts.settings.can_backfill or session.pt_solver._budget_exhausted:
            return summary, True
        if query.target_kind is routing.QueryTargetKind.CALL_CALLEE:
            if upstream is not None:
                uquery, ucut, usummary = backfill.make_additive_patch_query(query, upstream, session.intern)
                self._apply_query_refinement(uquery, ucut, usummary, scopes, None)
            return summary, True
        verify = None if reads is None else partial(self._replay, query, summary, reads, self.expected, proof_epoch)
        return summary, self._apply_query_refinement(query, cut, summary, scopes, verify)

    def _apply_query_refinement(
        self, query: routing.QuerySpec, cut: slicing.BackwardSlice,
        summary: transfer_engine.SliceRefinementSummary, scopes: tuple[ir.IRScopeUnit, ...],
        verify: Callable[[], bool] | None,
    ) -> bool:
        session = self.session
        args = session, query, cut, summary, scopes, self.snapshot, self.metrics, verify
        amendments, revision, accepted = (_backfill(*args) if self.additions is None
                                          else _backfill(*args, batch=self.additions))
        if self.additions is None and accepted and any(r.mode is backfill.BackfillMode.ADDITIVE_EXPAND for r in amendments):
            backfill.settle_additive_backfills(session.pt_solver)
            revision = session.pt_solver.settled_publication()
        self.expected = revision if self.opts.replay is not None else None
        if accepted:
            self.records.extend(amendments)
        elif self.records:
            _abort_changed_graph(session, self.snapshot, self.records, self.sources)
        if self.attributes is not None:
            self.attributes._publish_wide_donor(query, amendments, revision, accepted)
        return accepted

def _native_guided_pruner(
    pruner: _Prune | None, session: AnalysisSession, metrics: _Telemetry, traffic: _SmtTraffic
) -> TypeGuard[multi_hop_encoder._TimedPruner]:
    if type(pruner) is not multi_hop_encoder._TimedPruner:
        return False
    encoder = pruner.encoder
    return (
        type(encoder) is multi_hop_encoder.MultiHopFeasibilityEncoder
        and encoder._solver is traffic
        and encoder._intern is session.intern
        and pruner.frame is None
        and pruner.metrics is metrics
        and metrics.sink is _NOOP
        and type(metrics.output) is tm.InMemoryTelemetryRecorder
        and _native_branch_methods(pruner)
    )

def _requires_guided_window(opts: _Refinement, verify_loop: object | None) -> bool:
    ai = opts.settings.ai_opts
    return opts.partition is not None or verify_loop is not None or (ai is not None and ai.trace_partition_mode is options.TracePartitionMode.UNIFORM_FULL)

def _guided_observation(session: AnalysisSession, opts: _Refinement, metrics: _Telemetry, verify_loop: interproc_slice_runner.LoopVerifier | None = None) -> _GuidedObservation | None:
    settings, traffic, pruner = opts.settings.ai_opts, opts.traffic, opts.prune
    if settings is None:
        return None
    mode = settings.trace_partition_mode
    guided = (mode is options.TracePartitionMode.GALOIS_STRAT_GUIDED and opts.partition is not None) or mode is options.TracePartitionMode.UNIFORM_FULL
    fixed = mode is not options.TracePartitionMode.GALOIS_STRAT_GUIDED and _fixed_proof_enabled(opts, verify_loop)
    if (
        not (guided or fixed)
        or traffic is None
        or traffic.backend is None
        or not _native_guided_pruner(pruner, session, metrics, traffic)
    ):
        return None
    return _GuidedObservation(pruner, traffic.backend, fixed_proof_attribute=fixed)

def _fixed_proof_enabled(opts: _Refinement, verify_loop: interproc_slice_runner.LoopVerifier | None) -> bool:
    return opts.partition is None and opts.settings.can_backfill and opts.replay is not None and opts.settings.loop_summarizer is not None and verify_loop is not None

def _current_global_observation(session: AnalysisSession, view: protocols.PointsToGraphView, revision: object | None, traffic: _SmtTraffic) -> bool:
    return revision is not None and type(view) is incremental_solver.IncrementalPointsToSolver and view is session.pt_solver and traffic.backend is not None


_AiOpts = options.AbstractInterpOptions | None

def _init_refinement_pass(
    session: AnalysisSession, opts: _Refinement, snap: SourceSnapshot, m: _Telemetry, ai: _AiOpts
) -> tuple[_RefinementPass, transfer_engine.LocalAbstractInterpreter, InductiveProofGate]:
    symbols = session.sym_index
    slicer = slicing.MethodSafeBackwardSlicer(symbols, symbols.statement_owner_snapshot)
    interpreter = transfer_engine.LocalAbstractInterpreter()
    gate = InductiveProofGate(m)
    step, verifier = (
        make_loop_step_replayer(transfer_engine.replay_local_stmt, ai),
        gate.measure_verifier(gate.verify_proposal),
    )
    build_cb = interproc_slice_runner.build_trusted_loop_verify_callback
    pos = (symbols, session.intern, session.norm, verifier)
    verify_loop = (
        None if opts.settings.loop_summarizer is None else build_cb(*pos, step_statement=step)
    )
    interpret = partial(
        interpreter.interpret_slice, sym_index=symbols, intern=session.intern, norm=session.norm,
        max_states=opts.settings.max_local_states, options=ai, module_trees=session.module_trees,
        collect_partition_telemetry=m.slice_collector,
    )
    work = _RefinementPass(session, opts, snap, m, slicer, interpret, verify_loop)
    work.expected = session.pt_solver.settled_publication() if opts.replay is not None else None
    if opts.settings.can_backfill and session.pt_solver._options.batch_additive_backfills:
        work.additions = backfill.AdditiveRound()
    return work, interpreter, gate

def _record_query_result(
    query: routing.QuerySpec, val: _Val, values: list[tuple[StmtId, _Val]], callees: list[tuple[StmtId, _Val]],
    *, watchdog: bool = False,
) -> None:
    if watchdog and val.is_closed_exact():
        return
    (callees if query.target_kind is routing.QueryTargetKind.CALL_CALLEE else values).append((query.stmt_id, val))

def _check_refine_deadline(deadline_ns: int, strict: bool) -> bool:
    if process_time_ns() < deadline_ns:
        return False
    if strict:
        raise TimeoutError("Stage-2 local refinement CPU deadline exceeded")
    return True

def _run_cluster(
    work: _RefinementPass, task: worklist.ProducerClusterTask, view: protocols.PointsToGraphView,
    deadline_ns: int, values: list[tuple[StmtId, _Val]], callees: list[tuple[StmtId, _Val]], strict: bool = False,
) -> int:
    rep = task.representative_query
    rep_summary, accepted = work._run_query(rep, view)
    work.visited_queries += 1
    loops, rep_wd = rep_summary.verified_loop_proposals, rep_summary.hit_state_watchdog
    if accepted:
        _record_query_result(rep, rep_summary.target_slot_val, values, callees, watchdog=rep_wd)
    intern = work.session.intern
    for consumer in task.dependent_consumers:
        if accepted and worklist.can_reuse_cluster_summary(task, rep_summary, consumer, view, intern):
            _record_query_result(consumer, rep_summary.target_slot_val, values, callees, watchdog=rep_wd)
        elif len((cur := view.get_slot_val(consumer.target_slot)).v_exact) == 1 and cur.is_closed_exact():
            _record_query_result(consumer, cur, values, callees)
        elif _check_refine_deadline(deadline_ns, strict):
            break
        else:
            csum, cacc = work._run_query(consumer, view)
            loops += csum.verified_loop_proposals
            if cacc:
                _record_query_result(consumer, csum.target_slot_val, values, callees, watchdog=csum.hit_state_watchdog)
        work.visited_queries += 1
    return loops

def _maybe_collect_closed_entry(
    session: AnalysisSession, view: protocols.PointsToGraphView, opts: _Refinement, work: _RefinementPass,
    ai_opts: _AiOpts, values: list[tuple[StmtId, _Val]], callees: list[tuple[StmtId, _Val]],
) -> tuple[int, list[tuple[StmtId, _Val]]]:
    ov: list[tuple[StmtId, _Val]] = []
    if not (opts.settings.can_backfill and opts.settings.enable_global_base):
        return 0, ov
    base = (session.sym_index, view, session.intern, session.norm, session.tamper_indexer, ai_opts)
    cnt = collect_closed_entry_refinements(*base, opts.settings.loop_summarizer, work.verify_loop, opts.partition, session.residual_ports, values, ov)
    callees.extend(ov)
    return cnt, ov

def _merge_overlay_pub(pub: CallConsumerPublication, ov: list[tuple[StmtId, _Val]]) -> CallConsumerPublication:
    if not ov:
        return pub
    kept = [(s, v) for s, v in ov if not ((p := pub.targets.get(s)) is not None and p.is_closed_exact() and p.v_exact and len(p.v_exact) < len(v.v_exact))]
    return CallConsumerPublication(immutable_map_from_pairs((*pub.targets.items(), *kept)), pub.overlays)

def _refine(
    session: AnalysisSession, view: protocols.PointsToGraphView, opts: _Refinement,
    snapshot: SourceSnapshot, metrics: _Telemetry, ai_opts: _AiOpts,
    refinement_cpu_ms: int | None = None,
) -> _RefineResult:
    started, verified_loops, exhaustive = perf_counter_ns(), 0, opts.settings.slice_budget[1] >= 100_000
    work, interpreter, gate = _init_refinement_pass(session, opts, snapshot, metrics, ai_opts)
    queries = backfill.prioritize_sealable_queries(_refinable_symbols(session), view, session.intern, opts.settings.max_refinement_queries, routing.collect_session_queries)
    if queries and opts.settings.enable_global_base:
        work.bridge = worklist.DeterministicProtocolBridge(session.sym_index, view, session.intern, session.norm)
    tasks = worklist.order_clusters_for_execution(worklist.cluster_queries_by_root_producer(queries, work.slicer, view, session.intern))
    ordered = tuple(q for t in tasks for q in (t.representative_query, *t.dependent_consumers))
    work._prepare_attributes(ordered, view, interpreter)
    budget_ms = _cpu_budget(refinement_cpu_ms, exhaustive)
    cpu_start = process_time_ns()
    values, callees, deadline = list[tuple[StmtId, _Val]](), list[tuple[StmtId, _Val]](), cpu_start + budget_ms * 1_000_000
    for task in tasks:
        if _check_refine_deadline(deadline, exhaustive):
            break
        verified_loops += _run_cluster(work, task, view, deadline, values, callees, exhaustive)
    work._release()
    if work.additions is not None:
        counts = (("rounds", work.additions.rounds), ("facts", work.additions.expansions))
        metrics.record(tm.TelemetryEvent("Stage4_Backfill", "additive_rounds", tm.TelemetryLevel.INFO, 0.0, counts))
    _budget_event(refinement_cpu_ms, metrics, ordered, work.visited_queries, cpu_start)
    ov_cnt, ov_callees = _maybe_collect_closed_entry(session, view, opts, work, ai_opts, values, callees)
    verified_loops += ov_cnt
    if work.attributes is not None:
        work.attributes.capture = None
    if work.slice_stmts or work.watchdog_hits:
        fp = (("slice_stmts_total", work.slice_stmts), ("watchdog_state_merges", work.watchdog_hits))
        metrics.record(tm.TelemetryEvent("Frontend", "slice_footprint", tm.TelemetryLevel.INFO, 0.0, fp))
    stats = (("local_slices_executed", work.executed), ("inductive_gate_accepted", verified_loops))
    tm.emit_metric_safe(metrics, "Stage2_Local", "refine_queries", started + gate.elapsed_ns, stats)
    refined_values = immutable_map_from_pairs(values)
    analysis = (session.sym_index, view, session.intern, session.tamper_indexer, metrics)
    pub0 = backfill.publish_call_consumer_views(callees, ordered, *analysis, allocations=refined_values)
    publication = _merge_overlay_pub(pub0, ov_callees)
    owned = _owned_backfills(session.pt_solver, work.records, session.owned_redirects)
    _revoke_changed_sources(session, snapshot, owned, work.sources if ordered else None)
    work._check_publication()
    return refined_values, tuple(work.records), publication

def _contracts(session: AnalysisSession) -> AdmittedContracts | None:
    solver = session.pt_solver
    snapshot, trees = session.contract_snapshot, session.module_trees
    if solver._plan is None or snapshot is None or trees is None:
        return None
    if solver._plan.independent_stages and not solver._stage_one:
        return None
    if solver.settled_publication() is None or len(snapshot.paths) != len(snapshot.hashes):
        solver.contracts.count("incomplete_snapshot")
        return None
    try:
        checker = AdmittedContracts(solver, trees, snapshot.hashes, session.residual_ports)
    except (ValueError, RecursionError):
        solver.contracts.count("unavailable_frame")
        return None
    checker.propagate()
    return checker


def _contract_records(session: AnalysisSession, records, snapshot) -> tuple[backfill.BackfillRecord, ...]:
    if not session.pt_solver.contracts.owned:
        return records
    result = []
    for cert in session.pt_solver.contracts.owned.values():
        mode = (backfill.BackfillMode.CERTIFIED_ANCHOR_REDIRECT if cert.write.narrow else
                backfill.BackfillMode.ADDITIVE_EXPAND)
        result.append(backfill.BackfillRecord(
            cert.ident, mode, cert.write.slot, cert.removed, cert.fingerprint,
            frozenset(dict(cert.fingerprint.ast_hashes)),
        ))
    merged = (*result, *records)
    _revoke_changed_sources(session, snapshot, merged)
    return merged


def _global(
    session: AnalysisSession,
    config: SessionConfiguration,
    metrics: _Telemetry,
    residuals: tuple[FrontendSyntaxResidual, ...],
) -> protocols.PointsToGraphView:
    if not config.enable_global_base:
        return slicing.ASTDirectGraphView(session.sym_index, session.intern)
    started = perf_counter_ns()
    symbols, trees, intern = session.sym_index, session.module_trees, session.intern
    solver: incremental_solver.IncrementalPointsToSolver = session.pt_solver
    units = tuple(map(symbols.get_scope_unit, symbols.scope_ids_in_project()))
    build = ConservativeConstraintBuilder().build_project_constraints
    pointer_opts: options.PointerAnalysisOptions = config.pointer_opts
    roots = discover_entry_roots(pointer_opts, symbols, intern)
    root_count = len(roots)
    if pointer_opts.entry_point_discovery is options.EntryPointDiscoveryMode.MODULE_TOP_ONLY:
        roots = tuple(root for root in roots if root.open_caller)
    pos = (units, symbols, intern, session.norm)
    constraints = build(*pos, entry_roots=roots, module_trees=trees, pointer_opts=pointer_opts)
    solver.load_constraints(constraints)
    if residuals:
        _inject_residual_ports(session, units)
    steps = solver.solve_to_fixpoint()
    settled = int(solver.settled_publication() is not None)
    stats = (("steps", steps), ("synthesized_entry_roots", root_count), ("settled", settled))
    tm.emit_metric_safe(metrics, "Stage1_Global", "solve", started, stats)
    checker = _contracts(session)
    was_exhausted = solver._budget_exhausted
    if config.seed_injector is not None and _seed(session, config.seed_injector, metrics):
        started = perf_counter_ns()
        steps = (
            solver.propagate_incremental_delta() if was_exhausted else solver.solve_to_fixpoint()
        )
        replay = (("steps", steps), ("settled", int(solver.settled_publication() is not None)))
        tm.emit_metric_safe(metrics, "Stage1_Global", "seed_replay", started, replay)
    if checker is not None:
        checker.propagate()
        for redirect in solver.active_anchor_redirects():
            if redirect.cert_id in solver.contracts.owned:
                session.owned_redirects[redirect.cert_id] = redirect
        counts = tuple(sorted(solver.contracts.counters.items()))
        tm.emit_metric_safe(metrics, "Stage1_Global", "verified_writeback", perf_counter_ns(), counts)
    activation = solver.global_activation_counts()
    tm.emit_metric_safe(metrics, "Stage1_Global", "activation", perf_counter_ns(), activation)
    return solver


class DemandDrivenOrchestrator:
    """Assemble trusted stages and receive optional agents through protocols."""

    def run_project(
        self,
        project_root: str,
        enable_global_base: bool = True,
        enable_local_refine: bool = True,
        enable_smt: bool = True,
        prefer_z3: bool = False,
        enable_backfill: bool = True,
        max_slice_funcs: int = 25,
        max_slice_stmts: int = 4000,
        max_local_states: int = 256,
        smt_branch_timeout_ms: int = 50,
        smt_chain_timeout_ms: int = 150,
        max_refinement_queries: int = 500,
        seed_injector: protocols.GatedSeedInjector | None = None,
        loop_summarizer: protocols.GatedLoopSummarizer | None = None,
        partition_advisor: protocols.GatedPartitionAdvisor | None = None,
        telemetry: tm.TelemetrySink = _NOOP,
        *,
        pointer_opts: options.PointerAnalysisOptions = _DEFAULT_POINTER_OPTIONS,
        ai_opts: options.AbstractInterpOptions | None = None,
        refinement_cpu_ms: int | None = None,
    ) -> SessionOutput:
        """Analyze the project with the selected independent stage switches."""
        stages = (enable_global_base, enable_local_refine, enable_smt, prefer_z3, enable_backfill)
        limits = (max_slice_funcs, max_slice_stmts, max_local_states)
        timeouts = (smt_branch_timeout_ms, smt_chain_timeout_ms, max_refinement_queries)
        agents = (seed_injector, loop_summarizer, partition_advisor)
        config = SessionConfiguration(*stages, *limits, *timeouts, *agents, pointer_opts, ai_opts)
        return run_demand_driven_session(project_root, telemetry, config=config, refinement_cpu_ms=refinement_cpu_ms)

def _has_refinable_modules(session: AnalysisSession) -> bool:
    affected = session.residual_ports
    return not affected or len(affected) < len(session.sym_index.all_module_qualnames())


def run_demand_driven_session(
    project_root: str,
    telemetry: tm.TelemetrySink = _NOOP,
    *,
    config: SessionConfiguration = protocols.DEFAULT_SESSION_CONFIGURATION,
    refinement_cpu_ms: int | None = None,
) -> SessionOutput:
    """Run the configured pipeline, defaulting to deterministic full analysis."""
    _validate_local_budget(refinement_cpu_ms)
    config.validate_collaborators()
    recorder = tm.InMemoryTelemetryRecorder()
    metrics = _Telemetry(recorder, telemetry)
    root = str(Path(project_root).resolve())
    session, bundle, snapshot, residuals = _frontend(
        root, metrics, config.pointer_opts, config.ai_opts
    )
    session.contract_snapshot = snapshot
    view = _global(session, config, metrics, residuals)
    seeded = config.enable_global_base and config.seed_injector is not None
    if seeded:
        _check_compiled_cfgs(session.sym_index, session._compiled_cfgs)
    solver = session.pt_solver
    revision, epoch = solver.settled_publication(), session.tamper_indexer.current_epoch()
    if config.enable_local_refine and _has_refinable_modules(session):
        ai_opts: options.AbstractInterpOptions = config.ai_opts or options.AbstractInterpOptions()
        timeouts = config.smt_timeouts(ai_opts.interprocedural_slice_mode)
        traffic = _SmtTraffic() if metrics.sink is _NOOP else None
        pos = (session, metrics, config.prefer_z3, timeouts)
        cbs = _smt_callbacks(*pos, record_branch_proofs=config.can_backfill, traffic=traffic)
        part = config.partition_for(ai_opts.trace_partition_mode)
        refine = _Refinement(config, *cbs, part, traffic)
        refined = _refine(session, view, refine, snapshot, metrics, ai_opts, refinement_cpu_ms)
        if seeded:
            _check_compiled_cfgs(session.sym_index, session._compiled_cfgs)
        if (refine.replay is not None or refined[1]) and revision is not None:
            # The transactional refine path checks its own successive publications.
            revision, epoch = solver.settled_publication(), session.tamper_indexer.current_epoch()
    else:
        _revoke_changed_sources(session, snapshot)
        refined = ImmutableMap.empty(), (), CallConsumerPublication()
    ident = (root, session.intern, session.norm, session.sym_index, session.tamper_indexer)
    values, records, calls = refined
    records = _contract_records(session, records, snapshot)
    if solver._plan and solver._plan.positive_events:
        from pythonstan.tcb_core.gates.witness_publication_v31 import supplement
        supplement(session)
    ev, pub = (
        (bundle, values, records, recorder.events(), residuals),
        (recorder.build_activation_counters(), calls.targets, calls.overlays),
    )
    redirects, cfgs = session.owned_redirects.copy(), session._compiled_cfgs if seeded else None
    live = _Publication(solver, revision, epoch, snapshot, list(records), redirects, cfgs)
    live.checked_backfills()
    return SessionOutput(*ident, solver, *ev, *pub, _publication=live)


def _validate_local_budget(value: int | None) -> None:
    if value is not None and (type(value) is not int or value < 1):
        raise ValueError("refinement_cpu_ms must be a positive integer")


def _budget_event(budget_ms: int | None, metrics: _Telemetry, ordered: tuple[routing.QuerySpec, ...], visited: int, cpu_start: int) -> None:
    if budget_ms is not None:
        deferred = ordered[visited:]
        counts = (
            ("cpu_limit_ms", budget_ms), ("cpu_used_ms", (process_time_ns()-cpu_start)//1_000_000),
            ("scheduled", len(ordered)), ("visited", visited), ("deferred", len(deferred)),
            *(("deferred_stmt", int(q.stmt_id)) for q in deferred if q.stmt_id >= 0),
        )
        metrics.record(tm.TelemetryEvent("Stage2_Local", "refinement_budget", tm.TelemetryLevel.INFO, 0.0, counts))

def _cpu_budget(explicit: int | None, exhaustive: bool) -> int:
    return explicit or (300_000 if exhaustive else 60_000)
