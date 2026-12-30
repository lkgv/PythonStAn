"""Measure selected IR and collect covered local disproofs of tampering."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cache
from hashlib import sha256
from pathlib import Path

from pythonstan.graph import cfg_model
from pythonstan.graph.cfg_model import BlockId, ControlFlowGraph, EdgeChannel, ScopeId, StmtId
from pythonstan.graph.dominator import (
    DominatorTree,
    compute_must_intervene_blocks,
    strictly_dominates,
)
from pythonstan.tcb_core import errors, ir_nodes as ir
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine.backward_slicer import BackwardSlice
from pythonstan.tcb_core.protocols import (
    PointsToGraphView,
    SliceTelemetryDTO,
    SymbolIndexView,
    TamperIndexView,
)
from pythonstan.tcb_core.smt_seal.module_sealer import (
    ModuleSealCertificate,
    SealStatus,
    StratifiedModuleSealer,
)
from pythonstan.utils.immutable_map import ImmutableMap

_Access = ir.IRLoadAttr | ir.IRStoreAttr | ir.IRLoadSubscr | ir.IRStoreSubscr
_ORDINARY = frozenset({EdgeChannel.NORMAL, EdgeChannel.LOOP_BACK})
_LOOP_DEPTH_GRAPH_LIMIT = 128


def _loop_body(
    graph: ControlFlowGraph, dom: DominatorTree, header: BlockId, tails: set[BlockId]
) -> frozenset[BlockId]:
    members = {header}
    pending = list(tails)
    while pending:
        block = pending.pop()
        if block in members:
            continue
        members.add(block)
        pending.extend(edge.src for edge in graph.preds(block) if dom.dominates(header, edge.src))
    return frozenset(members)


def _natural_loop_depth(graph: ControlFlowGraph) -> int:
    dom = DominatorTree.build(graph)
    headers: dict[BlockId, set[BlockId]] = {}
    for block in graph.blocks:
        for edge in graph.succs(block.block_id):
            if edge.channel in _ORDINARY and dom.dominates(edge.dst, edge.src):
                headers.setdefault(edge.dst, set()).add(edge.src)
    bodies = (_loop_body(graph, dom, head, tails) for head, tails in headers.items())
    levels: list[tuple[frozenset[BlockId], int]] = []
    for body in sorted(bodies, key=len):
        depth = 1 + max((depth for inner, depth in levels if inner < body), default=0)
        levels.append((body, depth))
    return max((depth for _, depth in levels), default=0)


def _immutable_loop_graph(graph: ControlFlowGraph) -> bool:
    return (
        type(graph.entry_block) is int
        and type(graph.blocks) is tuple
        and all(type(b) is cfg_model.BasicBlock and type(b.block_id) is int for b in graph.blocks)
        and all(_immutable_adjacency(edges) for edges in (graph.in_edges, graph.out_edges))
    )


def _immutable_adjacency(edges: ImmutableMap[BlockId, tuple[cfg_model.CFGEdge, ...]]) -> bool:
    return type(edges) is ImmutableMap and all(
        type(block) is int
        and type(items) is tuple
        and all(
            type(edge) is cfg_model.CFGEdge
            and type(edge.src) is type(edge.dst) is int
            and type(edge.channel) is EdgeChannel
            for edge in items
        )
        for block, items in edges.items()
    )


@dataclass(slots=True)
class SliceTelemetryCollector:
    """Collect live slice metrics while sharing immutable CFG topology within one analysis."""

    _loop_depths: dict[ScopeId, tuple[ControlFlowGraph, int]] = field(
        default_factory=dict, init=False
    )

    def __call__(
        self,
        cut: BackwardSlice,
        symbols: SymbolIndexView,
        view: PointsToGraphView,
        max_states: int,
        *,
        intern: ids.SessionInternTable | None = None,
        current_state_count: int = 0,
    ) -> SliceTelemetryDTO:
        """Recalculate query, point-to and lexical facts for each requested cut."""
        return collect_slice_telemetry(
            cut,
            symbols,
            view,
            max_states,
            intern=intern,
            current_state_count=current_state_count,
            _loop_depth=self._depth,
        )

    def _depth(self, graph: ControlFlowGraph) -> int:
        if type(graph) is not ControlFlowGraph or type(graph.scope_id) is not int:
            return _natural_loop_depth(graph)
        key = graph.scope_id
        cached = self._loop_depths.get(key)
        if cached is not None and cached[0] is graph:
            return cached[1]
        depth = _natural_loop_depth(graph)
        if len(self._loop_depths) < _LOOP_DEPTH_GRAPH_LIMIT and _immutable_loop_graph(graph):
            self._loop_depths[key] = (graph, depth)
        return depth


def _scope_depths(scope: ir.IRScopeUnit, symbols: SymbolIndexView) -> tuple[int, int]:
    nested = closures = 0
    visited: set[ScopeId] = set()
    while (parent := scope.parent_scope_id) is not None:
        if parent in visited:
            raise ValueError("cyclic lexical scope parents")
        visited.add(parent)
        scope = symbols.get_scope_unit(parent)
        nested += scope.kind is not ir.ScopeKind.MODULE
        closures += scope.kind is ir.ScopeKind.FUNCTION
    return nested, closures


def _closed_strings(
    value: ProductLatticeVal, intern: ids.SessionInternTable
) -> frozenset[str] | None:
    if not value.v_exact or not value.is_closed_exact():
        return None
    strings: set[str] = set()
    for atom in value.v_exact:
        desc = intern.get_atom(ids.AtomId(atom))
        if desc.kind is not ids.AtomKind.CONST_STR or not isinstance(desc.const_val, str):
            return None
        strings.add(desc.const_val)
    return frozenset(strings)


def _points_to_features(
    scopes: tuple[ir.IRScopeUnit, ...], pt_view: PointsToGraphView, intern: ids.SessionInternTable
) -> tuple[int, float]:
    width = string_uses = argument_uses = 0

    @cache
    def lookup(scope_id: ScopeId, name: str) -> ProductLatticeVal:
        slot = intern.intern_slot(ids.make_var_slot_desc(scope_id, name))
        return pt_view.get_slot_val(slot)

    for scope in scopes:
        for stmt in scope.stmts:
            if isinstance(stmt, _Access):
                width = max(width, len(lookup(scope.scope_id, stmt.base_var).all_known_atoms()))
            if isinstance(stmt, ir.IRCallStmt):
                arguments = (*stmt.pos_args, *((name, key is None) for key, name in stmt.kw_args))
                argument_uses += len(arguments)
                string_uses += sum(
                    not unpacked
                    and _closed_strings(lookup(scope.scope_id, name), intern) is not None
                    for name, unpacked in arguments
                )
    return width, string_uses / max(1, argument_uses)


def _slice_depths(
    scopes: tuple[ir.IRScopeUnit, ...],
    symbols: SymbolIndexView,
    loop_depth: Callable[[ControlFlowGraph], int],
) -> tuple[int, int, int]:
    loops = lexical = closures = 0
    for scope in scopes:
        scope_depth, closure_depth = _scope_depths(scope, symbols)
        loops = max(loops, loop_depth(symbols.get_cfg(scope.scope_id)))
        lexical = max(lexical, scope_depth)
        closures = max(closures, closure_depth)
    return loops, lexical, closures


def collect_slice_telemetry(
    cut: BackwardSlice,
    sym_index: SymbolIndexView,
    pt_view: PointsToGraphView,
    max_states: int,
    *,
    intern: ids.SessionInternTable | None = None,
    current_state_count: int = 0,
    _loop_depth: Callable[[ControlFlowGraph], int] | None = None,
) -> SliceTelemetryDTO:
    """Measure a cut. State count defaults to zero before materializing local states."""
    if max_states <= 0 or current_state_count < 0:
        raise ValueError("slice telemetry requires a positive budget and nonnegative count")
    root = sym_index.get_scope_unit(cut.root_scope_id)
    scopes = tuple(sym_index.get_scope_unit(sid) for sid in dict.fromkeys(cut.included_scopes))
    stmts = tuple(stmt for scope in scopes for stmt in scope.stmts)
    branches = sum(isinstance(stmt, ir.IRJumpCond) for stmt in stmts)
    accesses = sum(isinstance(stmt, _Access) for stmt in stmts)
    depth = _natural_loop_depth if _loop_depth is None else _loop_depth
    loops, lexical, closures = _slice_depths(scopes, sym_index, depth)
    width, str_ratio = (0, 0.0) if intern is None else _points_to_features(scopes, pt_view, intern)
    snippet = (
        f"{root.qualname} branches={branches} natural_loop_depth={loops} "
        f"lexical_scope_depth={lexical} closure_depth={closures} "
        f"attr_dict_operations={accesses} points_to={'available' if intern else 'unavailable'}"
    )
    return SliceTelemetryDTO(
        root.qualname,
        snippet,
        width,
        str_ratio,
        accesses / max(1, len(stmts)),
        current_state_count,
        max_states,
    )


@dataclass(frozen=True, slots=True)
class LocalTamperCoverage:
    """Trusted all-entry coverage and optional ordinary builtin setattr name facts.

    Each unreachable block needs a proof covering all entries and resumes.
    Name facts must cover all executions of the site and exclude user write hooks.
    """

    all_entries_covered: bool
    reached_blocks: frozenset[BlockId]
    unreachable_blocks: frozenset[BlockId] = frozenset()
    ordinary_setattr_names: tuple[tuple[StmtId, ProductLatticeVal], ...] = ()


def _dominated_by_dead_block(
    graph: ControlFlowGraph, dom: DominatorTree, block: BlockId, dead: frozenset[BlockId]
) -> bool:
    if not dead or any(
        edge.channel is EdgeChannel.YIELD_SUSPEND
        for node in graph.blocks
        for edge in graph.succs(node.block_id)
    ):
        return False
    must = compute_must_intervene_blocks(graph, graph.entry_block, block, tuple(dead))
    return any(strictly_dominates(dom, before, block) for before in must)


def _disjoint_name(
    stmt: ir.IRStmt,
    value: ProductLatticeVal | None,
    queried: frozenset[str],
    intern: ids.SessionInternTable | None,
) -> bool:
    if not isinstance(stmt, ir.IRCallStmt) or value is None or not queried or intern is None:
        return False
    names = _closed_strings(value, intern)
    return bool(names and names.isdisjoint(queried))


def _scope_disproofs(
    scope: ir.IRScopeUnit,
    graph: ControlFlowGraph,
    candidates: frozenset[StmtId],
    proof: LocalTamperCoverage,
    queried: frozenset[str],
    intern: ids.SessionInternTable | None,
) -> set[StmtId]:
    owners = {stmt: block.block_id for block in graph.blocks for stmt in block.stmts}
    dom = DominatorTree.build(graph)
    names = dict(proof.ordinary_setattr_names)
    if len(names) != len(proof.ordinary_setattr_names):
        return set()
    disproved: set[StmtId] = set()
    for stmt in scope.stmts:
        if (block := owners.get(stmt.stmt_id)) is None or stmt.stmt_id not in candidates:
            continue
        if block in proof.reached_blocks:
            rejected = _disjoint_name(stmt, names.get(stmt.stmt_id), queried, intern)
        else:
            rejected = block in proof.unreachable_blocks or _dominated_by_dead_block(
                graph, dom, block, proof.unreachable_blocks
            )
        if rejected:
            disproved.add(stmt.stmt_id)
    return disproved


def compute_locally_disproved_tamper_sites(
    cut: BackwardSlice,
    sym_index: SymbolIndexView,
    module_qualname: str,
    candidate_sites: frozenset[StmtId],
    coverage: Mapping[ScopeId, LocalTamperCoverage],
    queried_attributes: frozenset[str] = frozenset(),
    *,
    intern: ids.SessionInternTable | None = None,
) -> frozenset[StmtId]:
    """Prove dead sites or disjoint writes for this exact set of queried attributes."""
    if cut.is_truncated or not candidate_sites:
        return frozenset()
    disproved: set[StmtId] = set()
    for sid in cut.included_scopes:
        proof = coverage.get(sid)
        scope = sym_index.get_scope_unit(sid)
        if proof is None or scope.module_qualname != module_qualname:
            continue
        graph = sym_index.get_cfg(sid)
        if not (
            proof.all_entries_covered
            and graph.entry_block in proof.reached_blocks
            and proof.reached_blocks.isdisjoint(proof.unreachable_blocks)
            and (proof.reached_blocks | proof.unreachable_blocks).issubset(graph.block_index.keys())
        ):
            continue
        disproved.update(
            _scope_disproofs(scope, graph, candidate_sites, proof, queried_attributes, intern)
        )
    return frozenset(disproved)


def collect_slice_module_seals(
    cut: BackwardSlice,
    scopes: tuple[ir.IRScopeUnit, ...],
    symbols: SymbolIndexView,
    tamper: TamperIndexView,
) -> tuple[tuple[ModuleSealCertificate, ...], frozenset[str]]:
    """Bind the sealer to module-local coverage from this exact cut."""
    included = frozenset(stmt.stmt_id for scope in scopes for stmt in scope.stmts)
    root = symbols.get_scope_unit(cut.root_scope_id)
    sealer = StratifiedModuleSealer()
    certificates = []
    for name in sorted({scope.module_qualname for scope in scopes}):
        sites = frozenset(tamper.get_dyn_attr_write_sites(name))
        coverage = {}
        # Module initialization has no callable parent; it cannot lift a producer proof.
        if sites and root.kind is ir.ScopeKind.MODULE:
            graph = symbols.get_cfg(cut.root_scope_id)
            reached = frozenset(graph.reverse_postorder())
            coverage[graph.scope_id] = LocalTamperCoverage(
                True, reached, frozenset(graph.block_index.keys()) - reached
            )
        disproved = compute_locally_disproved_tamper_sites(cut, symbols, name, sites, coverage)
        certificates.append(sealer.evaluate_module(name, tamper, included, disproved))
    sealed = frozenset(c.module_qualname for c in certificates if c.status is SealStatus.SEALED)
    return tuple(certificates), sealed


def _source_digest(source: str, visible: bool) -> str | None:
    path = Path(source)
    try:
        return None if not visible or path.is_symlink() else sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


@dataclass(frozen=True, slots=True)
class SliceSourceChanges:
    """Changed byte identities and the relevant compiled source location."""

    hashes: Mapping[str, str | None]
    location: str
    detail: str


@dataclass(slots=True)
class SourceSnapshot:
    """Capture discovered paths and the byte identities actually compiled."""

    hashes: dict[str, str] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)
    discover: Callable[[], tuple[str, ...]] = tuple
    paths: tuple[str, ...] = field(init=False)
    load: Callable[[str, str], object] | None = None

    def __post_init__(self) -> None:
        self.paths = self.discover()

    def record(self, module: str, path: str, digest: str) -> None:
        """Capture the digest from the bytes actually passed to the compiler."""
        self.hashes[module] = self.files[path] = digest

    def newly_admitted(self, current: frozenset[str]) -> str:
        """Find a new path or an isolated file no longer proven to be isolated."""
        added = min(current.difference(self.paths), default="")
        if added or self.load is None:
            return added
        for path in sorted(current.difference(self.files)):
            with suppress(errors.FrontendSyntaxIsolationError):
                with suppress(OSError):
                    self.load(path, "")  # Lexical admission does not assign module identities.
                return path
        return ""


@dataclass(slots=True)
class SliceSourceEvidence:
    """Accumulate source dependencies of published slice observations."""

    _dependencies: set[str] = field(default_factory=set)

    def add_cut(
        self, cut: BackwardSlice, symbols: SymbolIndexView, extra: frozenset[str]
    ) -> tuple[ir.IRScopeUnit, ...]:
        """Record the cut's source modules and its explicit sibling dependencies."""
        scopes = tuple(map(symbols.get_scope_unit, cut.included_scopes))
        self._dependencies.update(extra, (scope.module_qualname for scope in scopes))
        return scopes

    def changed_sources(
        self, symbols: SymbolIndexView, snapshot: SourceSnapshot
    ) -> SliceSourceChanges | None:
        """Recheck discovered paths and the compiled identities used by proofs."""
        if not self._dependencies:
            return None
        current = frozenset(snapshot.discover())
        if added := snapshot.newly_admitted(current):
            detail = "newly admitted or unreadable Python source"
            return SliceSourceChanges(dict.fromkeys(self._dependencies), added, detail)
        changes: dict[str, str | None] = {}
        details, location = [], ""
        for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project()):
            name, source = unit.module_qualname, unit.file_path
            if unit.kind is not ir.ScopeKind.MODULE or name not in self._dependencies:
                continue
            old_digest = snapshot.files[source]
            digest = _source_digest(source, source in current or not snapshot.paths)
            if digest != old_digest:
                # One qualified name can cover multiple files, each with its own loaded bytes.
                changes[name] = None if digest == snapshot.hashes[name] else digest
                details.append(f"{name}: {old_digest} -> {digest or 'unavailable'}")
                location = location or source
        return SliceSourceChanges(changes, location, ", ".join(details)) if changes else None
