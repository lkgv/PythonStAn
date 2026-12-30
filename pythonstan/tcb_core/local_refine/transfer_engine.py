"""Propagate local states over bounded CFGs with explicit open fallbacks."""

from __future__ import annotations

import ast
from ast import Module
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache, partial
from itertools import chain, pairwise, takewhile
from types import MappingProxyType, MethodType
from typing import Literal, Protocol, TypeAlias, TypeVar, assert_never, runtime_checkable

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import (
    ir_nodes as ir,
    ir_ops as ops,
    protocols as contracts,
    telemetry as tm,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.product_lattice import (
    WIDE_SLOT_CAP,
    ConstantQuotientNormalizer as _Norm,
    ProductLatticeVal as _Val,
)
from pythonstan.tcb_core.local_refine import (
    fixpoint_narrowing as fixpoint,
    interproc_slice_runner as interproc,
    local_state as ls,
    transfer_calls_bind,
    transfer_frame_seed,
    transfer_heap_dict,
    transfer_reflection_obs,
    transfer_scalar_seq,
)
from pythonstan.tcb_core.local_refine.backward_slicer import (
    BackwardSlice,
    initialized_lexical_function_bindings,
)
from pythonstan.tcb_core.local_refine.branch_refiner import (
    BranchStateRefiner,
    is_comparison_operator,
    signed_comparison_sites,
)
from pythonstan.tcb_core.local_refine.domains import (
    ScalarInstruction,
    ScalarLiteral,
    advance_range_cursor,
    dict_view_domain as dictionaries,
    exact_integer_values,
    literal_atom,
    scalar_operand,
    scalar_product,
    tuple_seq_domain as sequence,
)
from pythonstan.tcb_core.local_refine.domains.scalar_domains import (
    IntLattice,
    ScalarFactBundle,
    StrLattice,
    expand_bounded_range,
)
from pythonstan.tcb_core.local_refine.fixpoint_narrowing import (
    FixpointResult,
    PartitionedCFGWorklist,
    PartitionInputs,
    StateKey,
    compute_partition_tag,
    run_two_phase_fixpoint,
)
from pythonstan.tcb_core.local_refine.local_meta_ai import LocalMetaInterpreter
from pythonstan.tcb_core.local_refine.transfer_async_gen import (
    _Action as _Action,
    _activation_statements as _activation_statements,
    _async_advance_edges as _async_advance_edges,
    _async_advance_operands as _async_advance_operands,
    _async_await_resume_edges as _async_await_resume_edges,
    _async_exhaustion_edges as _async_exhaustion_edges,
    _async_iteration_entry as _async_iteration_entry,
    _async_stop_spans as _async_stop_spans,
    _can_resume as _can_resume,
    _Channel as _Channel,
    _closed_context_exit as _closed_context_exit,
    _compiled_async_awaits as _compiled_async_awaits,
    _create_activation as _create_activation,
    _Edges as _Edges,
    _observe_delegated_activation as _observe_delegated_activation,
    _Raised as _Raised,
    _Raises as _Raises,
    _resume as _resume,
    _resume_effect as _resume_effect,
    _resume_terminal as _resume_terminal,
    _ResumeOutcome as _ResumeOutcome,
    _saved_generator_env as _saved_generator_env,
    _single_activation_phase as _single_activation_phase,
    _single_context_phase as _single_context_phase,
    _suspended_phase as _suspended_phase,
    _Suspension as _Suspension,
    _Terminal as _Terminal,
)
from pythonstan.tcb_core.local_refine.transfer_calls_bind import (
    _call_parameters as _call_parameters,
)
from pythonstan.tcb_core.local_refine.transfer_frame_seed import (
    _ENTRY_FRAME_DISCARD as _ENTRY_FRAME_DISCARD,
    _ENTRY_FRAME_PUT as _ENTRY_FRAME_PUT,
    _ENTRY_FRAME_REMOVE as _ENTRY_FRAME_REMOVE,
    _entry_parameters as _entry_parameters,
    _guard_stmt_ids as _guard_stmt_ids,
    _has_signed_history as _has_signed_history,
    _native_frame_names as _native_frame_names,
    _parameter_names as _parameter_names,
    _PathHistory as _PathHistory,
    _port as _port,
    _statement_block as _statement_block,
    _trace_only_guards as _trace_only_guards,
)
from pythonstan.tcb_core.local_refine.transfer_reflection_obs import (
    _LITERAL_VALUE_KINDS as _LITERAL_VALUE_KINDS,
    _isolated_reflection_sibling as _isolated_reflection_sibling,
    _local_reflection as _local_reflection,
    _LocalReflection as _LocalReflection,
    _matches_reflection_calls as _matches_reflection_calls,
    _open_attribute_target as _open_attribute_target,
    _ordinary_call_value as _ordinary_call_value,
    _ordinary_observation_frame as _ordinary_observation_frame,
    _ordinary_observation_root as _ordinary_observation_root,
)
from pythonstan.tcb_core.local_refine.transfer_scalar_seq import (
    _BOOLEAN_VALUE as _BOOLEAN_VALUE,
    _has_unpack_support as _has_unpack_support,
)
from pythonstan.tcb_core.options import (
    AbstractInterpOptions,
    ContainerDomainLevel,
    ExceptionPrecisionMode,
    InterprocSliceMode,
    ScalarDomainLevel,
    TracePartitionMode,
)
from pythonstan.utils.immutable_map import (
    Comparable,
    ImmutableMap,
    ImmutableSet,
    MapBackendKind,
    immutable_map_from_pairs,
)

_State: TypeAlias = ls.LocalExecState
_Scope: TypeAlias = ir.IRScopeUnit
_Stmt: TypeAlias = ir.IRStmt
_AttributeStmt: TypeAlias = ir.IRStoreAttr | ir.IRStoreSubscr | ir.IRLoadAttr
_PlainStmt: TypeAlias = (
    _AttributeStmt
    | ir.IRCopyVar
    | ir.IRAssignConst
    | ir.IRCatchExc
    | ir.IRCallStmt
    | ir.IRImportStmt
    | ir.IRFuncDef
    | ir.IRClassDef
    | ops.IRSuperResolve
)
_Successor: TypeAlias = tuple[cfg.BlockId, _State]
_HandlerTypes: TypeAlias = Mapping[cfg.BlockId, tuple[str, ...] | None]
_Pruner: TypeAlias = Callable[[ir.IRJumpCond, bool, _State], bool]
_BranchPrefixProof: TypeAlias = Callable[
    [ir.IRJumpCond, bool, cfg.EdgeGuardSpec | None], tuple[bool, cfg.EdgeGuardSpec | None]
]
_GateResult: TypeAlias = tuple[bool, tuple[contracts.LeakageSlotDiff, ...], str]
_SIGNED_INTEGER_OPS = MappingProxyType(
    {
        cfg.GuardPredKind.EQ_CONST: ("==", "!="),
        cfg.GuardPredKind.CMP_ORDER: ("<", "<=", ">", ">="),
    }
)
_SYNC_CONTEXT = "contextlib._GeneratorContextManager"
_REFLECTION_GLOBALS = frozenset(("getattr", "__builtins__", "__build_class__"))
_RANGE = "builtins.range"
_RANGE_ITERATOR = "builtins.range_iterator"
_TUPLE_ITERATOR = "builtins.tuple_iterator"
_LIST_APPEND = "builtins.list.append"
_STR_FORMAT = "builtins.str.format"
_RANGE_CALLS = frozenset(("range", "iter", "next"))
_RANGE_EXCEPTIONS = frozenset(("StopIteration", "ValueError"))
_RANGE_GLOBALS = _RANGE_CALLS | {"__builtins__", "StopIteration"}
_SIGNED_LITERAL_OPS = frozenset((ops.UnaryOpKind.UADD, ops.UnaryOpKind.USUB))
_RANGE_STEPS = ir.IRAssignConst | ir.IRCopyVar | ir.IRReturnStmt | ir.IRCatchExc | ir.IRGoto
_EXCEPTION_STEPS = _RANGE_STEPS | ops.IRBinOp | ops.IRUnaryOp | ir.IRJumpCond | ir.IRLoadSubscr
# These native types also support construction without arguments or Python hooks.
_BUILTIN_EXCEPTIONS = MappingProxyType(
    {
        kind.__name__: kind
        for kind in (
            BaseException,
            Exception,
            ArithmeticError,
            ZeroDivisionError,
            OverflowError,
            LookupError,
            IndexError,
            KeyError,
            TypeError,
            ValueError,
            NameError,
            UnboundLocalError,
            AttributeError,
            RuntimeError,
            StopIteration,
        )
    }
)
_SELECTOR_EXCEPTION_NAMES = frozenset(
    (
        *_BUILTIN_EXCEPTIONS,
        "ImportError",
        "ModuleNotFoundError",
        "OSError",
        "KeyboardInterrupt",
        "SystemExit",
    )
)
_CONTEXT_BODY = (
    ir.IRAssignConst | ir.IRCopyVar | ir.IRStoreSubscr | ir.IRYieldStmt | ir.IRReturnStmt
)
_CONTEXT_ROOT = (
    ir.IRAssignConst
    | ir.IRCopyVar
    | ir.IRStoreSubscr
    | ir.IRReturnStmt
    | ir.IRAllocObj
    | ir.IRLoadSubscr
    | ir.IRCallStmt
    | ir.IRGoto
    | ir.IRCatchExc
    | ops.IRWithEnter
    | ops.IRWithExit
)
_LoopCheck: TypeAlias = Callable[
    [_Scope, cfg.BlockId, _State, _State, contracts.RelInvProposal],
    tuple[bool, _State | None, tuple[contracts.LeakageSlotDiff, ...], str],
]


class _PartitionCollector(Protocol):
    def __call__(
        self,
        cut: BackwardSlice,
        symbols: contracts.SymbolIndexView,
        view: contracts.PointsToGraphView,
        max_states: int,
        /,
        *,
        intern: ids.SessionInternTable,
        current_state_count: int,
    ) -> contracts.SliceTelemetryDTO: ...


@dataclass(frozen=True, slots=True)
class _ExplicitRaise:
    scope_id: cfg.ScopeId
    terminal: ir.IRRaiseStmt
    constructor: ir.IRCallStmt | None
    name: str
    handlers: _HandlerTypes


def _selector_normal_chain(graph: cfg.ControlFlowGraph, terms: Sequence[_Stmt]) -> bool:
    blocks = [cfg.BlockId(term.stmt_id) for term in terms]
    return all(_statement_block(graph, term.stmt_id) is not None for term in terms) and all(
        tuple((edge.src, edge.channel) for edge in graph.preds(block))
        == ((prior, cfg.EdgeChannel.NORMAL),)
        for prior, block in pairwise(blocks)
    )


def _selector_split_edges(graph: cfg.ControlFlowGraph, jump: ir.IRJumpCond, matched: str) -> bool:
    block = cfg.BlockId(jump.stmt_id)
    edges = graph.succs(block)
    if len(edges) != 2 or jump.true_target == jump.false_target:
        return False
    for polarity, target in ((True, jump.true_target), (False, jump.false_target)):
        guard = cfg.EdgeGuardSpec(jump.stmt_id, cfg.GuardPredKind.IS_NONE, polarity, matched)
        if not any(
            (edge.dst, edge.channel, edge.guard_var, edge.guard_polarity, edge.guard_spec)
            == (target, cfg.EdgeChannel.NORMAL, jump.cond_var, polarity, guard)
            for edge in edges
        ):
            return False
    return True


def _selector_compiler_split(
    terms: Sequence[_Stmt], graph: cfg.ControlFlowGraph
) -> tuple[ir.IRCopyVar, ir.IRCatchExc, ir.IRJumpCond] | None:
    match terms:
        case [
            ir.IRCopyVar(target="$exception", may_read_unbound=False) as restore,
            ir.IRCatchExc(
                target_var=str() as matched, exc_type_vars=(), caught_type_vars=[selector]
            ) as catch,
            ir.IRAssignConst(lit_kind=ir.LiteralKind.NONE, lit_val=None) as null,
            ops.IRBinOp(op=ops.BinOpKind.IS) as compare,
            ir.IRJumpCond(raw_pred_kind="truth") as jump,
        ]:
            if len({term.span for term in terms}) != 1:
                return None
            temporaries = {restore.source, selector, matched, null.target, compare.target}
            if len(temporaries) != 5 or not all(name.startswith("$ir_") for name in temporaries):
                return None
            if (compare.left_var, compare.right_var, jump.pred_operands, jump.cond_var) != (
                matched,
                null.target,
                (compare.target,),
                compare.target,
            ):
                return None
            exceptional = graph.succs(cfg.BlockId(catch.stmt_id), cfg.EdgeChannel.EXCEPTION)
            if (
                exceptional
                and _selector_normal_chain(graph, terms)
                and _selector_split_edges(graph, jump, matched)
            ):
                return restore, catch, jump
    return None


def _catch_all_captures(scope: _Scope, graph: cfg.ControlFlowGraph) -> dict[str, cfg.BlockId]:
    captures = {}
    for stmt in scope.stmts:
        match stmt:
            case ir.IRCatchExc(target_var=str() as saved, exc_type_vars=(), caught_type_vars=()):
                block = _statement_block(graph, stmt.stmt_id)
                if block is None:
                    continue
                preds = graph.preds(block.block_id)
                if preds and all(
                    edge.channel is cfg.EdgeChannel.EXCEPTION and not edge.caught_exc_names
                    for edge in preds
                ):
                    captures[saved] = block.block_id
    return captures


def _selector_capture_dominates(
    graph: cfg.ControlFlowGraph, capture: cfg.BlockId, restore: cfg.BlockId
) -> bool:
    frontier = [restore]
    visited: set[cfg.BlockId] = set()
    while frontier:
        current = frontier.pop()
        if current in visited:
            continue
        visited.add(current)
        if current == capture:
            continue
        predecessors = graph.preds(current)
        if current == graph.entry_block or not predecessors:
            return False
        frontier.extend(edge.src for edge in predecessors)
    return capture in visited


def _selector_capture_verified(
    captures: Mapping[str, cfg.BlockId],
    writes: Mapping[str, int],
    graph: cfg.ControlFlowGraph,
    split: tuple[ir.IRCopyVar, ir.IRCatchExc, ir.IRJumpCond],
) -> bool:
    restore, catch, jump = split
    assert catch.target_var is not None
    capture = captures.get(restore.source)
    return (
        capture is not None
        and all(writes[name] == 1 for name in (restore.source, catch.target_var, jump.cond_var))
        and _selector_capture_dominates(graph, capture, cfg.BlockId(restore.stmt_id))
    )


def _exception_selector_sites(
    scope: _Scope, graph: cfg.ControlFlowGraph
) -> tuple[frozenset[cfg.StmtId], frozenset[cfg.StmtId]]:
    captures = _catch_all_captures(scope, graph)
    writes = Counter(name for stmt in scope.stmts for name in ir.stmt_write_vars(stmt))
    catches, jumps = set(), set()
    for index, stmt in enumerate(scope.stmts[1:-3], 1):
        if not isinstance(stmt, ir.IRCatchExc) or not stmt.caught_type_vars:
            continue
        split = _selector_compiler_split(scope.stmts[index - 1 : index + 4], graph)
        if split is not None and _selector_capture_verified(captures, writes, graph, split):
            _, catch, jump = split
            catches.add(catch.stmt_id)
            jumps.add(jump.stmt_id)
    return frozenset(catches), frozenset(jumps)


_IterationStep: TypeAlias = tuple[_State, _Val | None, _Raised | Literal[False]]


@dataclass(frozen=True, slots=True)
class GuardedBranchSummary:
    guard_stmts: tuple[cfg.StmtId, ...]
    exit_channel: _Channel
    return_val: _Val
    out_state: _State


@dataclass(frozen=True, slots=True)
class DictStoreCommit:
    """Observe a settled local store that later stores may supersede before the read."""

    scope_id: cfg.ScopeId
    activation_site: cfg.StmtId
    read_site: cfg.StmtId
    field: ls.FieldSlotKey
    write_event: ls.WriteEventId
    value: _Val


@dataclass(frozen=True, slots=True)
class DictReadArgumentOrigin:
    """A dictionary read's committed source and its observed positional binding."""

    source: DictStoreCommit
    call_site: cfg.StmtId
    operand_position: int
    operand_var: str
    callee_scope: cfg.ScopeId
    parameter: str


@dataclass(frozen=True, slots=True)
class ObservedHeapRead:
    """Carry a source observation for the actual invocation and bound frame."""

    origin: DictReadArgumentOrigin
    committed_writes: tuple[ls.WriteEventId, ...]
    call: ir.IRCallStmt = field(repr=False, compare=False)
    bound: _State = field(repr=False, compare=False)

    def matches_binding(self, hop: interproc.ResolvedSliceCall, bound: _State) -> bool:
        if self.call is not hop.call_stmt or self.bound is not bound:
            return False
        origin, writes = self.origin, self.committed_writes
        source = origin.source
        if (
            (source.scope_id, origin.callee_scope, origin.call_site, hop.receiver_atom)
            != (hop.caller_scope, hop.callee_scope.scope_id, self.call.stmt_id, None)
            or not writes
            or writes[-1] != source.write_event
            or len(set(writes)) != len(writes)
            or ls.WriteEventId(source.read_site) in writes
            or ls.WriteEventId(origin.call_site) in writes
            or source.read_site == origin.call_site
        ):
            return False
        return self._matches_operand(hop)

    def _matches_operand(self, hop: interproc.ResolvedSliceCall) -> bool:
        origin = self.origin
        formals = _call_parameters(self.call, hop.callee_scope.param_sig, False)
        pos = origin.operand_position
        return (
            formals is not None
            and 0 <= pos < len(formals)
            and self.call.pos_args[pos] == (origin.operand_var, False)
            and formals[pos] == origin.parameter
            and ls._unique_exact(origin.source.value) is not None
            and self.bound.env_map.get((origin.callee_scope, origin.parameter))
            == origin.source.value
        )


@dataclass(frozen=True, slots=True)
class SliceRefinementSummary:
    target_slot_val: _Val
    visible_write_events: frozenset[ls.WriteEventId]
    write_event_sources: ImmutableMap[ls.WriteEventId, _Val]
    branch_summaries: tuple[GuardedBranchSummary, ...]
    used_heuristic_or_open: bool
    hit_state_watchdog: bool
    verified_loop_proposals: int = 0
    branch_refinements_applied: int = 0
    source_inventory: frozenset[str] = frozenset()
    dict_store_commits: tuple[DictStoreCommit, ...] = ()
    dict_read_argument: DictReadArgumentOrigin | None = None
    applied_partition: AppliedPartitionDecision | None = field(
        default=None, kw_only=True, compare=False, repr=False
    )

    def dependency_hashes(
        self, modules: set[str], hashes: Mapping[str, str]
    ) -> tuple[tuple[str, str], ...]:
        """Track every source used by the proof, including isolated siblings."""
        return tuple((name, hashes[name]) for name in sorted(modules | self.source_inventory))


class FrontendModuleSources(Mapping[cfg.ScopeId, Module]):
    """Original ASTs from one frontend load, indexed by the matching lowered module."""

    def __init__(self, sources: Mapping[cfg.ScopeId, Module], units: Sequence[_Scope]) -> None:
        self._sources = MappingProxyType(dict(sources))
        self._units = MappingProxyType({unit.scope_id: unit for unit in units})

    def __getitem__(self, scope: cfg.ScopeId) -> Module:
        return self._sources[scope]

    def __iter__(self) -> Iterator[cfg.ScopeId]:
        return iter(self._sources)

    def __len__(self) -> int:
        return len(self._sources)

    def _matches_index(self, units: Mapping[cfg.ScopeId, _Scope]) -> bool:
        return self._units.keys() == units.keys() and all(
            self._units[key] is unit for key, unit in units.items()
        )


@runtime_checkable
class _ScopeAwarePruner(Protocol):
    def bind_guard_scope(
        self, graph: cfg.ControlFlowGraph, prove_prefix: _BranchPrefixProof
    ) -> _Pruner: ...


def _branch_cfg_region(
    start: cfg.BlockId, edges: Callable[[cfg.BlockId], _Edges], *, backwards: bool
) -> set[cfg.BlockId] | None:
    pending = [start]
    visited: set[cfg.BlockId] = set()
    while pending:
        block = pending.pop()
        if block in visited:
            continue
        visited.add(block)
        for edge in edges(block):
            if edge.channel is not cfg.EdgeChannel.NORMAL:
                return None
            pending.append(edge.src if backwards else edge.dst)
    return visited


def _primitive_prefix_statement(stmt: _Stmt) -> bool:
    if isinstance(stmt, ops.IRBinOp):
        return is_comparison_operator(stmt.op) or stmt.op in (
            ops.BinOpKind.IS,
            ops.BinOpKind.IS_NOT,
        )
    if isinstance(stmt, ir.IRAllocObj):
        return stmt.alloc_kind == "tuple"
    return isinstance(stmt, ir.IRAssignConst | ir.IRCopyVar | ir.IRJumpCond | ir.IRGoto)


def route_exception_to_handlers(
    exc_state: _State, raised_val: _Val, out_edges: _Edges, scope_id: cfg.ScopeId, norm: _Norm
) -> list[tuple[cfg.BlockId, _State]]:
    """Send the actual committed state along every possibly matching exceptional edge."""
    exc_state = _trace_only_guards(exc_state)
    caught = replace(exc_state, env_map=exc_state.env_map.put((scope_id, "$exception"), raised_val))
    return [(edge.dst, caught) for edge in out_edges if edge.channel is cfg.EdgeChannel.EXCEPTION]


def _starts_with_source_type_check(edges: _Edges, handlers: _HandlerTypes) -> bool:
    first = next((edge for edge in edges if edge.channel is cfg.EdgeChannel.EXCEPTION), None)
    return first is not None and bool(first.caught_exc_names) and first.dst in handlers


def _handler_target(
    ancestry: frozenset[str],
    edges: _Edges,
    handlers: _HandlerTypes,
) -> cfg.BlockId | None:
    for edge in edges:
        if edge.channel is not cfg.EdgeChannel.EXCEPTION:
            continue
        if not edge.caught_exc_names:
            return edge.dst
        types = handlers.get(edge.dst)
        if types != edge.caught_exc_names:
            return None
        if not ancestry.isdisjoint(types):
            return edge.dst
    return None


def _builtin_exception_ancestry(desc: ids.AtomDescriptor) -> frozenset[str] | None:
    name = desc.qualname.removeprefix("builtins.")
    kind = _BUILTIN_EXCEPTIONS.get(name)
    if desc.kind is not ids.AtomKind.INSTANCE or kind is None:
        return None
    if desc.qualname != f"builtins.{name}" or desc.class_qualname != desc.qualname:
        return None
    return frozenset(base.__name__ for base in kind.__mro__)


def _route_known_builtin_exception(
    machine: _Transfer,
    scope: _Scope,
    state: _State,
    value: _Val,
    edges: _Edges,
    handlers: _HandlerTypes,
) -> list[_Successor] | None:
    if not value.is_closed_exact() or not value.v_exact:
        return None
    values: dict[cfg.BlockId, _Val] = {}
    for atom in map(ids.AtomId, value.v_exact):
        ancestry = _builtin_exception_ancestry(machine.intern.get_atom(atom))
        if ancestry is None:
            return None
        dst = _handler_target(ancestry, edges, handlers)
        if dst is None:
            return None
        values[dst] = values.get(dst, _Val.bottom()).join(_Val.from_exact_atom(atom), machine.norm)
    key = scope.scope_id, "$exception"
    return [
        (dst, replace(state, env_map=state.env_map.put(key, selected)))
        for dst, selected in values.items()
    ]


def _plain_class_header(stmt: ir.IRClassDef, body: _Scope, parent: cfg.ScopeId) -> bool:
    special = (
        stmt.base_vars,
        stmt.metaclass_var is not None,
        stmt.keyword_vars,
        stmt.decorator_vars,
        stmt.is_dataclass,
        stmt.is_enum,
        stmt.slots_names is not None,
        body.global_vars,
        body.cell_vars,
        body.free_vars,
    )
    return not any(special) and body.kind is ir.ScopeKind.CLASS and body.parent_scope_id == parent


def _literal_class_body(stmt: ir.IRClassDef, body: _Scope, parent: cfg.ScopeId) -> bool:
    return _plain_class_header(stmt, body, parent) and all(
        isinstance(part, ir.IRAssignConst) and not part.target.startswith("__")
        for part in body.stmts
    )


def _range_scope_statement(stmt: _Stmt, literals: frozenset[str]) -> bool:
    if isinstance(stmt, ir.IRCallStmt):
        return stmt.func_var in _RANGE_CALLS
    if isinstance(stmt, ops.IRUnaryOp):
        if stmt.is_async_iteration:
            return False
        return stmt.op in (ops.UnaryOpKind.ITER_INIT, ops.UnaryOpKind.ITER_NEXT) or (
            stmt.op in _SIGNED_LITERAL_OPS and stmt.operand_var in literals
        )
    return isinstance(stmt, _RANGE_STEPS)


def _range_literal_operands(scope: _Scope) -> frozenset[str]:
    writes = Counter(name for stmt in scope.stmts for name in ir.stmt_write_vars(stmt))
    local = scope.local_vars - (scope.global_vars | scope.cell_vars | scope.free_vars)
    return frozenset(
        stmt.target
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRAssignConst)
        and stmt.lit_kind is ir.LiteralKind.INT
        and type(stmt.lit_val) is int
        and stmt.target in local
        and writes[stmt.target] == 1
    )


def _range_scope_supported(scope: _Scope) -> bool:
    multi_arg = any(
        isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "range" and len(stmt.pos_args) > 1
        for stmt in scope.stmts
    )
    literals = _range_literal_operands(scope) if multi_arg else frozenset()
    return all(_range_scope_statement(stmt, literals) for stmt in scope.stmts)


def _range_handler_types(
    scope: _Scope, tree: Module, symbols: contracts.SymbolIndexView
) -> frozenset[str] | None:
    unstable = scope.local_vars | scope.cell_vars | scope.free_vars
    if "StopIteration" in unstable:
        return None
    handlers = set()
    for node in ast.walk(tree):
        match node:
            case ast.ExceptHandler(type=None):
                pass
            case ast.ExceptHandler(type=ast.Name(id=name)) if name in _RANGE_EXCEPTIONS:
                handlers.add(name)
            case ast.ExceptHandler():
                return None
    if "ValueError" in handlers and (
        "ValueError" in unstable or not _namespace_pristine(symbols, frozenset({"ValueError"}))
    ):
        return None
    return frozenset(handlers)


@dataclass(frozen=True, slots=True)
class _PlainLocalClass:
    definition: ir.IRClassDef
    methods: Mapping[str, _Scope]


@dataclass(slots=True)
class _Transfer:
    intern: ids.SessionInternTable
    norm: _Norm
    symbols: contracts.SymbolIndexView | None = None
    graph: contracts.PointsToGraphView | None = None
    incomplete: bool = False
    writes: dict[ls.WriteEventId, _Val] = field(default_factory=dict)
    options: AbstractInterpOptions = field(default_factory=AbstractInterpOptions)
    entry_parameters: frozenset[tuple[cfg.ScopeId, str]] = frozenset()
    resolve_call: interproc.ResolveSliceCall | None = None
    call_scopes: dict[ids.AtomId, _Scope] = field(default_factory=dict)
    generator_scopes: dict[ids.AtomId, _Scope] = field(default_factory=dict)
    strict_frame: bool = False
    source_entry: cfg.ScopeId | None = None
    module_call_witness: bool = False
    plain_class_entry: cfg.ScopeId | None = None
    allow_multikey_dict: bool = False
    plain_classes: Mapping[ids.AtomId, _PlainLocalClass] = field(default_factory=dict)
    plain_module_hook: tuple[cfg.ScopeId, cfg.StmtId, ids.AtomId] | None = None
    bounded_range_entry: cfg.ScopeId | None = None
    range_error_entry: cfg.ScopeId | None = None
    initialized_functions: dict[tuple[str, str], ids.AtomId] = field(default_factory=dict)
    signed_comparisons: frozenset[cfg.StmtId] = frozenset()
    context_factory: tuple[str, _Scope] | None = None
    source_handlers: tuple[cfg.ScopeId, _HandlerTypes] | None = None
    string_format_bindings: dict[tuple[cfg.ScopeId, ids.AtomId], str] = field(default_factory=dict)
    explicit_raise: _ExplicitRaise | None = None
    saved_reraises: tuple[ir.IRRaiseStmt, ...] = ()
    evaluated_catches: frozenset[cfg.StmtId] = frozenset()
    async_iteration_awaits: (
        tuple[_Scope, cfg.ControlFlowGraph, frozenset[ops.IRYieldFromStmt]] | None
    ) = None
    compiled_cfg: cfg.ControlFlowGraph | None = None

    def opened(self, site: cfg.StmtId, kind: ids.OpenPortKind | None = None) -> _Val:
        self.incomplete = True
        return _port(self.intern, kind or ids.OpenPortKind.EXT_OPEN_TOP, site)

    def read(self, state: _State, scope: _Scope, name: str | None, site: cfg.StmtId) -> _Val:
        if name is None:
            return _Val.from_exact_atom(ids.NONE_ATOM_ID)
        key = scope.scope_id, name
        local = state.env_map.get(key)
        if local is not None:
            self.incomplete |= not local.is_closed_exact() and key not in self.entry_parameters
            return local
        if self.strict_frame:
            atom = self.initialized_functions.get((scope.module_qualname, name))
            if name in scope.global_vars and atom is not None:
                return _Val.from_exact_atom(atom)
            return self.opened(site)
        if self.graph is None:
            return self.opened(site)
        slot = self.intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, name))
        value = self.graph.get_slot_val(slot)
        if value != _Val.bottom():
            return value
        if key in self.entry_parameters:
            return _port(self.intern, ids.OpenPortKind.EXT_OPEN_TOP, site)
        return self.opened(site)

    def write(self, state: _State, scope: _Scope, name: str, value: _Val) -> _State:
        key = scope.scope_id, name
        if _has_signed_history(state) and any(
            isinstance(entry, cfg.EdgeGuardSpec) and name in (entry.subject_var, entry.rhs_var)
            for entry in state.path_guards
        ):
            state = _trace_only_guards(state)
        return replace(
            state, env_map=state.env_map.put(key, value), scalar_map=state.scalar_map.remove(key)
        )

    def store(
        self,
        state: _State,
        recv: _Val,
        attr: str | None,
        key_val: _Val | None,
        value: _Val,
        site: cfg.StmtId,
    ) -> tuple[_State, _Raises]:
        intercepted = attr is not None and LocalMetaInterpreter().has_intercepting_write_protocol(
            recv, attr, state, self.intern
        )
        strong = ls.can_strong_update(state, recv, attr, key_val, intercepted, self.intern)
        if attr is None:
            strong, fails = ls.classify_subscript_write(recv, strong, self.intern)
            if fails:
                return state, "raise"
        event = ls.WriteEventId(site)
        self.writes[event] = self.writes.get(event, _Val.bottom()).join(value, self.norm)
        events = ImmutableSet.singleton(event)
        heap = state.heap_ver_map
        if strong is not None:
            return replace(state, heap_ver_map=heap.put(strong, (value, events))), False
        value = value.join(self.opened(site, ids.OpenPortKind.EXTERNAL_MUT), self.norm)
        for atom in recv.all_known_atoms():
            key = ls.FieldSlotKey(ids.AtomId(atom), "any_key", "*")
            previous, provenance = heap.get(key) or (_Val.bottom(), ImmutableSet.empty())
            heap = heap.put(key, (value.join(previous, self.norm), events.union(provenance)))
        return ls.weaken_allocations(replace(state, heap_ver_map=heap)), True

    def _literal(self, value: ScalarLiteral) -> _Val:
        return _Val.from_exact_atom(literal_atom(value, self.intern))

    def _instance_atom(self, kind: str, site: cfg.StmtId, label: str | None = None) -> ids.AtomId:
        return self.intern.intern_atom(
            ids.AtomDescriptor(ids.AtomKind.INSTANCE, label or kind, site, kind)
        )

    def _allocate_builtin_exception(
        self, state: _State, name: str, site: cfg.StmtId
    ) -> tuple[_State, _Val]:
        atom = self._instance_atom(f"builtins.{name}", site)
        return ls.record_allocation(state, atom), _Val.from_exact_atom(atom)

    def _error_value(self, names: frozenset[str], site: cfg.StmtId) -> _Val:
        value = _Val.bottom()
        for name in sorted(names):
            label = f"builtins.{name}"
            value = value.join(_Val.from_exact_atom(self._instance_atom(label, site)), self.norm)
        return value

    def _bind_outcome(
        self,
        state: _State,
        scope: _Scope,
        stmt: ScalarInstruction | ir.IRLoadSubscr,
        value: _Val | None,
        errors: frozenset[str],
    ) -> tuple[_State, _Raises]:
        bound = state if value is None else self.write(state, scope, stmt.target, value)
        effect = (
            _Raised(self._error_value(errors, stmt.stmt_id), value is not None, builtin=True)
            if errors
            else False
        )
        return bound, effect

    def _scalar_transfer(
        self, state: _State, scope: _Scope, stmt: ScalarInstruction
    ) -> tuple[_State, _Raises]:
        return transfer_scalar_seq.exec_scalar_transfer(self, state, scope, stmt)

    def _iteration_transfer(
        self, state: _State, scope: _Scope, stmt: ops.IRUnaryOp,
    ) -> tuple[_State, _Raises]:
        if stmt.is_async_iteration:
            normal, affected, error = self._async_protocol_effects(
                state, scope, stmt.stmt_id, stmt.target
            )
            return normal, _Raised(error, True, affected)
        return self._iterate(
            state, scope, stmt, stmt.operand_var, advance=stmt.op is ops.UnaryOpKind.ITER_NEXT
        )

    def _plain_integer(self, value: _Val) -> bool:
        return transfer_scalar_seq.exec_plain_integer(self, value)

    def _allocate_sequence(
        self, state: _State, scope: _Scope, stmt: ir.IRAllocObj
    ) -> tuple[_State, _Raises]:
        return transfer_scalar_seq.exec_allocate_sequence(self, state, scope, stmt)

    def _tuple_input_has_support(self, scope: _Scope, name: str, value: _Val) -> bool:
        return transfer_scalar_seq.exec_tuple_input_has_support(self, scope, name, value)

    def _bind_sequence(
        self,
        state: _State,
        scope: _Scope,
        stmt: ir.IRAllocObj | ops.IRBinOp | ops.IRAugAssign,
        build: Callable[[], sequence.TupleDisjVal],
        kind: str,
    ) -> _State:
        return transfer_scalar_seq.exec_bind_sequence(self, state, scope, stmt, build, kind)

    def _sequence_arithmetic(
        self, state: _State, scope: _Scope, stmt: ScalarInstruction
    ) -> tuple[_State, _Raises] | None:
        return transfer_scalar_seq.exec_sequence_arithmetic(self, state, scope, stmt)

    def _nonempty_tuple_operand(
        self, state: _State, scope: _Scope, name: str
    ) -> sequence.TupleDisjVal | None:
        return transfer_scalar_seq.exec_nonempty_tuple_operand(self, state, scope, name)

    def _tuple_shape(self, state: _State, receiver: _Val) -> sequence.TupleDisjVal | None:
        return transfer_scalar_seq.exec_tuple_shape(self, state, receiver)

    def _native_sequence_atom(self, owner: ids.AtomId, kind: str) -> bool:
        return transfer_scalar_seq.exec_native_sequence_atom(self, owner, kind)

    def _list_shape(self, state: _State, owner: ids.AtomId) -> sequence.TupleDisjVal | None:
        return transfer_scalar_seq.exec_list_shape(self, state, owner)

    def _closed_sequence_owner(self, value: _Val | None, kind: str) -> ids.AtomId | None:
        return transfer_scalar_seq.exec_closed_sequence_owner(self, value, kind)

    def _list_inplace_add(
        self, state: _State, scope: _Scope, stmt: ScalarInstruction
    ) -> tuple[_State, _Raises] | None:
        return transfer_scalar_seq.exec_list_inplace_add(self, state, scope, stmt)

    def _extend_list(
        self, state: _State, scope: _Scope, stmt: ops.IRAugAssign, owner: ids.AtomId
    ) -> _State | None:
        return transfer_scalar_seq.exec_extend_list(self, state, scope, stmt, owner)

    def _extend_list_shape(
        self,
        state: _State,
        owner: ids.AtomId,
        site: cfg.StmtId,
        before: sequence.TupleDisjVal,
        added: sequence.TupleDisjVal,
    ) -> _State:
        return transfer_scalar_seq.exec_extend_list_shape(self, state, owner, site, before, added)

    def _record_list_extension(
        self,
        state: _State,
        owner: ids.AtomId,
        site: cfg.StmtId,
        before: sequence.TupleDisjVal,
        added: sequence.TupleDisjVal,
    ) -> _State:
        return transfer_heap_dict.exec_record_list_extension(
            self, state, owner, site, before, added
        )

    def _record_list_write(
        self,
        state: _State,
        owner: ids.AtomId,
        site: cfg.StmtId,
        value: _Val,
        index: int | None,
    ) -> _State:
        return transfer_heap_dict.exec_record_list_write(self, state, owner, site, value, index)

    def _allocate_dict(
        self, state: _State, scope: _Scope, stmt: ir.IRAllocObj
    ) -> tuple[_State, _Raises]:
        return transfer_heap_dict.exec_allocate_dict(self, state, scope, stmt)

    def _dict_subscript(
        self,
        state: _State,
        scope: _Scope,
        stmt: ir.IRLoadSubscr,
        shape: dictionaries.DictMapVal,
        index: _Val,
    ) -> tuple[_State, _Raises]:
        return transfer_heap_dict.exec_dict_subscript(self, state, scope, stmt, shape, index)

    def _store_subscript(
        self, state: _State, scope: _Scope, stmt: ir.IRStoreSubscr
    ) -> tuple[_State, _Raises]:
        return transfer_heap_dict.exec_store_subscript(self, state, scope, stmt)

    def _store_native_list(
        self,
        state: _State,
        stmt: ir.IRStoreSubscr,
        receiver: _Val,
        owner: ids.AtomId,
        key: _Val,
        incoming: _Val,
    ) -> tuple[_State, _Raises]:
        return transfer_heap_dict.exec_store_native_list(
            self, state, stmt, receiver, owner, key, incoming
        )

    def _exact_list_index(self, key: _Val) -> int | None:
        return transfer_heap_dict.exec_exact_list_index(self, key)

    def _store_list_index(
        self,
        state: _State,
        site: cfg.StmtId,
        owner: ids.AtomId,
        shape: sequence.TupleDisjVal,
        index: int,
        incoming: _Val,
    ) -> tuple[_State, _Raises] | None:
        return transfer_heap_dict.exec_store_list_index(
            self, state, site, owner, shape, index, incoming
        )

    def _list_index_error(self, site: cfg.StmtId, *, has_normal: bool) -> _Raised:
        return transfer_heap_dict.exec_list_index_error(self, site, has_normal=has_normal)

    def _list_store_outcome(
        self,
        state: _State,
        site: cfg.StmtId,
        owner: ids.AtomId,
        incoming: _Val,
        before: sequence.TupleDisjVal,
        rows: tuple[sequence.TupleExact, ...],
        positions: set[int],
    ) -> tuple[_State, _Raises]:
        return transfer_heap_dict.exec_list_store_outcome(
            self, state, site, owner, incoming, before, rows, positions
        )

    def _local_string_dict_field(
        self, state: _State, scope: _Scope, stmt: ir.IRLoadSubscr | ir.IRStoreSubscr
    ) -> tuple[ls.FieldSlotKey, dictionaries.KeySig] | None:
        return transfer_heap_dict.exec_local_string_dict_field(self, state, scope, stmt)

    def _subscript(
        self, state: _State, scope: _Scope, stmt: ir.IRLoadSubscr
    ) -> tuple[_State, _Raises]:
        return transfer_heap_dict.exec_subscript(self, state, scope, stmt)

    def _unpacked_state(
        self, state: _State, scope: _Scope, stmt: ops.IRUnpackSeq, row: sequence.UnpackedSequence
    ) -> _State:
        return transfer_scalar_seq.exec_unpacked_state(self, state, scope, stmt, row)

    def _unpack(
        self, state: _State, scope: _Scope, stmt: ops.IRUnpackSeq
    ) -> tuple[_State, _Raises]:
        return transfer_scalar_seq.exec_unpack(self, state, scope, stmt)

    def _delegate(
        self, state: _State, scope: _Scope, stmt: ops.IRYieldFromStmt
    ) -> tuple[_State, _Raises]:
        if self._is_async_iteration_await(scope, stmt):
            normal, affected, value = self._async_protocol_effects(
                state, scope, stmt.stmt_id, stmt.target
            )
            return normal, _Suspension(value, affected, value)
        original = self.read(state, scope, stmt.subiter_var, stmt.stmt_id)
        shape = self._tuple_shape(state, original)
        if shape is None:
            escaped = ls.weaken_allocations(replace(state, dict_map=ImmutableMap.empty()))
            value = self.opened(stmt.stmt_id)
            normal = self.write(escaped, scope, stmt.target, value) if stmt.target else escaped
            return normal, _Suspension(value, escaped, value)
        if stmt.is_await:
            return state, _Raised(self._error_value(frozenset({"TypeError"}), stmt.stmt_id), False)
        normal = (
            self.write(state, scope, stmt.target, self._literal(None)) if stmt.target else state
        )
        yielded = shape.element_support(self.norm)
        return normal, _Suspension(yielded, state) if yielded != _Val.bottom() else False

    def _is_async_iteration_await(self, scope: _Scope, stmt: ops.IRYieldFromStmt) -> bool:
        graph = self.compiled_cfg
        if not stmt.is_await or graph is None or graph.scope_id != scope.scope_id:
            return False
        cached = self.async_iteration_awaits
        if cached is None or cached[0] is not scope or cached[1] is not graph:
            cached = scope, graph, _compiled_async_awaits(scope, graph)
            self.async_iteration_awaits = cached
        return stmt in cached[2]

    def _async_protocol_effects(
        self, state: _State, scope: _Scope, site: cfg.StmtId, target: str | None,
    ) -> tuple[_State, _State, _Val]:
        self.incomplete |= self.strict_frame
        affected = self._unknown_protocol_effects(state, scope, site, include_local_bindings=True)
        result = self.opened(site)
        return self._bind_optional_result(affected, scope, target, result), affected, result

    def _open_effect(self, state: _State, scope: _Scope, stmt: _Stmt) -> tuple[_State, _Raises]:
        state = _trace_only_guards(state)
        value = self.opened(stmt.stmt_id)
        for name in ir.stmt_write_vars(stmt):
            state = self.write(state, scope, name, value)
        return ls.weaken_allocations(replace(state, dict_map=ImmutableMap.empty())), True

    def _call(self, state: _State, caller: _Scope, stmt: ir.IRCallStmt) -> tuple[_State, _Raises]:
        context = self._create_context(state, caller, stmt)
        if context is not None:
            return context, False
        native = self._call_native_bound_method(state, caller, stmt)
        if native is not None:
            return native
        resolve = self.resolve_call
        if resolve is None and self.plain_class_entry != caller.scope_id:
            return self._open_effect(state, caller, stmt)
        builtin = self._call_known_builtin(state, caller, stmt) if resolve is not None else None
        if builtin is not None:
            return builtin
        target = ls._unique_exact(self.read(state, caller, stmt.func_var, stmt.stmt_id))
        if target is None:
            return self._open_effect(state, caller, stmt)
        proved = self._call_plain_object(state, caller, stmt, target, resolve)
        if proved is not None:
            return proved
        if resolve is None:
            return self._open_effect(state, caller, stmt)
        return self._call_lexical(state, caller, stmt, target, resolve)

    def _call_native_bound_method(
        self, state: _State, scope: _Scope, stmt: ir.IRCallStmt
    ) -> tuple[_State, _Raises] | None:
        appended = self._call_native_list_append(state, scope, stmt)
        if appended is not None:
            return appended
        return self._call_native_string_format(state, scope, stmt)

    def _call_native_string_format(
        self, state: _State, scope: _Scope, stmt: ir.IRCallStmt
    ) -> tuple[_State, _Raises] | None:
        if not self.string_format_bindings:
            return None
        local = state.env_map.get((scope.scope_id, stmt.func_var))
        atom = ls._unique_exact(local) if local is not None else None
        if atom is None or stmt.func_var not in scope.local_vars:
            return None
        key = scope.scope_id, atom
        template = self.string_format_bindings.get(key)
        if template is None:
            return None
        result = self._interpolate_string_format(state, scope, stmt, template)
        if result is not None:
            return result
        # Other fields and operand kinds can call Python through the format protocol.
        affected = self._unknown_protocol_effects(state, scope, stmt.stmt_id)
        return self._open_effect(affected, scope, stmt)

    def _interpolate_string_format(
        self, state: _State, scope: _Scope, stmt: ir.IRCallStmt, template: str
    ) -> tuple[_State, _Raises] | None:
        prefix, marker, suffix = template.partition("{}")
        if not marker or "{" in prefix + suffix or "}" in prefix + suffix or stmt.kw_args:
            return None
        match stmt.pos_args:
            case ():
                error = self._error_value(frozenset({"IndexError"}), stmt.stmt_id)
                return state, _Raised(error, has_normal=False, builtin=True)
            case ((name, False),):
                value = self._string_format_argument(state, scope, name, template)
                if value is not None:
                    return self._bind_optional_result(state, scope, stmt.target, value), False
        return None

    def _string_format_argument(
        self, state: _State, scope: _Scope, name: str, template: str
    ) -> _Val | None:
        local = state.env_map.get((scope.scope_id, name))
        if local is None or name not in scope.local_vars:
            return None
        facts = scalar_operand(local, self.intern, self.options, strict_builtin_strings=True)
        if (
            facts is None
            or facts.str_val.is_bot
            or facts != ScalarFactBundle(str_val=facts.str_val)
        ):
            return None
        if self.options.scalar_domain_level is ScalarDomainLevel.ATOMS_ONLY:
            return _Val.from_exact_atom(ids.STR_TOP_ID)
        limit = self.options.max_const_strs
        value = StrLattice.finite((template,), limit).format_interp(facts.str_val, limit)
        return scalar_product(ScalarFactBundle(str_val=value), self.intern, self.norm)

    def _call_native_list_append(
        self, state: _State, scope: _Scope, stmt: ir.IRCallStmt
    ) -> tuple[_State, _Raises] | None:
        owner = self._bound_list_append_owner(state, scope, stmt)
        before = self._list_shape(state, owner) if owner is not None else None
        if owner is None or before is None:
            return None
        args = self._bound_append_arguments(state, scope, stmt)
        if args is None:
            return None
        if len(stmt.pos_args) != 1 or stmt.kw_args:
            error = self._error_value(frozenset({"TypeError"}), stmt.stmt_id)
            return state, _Raised(error, has_normal=False, builtin=True)
        (value,) = args
        added = sequence.TupleDisjVal.from_elems((value,), self.options, self.norm)
        updated = self._extend_list_shape(state, owner, stmt.stmt_id, before, added)
        return self._bind_optional_result(updated, scope, stmt.target, self._literal(None)), False

    def _bound_append_arguments(
        self, state: _State, scope: _Scope, stmt: ir.IRCallStmt
    ) -> tuple[_Val, ...] | None:
        if any(star for _, star in stmt.pos_args) or any(key is None for key, _ in stmt.kw_args):
            return None
        names = tuple(name for name, _ in stmt.pos_args) + tuple(name for _, name in stmt.kw_args)
        args = []
        for name in names:
            value = state.env_map.get((scope.scope_id, name))
            if value is None or not self._tuple_input_has_support(scope, name, value):
                return None
            args.append(value)
        return tuple(args)

    def _bound_list_append_owner(
        self, state: _State, scope: _Scope, stmt: ir.IRCallStmt
    ) -> ids.AtomId | None:
        local = state.env_map.get((scope.scope_id, stmt.func_var))
        target = ls._unique_exact(local) if local is not None else None
        if target is None:
            return None
        method = self.intern.get_atom(target)
        owner = self._list_append_receiver(method)
        if owner is None or method.alloc_stmt_id is None:
            return None
        if not self._native_sequence_atom(owner, "builtins.list"):
            return None
        load = next((part for part in scope.stmts if part.stmt_id == method.alloc_stmt_id), None)
        if not isinstance(load, ir.IRLoadAttr):
            return None
        return owner if self._global_list_append_binding(scope, load, owner) is not None else None

    def _list_append_receiver(self, method: ids.AtomDescriptor) -> ids.AtomId | None:
        if method.kind is not ids.AtomKind.BUILTIN_FUNC or method.qualname != _LIST_APPEND:
            return None
        return method.receiver_atom

    def _call_or_construct_exception(
        self, state: _State, scope: _Scope, stmt: ir.IRCallStmt
    ) -> tuple[_State, _Raises]:
        proof = self.explicit_raise
        if proof is not None and proof.scope_id == scope.scope_id and proof.constructor is stmt:
            assert stmt.target is not None
            state, value = self._allocate_builtin_exception(state, proof.name, stmt.stmt_id)
            return self.write(state, scope, stmt.target, value), False
        return self._call(state, scope, stmt)

    def _call_lexical(
        self,
        state: _State,
        caller: _Scope,
        stmt: ir.IRCallStmt,
        target: ids.AtomId,
        resolve: interproc.ResolveSliceCall,
    ) -> tuple[_State, _Raises]:
        return transfer_calls_bind.exec_call_lexical(self, state, caller, stmt, target, resolve)

    def _call_plain_object(
        self,
        state: _State,
        caller: _Scope,
        stmt: ir.IRCallStmt,
        target: ids.AtomId,
        resolve: interproc.ResolveSliceCall | None,
    ) -> tuple[_State, _Raises] | None:
        if self.plain_class_entry != caller.scope_id:
            return None
        descriptor = self.intern.get_atom(target)
        if descriptor.kind is ids.AtomKind.CLASS:
            return self._allocate_plain_instance(state, caller, stmt, target)
        if descriptor.kind is ids.AtomKind.BOUND_METHOD and resolve is not None:
            return self._call_bound_method(state, caller, stmt, descriptor, resolve)
        return None

    def _active_plain_class(self, state: _State, owner: ids.AtomId) -> _PlainLocalClass | None:
        candidate = self.plain_classes.get(owner)
        if candidate is None or state.alloc_counts.get(owner) is not ls.AllocCount.ONE:
            return None
        heap = state.heap_ver_map
        stamp = heap.get(ls.FieldSlotKey(owner, "tuple_idx", "$class_namespace"))
        expected = ImmutableSet.singleton(ls.WriteEventId(candidate.definition.stmt_id))
        if stamp != (_Val.bottom(), expected) or ls.FieldSlotKey(owner, "any_key", "*") in heap:
            return None
        if heap.get(ls.FieldSlotKey(owner, "attr", "__bases__")) != stamp:
            return None
        return candidate

    def _allocate_plain_instance(
        self, state: _State, scope: _Scope, stmt: ir.IRCallStmt, owner: ids.AtomId
    ) -> tuple[_State, _Raises] | None:
        if stmt.pos_args or stmt.kw_args or self._active_plain_class(state, owner) is None:
            return None
        instance = self._instance_atom(self.intern.get_atom(owner).qualname, stmt.stmt_id)
        if instance in state.alloc_counts:
            return None
        state = ls.record_allocation(state, instance)
        state = replace(
            state, live_class_map=state.live_class_map.put(instance, bitset_from_ints((owner,)))
        )
        return self._bind_optional_result(
            state, scope, stmt.target, _Val.from_exact_atom(instance)
        ), False

    def _plain_receiver_class(
        self, state: _State, receiver: ids.AtomId
    ) -> tuple[ids.AtomId, _PlainLocalClass] | None:
        desc = self.intern.get_atom(receiver)
        if (
            desc.kind is not ids.AtomKind.INSTANCE
            or desc.alloc_stmt_id is None
            or state.alloc_counts.get(receiver) is not ls.AllocCount.ONE
        ):
            return None
        classes = state.live_class_map.get(receiver)
        if classes is None or len(classes) != 1:
            return None
        owner = ids.AtomId(next(iter(classes)))
        if desc.class_qualname != self.intern.get_atom(owner).qualname:
            return None
        shape = self._active_plain_class(state, owner)
        if shape is None or ls.FieldSlotKey(receiver, "any_key", "*") in state.heap_ver_map:
            return None
        if ls.FieldSlotKey(receiver, "attr", "__class__") in state.heap_ver_map:
            return None
        return owner, shape

    def _known_method(
        self, state: _State, receiver: ids.AtomId, name: str
    ) -> tuple[ids.AtomId, _Scope] | None:
        attached = self._plain_receiver_class(state, receiver)
        if attached is None or ls.FieldSlotKey(receiver, "attr", name) in state.heap_ver_map:
            return None
        owner, shape = attached
        scope = shape.methods.get(name)
        member = state.heap_ver_map.get(ls.FieldSlotKey(owner, "attr", name))
        expected = ImmutableSet.singleton(ls.WriteEventId(shape.definition.stmt_id))
        if scope is None or member is None or member[1] != expected:
            return None
        atom = ls._unique_exact(member[0])
        function = ids.AtomDescriptor(ids.AtomKind.FUNCTION, scope.qualname)
        return (
            (atom, scope) if atom is not None and self.intern.get_atom(atom) == function else None
        )

    def _verified_bound_method(self, state: _State, target: ids.AtomDescriptor) -> _Scope | None:
        receiver = target.receiver_atom
        if receiver is None:
            return None
        proof = self._known_method(state, receiver, target.qualname.rsplit(".", 1)[-1])
        if proof is None:
            return None
        function, callee = proof
        return (
            callee
            if callee.qualname == target.qualname and not self._code_may_change(state, function)
            else None
        )

    def _call_bound_method(
        self,
        state: _State,
        caller: _Scope,
        stmt: ir.IRCallStmt,
        target: ids.AtomDescriptor,
        resolve: interproc.ResolveSliceCall,
    ) -> tuple[_State, _Raises] | None:
        return transfer_calls_bind.exec_call_bound_method(
            self, state, caller, stmt, target, resolve
        )

    def _ordinary_call(
        self,
        state: _State,
        caller: _Scope,
        stmt: ir.IRCallStmt,
        callee: _Scope,
        bound: _State,
        resolve: interproc.ResolveSliceCall,
        *,
        receiver: ids.AtomId | None = None,
    ) -> tuple[_State, _Raises]:
        return transfer_calls_bind.exec_ordinary_call(
            self, state, caller, stmt, callee, bound, resolve, receiver=receiver
        )

    def _call_known_builtin(
        self, state: _State, caller: _Scope, stmt: ir.IRCallStmt
    ) -> tuple[_State, _Raises] | None:
        name = stmt.func_var
        if name not in ("iter", "next", "getattr", "range"):
            return None
        if not self._verified_bare_builtin(state, caller, stmt):
            return None
        if name == "getattr":
            if self._pristine_direct_entry(caller):
                return self._getattr(state, caller, stmt)
            return None
        if name == "range":
            if not self.incomplete and caller.scope_id in (
                self.bounded_range_entry,
                self.range_error_entry,
            ):
                return self._create_range(state, caller, stmt)
            return None
        return self._call_iteration_builtin(state, caller, stmt)

    def _verified_bare_builtin(self, state: _State, caller: _Scope, stmt: ir.IRCallStmt) -> bool:
        name = stmt.func_var
        if self.graph is None or not self.strict_frame:
            return False
        if name in caller.local_vars | caller.cell_vars | caller.free_vars:
            return False
        if (caller.scope_id, name) in state.env_map:
            return False
        if (caller.module_qualname, name) in self.initialized_functions:
            return False
        slot = self.intern.intern_slot(ids.make_call_target_slot_desc(stmt.stmt_id))
        atom = ls._unique_exact(self.graph.get_slot_val(slot))
        expected = ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, f"builtins.{name}")
        return atom is not None and self.intern.get_atom(atom) == expected

    def _pristine_direct_entry(self, scope: _Scope) -> bool:
        return self.source_entry == scope.scope_id and not self.incomplete

    def _getattr(self, state: _State, scope: _Scope, stmt: ir.IRCallStmt) -> tuple[_State, _Raises]:
        if (
            not stmt.kw_args
            and len(stmt.pos_args) == 2
            and not any(star for _, star in stmt.pos_args)
        ):
            read = partial(self.read, state, scope, site=stmt.stmt_id)
            receiver, label = (read(name) for name, _ in stmt.pos_args)
            facts = scalar_operand(label, self.intern, self.options)
            names = (
                facts.str_val.enumerable_consts(self.options.reflective_name_window)
                if facts is not None and facts == ScalarFactBundle(str_val=facts.str_val)
                else None
            )
            result = self._load_known_attrs(state, receiver, names) if names else None
            if result is not None:
                return self._bind_optional_result(state, scope, stmt.target, result), False
        affected = self._unknown_protocol_effects(state, scope, stmt.stmt_id)
        return self._open_effect(affected, scope, stmt)

    def _load_known_attrs(
        self, state: _State, receiver: _Val, names: tuple[str, ...]
    ) -> _Val | None:
        return transfer_reflection_obs.exec_load_known_attrs(self, state, receiver, names)

    def _proved_attribute_read(
        self, state: _State, receiver: _Val, owner: ids.AtomId, name: str
    ) -> _Val | None:
        return transfer_reflection_obs.exec_proved_attribute_read(
            self, state, receiver, owner, name
        )

    def _read_exact_attribute(self, state: _State, receiver: _Val, name: str) -> _Val | None:
        return transfer_reflection_obs.exec_read_exact_attribute(self, state, receiver, name)

    def _literal_member(self, state: _State, owner: ids.AtomId, name: str) -> bool:
        return transfer_reflection_obs.exec_literal_member(self, state, owner, name)

    def _literal_support(self, value: _Val) -> bool:
        return transfer_reflection_obs.exec_literal_support(self, value)

    def _range_arguments(
        self, state: _State, scope: _Scope, stmt: ir.IRCallStmt
    ) -> tuple[int, int, int] | None:
        if stmt.kw_args or any(star for _, star in stmt.pos_args):
            return None
        read = partial(self.read, state, scope, site=stmt.stmt_id)
        numbers: list[int] = []
        for name, _ in stmt.pos_args:
            exact = exact_integer_values(read(name), self.intern)
            if exact is None or len(exact) != 1:
                return None
            numbers.append(exact[0])
        match numbers:
            case [stop] if stop >= 0:
                return 0, stop, 1
            case [start, stop]:
                return start, stop, 1
            case [start, stop, step]:
                return start, stop, step
        return None

    def _create_range(
        self, state: _State, scope: _Scope, stmt: ir.IRCallStmt
    ) -> tuple[_State, _Raises]:
        arguments = self._range_arguments(state, scope, stmt)
        if arguments is None:
            return self._open_effect(state, scope, stmt)
        start, stop, step = arguments
        if step == 0:
            error = self._error_value(frozenset({"ValueError"}), stmt.stmt_id)
            return state, _Raised(error, has_normal=False, builtin=True)
        if self.range_error_entry == scope.scope_id:
            return self._open_effect(state, scope, stmt)
        progression = range(start, stop, step)
        try:
            length = len(progression)
        except OverflowError:
            return self._open_effect(state, scope, stmt)
        if length > self.options.range_enum_window:
            return self._open_effect(state, scope, stmt)
        extent = expand_bounded_range(IntLattice.finite((length,), 1), self.options)
        if extent is None or type(iter(progression)) is not type(iter(range(0))):
            return self._open_effect(state, scope, stmt)
        owner = self._instance_atom(_RANGE, stmt.stmt_id)
        state = self._write_range_layout(
            state, owner, self._literal(len(extent)), (start, step), stmt.stmt_id
        )
        state = ls.record_allocation(state, owner)
        return self._bind_optional_result(
            state, scope, stmt.target, _Val.from_exact_atom(owner)
        ), False

    @staticmethod
    def _write_iteration_field(
        state: _State, owner: ids.AtomId, key: str, value: _Val, site: cfg.StmtId
    ) -> _State:
        slot = ls.FieldSlotKey(owner, "iterator", key)
        event = ImmutableSet.singleton(ls.WriteEventId(site))
        return replace(state, heap_ver_map=state.heap_ver_map.put(slot, (value, event)))

    def _write_range_layout(
        self,
        state: _State,
        owner: ids.AtomId,
        size: _Val,
        stride: tuple[int, int],
        site: cfg.StmtId,
    ) -> _State:
        if stride == (0, 1):
            return self._write_iteration_field(state, owner, "stop", size, site)
        state = self._write_iteration_field(state, owner, "stride_length", size, site)
        for key, value in zip(("start", "step"), stride, strict=True):
            state = self._write_iteration_field(state, owner, key, self._literal(value), site)
        return state

    def _read_range_layout(
        self, state: _State, owner: ids.AtomId
    ) -> tuple[_Val, tuple[int, int]] | None:
        legacy = state.heap_ver_map.get(ls.FieldSlotKey(owner, "iterator", "stop"))
        extended = state.heap_ver_map.get(ls.FieldSlotKey(owner, "iterator", "stride_length"))
        if legacy is not None:
            # A join can carry both encodings for the same allocation site.
            has_stride = any(
                ls.FieldSlotKey(owner, "iterator", key) in state.heap_ver_map
                for key in ("start", "step")
            )
            return (legacy[0], (0, 1)) if extended is None and not has_stride else None
        if extended is None or (stride := self._range_stride(state, owner)) is None:
            return None
        return extended[0], stride

    def _range_iteration(
        self,
        state: _State,
        site: cfg.StmtId,
        owner: ids.AtomId,
        *,
        advance: bool,
        default: _Val | None,
    ) -> _IterationStep | None:
        kind = self.intern.get_atom(owner).class_qualname
        if (
            kind not in (_RANGE, _RANGE_ITERATOR)
            or state.alloc_counts.get(owner) is not ls.AllocCount.ONE
        ):
            return None
        layout = self._read_range_layout(state, owner)
        if layout is None:
            return None
        stop, stride = layout
        if kind == _RANGE_ITERATOR:
            if advance:
                return self._next_range(state, site, owner, stop, stride, default)
            return state, _Val.from_exact_atom(owner), False
        if advance:
            return None
        iterator = self._instance_atom(_RANGE_ITERATOR, site)
        state = self._write_range_layout(state, iterator, stop, stride, site)
        state = self._write_iteration_field(state, iterator, "position", self._literal(0), site)
        return ls.record_allocation(state, iterator), _Val.from_exact_atom(iterator), False

    def _range_stride(self, state: _State, owner: ids.AtomId) -> tuple[int, int] | None:
        integers = []
        for key in ("start", "step"):
            stored = state.heap_ver_map.get(ls.FieldSlotKey(owner, "iterator", key))
            value = exact_integer_values(stored[0], self.intern) if stored is not None else None
            if value is None or len(value) != 1:
                return None
            integers.append(value[0])
        start, step = integers
        return (start, step) if step else None

    def _start_cursor(
        self, state: _State, site: cfg.StmtId, iterator: ids.AtomId, field: str, value: _Val
    ) -> _IterationStep:
        state = self._write_iteration_field(state, iterator, field, value, site)
        state = self._write_iteration_field(state, iterator, "position", self._literal(0), site)
        return ls.record_allocation(state, iterator), _Val.from_exact_atom(iterator), False

    def _next_range(
        self,
        state: _State,
        site: cfg.StmtId,
        owner: ids.AtomId,
        stop: _Val,
        stride: tuple[int, int],
        default: _Val | None,
    ) -> _IterationStep | None:
        bounds = self._range_cursor(state, owner, stop)
        if bounds is None:
            return None
        positions, end = bounds
        start, step = stride
        advance = (
            advance_range_cursor(positions, end, default, self.intern, self.norm)
            if stride == (0, 1)
            else self._indexed_cursor_step(
                positions, end, default, lambda pos: self._literal(start + pos * step)
            )
        )
        return self._finish_cursor_step(state, site, owner, end, advance, default)

    def _range_cursor(
        self, state: _State, owner: ids.AtomId, stop: _Val
    ) -> tuple[tuple[int, ...], int] | None:
        positions = self._iterator_positions(state, owner)
        ends = exact_integer_values(stop, self.intern)
        if positions is None or ends is None or len(ends) != 1:
            return None
        end = ends[0]
        return (positions, end) if all(0 <= pos <= end for pos in positions) else None

    def _iterator_positions(self, state: _State, owner: ids.AtomId) -> tuple[int, ...] | None:
        stored = state.heap_ver_map.get(ls.FieldSlotKey(owner, "iterator", "position"))
        return exact_integer_values(stored[0], self.intern) if stored is not None else None

    def _finish_cursor_step(
        self,
        state: _State,
        site: cfg.StmtId,
        owner: ids.AtomId,
        end: int,
        step: tuple[_Val, _Val, bool],
        default: _Val | None,
    ) -> _IterationStep:
        normal, cursor, stopped = step
        if normal == _Val.bottom():
            return self._stop_iteration(state, site)
        updated = self._write_iteration_field(state, owner, "position", cursor, site)
        if stopped and default is None:
            exhausted, _, error = self._stop_iteration(state, site)
            assert isinstance(error, _Raised)
            exhausted = self._write_iteration_field(
                exhausted, owner, "position", self._literal(end), site
            )
            return updated, normal, replace(error, has_normal=True, committed=exhausted)
        return updated, normal, False

    def _tuple_iterator_row(self, state: _State, owner: ids.AtomId) -> tuple[_Val, ...] | None:
        atom = self.intern.get_atom(owner)
        if (atom.kind, atom.qualname, atom.class_qualname) != (
            ids.AtomKind.INSTANCE,
            "builtins.tuple",
            "builtins.tuple",
        ) or atom.alloc_stmt_id is None:
            return None
        if state.alloc_counts.get(owner) is not ls.AllocCount.ONE:
            return None
        shape = state.tuple_map.get(owner)
        if shape is None or shape.summary is not None or len(shape.exact_alts) != 1:
            return None
        row = shape.exact_alts[0].elems
        # Exhaustion releases the backing tuple and must not run element finalizers.
        return row if all(map(self._literal_support, row)) else None

    def _tuple_iteration(
        self,
        state: _State,
        site: cfg.StmtId,
        owner: ids.AtomId,
        advance: bool,
        default: _Val | None,
    ) -> _IterationStep | None:
        atom = self.intern.get_atom(owner)
        if atom.class_qualname == _TUPLE_ITERATOR:
            source = self._tuple_iterator_source(state, owner, atom)
            if source is None:
                return None
            if advance:
                return self._advance_tuple(state, site, owner, source, default)
            return state, _Val.from_exact_atom(owner), False
        if advance or self._tuple_iterator_row(state, owner) is None:
            return None
        iterator = self._instance_atom(_TUPLE_ITERATOR, site)
        if state.alloc_counts.get(iterator, ls.AllocCount.ZERO) is not ls.AllocCount.ZERO:
            return None
        return self._start_cursor(state, site, iterator, "source", _Val.from_exact_atom(owner))

    def _tuple_iterator_source(
        self, state: _State, owner: ids.AtomId, atom: ids.AtomDescriptor
    ) -> tuple[_Val, ...] | None:
        if (
            atom.kind is not ids.AtomKind.INSTANCE
            or atom.qualname != _TUPLE_ITERATOR
            or atom.alloc_stmt_id is None
            or state.alloc_counts.get(owner) is not ls.AllocCount.ONE
            or ls.FieldSlotKey(owner, "any_key", "*") in state.heap_ver_map
        ):
            return None
        field = state.heap_ver_map.get(ls.FieldSlotKey(owner, "iterator", "source"))
        source = ls._unique_exact(field[0]) if field is not None else None
        return self._tuple_iterator_row(state, source) if source is not None else None

    def _advance_tuple(
        self,
        state: _State,
        site: cfg.StmtId,
        owner: ids.AtomId,
        row: tuple[_Val, ...],
        default: _Val | None,
    ) -> _IterationStep | None:
        end = len(row)
        positions = self._iterator_positions(state, owner)
        if positions is None or any(not 0 <= position <= end for position in positions):
            return None
        step = self._indexed_cursor_step(positions, end, default, row.__getitem__)
        return self._finish_cursor_step(state, site, owner, end, step, default)

    def _indexed_cursor_step(
        self,
        positions: tuple[int, ...],
        end: int,
        default: _Val | None,
        at: Callable[[int], _Val],
    ) -> tuple[_Val, _Val, bool]:
        normal = cursor = _Val.bottom()
        for position in positions:
            if position < end:
                normal = normal.join(at(position), self.norm)
                cursor = cursor.join(self._literal(position + 1), self.norm)
        stopped = end in positions
        if stopped and default is not None:
            normal = normal.join(default, self.norm)
            cursor = cursor.join(self._literal(end), self.norm)
        return normal, cursor, stopped

    def _builtin_iteration(
        self,
        state: _State,
        site: cfg.StmtId,
        owner: ids.AtomId,
        advance: bool,
        default: _Val | None,
    ) -> _IterationStep | None:
        ranged = self._range_iteration(state, site, owner, advance=advance, default=default)
        if (
            ranged is not None
            or self.options.container_domain_level
            is not ContainerDomainLevel.FULL_VIEWS_AND_ITERATORS
            or (default is not None and not self._literal_support(default))
        ):
            return ranged
        return self._tuple_iteration(state, site, owner, advance, default)

    def _call_iteration_builtin(
        self, state: _State, caller: _Scope, stmt: ir.IRCallStmt
    ) -> tuple[_State, _Raises]:
        advance = stmt.func_var == "next"
        args = stmt.pos_args
        if stmt.kw_args or len(args) not in ((1, 2) if advance else (1,)):
            return self._open_effect(state, caller, stmt)
        if any(is_starred for _, is_starred in args):
            return self._open_effect(state, caller, stmt)
        default = self.read(state, caller, args[1][0], stmt.stmt_id) if len(args) == 2 else None
        if default is not None and (default == _Val.bottom() or not default.is_closed_exact()):
            return self._open_effect(state, caller, stmt)
        return self._iterate(state, caller, stmt, args[0][0], advance=advance, default=default)

    def _generator_atom(self, qualname: str, site: cfg.StmtId | None) -> ids.AtomId:
        return self.intern.intern_atom(
            ids.AtomDescriptor(ids.AtomKind.GENERATOR, qualname, site, "builtins.generator")
        )

    def _create_generator(
        self, state: _State, caller: _Scope, stmt: ir.IRCallStmt, body: _Scope, bound: _State
    ) -> _State:
        if stmt.target is None:
            return state
        generator = self._generator_atom(body.qualname, stmt.stmt_id)
        activated = _create_activation(state, body, generator, bound)
        return self.write(activated, caller, stmt.target, _Val.from_exact_atom(generator))

    def _create_context(self, state: _State, caller: _Scope, stmt: ir.IRCallStmt) -> _State | None:
        factory = self.context_factory
        if factory is None or stmt.func_var != factory[0]:
            return None
        if self.graph is None or stmt.target is None:
            return None
        body = factory[1]
        slot = self.intern.intern_slot(ids.make_anchor_slot_desc(stmt.stmt_id))
        candidates = self.graph.get_slot_val(slot)
        wrapper = ids.AtomDescriptor(
            ids.AtomKind.INSTANCE, body.qualname, stmt.stmt_id, _SYNC_CONTEXT
        )
        manager = self.intern.intern_atom(wrapper)
        if not candidates.v_exact.contains(manager):
            return None
        bound = self._bind_call(state, caller, stmt, body)
        if bound is None:
            return None
        generator = self._generator_atom(wrapper.qualname, wrapper.alloc_stmt_id)
        state = _create_activation(ls.record_allocation(state, manager), body, generator, bound)
        return self.write(state, caller, stmt.target, _Val.from_exact_atom(manager))

    def _code_may_change(self, state: _State, target: ids.AtomId) -> bool:
        fields = (
            ls.FieldSlotKey(target, "attr", "__code__"),
            ls.FieldSlotKey(target, "any_key", "*"),
        )
        if any(field in state.heap_ver_map for field in fields):
            return True
        if self.graph is None:
            return True
        slots = (
            self.intern.intern_slot(ids.make_field_slot_desc(target, name))
            for name in ("__code__", None)
        )
        return any(self.graph.get_slot_val(slot) != _Val.bottom() for slot in slots)

    def _bind_call(
        self,
        state: _State,
        caller: _Scope,
        stmt: ir.IRCallStmt,
        callee: _Scope,
        *,
        receiver: ids.AtomId | None = None,
    ) -> _State | None:
        return transfer_calls_bind.exec_bind_call(
            self, state, caller, stmt, callee, receiver=receiver
        )

    def fresh_frame(self, state: _State, scope: _Scope, site: cfg.StmtId) -> _State:
        """Make uninitialized locals explicit so joins cannot certify a missing binding."""
        clean = interproc.discard_scope_frame(_trace_only_guards(state), scope.scope_id)
        unbound = _port(self.intern, ids.OpenPortKind.UNBOUND_LOCAL, site)
        for name in sorted(scope.local_vars - scope.global_vars):
            clean = self.write(clean, scope, name, unbound)
        return clean

    def _apply_call(
        self,
        state: _State,
        caller: _Scope,
        stmt: ir.IRCallStmt,
        callee: cfg.ScopeId,
        summary: interproc.FunctionTransferSummary,
    ) -> tuple[_State, _Raises]:
        return transfer_calls_bind.exec_apply_call(self, state, caller, stmt, callee, summary)

    def _access(self, state: _State, scope: _Scope, stmt: _AttributeStmt) -> tuple[_State, _Raises]:
        site = stmt.stmt_id
        read = partial(self.read, state, scope, site=site)
        match stmt:
            case ir.IRStoreAttr(base_var=base, attr_name=attr, value_var=operand):
                state = replace(state, dict_map=ImmutableMap.empty())
                return self.store(state, read(base), attr, None, read(operand), site)
            case ir.IRStoreSubscr():
                return self._store_subscript(state, scope, stmt)
            case ir.IRLoadAttr():
                bound = (
                    self._read_native_string_format(state, scope, stmt)
                    if stmt.attr_name == "format"
                    else self._read_native_list_append(state, scope, stmt)
                )
                if bound is not None:
                    return bound, False
                state = replace(state, dict_map=ImmutableMap.empty())
                if self.symbols is None:
                    return self._open_effect(state, scope, stmt)
                value, may_throw = LocalMetaInterpreter().resolve_attribute_read(
                    read(stmt.base_var), stmt.attr_name, state, self.symbols, self.intern, self.norm
                )
                if may_throw:
                    state = ls.weaken_allocations(state)
                    value = value.join(self.opened(site), self.norm)
                return self.write(state, scope, stmt.target, value), may_throw
        assert_never(stmt)

    def _read_native_string_format(
        self, state: _State, scope: _Scope, stmt: ir.IRLoadAttr
    ) -> _State | None:
        if not self._registered_string_format_load(scope, stmt):
            return None
        local = state.env_map.get((scope.scope_id, stmt.base_var))
        owner = ls._unique_exact(local) if local is not None else None
        if owner is None:
            return None
        receiver = self.intern.get_atom(owner)
        template = receiver.const_val
        if receiver.kind is not ids.AtomKind.CONST_STR or type(template) is not str:
            return None
        method = ids.AtomDescriptor(
            ids.AtomKind.BUILTIN_FUNC, _STR_FORMAT, stmt.stmt_id, receiver_atom=owner
        )
        atom = self.intern.intern_atom(method)
        self.string_format_bindings[scope.scope_id, atom] = template
        return self.write(state, scope, stmt.target, _Val.from_exact_atom(atom))

    def _registered_string_format_load(self, scope: _Scope, stmt: ir.IRLoadAttr) -> bool:
        # Keep provenance inside the actual function frame and its registered IR.
        # The coarse frame can import global facts without a valid execution order.
        names = scope.local_vars
        if self.symbols is None or scope.kind is not ir.ScopeKind.FUNCTION:
            return False
        if (scope.global_vars and not self.strict_frame) or _has_untracked_bindings(scope):
            return False
        return (
            self.symbols.get_scope_unit(scope.scope_id) is scope
            and {stmt.target, stmt.base_var} <= names
            and any(candidate is stmt for candidate in scope.stmts)
        )

    def _read_native_list_append(
        self, state: _State, scope: _Scope, stmt: ir.IRLoadAttr
    ) -> _State | None:
        if (
            stmt.attr_name != "append"
            or self.options.container_domain_level is ContainerDomainLevel.HEAP_SLOTS_ONLY
        ):
            return None
        receiver = state.env_map.get((scope.scope_id, stmt.base_var))
        owner = self._closed_sequence_owner(receiver, "builtins.list")
        if owner is None or self._list_shape(state, owner) is None:
            return None
        binding = self._global_list_append_binding(scope, stmt, owner)
        if binding is None:
            return None
        # Preserve the actual loaded method's receiver in the local allocation namespace.
        local = replace(binding, receiver_atom=owner, alloc_stmt_id=stmt.stmt_id)
        target = _Val.from_exact_atom(self.intern.intern_atom(local))
        return self.write(state, scope, stmt.target, target)

    def _global_list_append_binding(
        self, scope: _Scope, stmt: ir.IRLoadAttr, owner: ids.AtomId
    ) -> ids.AtomDescriptor | None:
        if self.graph is None or stmt.attr_name != "append":
            return None
        slot = self.intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, stmt.target))
        value = self.graph.get_slot_val(slot)
        if not value.is_closed_exact():
            return None
        site = self.intern.get_atom(owner).alloc_stmt_id
        matches: list[ids.AtomDescriptor] = []
        for raw in value.v_exact:
            method = self.intern.get_atom(ids.AtomId(raw))
            receiver = self._list_append_receiver(method)
            if receiver is None or method.alloc_stmt_id is not None:
                return None
            receiver_desc = self.intern.get_atom(receiver)
            if (receiver_desc.kind, receiver_desc.class_qualname, receiver_desc.alloc_stmt_id) == (
                ids.AtomKind.INSTANCE,
                "builtins.list",
                site,
            ):
                matches.append(method)
        return matches[0] if len(matches) == 1 else None

    def _super_operand(
        self,
        state: _State,
        scope: _Scope,
        name: str,
        site: cfg.StmtId,
        *,
        compiler_class: bool = False,
    ) -> _Val:
        bindings = scope.free_bindings
        if not compiler_class:
            bindings += scope.cell_bindings
        binding = dict(bindings).get(name)
        if binding is None:
            return self.opened(site) if compiler_class else self.read(state, scope, name, site)
        entry = state.cell_map.get(binding)
        local = state.env_map.get((scope.scope_id, name))
        if entry is None or (local is not None and local != entry[0]):
            return self.opened(site)
        return entry[0]

    def _invalid_super_class(self, defining: _Val, receiver: _Val) -> bool:
        atom = ls._unique_exact(defining)
        if atom is None or ls._unique_exact(receiver) is None:
            return False
        return self.intern.get_atom(atom).kind in _LITERAL_VALUE_KINDS

    def _unknown_protocol_effects(
        self,
        state: _State,
        scope: _Scope,
        site: cfg.StmtId,
        *,
        include_local_bindings: bool = False,
    ) -> _State:
        state = _trace_only_guards(state)
        unknown = _port(self.intern, ids.OpenPortKind.EXTERNAL_MUT, site)
        heap = state.heap_ver_map
        event = ImmutableSet.singleton(ls.WriteEventId(site))
        owners = {key.owner_atom for key, _ in heap.items()}
        owners.update(state.alloc_counts.keys())
        owners.update(state.live_class_map.keys())
        for owner in sorted(owners):
            key = ls.FieldSlotKey(owner, "any_key", "*")
            previous, events = heap.get(key) or (_Val.bottom(), ImmutableSet.empty())
            heap = heap.put(key, (previous.join(unknown, self.norm), events.union(event)))
        cells = immutable_map_from_pairs(
            (cell, (value.join(unknown, self.norm), events.union(event)))
            for cell, (value, events) in state.cell_map.items()
        )
        volatile = scope.global_vars | scope.cell_vars | scope.free_vars
        env = immutable_map_from_pairs(
            (
                (sid, name),
                value.join(unknown, self.norm)
                if include_local_bindings or sid != scope.scope_id or name in volatile
                else value,
            )
            for (sid, name), value in state.env_map.items()
        )
        return ls.weaken_allocations(
            replace(
                state,
                heap_ver_map=heap,
                env_map=env,
                cell_map=cells,
                dict_map=ImmutableMap.empty(),
                scalar_map=ImmutableMap.empty(),
            )
        )

    def _super_transfer(
        self, state: _State, scope: _Scope, stmt: ops.IRSuperResolve
    ) -> tuple[_State, _Raises]:
        site = stmt.stmt_id
        implicit = stmt.current_cls_var == "__class__"
        defining = self._super_operand(
            state, scope, stmt.current_cls_var, site, compiler_class=implicit
        )
        receiver = self._super_operand(state, scope, stmt.self_or_cls_var, site)
        if self._invalid_super_class(defining, receiver):
            name = "RuntimeError" if implicit else "TypeError"
            return state, _Raised(self._error_value(frozenset({name}), site), False)
        value = _Val(omega_open=defining.omega_open.union(receiver.omega_open))
        may_raise = True
        if self.symbols is not None:
            value, may_raise = LocalMetaInterpreter().resolve_super(
                defining, receiver, state, self.symbols, self.intern, self.norm, site=site
            )
        if not may_raise:
            return self.write(state, scope, stmt.target, value), False
        # A failed subtype test may invoke user code through receiver.__class__.
        affected = self._unknown_protocol_effects(state, scope, site)
        raised = self.opened(site)
        normal = self.write(affected, scope, stmt.target, value.join(raised, self.norm))
        return normal, _Raised(raised, True, affected)

    def _with_transfer(
        self, state: _State, scope: _Scope, stmt: ops.IRWithEnter | ops.IRWithExit
    ) -> tuple[_State, _Raises]:
        site = stmt.stmt_id
        manager = self.read(state, scope, stmt.ctx_var, site)
        driven = self._drive_context(state, scope, stmt, manager)
        if driven is not None:
            return driven, False
        if self._non_manager(state, manager):
            return state, _Raised(self._error_value(frozenset({"TypeError"}), site), False)
        result = error = self.opened(site)
        affected = self._unknown_protocol_effects(state, scope, site)
        normal = affected
        if isinstance(stmt, ops.IRWithEnter) and stmt.as_target is not None:
            normal = self.write(affected, scope, stmt.as_target, result)
        if isinstance(stmt, ops.IRWithExit) and stmt.exc_var is not None:
            error = error.join(self.read(state, scope, stmt.exc_var, site), self.norm)
            normal = replace(
                affected, env_map=affected.env_map.remove((scope.scope_id, "$exception"))
            )
        if stmt.is_async:
            return normal, _Suspension(result, affected, error)
        return normal, _Raised(error, True, affected)

    def _drive_context(
        self, state: _State, caller: _Scope, stmt: ops.IRWithEnter | ops.IRWithExit, value: _Val
    ) -> _State | None:
        factory, manager = self.context_factory, ls._unique_exact(value)
        if factory is None or manager is None or stmt.is_async:
            return None
        if isinstance(stmt, ops.IRWithExit) and stmt.exc_var is not None:
            return None
        wrapper = self.intern.get_atom(manager)
        body = factory[1]
        if (wrapper.kind, wrapper.qualname, wrapper.class_qualname) != (
            ids.AtomKind.INSTANCE,
            body.qualname,
            _SYNC_CONTEXT,
        ):
            return None
        generator = self._generator_atom(wrapper.qualname, wrapper.alloc_stmt_id)
        return self._resume_context(state, caller, stmt, body, generator)

    def _resume_context(
        self,
        state: _State,
        caller: _Scope,
        stmt: ops.IRWithEnter | ops.IRWithExit,
        body: _Scope,
        generator: ids.AtomId,
    ) -> _State | None:
        entering = isinstance(stmt, ops.IRWithEnter)
        required = ls.GenPhaseKind.CREATED if entering else ls.GenPhaseKind.SUSPENDED
        if not _single_context_phase(state, generator, required):
            return None
        execution = replace(self, incomplete=False, writes={})
        value, outcomes = step_generator_protocol(
            generator, "enter_or_next", state, body, self.norm, execution=execution
        )
        if execution.incomplete:
            return None
        stepped = _closed_context_exit(value, outcomes, entering)
        if stepped is None:
            return None
        updated = self._commit_generator_step(state, body, stepped, execution)
        if isinstance(stmt, ops.IRWithEnter) and stmt.as_target is not None:
            updated = self.write(updated, caller, stmt.as_target, value)
        return updated

    def _commit_generator_step(
        self, original: _State, body: _Scope, stepped: _State, execution: _Transfer
    ) -> _State:
        for event, written in execution.writes.items():
            self.writes[event] = self.writes.get(event, _Val.bottom()).join(written, self.norm)
        return interproc.project_call_exit(stepped, body.scope_id, original)

    def _iterate(
        self,
        state: _State,
        scope: _Scope,
        stmt: ops.IRUnaryOp | ir.IRCallStmt,
        operand: str,
        *,
        advance: bool,
        default: _Val | None = None,
    ) -> tuple[_State, _Raises]:
        receiver = self.read(state, scope, operand, stmt.stmt_id)
        generator = ls._unique_exact(receiver)
        if generator is None:
            return self._open_effect(state, scope, stmt)
        builtin = self._builtin_iteration(state, stmt.stmt_id, generator, advance, default)
        if builtin is not None:
            updated, value, raised = builtin
            if isinstance(raised, _Raised) and isinstance(stmt, ops.IRUnaryOp):
                raised = replace(raised, compiler_exhaustion=stmt)
            return self._bind_optional_result(updated, scope, stmt.target, value), raised
        body = self._active_generator_body(state, generator)
        if body is None:
            return self._open_effect(state, scope, stmt)
        if not advance:
            return self._bind_optional_result(state, scope, stmt.target, receiver), False
        result = self._next_generator(state, stmt.stmt_id, body, generator)
        if result is None:
            affected = self._unknown_protocol_effects(state, scope, stmt.stmt_id)
            return self._open_effect(affected, scope, stmt)
        updated, value, stopped = result
        if stopped and default is not None:
            return self._bind_optional_result(updated, scope, stmt.target, default), False
        return self._bind_optional_result(updated, scope, stmt.target, value), stopped

    def _bind_optional_result(
        self, state: _State, scope: _Scope, target: str | None, value: _Val | None
    ) -> _State:
        return (
            self.write(state, scope, target, value)
            if target is not None and value is not None
            else state
        )

    def _active_generator_body(self, state: _State, generator: ids.AtomId) -> _Scope | None:
        descriptor = self.intern.get_atom(generator)
        if self.symbols is None or descriptor.kind is not ids.AtomKind.GENERATOR:
            return None
        if generator not in state.gen_phase_map:
            return None
        definition = self.symbols.resolve_qualname(descriptor.qualname)
        return self.generator_scopes.get(definition) if definition is not None else None

    def _next_generator(
        self,
        state: _State,
        site: cfg.StmtId,
        body: _Scope,
        generator: ids.AtomId,
    ) -> _IterationStep | None:
        phase = _single_activation_phase(state, generator)
        if phase is None:
            return None
        if phase.phase is ls.GenPhaseKind.EXHAUSTED:
            return self._stop_iteration(state, site)
        execution = replace(self, incomplete=False, writes={})
        value, outcomes = step_generator_protocol(
            generator, "enter_or_next", state, body, self.norm, execution=execution
        )
        if execution.incomplete or outcomes.exception is not None:
            return None
        if outcomes.suspended_yield is None:
            if outcomes.normal is None:
                return None
            completed = self._commit_generator_step(state, body, outcomes.normal, execution)
            return self._stop_iteration(completed, site)
        if outcomes.normal is not None or value == _Val.bottom() or not value.is_closed_exact():
            return None
        updated = self._commit_generator_step(state, body, outcomes.suspended_yield, execution)
        return updated, value, False

    def _stop_iteration(self, state: _State, site: cfg.StmtId) -> _IterationStep:
        return (
            state,
            None,
            _Raised(self._error_value(frozenset({"StopIteration"}), site), False, state),
        )

    def _non_manager(self, state: _State, manager: _Val) -> bool:
        return manager.is_closed_exact() and all(
            self.intern.get_atom(ids.AtomId(atom)).kind in _LITERAL_VALUE_KINDS
            or ids.AtomId(atom) in state.tuple_map
            or ids.AtomId(atom) in state.dict_map
            for atom in manager.v_exact
        )

    def _copy_capture(
        self, state: _State, scope: _Scope, stmt: ir.IRCopyVar
    ) -> tuple[_State, _Raises]:
        name, site = stmt.source, stmt.stmt_id
        binding = scope.scope_id, name
        if not stmt.may_read_unbound or binding in self.entry_parameters:
            return self.write(state, scope, stmt.target, self.read(state, scope, name, site)), False
        local = scope.kind is ir.ScopeKind.FUNCTION and name in scope.local_vars
        local = local and name not in (scope.global_vars | scope.free_vars)
        if self.strict_frame and local and name not in scope.cell_vars:
            return self._strict_local_capture(state, scope, stmt)
        error = "UnboundLocalError" if local else "NameError"
        raised = self._error_value(frozenset({error}), site)
        normal = self.write(state, scope, stmt.target, self.read(state, scope, name, site))
        return normal, _Raised(raised, has_normal=True)

    def _strict_local_capture(
        self, state: _State, scope: _Scope, stmt: ir.IRCopyVar
    ) -> tuple[_State, _Raises]:
        binding = state.env_map.get((scope.scope_id, stmt.source))
        if binding is None:
            raised = self._error_value(frozenset({"UnboundLocalError"}), stmt.stmt_id)
            return state, _Raised(raised, has_normal=False)
        missing = bitset_from_ints(
            port
            for port in binding.omega_open
            if self.intern.get_port(ids.PortId(port)).kind is ids.OpenPortKind.UNBOUND_LOCAL
        )
        value = replace(binding, omega_open=binding.omega_open.difference(missing))
        if missing.is_empty():
            self.incomplete |= not value.is_closed_exact()
            return self.write(state, scope, stmt.target, value), False
        raised = self._error_value(frozenset({"UnboundLocalError"}), stmt.stmt_id)
        if value == _Val.bottom():
            return state, _Raised(raised, has_normal=False)
        self.incomplete |= not value.is_closed_exact()
        return self.write(state, scope, stmt.target, value), _Raised(raised, has_normal=True)

    def _define_plain_class(
        self, state: _State, scope: _Scope, stmt: ir.IRClassDef
    ) -> tuple[_State, _Raises]:
        if self.symbols is None:
            return self._open_effect(state, scope, stmt)
        body = self.symbols.get_scope_unit(stmt.child_scope_id)
        atom = self.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, body.qualname))
        proof = self.plain_classes.get(atom)
        local = (
            proof is not None
            and proof.definition == stmt
            and self.plain_class_entry == scope.scope_id
        )
        if not local and not (
            self._pristine_direct_entry(scope) and _literal_class_body(stmt, body, scope.scope_id)
        ):
            return self._open_effect(state, scope, stmt)
        if atom in state.alloc_counts:
            return self._open_effect(state, scope, stmt)
        created = LocalMetaInterpreter().materialize_metaclass_effects(
            atom,
            stmt,
            state,
            self.symbols,
            self.intern,
            self.norm,
            namespace_metadata_complete=True,
        )
        created = ls.record_allocation(created, atom)
        return self.write(created, scope, stmt.target_var, _Val.from_exact_atom(atom)), False

    def _define_inert_hook(
        self, state: _State, scope: _Scope, stmt: ir.IRFuncDef | ir.IRImportStmt
    ) -> tuple[_State, _Raises]:
        hook = self.plain_module_hook
        if isinstance(stmt, ir.IRFuncDef) and hook is not None:
            owner, declaration, atom = hook
            if (scope.scope_id, stmt.stmt_id) == (owner, declaration):
                bound = self.write(state, scope, stmt.target_var, _Val.from_exact_atom(atom))
                return bound, False
        return self._open_effect(state, scope, stmt)

    def _allocate(
        self, state: _State, scope: _Scope, stmt: ir.IRAllocObj
    ) -> tuple[_State, _Raises]:
        kind = stmt.alloc_kind
        if kind in ("tuple", "list"):
            return self._allocate_sequence(state, scope, stmt)
        if kind == "dict":
            return self._allocate_dict(state, scope, stmt)
        if stmt.elem_vars or stmt.key_vars:
            return self._open_effect(state, scope, stmt)
        atom = self._instance_atom(f"builtins.{kind}", stmt.stmt_id)
        state = ls.record_allocation(state, atom)
        return self.write(state, scope, stmt.target, _Val.from_exact_atom(atom)), False

    def _selector_members(self, state: _State, selector: _Val) -> tuple[_Val, ...] | None:
        atom = ls._unique_exact(selector)
        if atom is None:
            return None
        if not self._selector_tuple(atom):
            return (selector,)
        shape = state.tuple_map.get(atom)
        if shape is None or shape.summary is not None or len(shape.exact_alts) != 1:
            return None
        return shape.exact_alts[0].elems

    def _selector_tuple(self, atom: ids.AtomId) -> bool:
        descriptor = self.intern.get_atom(atom)
        site = descriptor.alloc_stmt_id
        return site is not None and descriptor == ids.AtomDescriptor(
            ids.AtomKind.INSTANCE, "builtins.tuple", site, "builtins.tuple"
        )

    def _selector_member(self, value: _Val) -> str | Literal[False] | None:
        atom = ls._unique_exact(value)
        if atom is None:
            return None
        descriptor = self.intern.get_atom(atom)
        if descriptor.kind in _LITERAL_VALUE_KINDS or self._selector_tuple(atom):
            return False
        canonical = ids.AtomDescriptor(ids.AtomKind.CLASS, descriptor.qualname)
        if descriptor not in (canonical, replace(canonical, class_qualname=canonical.qualname)):
            return None
        namespace, _, name = descriptor.qualname.rpartition(".")
        if namespace == "builtins" and name in _SELECTOR_EXCEPTION_NAMES:
            symbols = self.symbols
            if symbols is not None and "builtins" not in symbols.all_module_qualnames():
                return name
        return None

    def _evaluated_selector_value(
        self, state: _State, pending: _Val, selector: _Val
    ) -> _Val | Literal[False] | None:
        members = self._selector_members(state, selector)
        if members is None:
            return None
        classes = tuple(map(self._selector_member, members))
        if any(member is False for member in classes):
            return False
        atom = ls._unique_exact(pending)
        if atom is None or atom in state.live_class_map or None in classes:
            return None
        error = self.intern.get_atom(atom)
        if error.alloc_stmt_id is None or error != ids.AtomDescriptor(
            ids.AtomKind.INSTANCE, error.qualname, error.alloc_stmt_id, error.qualname
        ):
            return None
        ancestry = _builtin_exception_ancestry(error)
        if ancestry is None:
            return None
        return pending if not ancestry.isdisjoint(classes) else self._literal(None)

    def _catch(self, state: _State, scope: _Scope, stmt: ir.IRCatchExc) -> tuple[_State, _Raises]:
        target, site = stmt.target_var, stmt.stmt_id
        if not stmt.caught_type_vars:
            if target is None:
                return state, False
            error = self.read(state, scope, "$exception", site)
            return self.write(state, scope, target, error), False
        pending = state.env_map.get((scope.scope_id, "$exception")) or _Val.bottom()
        if (
            target is not None
            and site in self.evaluated_catches
            and (
                self.options.exception_precision_mode
                is ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
            )
        ):
            selector = (
                state.env_map.get((scope.scope_id, stmt.caught_type_vars[0])) or _Val.bottom()
            )
            selected = self._evaluated_selector_value(state, pending, selector)
            if selected is False:
                raised, value = self._allocate_builtin_exception(state, "TypeError", site)
                return state, _Raised(value, False, raised, builtin=True)
            if selected is not None:
                return self.write(state, scope, target, selected), False
        unknown = self.opened(site)
        possible = pending.join(self._literal(None), self.norm).join(unknown, self.norm)
        normal = self.write(state, scope, target, possible) if target is not None else state
        return normal, _Raised(unknown, True, state)

    def _plain_transfer(
        self, state: _State, scope: _Scope, stmt: _PlainStmt
    ) -> tuple[_State, _Raises]:
        if isinstance(stmt, _AttributeStmt):
            return self._access(state, scope, stmt)
        match stmt:
            case ops.IRSuperResolve():
                return self._super_transfer(state, scope, stmt)
            case ir.IRCopyVar():
                return self._copy_capture(state, scope, stmt)
            case ir.IRAssignConst(target=target, lit_val=literal):
                return self.write(state, scope, target, self._literal(literal)), False
            case ir.IRCatchExc():
                return self._catch(state, scope, stmt)
            case ir.IRClassDef():
                return self._define_plain_class(state, scope, stmt)
            case ir.IRImportStmt() | ir.IRFuncDef():
                return self._define_inert_hook(state, scope, stmt)
            case ir.IRCallStmt():
                return self._call_or_construct_exception(state, scope, stmt)
        assert_never(stmt)

    def transfer(self, state: _State, scope: _Scope, stmt: _Stmt) -> tuple[_State, _Raises]:
        state = self._before_guarded_transfer(state, scope, stmt)
        if isinstance(stmt, _Terminal | ir.IRGoto):
            return state, False
        if isinstance(stmt, ScalarInstruction):
            return self._scalar_transfer(state, scope, stmt)
        if isinstance(stmt, ir.IRAllocObj):
            return self._allocate(state, scope, stmt)
        if isinstance(stmt, ir.IRLoadSubscr):
            return self._subscript(state, scope, stmt)
        if isinstance(stmt, ops.IRUnpackSeq):
            return self._unpack(state, scope, stmt)
        if isinstance(stmt, ops.IRYieldFromStmt):
            return self._delegate(state, scope, stmt)
        if isinstance(stmt, ops.IRWithEnter | ops.IRWithExit):
            return self._with_transfer(state, scope, stmt)
        if isinstance(stmt, _PlainStmt):
            return self._plain_transfer(state, scope, stmt)
        assert_never(stmt)

    def _before_guarded_transfer(self, state: _State, scope: _Scope, stmt: _Stmt) -> _State:
        if _has_signed_history(state) and not self._passes_signed_history(state, scope, stmt):
            return _trace_only_guards(state)
        return state

    def _passes_signed_history(self, state: _State, scope: _Scope, stmt: _Stmt) -> bool:
        if isinstance(stmt, _Terminal | ir.IRGoto):
            return True
        if isinstance(stmt, ops.IRBinOp):
            return (
                stmt.op in (ops.BinOpKind.IS, ops.BinOpKind.IS_NOT)
                or stmt.stmt_id in self.signed_comparisons
            )
        if not isinstance(stmt, ir.IRAssignConst | ir.IRCopyVar):
            return False
        if isinstance(stmt, ir.IRAssignConst) and stmt.target.startswith("$"):
            return True  # Compiler bookkeeping does not overwrite an authored binding.
        previous = state.env_map.get((scope.scope_id, stmt.target))
        if previous is None:
            return stmt.target not in _parameter_names(scope)
        # Discarding an arbitrary prior object can execute its finalizer.
        return previous.is_closed_exact() and all(
            self.intern.get_atom(ids.AtomId(atom)).kind in _LITERAL_VALUE_KINDS
            for atom in previous.v_exact
        )


def replay_local_stmt(
    state: _State,
    scope: _Scope,
    stmt: _Stmt,
    symbols: contracts.SymbolIndexView,
    norm: _Norm,
    *,
    options: AbstractInterpOptions | None = None,
) -> _State | None:
    """Replay one normal nonterminal step without global fallback for a loop proof."""
    if isinstance(stmt, _Terminal):
        return None
    machine = _Transfer(norm._intern, norm, symbols, options=options or AbstractInterpOptions())
    object.__setattr__(machine, 'allow_multikey_dict', True)
    if isinstance(stmt, ops.IRBinOp) and is_comparison_operator(stmt.op) and stmt in scope.stmts:
        machine.signed_comparisons = _replay_comparisons(scope, symbols)
    result, throws = machine.transfer(state, scope, stmt)
    return None if throws or machine.incomplete else result


def _range_iterator_owner(
    state: _State, scope: _Scope, operand: str, intern: ids.SessionInternTable
) -> ids.AtomId | None:
    receiver = state.env_map.get((scope.scope_id, operand))
    owner = ls._unique_exact(receiver) if receiver is not None else None
    if owner is None:
        return None
    atom = intern.get_atom(owner)
    iterator_identity = atom.kind, atom.qualname, atom.class_qualname
    if iterator_identity != (ids.AtomKind.INSTANCE, _RANGE_ITERATOR, _RANGE_ITERATOR):
        return None
    return owner if atom.alloc_stmt_id is not None else None


def replay_local_range_next(
    state: _State, scope: _Scope, stmt: ops.IRUnaryOp, norm: _Norm
) -> tuple[_State | None, _State | None] | None:
    """Replay a trusted builtin range/tuple/dict iterator's normal and exhaustion states."""
    if stmt.is_async_iteration or stmt.op is not ops.UnaryOpKind.ITER_NEXT:
        return None
    machine = _Transfer(
        norm._intern,
        norm,
        options=AbstractInterpOptions(
            container_domain_level=ContainerDomainLevel.FULL_VIEWS_AND_ITERATORS
        ),
    )
    owner = _range_iterator_owner(state, scope, stmt.operand_var, norm._intern)
    if owner is None:
        recv = machine.read(state, scope, stmt.operand_var, stmt.stmt_id)
        owner = ls._unique_exact(recv)
    if owner is None:
        return None
    step = machine._builtin_iteration(state, stmt.stmt_id, owner, True, None)
    if step is None:
        return None
    updated, value, stopped = step
    normal = machine._bind_optional_result(updated, scope, stmt.target, value)
    if isinstance(stopped, _Raised):
        assert stopped.committed is not None
        return (normal if stopped.has_normal else None), stopped.committed
    return normal, None


def _compiler_range_stop_edge(
    graph: cfg.ControlFlowGraph,
    block: cfg.BlockId,
    scope: _Scope,
    advance: ops.IRUnaryOp,
) -> cfg.CFGEdge | None:
    failures = graph.succs(block, cfg.EdgeChannel.EXCEPTION)
    if len(failures) == 2:
        catch, uncaught = failures
        if catch.dst == graph.uncaught_exc_exit_block:
            uncaught, catch = catch, uncaught
        stop_names = ("builtins.StopIteration",)
        exits = catch.caught_exc_names, uncaught.dst, uncaught.caught_exc_names
        if exits == (stop_names, graph.uncaught_exc_exit_block, ()):
            origin = ops.iteration_exit_origin(graph, catch.dst, frozenset({block}))
            if origin is None or not origin.stmts or origin.stmts[-1] != advance.stmt_id:
                return None
            if _is_stop_iteration_handler(scope, catch.dst, advance.span):
                return catch
    return None


def _is_stop_iteration_handler(scope: _Scope, block: cfg.BlockId, extent: cfg.SourceSpan) -> bool:
    handler = next((stmt for stmt in scope.stmts if stmt.stmt_id == cfg.StmtId(block)), None)
    match handler:
        case ir.IRCatchExc(
            span=span,
            target_var=None,
            exc_type_vars=("builtins.StopIteration",),
            caught_type_vars=(),
        ):
            return span == extent
    return False


def replay_local_range_edges(
    state: _State,
    scope: _Scope,
    stmt: ops.IRUnaryOp,
    norm: _Norm,
    graph: cfg.ControlFlowGraph,
    block: cfg.BlockId,
    members: frozenset[cfg.BlockId],
) -> tuple[tuple[cfg.CFGEdge, _State], ...]:
    """Bind a range advance to its normal edge and its compiler-created stop handler."""
    if stmt.is_async_iteration:
        raise cfg.LoopReplayUnavailable(f"unproved_range_iterator:{stmt.stmt_id}")
    stop = _compiler_range_stop_edge(graph, block, scope, stmt)
    if stop is None or stop.dst in members:
        raise cfg.LoopReplayUnavailable("unproved_range_exhaustion_exit")
    replay = replay_local_range_next(state, scope, stmt, norm)
    if replay is None:
        raise cfg.LoopReplayUnavailable(f"unproved_range_iterator:{stmt.stmt_id}")
    normal, exhausted = replay
    edges: list[tuple[cfg.CFGEdge, _State]] = []
    if normal is not None:
        edges.extend(
            (edge, normal)
            for edge in graph.succs(block)
            if edge.channel is not cfg.EdgeChannel.EXCEPTION
        )
    if exhausted is not None:
        edges.append((stop, exhausted))
    return tuple(edges)


def _replay_comparisons(scope: _Scope, symbols: contracts.SymbolIndexView) -> frozenset[cfg.StmtId]:
    try:
        graph = symbols.get_cfg(scope.scope_id)
    except KeyError:
        return frozenset()
    guards = tuple(
        edge.guard_spec
        for block in graph.blocks
        for edge in graph.succs(block.block_id)
        if edge.guard_spec is not None
    )
    return signed_comparison_sites(scope, guards)


def step_generator_protocol(
    gen_atom: ids.AtomId,
    action: _Action,
    state: _State,
    gen_scope: _Scope,
    norm: _Norm,
    *,
    execution: _Transfer | None = None,
) -> tuple[_Val, ls.ThreeChannelExit]:
    """Step active continuations and preserve sibling activations at summary allocations."""
    machine = execution or _Transfer(norm._intern, norm)
    created = ls.GenActivationPhase(ls.GenPhaseKind.CREATED)
    phases = state.gen_phase_map.get(gen_atom) or ImmutableSet.singleton(created)
    unique = state.alloc_counts.get(gen_atom) is ls.AllocCount.ONE
    outcomes: dict[_Channel, _State | None] = {"Norm": None, "Exc": None, "Yield": None}
    combined = _Val.bottom()
    for old in phases.to_tuple():
        side_exits: list[_ResumeOutcome] = []
        last = _resume(machine, old, gen_scope, state, action, side_exits)
        for value, stepped, phase, channel in (*side_exits, last):
            next_set = ImmutableSet.singleton(phase)
            merged = next_set if unique and value.is_closed_exact() else phases.union(next_set)
            stepped = replace(stepped, gen_phase_map=stepped.gen_phase_map.put(gen_atom, merged))
            combined = combined.join(value, norm)
            outcomes[channel] = ls.join_local_states(
                outcomes[channel], stepped, norm, opts=machine.options
            )
    return combined, ls.ThreeChannelExit(outcomes["Norm"], outcomes["Exc"], outcomes["Yield"])


def _lexical_loop_marker(
    scope: _Scope, graph: cfg.ControlFlowGraph, header: cfg.BlockId
) -> cfg.SourceSpan | None:
    sites = graph.get_block(header).stmts
    markers = (
        stmt for stmt in scope.stmts if stmt.stmt_id in sites and isinstance(stmt, ir.IRAssignConst)
    )
    marker = next((stmt for stmt in markers if stmt.target == f"$block_{header}"), None)
    return marker.span if marker is not None and marker.span.file_path == scope.file_path else None


def _source_loop_text(
    tree: Module | None, scope: _Scope, graph: cfg.ControlFlowGraph, header: cfg.BlockId
) -> str:
    span = _lexical_loop_marker(scope, graph, header) if tree is not None else None
    if span is None or tree is None:
        return scope.qualname
    location = span.start_line, span.start_col, span.end_line, span.end_col
    matching = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.For | ast.AsyncFor | ast.While)
        and (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset) == location
    ]
    if len(matching) != 1:
        return scope.qualname
    try:
        snippet = ast.unparse(matching[0])
    except RecursionError:
        return scope.qualname
    return snippet if len(snippet) <= 1536 else snippet[:1536] + "\n# Source truncated"


def _module_source(
    scope: _Scope, symbols: contracts.SymbolIndexView, source: Mapping[cfg.ScopeId, Module] | None
) -> Module | None:
    if source is None:
        return None
    while scope.parent_scope_id is not None:
        scope = symbols.get_scope_unit(scope.parent_scope_id)
    return source.get(scope.scope_id)


@dataclass(frozen=True, slots=True)
class _DictArgumentPlan:
    read: ir.IRLoadSubscr
    call: ir.IRCallStmt
    position: int
    field: ls.FieldSlotKey
    entries: Mapping[cfg.BlockId, _State]


_DictArgumentBinding = tuple[cfg.ScopeId, str, _Val]


@dataclass(slots=True)
class _DictArgumentReplay:
    plan: _DictArgumentPlan
    normal_blocks: int = 0
    read_source: tuple[ls.WriteEventId, _Val] | None = None
    binding: _DictArgumentBinding | DictReadArgumentOrigin | None = None


def _call_argument_names(stmts: Iterable[_Stmt]) -> Iterator[str]:
    """Count occurrences in call operand order, including repeated argument names."""
    for stmt in stmts:
        if isinstance(stmt, ir.IRCallStmt):
            yield from (name for name, _ in stmt.pos_args)
            yield from (name for _, name in stmt.kw_args)


@dataclass(frozen=True, slots=True)
class _PartitionRequest:
    query: BackwardSlice
    scope: ir.IRScopeUnit
    graph: cfg.ControlFlowGraph
    view: contracts.PointsToGraphView | None
    intern: ids.SessionInternTable
    norm: _Norm
    options: AbstractInterpOptions
    max_states: int
    target: ids.SlotDescriptor
    initial: _State
    inputs: PartitionInputs
    features: contracts.SliceTelemetryDTO | None

    def matches(self, other: _PartitionRequest) -> bool:
        bound_objects = (
            (self.scope, other.scope),
            (self.graph, other.graph),
            (self.view, other.view),
            (self.intern, other.intern),
            (self.norm, other.norm),
        )
        return (
            self.query == other.query
            and all(original is current for original, current in bound_objects)
            and self.options == other.options
            and self.max_states == other.max_states
            and self.target == other.target
            and self.initial == other.initial
            and self.inputs == other.inputs
            and type(other.features) is contracts.SliceTelemetryDTO
            and self.features == other.features
        )


_PARTITION_RECEIPT_ISSUER = object()


class PartitionReplayUnavailable(Exception):
    """The original applied partition cannot be authenticated for this request."""


class AppliedPartitionDecision:
    """A single replay of a real applied decision on the original scoped input."""

    def __init__(
        self,
        issuer: object,
        request: _PartitionRequest,
        strategy: contracts.PartitionStrategy,
    ) -> None:
        if issuer is not _PARTITION_RECEIPT_ISSUER:
            raise PartitionReplayUnavailable(
                "Only a completed partitioned run can issue a decision"
            )
        self._request, self._strategy = request, strategy
        self._used = False

    def _consume(
        self, request: _PartitionRequest, still_current: Callable[[], bool]
    ) -> contracts.PartitionStrategy:
        if self._used or not self._request.matches(request) or not still_current():
            raise PartitionReplayUnavailable("The applied partition's exact input has changed")
        self._used = True
        return self._strategy


@dataclass(frozen=True, slots=True)
class PartitionReplay:
    """Borrow an applied partition while its caller-owned source and graph proof is valid."""

    decision: AppliedPartitionDecision
    still_current: Callable[[], bool]


def _applied_partition(
    request: _PartitionRequest | None,
    strategy: contracts.PartitionStrategy,
    result: FixpointResult,
) -> AppliedPartitionDecision | None:
    if (
        request is None
        or request.view is None
        or not result.post_fixpoint
        or result.watchdog_hit
        or not result.galois_partitions_applied
        or type(request.features) is not contracts.SliceTelemetryDTO
        or type(strategy) is not contracts.PartitionStrategy
    ):
        return None
    return AppliedPartitionDecision(_PARTITION_RECEIPT_ISSUER, request, strategy)


_CheckAttributeProvider = Callable[
    [contracts.PointsToGraphView, contracts.PointsToGraphView, tuple[ids.PortId, ...]], bool
]
_K = TypeVar("_K", bound=Comparable)
_Item = TypeVar("_Item")


def _project_map(
    source: ImmutableMap[_K, _Item], project: Callable[[_Item], _Item]
) -> ImmutableMap[_K, _Item]:
    pairs = source.items()
    mapped = tuple((key, project(value)) for key, value in pairs)
    if all(before is after for (_, before), (_, after) in zip(pairs, mapped, strict=True)):
        return source
    return immutable_map_from_pairs(
        mapped, prefer_c_hamt=source.backend_kind() is MapBackendKind.C_HAMT
    )


class _ConflictingAttributeOrigin(Exception):
    """An independent use of the destination port prevents local origin substitution."""


@dataclass(frozen=True, slots=True)
class _AttributeOrigin:
    old: ids.PortId
    new: ids.PortId

    def value(self, value: _Val) -> _Val:
        if value.omega_open.contains(self.new):
            raise _ConflictingAttributeOrigin
        if not value.omega_open.contains(self.old):
            return value
        opened = bitset_from_ints(self.new if pid == self.old else pid for pid in value.omega_open)
        return replace(value, omega_open=opened)

    def _entry(self, entry: tuple[_Val, _Item]) -> tuple[_Val, _Item]:
        return self.value(entry[0]), entry[1]

    def _tuple(self, shape: sequence.TupleDisjVal) -> sequence.TupleDisjVal:
        exact = tuple(
            sequence.TupleExact(tuple(map(self.value, alt.elems))) for alt in shape.exact_alts
        )
        tail = shape.summary
        if tail is not None:
            tail = replace(
                tail, prefix=tuple(map(self.value, tail.prefix)), rest=self.value(tail.rest)
            )
        return sequence.TupleDisjVal(exact, tail)

    def _dict_entry(self, entry: dictionaries.DictSlotEntry) -> dictionaries.DictSlotEntry:
        return replace(entry, value=self.value(entry.value), key_value=self.value(entry.key_value))

    def _dict(self, fact: dictionaries.DictMapVal) -> dictionaries.DictMapVal:
        return dictionaries.DictMapVal(
            _project_map(fact.entries, self._dict_entry),
            self.value(fact.unknown_key_val),
            self.value(fact.unknown_key_domain),
        )

    def _state(self, state: _State) -> _State:
        return replace(
            state,
            env_map=_project_map(state.env_map, self.value),
            heap_ver_map=_project_map(state.heap_ver_map, self._entry),
            cell_map=_project_map(state.cell_map, self._entry),
            tuple_map=_project_map(state.tuple_map, self._tuple),
            dict_map=_project_map(state.dict_map, self._dict),
        )

    def branch(self, summary: GuardedBranchSummary) -> GuardedBranchSummary:
        return replace(
            summary,
            return_val=self.value(summary.return_val),
            out_state=self._state(summary.out_state),
        )


@dataclass(frozen=True, slots=True)
class _GuidedAttributeEntry:
    request: _PartitionRequest
    advisor: contracts.GatedPartitionAdvisor | None
    effective_strategy: contracts.PartitionStrategy
    proof: tuple[contracts.GatedLoopSummarizer, _LoopCheck] | None
    loop_tree: Module | None
    pruner: _Pruner | None
    source_handlers: tuple[cfg.ScopeId, _HandlerTypes] | None

    def matches(self, other: _GuidedAttributeEntry) -> bool:
        old, new = self.request, other.request
        collaborators = (
            (old.scope, new.scope),
            (old.graph, new.graph),
            (old.intern, new.intern),
            (old.norm, new.norm),
            (old.options, new.options),
            (self.advisor, other.advisor),
            (self.loop_tree, other.loop_tree),
            (self.pruner, other.pruner),
        )
        return (
            all(before is after for before, after in collaborators)
            and self._matches_proof(other)
            and old.max_states == new.max_states
            and self.source_handlers == other.source_handlers
            and self._matches_partition(other)
        )

    def _matches_partition(self, other: _GuidedAttributeEntry) -> bool:
        if self.effective_strategy is not other.effective_strategy:
            return False
        if self.effective_strategy is contracts.PartitionStrategy.ZERO_INSENSITIVE:
            return True
        return (
            self.effective_strategy is contracts.PartitionStrategy.ONE_RECV_CLS
            and self.advisor is None
            and self.proof is not None
            and self.request.inputs == PartitionInputs()
        )

    def _matches_proof(self, other: _GuidedAttributeEntry) -> bool:
        if self.proof is None or other.proof is None:
            return self.proof is other.proof
        return all(before is after for before, after in zip(self.proof, other.proof, strict=True))

    def matches_initial(self, other: _GuidedAttributeEntry, old: ids.PortId | None) -> bool:
        initial = self.request.initial
        if old is not None:
            request = other.request
            marker = ids.OpenBoundaryPort(
                ids.OpenPortKind.UNBOUND_LOCAL, request.query.root_query_stmt
            )
            origin = _AttributeOrigin(old, _prospective_port(request.intern, marker))
            try:
                initial = origin._state(initial)
            except _ConflictingAttributeOrigin:
                return False
        return initial == other.request.initial


_NATIVE_PARTITION_KEY = PartitionedCFGWorklist._key
_NATIVE_INITIAL_PARTITION = PartitionedCFGWorklist._initial_strategy
_NATIVE_PARTITION_TAG = fixpoint.compute_partition_tag


class _FixedReceiverWorklist(PartitionedCFGWorklist):
    """Witness the original key decisions of a certificate-enabled native solve."""

    saw_key = False
    saw_partition = False

    @staticmethod
    def native() -> bool:
        return (
            PartitionedCFGWorklist._key is _NATIVE_PARTITION_KEY
            and PartitionedCFGWorklist._initial_strategy is _NATIVE_INITIAL_PARTITION
            and fixpoint.compute_partition_tag is _NATIVE_PARTITION_TAG
        )

    def _key(self, block: cfg.BlockId, state: _State) -> StateKey:
        key = super()._key(block, state)
        self.saw_key = True
        if key[1]:
            self.saw_partition = True
        return key


@dataclass(frozen=True, slots=True)
class GuidedBranchCheck:
    """An uncached branch-pruner input recorded in native execution order."""

    jump: ir.IRJumpCond
    polarity: bool


class GuidedBranchReplayUnavailable(Exception):
    """A private branch trial needs the original native query."""


# The owner supplies a capability for its exact native timed pruner and private recorder.
# It rejects on a deferred operand request before any formula can reach a solver.
GuidedBranchStager: TypeAlias = Callable[
    [_Pruner, tuple[GuidedBranchCheck, ...], tm.TelemetrySink], tuple[tm.TelemetryEvent, ...] | None
]


@dataclass(frozen=True, slots=True)
class _SettledAttributeObservations:
    query: BackwardSlice
    summary: SliceRefinementSummary
    target_values: Mapping[cfg.StmtId, tuple[_Val, ...]]
    view: contracts.PointsToGraphView
    intern: ids.SessionInternTable
    norm: _Norm
    origin: ids.PortId | None
    incomplete: bool
    unmodeled_truth: bool
    guided: _GuidedAttributeEntry | None = None
    guided_branches: tuple[GuidedBranchCheck, ...] = ()
    fixed_subscript_inputs: Mapping[cfg.StmtId, PartitionInputs] = field(default_factory=dict)

    def supports_partition_inputs(self, entry: _GuidedAttributeEntry) -> bool:
        request = entry.request
        return (
            entry.effective_strategy is contracts.PartitionStrategy.ZERO_INSENSITIVE
            or request.inputs == PartitionInputs()
            or self.fixed_subscript_inputs.get(request.query.root_query_stmt) == request.inputs
        )


@dataclass(slots=True)
class AttributeObservations:
    """Collect results from the original native attribute or authorized call worklist."""

    candidate_sites: frozenset[cfg.StmtId]
    verify_provider: _CheckAttributeProvider
    capture_guided_branches: bool = field(default=False, kw_only=True)
    allow_wide_call: bool = field(default=False, kw_only=True)
    allow_fixed_proof_attribute: bool = field(default=False, kw_only=True)
    allow_fixed_proof_calls: bool = field(default=False, kw_only=True)
    allow_fixed_proof_subscripts: bool = field(default=False, kw_only=True)
    _started: bool = field(default=False, init=False)
    _valid: bool = field(default=True, init=False)
    _values: dict[cfg.StmtId, list[_Val]] = field(default_factory=dict, init=False)
    _rejected: set[cfg.StmtId] = field(default_factory=set, init=False)
    _ready: _SettledAttributeObservations | None = field(default=None, init=False)
    _attempted_guided_sites: set[cfg.StmtId] = field(default_factory=set, init=False)
    _guided_branches: list[GuidedBranchCheck] = field(default_factory=list, init=False)
    _guided_busy: bool = field(default=False, init=False)
    _guided_revoked: bool = field(default=False, init=False)
    _matching_subscript_inputs: dict[cfg.StmtId, PartitionInputs] = field(
        default_factory=dict, init=False
    )

    def _observation_target(self, flow: _Flow, stmt: _Stmt) -> str | None:
        if self.allow_fixed_proof_attribute:
            if type(stmt) is ir.IRLoadAttr:
                return stmt.target
            if type(stmt) is ir.IRLoadSubscr:
                return stmt.target if self.allow_fixed_proof_subscripts else None
            if not self.allow_fixed_proof_calls:
                return None
        elif isinstance(stmt, ir.IRLoadAttr | ir.IRLoadSubscr):
            return stmt.target
        if flow.ordinary_call_source and _ordinary_call_value(stmt):
            return stmt.target
        return None

    def _observe(self, flow: _Flow, stmt: _Stmt, state: _State) -> None:
        target = self._observation_target(flow, stmt)
        if target is None or stmt.stmt_id in self._rejected:
            return
        if stmt.stmt_id not in self.candidate_sites and stmt.stmt_id != flow.query.root_query_stmt:
            return
        key = flow.scope.scope_id, target
        value = state.env_map.get(key)
        if value is None or (
            not flow.machine.incomplete
            and not value.is_closed_exact()
            and key not in flow.machine.entry_parameters
        ):
            self._rejected.add(stmt.stmt_id)
            return
        self._values.setdefault(stmt.stmt_id, []).append(value)

    def _trace_key_inputs(
        self,
        flow: _Flow,
        stmts: Mapping[cfg.StmtId, _Stmt],
        primary: PartitionInputs,
        *,
        guided_zero: bool,
    ) -> PartitionInputs | Callable[[cfg.BlockId, _State], PartitionInputs]:
        mode = flow.machine.options.trace_partition_mode
        if mode is TracePartitionMode.UNPARTITIONED or (
            mode is TracePartitionMode.GALOIS_STRAT_GUIDED
            and self.capture_guided_branches
            and guided_zero
        ):
            # A guided receipt still requires the real M66 gate to confirm ZERO.
            return primary
        fixed_proof = self.allow_fixed_proof_attribute
        if fixed_proof and not self.allow_fixed_proof_subscripts:
            return primary
        subscripts = {
            site: _partition_inputs(stmt)
            for site in self.candidate_sites
            if isinstance(stmt := stmts.get(site), ir.IRLoadSubscr)
        }
        if not subscripts:
            return primary
        if mode is not TracePartitionMode.HEURISTIC_FIXED:
            self._rejected.update(subscripts)
            return primary
        # M66 calls this at its actual key decision. Fixed proof reuse also witnesses
        # that the native primary key is empty, so compare each alternate to that key.
        opts, intern = flow.machine.options, flow.machine.intern
        strategy = contracts.PartitionStrategy.ONE_RECV_CLS
        tag = _NATIVE_PARTITION_TAG if fixed_proof else compute_partition_tag

        return transfer_reflection_obs._observe_subscript_keys(
            self, flow, primary, subscripts, fixed_proof, opts, intern, strategy, tag
        )

    def _bind(self) -> AttributeObservations | None:
        if self._started:
            return None
        self._started = True
        return self

    def _eligible(self, flow: _Flow, result: FixpointResult) -> bool:
        root = flow.query.root_query_stmt
        return (
            self._valid
            and root not in self._rejected
            and root in self._values
            and result.post_fixpoint
            and not result.watchdog_hit
            and flow.observation_proof_replayable(result)
            and not any(
                pruned
                for observations in flow.pruning_decisions.values()
                for _, pruned in observations
            )
        )

    def _seal(self, flow: _Flow, summary: SliceRefinementSummary, fixed: FixpointResult) -> None:
        if not self._eligible(flow, fixed):
            return
        root, machine = flow.query.root_query_stmt, flow.machine
        target = {
            site: tuple(values)
            for site, values in self._values.items()
            if site != root and site not in self._rejected
        }
        view = machine.graph
        if view is None or not target or not _native_entry_methods(machine):
            return
        origin = (
            machine.intern._port_map[ids.OpenBoundaryPort(ids.OpenPortKind.UNBOUND_LOCAL, root)]
            if flow.signed_guards
            else None
        )
        if self.verify_provider(view, view, () if origin is None else (origin,)):
            self._ready = _SettledAttributeObservations(
                flow.query,
                summary,
                MappingProxyType(target),
                view,
                machine.intern,
                machine.norm,
                origin,
                machine.incomplete,
                flow.unmodeled_truth,
                flow.guided_entry,
                tuple(self._guided_branches),
                self._settled_subscript_inputs(target),
            )

    def _settled_subscript_inputs(
        self, targets: Mapping[cfg.StmtId, tuple[_Val, ...]]
    ) -> Mapping[cfg.StmtId, PartitionInputs]:
        return MappingProxyType(
            {
                site: inputs
                for site, inputs in self._matching_subscript_inputs.items()
                if site in targets
            }
        )


@dataclass(slots=True)
class GuidedAttributeReuse:
    """Try one alternate under live checks, including the final publication for a wide donor."""

    source: AttributeObservations
    accept: Callable[[SliceRefinementSummary], bool]
    stage_branches: GuidedBranchStager | None = field(default=None, kw_only=True)
    donor_current: Callable[[], bool] | None = field(default=None, kw_only=True)
    _used: bool = field(default=False, init=False)
    _source_site: cfg.StmtId | None = field(default=None, init=False)
    _branch_events: tuple[tm.TelemetryEvent, ...] = field(default=(), init=False)
    _sink: tm.TelemetrySink | None = field(default=None, init=False)

    @property
    def source_site(self) -> cfg.StmtId | None:
        """Return the real producer site only when the alternate was accepted."""
        return self._source_site

    def _bind(self, telemetry: tm.TelemetrySink | None) -> GuidedAttributeReuse | None:
        if self._used:
            self._source_site = None
            if type(self.source) is AttributeObservations and self.source._guided_busy:
                self.source._guided_revoked = True
            return None
        self._used = True
        self._sink = telemetry
        return self

    def _active_receipt(self, site: cfg.StmtId) -> _SettledAttributeObservations | None:
        source = self.source
        if type(source) is not AttributeObservations:
            return None
        if source._guided_busy:
            source._guided_revoked = True
        if source._guided_revoked or site in source._attempted_guided_sites:
            return None
        return source._ready

    def _project(self, entry: _GuidedAttributeEntry, flow: _Flow) -> SliceRefinementSummary | None:
        site = entry.request.query.root_query_stmt
        receipt = self._active_receipt(site)
        if receipt is None or receipt.guided is None:
            return None
        if (
            not receipt.guided.matches(entry)
            or not receipt.supports_partition_inputs(entry)
            or not receipt.guided.matches_initial(entry, receipt.origin)
        ):
            return None
        values = _matching_attribute_values(receipt, flow.query, flow.descriptor)
        view, slot = entry.request.view, flow.machine.intern._slot_map.get(flow.descriptor)
        if values is None or view is None or slot is None:
            return None
        return self._commit(flow, receipt, values, slot, site, view)

    def _commit(
        self,
        flow: _Flow,
        receipt: _SettledAttributeObservations,
        values: tuple[_Val, ...],
        slot: ids.SlotId,
        site: cfg.StmtId,
        view: contracts.PointsToGraphView,
    ) -> SliceRefinementSummary | None:
        source = self.source
        source._attempted_guided_sites.add(site)
        source._guided_busy = True
        projected = None
        try:
            if not self._donor_is_current(receipt) or source._guided_revoked:
                return None
            projected = _project_attribute_observation(
                source,
                receipt,
                values,
                slot,
                site,
                view,
                partial(self._accept_open, flow, receipt, view, slot),
                current=partial(self._commit_current, flow, receipt),
            )
        finally:
            source._guided_busy = False
            if projected is None:
                self._branch_events = ()
        if projected is not None:
            self._source_site = receipt.query.root_query_stmt
        return projected

    def _commit_current(self, flow: _Flow, receipt: _SettledAttributeObservations) -> bool:
        if flow.fixed_receiver_worklist is not None and (
            not self._donor_is_current(receipt) or not _FixedReceiverWorklist.native()
        ):
            return False
        return not self.source._guided_revoked and _native_entry_methods(flow.machine)

    def _donor_is_current(self, receipt: _SettledAttributeObservations) -> bool:
        guided = receipt.guided
        if (
            len(receipt.query.included_scopes) == 1
            and guided is not None
            and guided.effective_strategy is contracts.PartitionStrategy.ZERO_INSENSITIVE
        ):
            return True
        current = self.donor_current
        return current is not None and current()

    def _accept_open(
        self,
        flow: _Flow,
        receipt: _SettledAttributeObservations,
        view: contracts.PointsToGraphView,
        slot: ids.SlotId,
        summary: SliceRefinementSummary,
    ) -> bool:
        # A guided projection never participates in speculative proof replay or redirects.
        target = summary.target_slot_val
        return (
            bool(target.omega_open)
            and target.v_exact.issubset(view.get_slot_val(slot).v_exact)
            and self._stage(flow, receipt.guided_branches)
            and self._donor_is_current(receipt)
            and not self.source._guided_revoked
            and self.accept(summary)
        )

    def _stage(self, flow: _Flow, branches: tuple[GuidedBranchCheck, ...]) -> bool:
        if not branches:
            return True
        if self.stage_branches is None or flow.pruner is None or self._sink is None:
            return False
        try:
            events = self.stage_branches(flow.pruner, branches, self._sink)
        except GuidedBranchReplayUnavailable:
            return False
        if type(events) is not tuple or not _matches_staged_branches(events, branches):
            return False
        self._branch_events = events
        return True


def _matches_staged_branches(
    events: tuple[tm.TelemetryEvent, ...], branches: tuple[GuidedBranchCheck, ...]
) -> bool:
    return len(events) == len(branches) and all(
        type(event) is tm.TelemetryEvent
        and event.stage == "Stage2_SMT"
        and event.event_name == "branch_check"
        and event.level is tm.TelemetryLevel.INFO
        and event.counters == (("smt_branches_pruned", 0),)
        and event.duration_ms >= 0.0
        for event in events
    )


def _partition_inputs(root: _Stmt | None) -> PartitionInputs:
    return (
        PartitionInputs(receiver_var=root.base_var, key_var=root.index_var)
        if isinstance(root, ir.IRLoadSubscr | ir.IRStoreSubscr)
        else PartitionInputs()
    )


def _readonly_target_join(value: _Val, incoming: _Val, norm: _Norm) -> _Val | None:
    if (
        len(value.v_exact) + len(incoming.v_exact) > WIDE_SLOT_CAP
        or len(value.v_heur) + len(incoming.v_heur) > WIDE_SLOT_CAP
    ):
        # A wide quotient may intern a fresh class representative even on a declined demand.
        return None
    return value.join(incoming, norm)


def _prospective_port(intern: ids.SessionInternTable, port: ids.OpenBoundaryPort) -> ids.PortId:
    return intern._port_map.get(port, ids.PortId(len(intern._ports)))


@dataclass(slots=True)
class _Flow:
    machine: _Transfer
    scope: _Scope
    graph: cfg.ControlFlowGraph
    query: BackwardSlice
    descriptor: ids.SlotDescriptor
    pruner: _Pruner | None
    max_states: int
    proof: tuple[contracts.GatedLoopSummarizer, _LoopCheck] | None = None
    partition_replay: PartitionReplay | None = field(default=None, kw_only=True)
    attribute_observations: AttributeObservations | None = field(default=None, kw_only=True)
    guided_reuse: GuidedAttributeReuse | None = field(default=None, kw_only=True)
    guided_entry: _GuidedAttributeEntry | None = field(default=None, init=False)
    fixed_receiver_worklist: _FixedReceiverWorklist | None = field(default=None, init=False)
    applied_partition: AppliedPartitionDecision | None = field(default=None, init=False)
    loop_tree: Module | None = field(default=None, kw_only=True)
    exits: list[GuardedBranchSummary] = field(default_factory=list)
    target: _Val = field(default_factory=_Val.bottom)
    verified_loops: int = 0
    proof_attempted: bool = field(default=False, init=False)
    refinements: int = 0
    unmodeled_truth: bool = False
    stop_at_call_target: bool = False
    stop_after_constructor: bool = False
    ordinary_call_source: bool = field(default=False, init=False)
    wide_call_observation: bool = field(default=False, init=False)
    source_inventory: frozenset[str] = field(default_factory=frozenset)
    dict_store_commits: list[DictStoreCommit] = field(default_factory=list)
    dict_read_argument: DictReadArgumentOrigin | None = None
    guard_refiner: BranchStateRefiner = field(init=False)
    signed_guards: bool = field(init=False)
    evaluated_selector_jumps: frozenset[cfg.StmtId] = field(default=frozenset(), init=False)
    pruning_decisions: dict[tuple[cfg.StmtId, bool, int], list[tuple[_State, bool]]] = field(
        default_factory=dict
    )
    _pruning_environment_hash: tuple[ImmutableMap[tuple[cfg.ScopeId, str], _Val], int] | None = (
        field(default=None, init=False, repr=False, compare=False)
    )

    def __post_init__(self) -> None:
        self.guard_refiner = BranchStateRefiner(
            self.machine.intern, self.machine.norm, symbols=self.machine.symbols
        )
        guards = tuple(
            guard
            for _, edges in self.graph.out_edges.items()
            for edge in edges
            if (guard := edge.guard_spec) is not None
        )
        self.signed_guards = bool(guards)
        self.machine.signed_comparisons = signed_comparison_sites(self.scope, guards)
        self.machine.evaluated_catches = frozenset()
        self.machine.compiled_cfg = self.graph
        self.machine.async_iteration_awaits = None
        if any(
            guard.pred_kind is cfg.GuardPredKind.IS_NONE and guard.subject_var.startswith("$ir_")
            for guard in guards
        ):
            self.machine.evaluated_catches, self.evaluated_selector_jumps = (
                _exception_selector_sites(self.scope, self.graph)
            )

    def _partition_features(self, initial: _State) -> contracts.SliceTelemetryDTO:
        stmts, scope_id = self.scope.stmts, self.scope.scope_id
        arguments = tuple(_call_argument_names(stmts))
        string_args = sum(
            self._is_constant_string(initial.env_map.get((scope_id, n))) for n in arguments
        )
        accesses = sum(isinstance(stmt, _AttributeStmt | ir.IRLoadSubscr) for stmt in stmts)
        branches = sum(isinstance(stmt, ir.IRJumpCond) for stmt in stmts)
        loops = sum(block.is_loop_header for block in self.graph.blocks)
        snippet = f"{self.scope.qualname} ({branches} conditional branches, {loops} loop headers)"
        width = max(
            (len(value.all_known_atoms()) for _, value in initial.env_map.items()), default=0
        )
        return contracts.SliceTelemetryDTO(
            self.scope.qualname,
            snippet,
            width,
            string_args / max(1, len(arguments)),
            accesses / max(1, len(stmts)),
            1,
            self.max_states,
        )

    def _is_constant_string(self, value: _Val | None) -> bool:
        atom = ls._unique_exact(value) if value is not None else None
        return (
            atom is not None and self.machine.intern.get_atom(atom).kind is ids.AtomKind.CONST_STR
        )

    def _native_prefix(
        self, initial: _State, stmts: Mapping[cfg.StmtId, _Stmt], tip: cfg.StmtId
    ) -> dict[cfg.BlockId, _Stmt] | None:
        """Require an authenticated fresh frame and a primitive prefix on every route."""
        if not self.machine.strict_frame or self.scope.kind is not ir.ScopeKind.FUNCTION:
            return None
        region = _branch_cfg_region(cfg.BlockId(tip), self.graph.preds, backwards=True)
        if region is None or self.graph.entry_block not in region:
            return None
        statements: dict[cfg.BlockId, _Stmt] = {}
        for block_id in sorted(region - {self.graph.entry_block}):
            site = cfg.StmtId(block_id)
            if _statement_block(self.graph, site) is None:
                return None
            stmt = stmts.get(site)
            if stmt is None or not _primitive_prefix_statement(stmt):
                return None
            statements[block_id] = stmt
        return statements if self._prefix_locals_are_native(initial, statements.values()) else None

    def _prefix_locals_are_native(self, initial: _State, stmts: Iterable[_Stmt]) -> bool:
        names: set[str] = set()
        for stmt in stmts:
            names.update(ir.stmt_read_vars(stmt))
            names.update(ir.stmt_write_vars(stmt))
        local = self.scope.local_vars - self.scope.global_vars - self.scope.cell_vars
        if not names <= local - self.scope.free_vars:
            return False
        for name in names.intersection(_parameter_names(self.scope)):
            value = initial.env_map.get((self.scope.scope_id, name))
            if value is None or not self.guard_refiner.safe_primitive_truth(value):
                return False
        return True

    def _prove_branch_prefix(
        self,
        initial: _State,
        stmts: Mapping[cfg.StmtId, _Stmt],
        tip: cfg.StmtId,
        earlier: cfg.EdgeGuardSpec | None,
    ) -> bool:
        prefix = self._native_prefix(initial, stmts, tip)
        if prefix is None or earlier is None:
            return prefix is not None
        origin = prefix.get(cfg.BlockId(earlier.jump_stmt_id))
        if not isinstance(origin, ir.IRJumpCond) or origin.stmt_id == tip:
            return False
        target = origin.true_target if earlier.polarity else origin.false_target
        normal = partial(self.graph.succs, channel=cfg.EdgeChannel.NORMAL)
        subsequent = _branch_cfg_region(target, normal, backwards=False)
        if subsequent is None or cfg.BlockId(tip) not in subsequent:
            return False
        names = {earlier.subject_var, earlier.rhs_var}
        return all(
            names.isdisjoint(ir.stmt_write_vars(prefix[b])) for b in subsequent & prefix.keys()
        )

    def _registered_branch(
        self, stmts: Mapping[cfg.StmtId, _Stmt], jump: ir.IRJumpCond, side: bool
    ) -> cfg.CFGEdge | None:
        if self.graph.scope_id != self.scope.scope_id or stmts.get(jump.stmt_id) is not jump:
            return None
        block = _statement_block(self.graph, jump.stmt_id)
        if block is None:
            return None
        target = jump.true_target if side else jump.false_target
        shape = block.block_id, target, jump.cond_var, side
        edges = [
            edge
            for edge in self.graph.succs(block.block_id, cfg.EdgeChannel.NORMAL)
            if (edge.src, edge.dst, edge.guard_var, edge.guard_polarity) == shape
        ]
        return edges[0] if len(edges) == 1 else None

    def _prior_guard(self, stmts: Mapping[cfg.StmtId, _Stmt], spec: cfg.EdgeGuardSpec) -> bool:
        stmt = stmts.get(spec.jump_stmt_id)
        if not isinstance(stmt, ir.IRJumpCond):
            return False
        edge = self._registered_branch(stmts, stmt, spec.polarity)
        return edge is not None and self._authored_guard(stmt, edge) == spec

    def _normal_predecessor_statement(
        self, stmts: Mapping[cfg.StmtId, _Stmt], site: cfg.StmtId
    ) -> _Stmt | None:
        edges = self.graph.preds(cfg.BlockId(site))
        if len(edges) != 1 or edges[0].channel is not cfg.EdgeChannel.NORMAL:
            return None
        origin = self.graph.block_index.get(edges[0].src)
        return stmts.get(origin.stmts[0]) if origin is not None and len(origin.stmts) == 1 else None

    def _literal_branch(self, stmts: Mapping[cfg.StmtId, _Stmt], jump: ir.IRJumpCond) -> bool:
        if jump.raw_pred_kind != "truth" or not jump.cond_var.startswith("$"):
            return False
        producer = self._normal_predecessor_statement(stmts, jump.stmt_id)
        if isinstance(producer, ir.IRAssignConst) and producer.target.startswith("$block_"):
            producer = self._normal_predecessor_statement(stmts, producer.stmt_id)
        return isinstance(producer, ir.IRAssignConst) and (
            producer.target,
            producer.lit_kind,
            producer.span.start_line,
        ) == (jump.cond_var, ir.LiteralKind.BOOL, jump.span.start_line)

    def _prove_live_guard(
        self,
        initial: _State,
        stmts: Mapping[cfg.StmtId, _Stmt],
        jump: ir.IRJumpCond,
        side: bool,
        earlier: cfg.EdgeGuardSpec | None,
    ) -> tuple[bool, cfg.EdgeGuardSpec | None]:
        edge = self._registered_branch(stmts, jump, side)
        if edge is None:
            return False, None
        if earlier is None and edge.guard_spec is None and self._literal_branch(stmts, jump):
            return True, None  # The compiler's literal condition has no live Python binding.
        if not self._prove_branch_prefix(initial, stmts, jump.stmt_id, earlier):
            return False, None
        if earlier is not None and not self._prior_guard(stmts, earlier):
            return False, None
        current = self._authored_guard(jump, edge)
        return edge.guard_spec is None or current is not None, current

    def solve(
        self,
        initial: _State,
        advisor: contracts.GatedPartitionAdvisor | None,
        telemetry: contracts.SliceTelemetryDTO | None = None,
    ) -> FixpointResult:
        result = self._solve(initial, advisor, telemetry, allow_projection=False)
        assert isinstance(result, FixpointResult)
        return result

    def _solve(
        self,
        initial: _State,
        advisor: contracts.GatedPartitionAdvisor | None,
        telemetry: contracts.SliceTelemetryDTO | None,
        *,
        allow_projection: bool,
    ) -> FixpointResult | SliceRefinementSummary:
        stmts = {stmt.stmt_id: stmt for stmt in self.scope.stmts}
        base_pruner = self.pruner
        if isinstance(self.pruner, _ScopeAwarePruner):
            proof = cache(partial(self._prove_live_guard, initial, stmts))
            self.pruner = self.pruner.bind_guard_scope(self.graph, proof)
        root = stmts.get(self.query.root_query_stmt)
        self.wide_call_observation = self._wide_call_route(root, advisor)
        if (
            self.attribute_observations is not None or self.guided_reuse is not None
        ) and not _ordinary_observation_root(self, root):
            self.attribute_observations = self.guided_reuse = None
        inputs = _partition_inputs(root)
        request, strategy = self._select_partition(initial, inputs, advisor, telemetry)
        deferred: dict[cfg.BlockId, bool] = {}
        worklist = self._observation_worklist(
            root, stmts, inputs, advisor, strategy, base_pruner, deferred
        )
        self.guided_entry = self._observation_entry(
            initial, inputs, advisor, request, worklist, base_pruner, choice=strategy
        )
        if allow_projection and (projected := self._project_guided()) is not None:
            self.pruner = base_pruner
            return projected
        narrow = partial(ls.narrow_local_states, opts=self.machine.options)
        entry_seeds = (
            fixpoint.split_guided_entry_states(worklist, initial) if advisor is not None else None
        )
        result = run_two_phase_fixpoint(
            worklist, initial, partial(self.step, stmts), narrow=narrow, entry_states=entry_seeds
        )
        if advisor is not None:
            self.applied_partition = _applied_partition(request, strategy, result)
        if any(deferred.values()):
            self._certify_settled_loops(result, deferred, stmts)
        self._replay_settled(result, stmts, root)
        self.pruner = base_pruner
        return result

    def _observation_worklist(
        self,
        root: _Stmt | None,
        stmts: Mapping[cfg.StmtId, _Stmt],
        inputs: PartitionInputs,
        advisor: contracts.GatedPartitionAdvisor | None,
        strategy: contracts.PartitionStrategy,
        base_pruner: _Pruner | None,
        deferred: dict[cfg.BlockId, bool],
    ) -> PartitionedCFGWorklist:
        fixed_proof = self._fixed_proof_route(root, advisor, base_pruner)
        worklist_type = _FixedReceiverWorklist if fixed_proof else PartitionedCFGWorklist
        on_widen = (
            partial(self._certify_or_defer, deferred, stmts) if self.proof is not None else None
        )
        return worklist_type(
            self.graph,
            self.scope,
            self.machine.options,
            self.machine.intern,
            self.machine.norm,
            strategy=strategy,
            inputs=self._observation_inputs(stmts, inputs, advisor, strategy),
            max_local_states=self.max_states,
            on_widen=on_widen,
        )

    def _certify_or_defer(
        self,
        deferred: dict[cfg.BlockId, bool],
        stmts: Mapping[cfg.StmtId, _Stmt],
        block: cfg.BlockId,
        old: _State,
        widened: _State,
    ) -> None:
        bounds = self._range_loop_bounds(block, widened, stmts)
        if bounds is not None and max(bounds[0]) < bounds[1]:
            deferred.setdefault(block, True)
        else:
            deferred[block] = False
            self.certify(block, old, widened)

    def _fixed_proof_route(
        self,
        root: _Stmt | None,
        advisor: contracts.GatedPartitionAdvisor | None,
        pruner: _Pruner | None,
    ) -> bool:
        capture, reuse = self.attribute_observations, self.guided_reuse
        source = capture if capture is not None else (None if reuse is None else reuse.source)
        if type(source) is not AttributeObservations or not source.allow_fixed_proof_attribute:
            return False
        enabled = (
            self._fixed_proof_frame(advisor, pruner)
            and source.capture_guided_branches
            and not source.allow_wide_call
            and self._fixed_proof_observer(capture, reuse)
            and self._fixed_proof_target(root, source, reuse)
        )
        if not enabled:
            self.attribute_observations = self.guided_reuse = None
        return enabled

    def _fixed_proof_frame(
        self,
        advisor: contracts.GatedPartitionAdvisor | None,
        pruner: _Pruner | None,
    ) -> bool:
        return (
            advisor is None
            and pruner is not None
            and self.proof is not None
            and type(self.loop_tree) is Module
            and self.query.included_scopes == (self.scope.scope_id,)
            and self.machine.options.trace_partition_mode is TracePartitionMode.HEURISTIC_FIXED
            and _native_entry_methods(self.machine)
            and _FixedReceiverWorklist.native()
        )

    def _fixed_proof_target(
        self, root: _Stmt | None, source: AttributeObservations, reuse: GuidedAttributeReuse | None
    ) -> bool:
        if type(root) is ir.IRLoadAttr:
            return True
        if reuse is None:
            return False
        if type(root) is ir.IRLoadSubscr:
            return source.allow_fixed_proof_subscripts
        return (
            source.allow_fixed_proof_calls
            and self.ordinary_call_source
            and _ordinary_call_value(root)
        )

    @staticmethod
    def _fixed_proof_observer(
        capture: AttributeObservations | None, reuse: GuidedAttributeReuse | None
    ) -> bool:
        if reuse is None:
            return capture is not None
        return (
            capture is None and reuse.stage_branches is not None and reuse.donor_current is not None
        )

    def _observation_entry(
        self,
        initial: _State,
        inputs: PartitionInputs,
        advisor: contracts.GatedPartitionAdvisor | None,
        request: _PartitionRequest | None,
        worklist: PartitionedCFGWorklist,
        base_pruner: _Pruner | None,
        *,
        choice: contracts.PartitionStrategy,
    ) -> _GuidedAttributeEntry | None:
        if type(worklist) is not _FixedReceiverWorklist:
            return self._guided_observation(advisor, request, worklist, base_pruner, choice=choice)
        if worklist._strategy is not contracts.PartitionStrategy.ONE_RECV_CLS:
            self.attribute_observations = self.guided_reuse = None
            return None
        self.fixed_receiver_worklist = worklist
        return _GuidedAttributeEntry(
            self._partition_request(initial, inputs, None),
            None,
            worklist._strategy,
            self.proof,
            self.loop_tree,
            base_pruner,
            self.machine.source_handlers,
        )

    def _wide_call_route(
        self, root: _Stmt | None, advisor: contracts.GatedPartitionAdvisor | None
    ) -> bool:
        if advisor is None or len(self.query.included_scopes) <= 1:
            return False
        if not _ordinary_call_value(root) or not self.ordinary_call_source:
            return False
        if not self._has_wide_call_authority() or not _ordinary_observation_frame(
            self, root.stmt_id
        ):
            return False
        machine = self.machine
        return (
            self.query.root_scope_id == self.scope.scope_id == self.query.included_scopes[0]
            and self.scope.scope_id in self.query.entry_scopes
            and not machine.initialized_functions
            and not machine.plain_classes
            and not machine.module_call_witness
            and not machine.writes
        )

    def _has_wide_call_authority(self) -> bool:
        capture, reuse = self.attribute_observations, self.guided_reuse
        if capture is not None:
            return reuse is None and capture.allow_wide_call and capture.capture_guided_branches
        return (
            reuse is not None
            and type(reuse.source) is AttributeObservations
            and reuse.source.allow_wide_call
            and reuse.donor_current is not None
        )

    def _observation_inputs(
        self,
        stmts: Mapping[cfg.StmtId, _Stmt],
        inputs: PartitionInputs,
        advisor: contracts.GatedPartitionAdvisor | None,
        choice: contracts.PartitionStrategy,
    ) -> PartitionInputs | Callable[[cfg.BlockId, _State], PartitionInputs]:
        capture = self.attribute_observations
        return (
            inputs
            if capture is None
            else capture._trace_key_inputs(
                self,
                stmts,
                inputs,
                guided_zero=advisor is not None
                and choice is contracts.PartitionStrategy.ZERO_INSENSITIVE,
            )
        )

    def _guided_observation(
        self,
        advisor: contracts.GatedPartitionAdvisor | None,
        request: _PartitionRequest | None,
        worklist: PartitionedCFGWorklist,
        base_pruner: _Pruner | None,
        *,
        choice: contracts.PartitionStrategy,
    ) -> _GuidedAttributeEntry | None:
        if self.attribute_observations is None and self.guided_reuse is None:
            return None
        if (
            advisor is not None
            and request is not None
            and choice is worklist._strategy is contracts.PartitionStrategy.ZERO_INSENSITIVE
            and request.options.trace_partition_mode is TracePartitionMode.GALOIS_STRAT_GUIDED
            and (
                self.wide_call_observation
                or request.query.included_scopes == (request.scope.scope_id,)
            )
            and _native_entry_methods(self.machine)
        ):
            return _GuidedAttributeEntry(
                request,
                advisor,
                worklist._strategy,
                self.proof,
                self.loop_tree,
                base_pruner,
                self.machine.source_handlers,
            )
        if advisor is not None or self.proof is not None:
            self.attribute_observations = None
        return None

    def _project_guided(self) -> SliceRefinementSummary | None:
        if self.guided_entry is None or self.guided_reuse is None:
            return None
        return self.guided_reuse._project(self.guided_entry, self)

    def observation_proof_replayable(self, fixed: FixpointResult) -> bool:
        worklist = self.fixed_receiver_worklist
        if worklist is not None and not self._fixed_proof_quiet(worklist, fixed):
            return False
        if self.wide_call_observation and (
            self.verified_loops
            or fixed.galois_partitions_applied
            or fixed.partition_merges
            or fixed.narrowing_passes_run
        ):
            return False
        if self.guided_entry is None:
            return True
        capture = self.attribute_observations
        return fixed.widening_steps == 0 and (
            not self.pruning_decisions or (capture is not None and capture.capture_guided_branches)
        )

    def _fixed_proof_quiet(self, worklist: _FixedReceiverWorklist, fixed: FixpointResult) -> bool:
        return (
            _FixedReceiverWorklist.native()
            and worklist.saw_key
            and not worklist.saw_partition
            and not self.proof_attempted
            and not fixed.widening_steps
            and not fixed.narrowing_passes_run
            and not fixed.partition_merges
            and not fixed.galois_partitions_applied
        )

    def _bind_observations(
        self,
        capture: AttributeObservations | None,
        reuse: GuidedAttributeReuse | None,
        telemetry: tm.TelemetrySink | None,
    ) -> None:
        if type(capture) is AttributeObservations:
            self.attribute_observations = capture._bind()
        if type(reuse) is GuidedAttributeReuse:
            self.guided_reuse = reuse._bind(telemetry)

    def _select_partition(
        self,
        initial: _State,
        inputs: PartitionInputs,
        advisor: contracts.GatedPartitionAdvisor | None,
        features: contracts.SliceTelemetryDTO | None,
    ) -> tuple[_PartitionRequest | None, contracts.PartitionStrategy]:
        replay = self.partition_replay
        if replay is None and advisor is None:
            return None, contracts.PartitionStrategy.ZERO_INSENSITIVE
        features = features or self._partition_features(initial)
        request = self._partition_request(initial, inputs, features)
        if replay is not None:
            if advisor is not None or type(replay.decision) is not AppliedPartitionDecision:
                raise PartitionReplayUnavailable(
                    "A replay cannot ask an advisor or accept a substitute"
                )
            return request, replay.decision._consume(request, replay.still_current)
        assert advisor is not None
        return request, advisor.select_strategy(features)

    def _partition_request(
        self,
        initial: _State,
        inputs: PartitionInputs,
        features: contracts.SliceTelemetryDTO | None,
    ) -> _PartitionRequest:
        return _PartitionRequest(
            self.query,
            self.scope,
            self.graph,
            self.machine.graph,
            self.machine.intern,
            self.machine.norm,
            self.machine.options,
            self.max_states,
            self.descriptor,
            initial,
            inputs,
            features,
        )

    def _replay_settled(
        self, result: FixpointResult, stmts: dict[cfg.StmtId, _Stmt], root: _Stmt | None
    ) -> None:
        self.dict_store_commits.clear()
        self.dict_read_argument = None
        commit_prefix, commit_target = self._dict_commit_prefix(result, root)
        trace = None
        if commit_target is not None and isinstance(root, ir.IRLoadSubscr):
            plan = self._dict_argument_plan(result, stmts, root, commit_target[1])
            trace = _DictArgumentReplay(plan) if plan is not None else None
        for (block, _), state in result.states.items():
            outgoing = (
                self.step(stmts, block, state, record=True)
                if trace is None
                else self._replay_dict_argument(stmts, block, state, trace)
            )
            if block in commit_prefix:
                assert commit_target is not None
                self._record_dict_commit(stmts, block, state, outgoing, commit_target)
        if trace is not None:
            self.dict_read_argument = self._finish_dict_argument(trace)

    def _dict_argument_plan(
        self,
        result: FixpointResult,
        stmts: Mapping[cfg.StmtId, _Stmt],
        read: ir.IRLoadSubscr,
        field: ls.FieldSlotKey,
    ) -> _DictArgumentPlan | None:
        if self.machine.resolve_call is None or len(stmts) > self.max_states:
            return None
        uses = [
            stmt
            for stmt in stmts.values()
            if isinstance(stmt, ir.IRCallStmt) and (read.target, False) in stmt.pos_args
        ]
        if len(uses) != 1:
            return None
        (call,) = uses
        if call.kw_args or call.pos_args.count((read.target, False)) != 1:
            return None
        entries = self._dict_operand_prefix(result, stmts, read, call)
        return (
            _DictArgumentPlan(read, call, call.pos_args.index((read.target, False)), field, entries)
            if entries
            else None
        )

    def _dict_operand_prefix(
        self,
        result: FixpointResult,
        stmts: Mapping[cfg.StmtId, _Stmt],
        read: ir.IRLoadSubscr,
        call: ir.IRCallStmt,
    ) -> dict[cfg.BlockId, _State]:
        end = cfg.BlockId(call.stmt_id)
        entries = self._settled_prefix(result, end)
        if cfg.BlockId(read.stmt_id) not in entries:
            return {}
        for block in entries.keys() - {end}:
            sites = self.graph.get_block(block).stmts
            if len(sites) != 1:
                return {}
            stmt = stmts[sites[0]]
            if stmt is not read and not self._preserves_read_operand(stmt, read.target):
                return {}
        return entries

    def _preserves_read_operand(self, stmt: _Stmt, operand: str) -> bool:
        if operand in ir.stmt_write_vars(stmt):
            return False
        if isinstance(stmt, ir.IRAllocObj):
            return (stmt.alloc_kind, stmt.elem_vars, stmt.key_vars) == ("dict", (), ())
        return isinstance(stmt, ir.IRAssignConst | ir.IRCopyVar | ir.IRStoreSubscr)

    def _replay_dict_argument(
        self,
        stmts: dict[cfg.StmtId, _Stmt],
        block: cfg.BlockId,
        state: _State,
        trace: _DictArgumentReplay,
    ) -> tuple[_Successor, ...]:
        plan = trace.plan
        if block == cfg.BlockId(plan.call.stmt_id):
            return self._replay_bound_operand(stmts, block, state, trace)
        outgoing = self.step(stmts, block, state, record=True)
        if (
            block not in plan.entries
            or (normal := self._single_normal_outcome(block, outgoing)) is None
        ):
            return outgoing
        if plan.entries.get(outgoing[0][0]) != normal:
            return outgoing
        (site,) = self.graph.get_block(block).stmts
        stmt = stmts[site]
        if (
            isinstance(stmt, ir.IRStoreSubscr)
            and self._dict_store_value(state, normal, stmt) is None
        ):
            return outgoing
        trace.normal_blocks += 1
        if stmt is plan.read:
            trace.read_source = self._matched_read_source(state, normal, plan)
        return outgoing

    def _matched_read_source(
        self, before: _State, after: _State, plan: _DictArgumentPlan
    ) -> tuple[ls.WriteEventId, _Val] | None:
        value = after.env_map.get((self.scope.scope_id, plan.read.target))
        current = before.heap_ver_map.get(plan.field)
        if value is None or current is None or ls._unique_exact(value) is None:
            return None
        if value != current[0] or len(current[1]) != 1:
            return None
        (event,) = current[1].to_tuple()
        return event, value

    def _replay_bound_operand(
        self,
        stmts: dict[cfg.StmtId, _Stmt],
        block: cfg.BlockId,
        state: _State,
        trace: _DictArgumentReplay,
    ) -> tuple[_Successor, ...]:
        resolve = self.machine.resolve_call
        assert resolve is not None
        matches = []

        def observe(hop: interproc.ResolvedSliceCall, bound: _State) -> interproc.SliceCallResult:
            binding = self._matched_dict_binding(hop, bound, trace.plan)
            origin = self._dict_argument_origin(trace, binding) if binding is not None else None
            if origin is not None:
                receipt = self._observed_heap_read(origin, hop.call_stmt, bound)
                if receipt is not None:
                    hop = replace(hop, heap_read=receipt)
            result = resolve(hop, bound)
            summary = result.summary
            if (
                binding is not None
                and summary is not None
                and summary.normal is not None
                and summary.exception is None
                and summary.suspended_yield is None
            ):
                matches.append(origin if origin is not None else binding)
            return result

        self.machine.resolve_call = observe
        try:
            outgoing = self.step(stmts, block, state, record=True)
        finally:
            self.machine.resolve_call = resolve
        if len(matches) == 1:
            (trace.binding,) = matches
        return outgoing

    def _matched_dict_binding(
        self,
        hop: interproc.ResolvedSliceCall,
        bound: _State,
        plan: _DictArgumentPlan,
    ) -> _DictArgumentBinding | None:
        if hop.call_stmt is not plan.call or (hop.caller_scope, hop.receiver_atom) != (
            self.scope.scope_id,
            None,
        ):
            return None
        callee = hop.callee_scope
        formals = _call_parameters(plan.call, callee.param_sig, False)
        if formals is None:
            return None
        parameter = formals[plan.position]
        value = bound.env_map.get((callee.scope_id, parameter))
        return (callee.scope_id, parameter, value) if value is not None else None

    def _finish_dict_argument(self, trace: _DictArgumentReplay) -> DictReadArgumentOrigin | None:
        binding = trace.binding
        if binding is None or isinstance(binding, DictReadArgumentOrigin):
            return binding
        return self._dict_argument_origin(trace, binding)

    def _dict_argument_origin(
        self, trace: _DictArgumentReplay, binding: _DictArgumentBinding
    ) -> DictReadArgumentOrigin | None:
        plan = trace.plan
        if trace.normal_blocks != len(plan.entries) - 1 or trace.read_source is None:
            return None
        event, value = trace.read_source
        scope, parameter, bound = binding
        if bound != value:
            return None
        matches = [
            commit
            for commit in self.dict_store_commits
            if (commit.write_event, commit.field, commit.value) == (event, plan.field, value)
        ]
        if len(matches) != 1:
            return None
        return DictReadArgumentOrigin(
            matches[0], plan.call.stmt_id, plan.position, plan.read.target, scope, parameter
        )

    def _observed_heap_read(
        self, origin: DictReadArgumentOrigin, call: ir.IRCallStmt, bound: _State
    ) -> ObservedHeapRead | None:
        source = origin.source
        remaining = {
            cfg.BlockId(event.write_event): event.write_event
            for event in self.dict_store_commits
            if (event.scope_id, event.activation_site, event.read_site, event.field)
            == (source.scope_id, source.activation_site, source.read_site, source.field)
        }
        reverse_writes: list[ls.WriteEventId] = []
        block = cfg.BlockId(source.read_site)
        for _ in range(self.max_states):
            pending = self.graph.preds(block)
            if len(pending) != 1 or pending[0].channel is not cfg.EdgeChannel.NORMAL:
                return None
            block = pending[0].src
            event = remaining.pop(block, None)
            if event is not None:
                reverse_writes.append(event)
                if not remaining:
                    return ObservedHeapRead(origin, tuple(reversed(reverse_writes)), call, bound)
        return None

    def _dict_commit_activation(self) -> cfg.StmtId | None:
        view, symbols = self.machine.graph, self.machine.symbols
        parent = self.scope.parent_scope_id
        if (
            self.scope.kind is not ir.ScopeKind.FUNCTION
            or not self.machine.strict_frame
            or view is None
            or symbols is None
            or parent is None
        ):
            return None
        return self._single_module_activation(view, symbols, parent)

    def _single_module_activation(
        self,
        view: contracts.PointsToGraphView,
        symbols: contracts.SymbolIndexView,
        parent: cfg.ScopeId,
    ) -> cfg.StmtId | None:
        module = symbols.get_scope_unit(parent)
        if module.kind is not ir.ScopeKind.MODULE or not module.stmts:
            return None
        invocation = module.stmts[-1]
        if not isinstance(invocation, ir.IRCallStmt):
            return None
        scope, site = self.scope.scope_id, invocation.stmt_id
        callers = view.callers_of_scope(scope)
        if callers != ((parent, site),) or not view.is_all_callers_closed(scope):
            return None
        return site if _single_visit_query_block(symbols.get_cfg(parent), site) else None

    def _normal_prefix(self, block: cfg.BlockId) -> set[cfg.BlockId]:
        prefix: set[cfg.BlockId] = set()
        while block != self.graph.entry_block:
            prior = self.graph.preds(block)
            if len(prior) != 1 or prior[0].channel is not cfg.EdgeChannel.NORMAL:
                return set()
            if block in prefix or len(prefix) >= self.max_states:
                return set()
            prefix.add(block)
            block = prior[0].src
        return prefix

    def _dict_commit_prefix(
        self, result: FixpointResult, read: _Stmt | None
    ) -> tuple[set[cfg.BlockId], tuple[cfg.StmtId, ls.FieldSlotKey] | None]:
        empty: set[cfg.BlockId] = set()
        if not isinstance(read, ir.IRLoadSubscr) or self.scope.scope_id != self.query.root_scope_id:
            return empty, None
        if self.query.is_truncated or result.watchdog_hit or not result.post_fixpoint:
            return empty, None
        activation = self._dict_commit_activation()
        if activation is None:
            return empty, None
        site = cfg.BlockId(read.stmt_id)
        entries = self._settled_prefix(result, site)
        if not entries:
            return empty, None
        field = self._requested_dict_field(entries[site], read)
        return (empty, None) if field is None else (entries.keys() - {site}, (activation, field))

    def _settled_prefix(
        self, result: FixpointResult, site: cfg.BlockId
    ) -> dict[cfg.BlockId, _State]:
        prefix = self._normal_prefix(site)
        if not prefix:
            return {}
        settled = [(block, state) for (block, _), state in result.states.items() if block in prefix]
        entries = dict(settled)
        if len(settled) != len(prefix) or entries.keys() != prefix:
            return {}
        return entries

    def _requested_dict_field(self, state: _State, read: ir.IRLoadSubscr) -> ls.FieldSlotKey | None:
        address = self.machine._local_string_dict_field(state, self.scope, read)
        if address is None:
            return None
        field, key = address
        shape = state.dict_map.get(field.owner_atom)
        assert shape is not None
        value, presence = shape.lookup_getitem(key, self.machine.norm)
        if presence is not dictionaries.Presence.PRESENT or ls._unique_exact(value) is None:
            return None
        return field

    def _record_dict_commit(
        self,
        stmts: Mapping[cfg.StmtId, _Stmt],
        block: cfg.BlockId,
        original: _State,
        outgoing: tuple[_Successor, ...],
        target: tuple[cfg.StmtId, ls.FieldSlotKey],
    ) -> None:
        sites = self.graph.get_block(block).stmts
        if len(sites) != 1 or not isinstance(stmt := stmts[sites[0]], ir.IRStoreSubscr):
            return
        stored = self._single_normal_outcome(block, outgoing)
        if stored is None:
            return
        activation, field = target
        update = self._dict_store_value(original, stored, stmt)
        if update is None or update[0] != field:
            return
        self.dict_store_commits.append(
            DictStoreCommit(
                self.scope.scope_id,
                activation,
                self.query.root_query_stmt,
                field,
                ls.WriteEventId(stmt.stmt_id),
                update[1],
            )
        )

    def _dict_store_value(
        self,
        original: _State,
        stored: _State,
        stmt: ir.IRStoreSubscr,
    ) -> tuple[ls.FieldSlotKey, _Val] | None:
        address = self.machine._local_string_dict_field(original, self.scope, stmt)
        if address is None:
            return None
        field = address[0]
        event = ls.WriteEventId(stmt.stmt_id)
        expected = ImmutableSet.singleton(event)
        entry = stored.heap_ver_map.get(field)
        if entry is None or entry[1] != expected or ls._unique_exact(entry[0]) is None:
            return None
        return field, entry[0]

    def _single_normal_outcome(
        self, block: cfg.BlockId, outgoing: tuple[_Successor, ...]
    ) -> _State | None:
        if len(outgoing) != 1:
            return None
        ((destination, state),) = outgoing
        normal = self.graph.succs(block, cfg.EdgeChannel.NORMAL)
        if len(normal) != 1 or normal[0].dst != destination:
            return None
        if any(
            edge.dst == destination for edge in self.graph.succs(block, cfg.EdgeChannel.EXCEPTION)
        ):
            return None
        return state

    def _range_loop_bounds(
        self, block: cfg.BlockId, state: _State, stmts: Mapping[cfg.StmtId, _Stmt]
    ) -> tuple[tuple[int, ...], int] | None:
        if self.machine.bounded_range_entry != self.scope.scope_id:
            return None
        span = _lexical_loop_marker(self.scope, self.graph, block)
        edges = self.graph.succs(block)
        if span is None or len(edges) != 1:
            return None
        (edge,) = edges
        if edge != cfg.CFGEdge(block, edge.dst, cfg.EdgeChannel.NORMAL):
            return None
        sites = self.graph.get_block(edge.dst).stmts
        advance = stmts.get(sites[-1]) if sites else None
        return (
            self._range_advance_bounds(state, advance)
            if ops.is_iterator_advance(advance, span)
            else None
        )

    def _range_advance_bounds(
        self, state: _State, advance: ops.IRUnaryOp
    ) -> tuple[tuple[int, ...], int] | None:
        owner = _range_iterator_owner(state, self.scope, advance.operand_var, self.machine.intern)
        if owner is None or state.alloc_counts.get(owner) is not ls.AllocCount.ONE:
            return None
        layout = self.machine._read_range_layout(state, owner)
        return self.machine._range_cursor(state, owner, layout[0]) if layout is not None else None

    def _certify_settled_loops(
        self,
        result: FixpointResult,
        deferred: Mapping[cfg.BlockId, bool],
        stmts: Mapping[cfg.StmtId, _Stmt],
    ) -> None:
        if not result.post_fixpoint or result.watchdog_hit:
            return
        entries: dict[cfg.BlockId, _State | None] = {}
        for (block, _), state in result.states.items():
            if deferred.get(block, False):
                entries[block] = state if block not in entries else None
        for block in deferred:
            if (entry := entries.get(block)) is not None:
                bounds = self._range_loop_bounds(block, entry, stmts)
                if bounds is not None and min(bounds[0]) < bounds[1] <= max(bounds[0]):
                    # Cover the full header, including every input discovered after widening.
                    self.certify(block, entry, entry)

    def _loop_touches_heap_or_query(self, block: cfg.BlockId) -> bool:
        syms = self.machine.symbols
        if syms is None or not hasattr(syms, 'all_module_qualnames') or len(syms.all_module_qualnames()) <= 10:
            return True
        try:
            members = cfg.natural_loop_members(self.graph, block)
        except cfg.LoopReplayUnavailable:
            return False
        stmt_by_id = {s.stmt_id: s for s in self.scope.stmts}
        q_var = self.descriptor.key_label if self.descriptor.kind in (ids.SlotKind.VAR, ids.SlotKind.PARAM) else ""
        for bid in members:
            for sid in self.graph.get_block(bid).stmts:
                st = stmt_by_id.get(sid)
                if st is None:
                    continue
                if isinstance(
                    st,
                    (ir.IRStoreAttr, ir.IRStoreSubscr, ir.IRLoadSubscr, ir.IRYieldStmt, ir.IRAllocObj),
                ):
                    return True
                if isinstance(st, ir.IRLoadAttr) and st.attr_name in {
                    "append", "extend", "add", "insert", "update", "setdefault", "pop", "start", "read", "bind"
                }:
                    return True
                if isinstance(st, ir.IRCallStmt) and st.func_var in {"setattr", "type", "getattr"}:
                    return True
                if q_var and q_var in ir.stmt_write_vars(st):
                    return True
        return False

    def certify(self, block: cfg.BlockId, old: _State, widened: _State) -> _State:
        assert self.proof is not None
        if not self._loop_touches_heap_or_query(block):
            return widened
        self.proof_attempted = True
        summarizer, verify = self.proof
        accepted: dict[contracts.RelInvProposal, _State] = {}

        def check(proposal: contracts.RelInvProposal) -> _GateResult:
            approved, state, diffs, reason = verify(self.scope, block, old, widened, proposal)
            if approved and state is not None:
                accepted[proposal] = state
            return approved and state is not None, diffs, reason

        snippet = _source_loop_text(self.loop_tree, self.scope, self.graph, block)
        choice = summarizer.synthesize_verified_loop(self.scope, block, snippet, check)
        proven_exit = accepted.get(choice) if choice is not None else None
        self.verified_loops += int(proven_exit is not None)
        return widened if proven_exit is None else proven_exit

    def observe(self, state: _State, stmt: _Stmt, value: _Val) -> None:
        if stmt.stmt_id != self.query.root_query_stmt:
            return
        desc = self.descriptor
        if desc.kind in (ids.SlotKind.VAR, ids.SlotKind.PARAM):
            value = self.machine.read(state, self.scope, desc.key_label, stmt.stmt_id)
        elif desc.kind not in (
            ids.SlotKind.RET,
            ids.SlotKind.PRODUCER_ANCHOR,
            ids.SlotKind.CALL_TARGET_ANCHOR,
        ):
            value = self.machine.opened(stmt.stmt_id)
        self.target = self.target.join(value, self.machine.norm)

    def _pre_call_observation(self, state: _State, stmt: _Stmt, *, record: bool) -> bool:
        """Record the callee before transfer and signal a terminal observation."""
        if (
            record
            and self.descriptor.kind is ids.SlotKind.CALL_TARGET_ANCHOR
            and isinstance(stmt, ir.IRCallStmt)
        ):
            callee = self.machine.read(state, self.scope, stmt.func_var, stmt.stmt_id)
            if self.stop_at_call_target and any(
                not self._certified_callee(state, stmt, ids.AtomId(atom)) for atom in callee.v_exact
            ):
                callee = callee.join(self.machine.opened(stmt.stmt_id), self.machine.norm)
            self.observe(state, stmt, callee)
        return self.stop_at_call_target

    def _certified_callee(self, state: _State, stmt: ir.IRCallStmt, atom: ids.AtomId) -> bool:
        machine = self.machine
        if atom in machine.initialized_functions.values():
            return not machine._code_may_change(state, atom)
        target = machine.intern.get_atom(atom)
        if (machine.plain_class_entry, target.kind) != (
            self.scope.scope_id,
            ids.AtomKind.BOUND_METHOD,
        ):
            return False
        member = machine._verified_bound_method(state, target)
        return (
            member is not None and _call_parameters(stmt, member.param_sig, bound=True) is not None
        )

    def _observe_result(self, state: _State, stmt: _Stmt, *, record: bool) -> bool:
        if record and self.descriptor.kind is not ids.SlotKind.CALL_TARGET_ANCHOR:
            names = ir.stmt_write_vars(stmt)
            value = (
                self.machine.read(state, self.scope, names[0], stmt.stmt_id)
                if names
                else _Val.bottom()
            )
            self.observe(state, stmt, value)
        return self.stop_after_constructor

    def target_requires_open(self) -> bool:
        return _open_attribute_target(
            self.target,
            self.machine.intern,
            self.machine.module_call_witness or self.machine.incomplete,
            self.unmodeled_truth,
        )

    def _query_value(
        self, fixed: FixpointResult, view: contracts.PointsToGraphView, slot: ids.SlotId
    ) -> _Val:
        truncated = self.query.is_truncated or fixed.watchdog_hit or not fixed.post_fixpoint
        if not truncated and not self.target_requires_open():
            return self.target
        kinds = ids.OpenPortKind
        kind = kinds.TRUNCATED_SLICE if truncated else kinds.EXT_OPEN_TOP
        opened = _port(self.machine.intern, kind, self.query.root_query_stmt)
        norm = self.machine.norm
        return self.target.join(view.get_slot_val(slot), norm).join(opened, norm)

    def _finish_query(
        self,
        fixed: FixpointResult,
        view: contracts.PointsToGraphView,
        slot: ids.SlotId,
        telemetry: tm.TelemetrySink | None,
    ) -> SliceRefinementSummary:
        _record_fixpoint_telemetry(fixed, telemetry)
        summary = self._query_summary(self._query_value(fixed, view, slot), fixed)
        if self.attribute_observations is not None:
            self.attribute_observations._seal(self, summary, fixed)
        return summary

    def _query_summary(self, value: _Val, fixed: FixpointResult) -> SliceRefinementSummary:
        return SliceRefinementSummary(
            value,
            frozenset(self.machine.writes),
            immutable_map_from_pairs(self.machine.writes.items()),
            tuple(self.exits),
            not value.is_closed_exact(),
            fixed.watchdog_hit,
            self.verified_loops,
            self.refinements,
            self.source_inventory,
            tuple(self.dict_store_commits),
            self.dict_read_argument,
            applied_partition=self.applied_partition,
        )

    def step(
        self,
        stmts: dict[cfg.StmtId, _Stmt],
        block: cfg.BlockId,
        state: _State,
        *,
        record: bool = False,
    ) -> tuple[_Successor, ...]:
        machine = self.machine if record else replace(self.machine, incomplete=False, writes={})
        self._check_attribute_ordering(state)
        edges = self.graph.succs(block)
        outgoing: list[_Successor] = []
        terminal: _Stmt | None = None
        for site in self.graph.get_block(block).stmts:
            terminal = stmt = stmts[site]
            if isinstance(stmt, _Terminal):
                break
            incoming = state
            at_site = site == self.query.root_query_stmt
            if at_site and self._pre_call_observation(incoming, stmt, record=record):
                return tuple(outgoing)
            state, effect = machine.transfer(state, self.scope, stmt)
            self._check_attribute_ordering(state)
            if effect and not self._route_effect(
                machine, outgoing, incoming, state, edges, site, effect, record=record
            ):
                return tuple(outgoing)
            if self._observe_transferred(state, stmt, at_site=at_site, record=record):
                return tuple(outgoing)
        outgoing.extend(self.finish(machine, block, terminal, state, edges, record=record))
        return tuple(outgoing)

    def _check_attribute_ordering(self, state: _State) -> None:
        capture = self.attribute_observations
        if capture is not None and state.gen_phase_map:
            # Suspended activation ordering can depend on the raw environment port IDs.
            capture._valid = False

    def _observe_transferred(
        self, state: _State, stmt: _Stmt, *, at_site: bool, record: bool
    ) -> bool:
        capture = self.attribute_observations
        if capture is not None and record:
            capture._observe(self, stmt, state)
        return at_site and self._observe_result(state, stmt, record=record)

    def _route_effect(
        self,
        machine: _Transfer,
        outgoing: list[_Successor],
        incoming: _State,
        state: _State,
        edges: _Edges,
        site: cfg.StmtId,
        effect: _Raises,
        *,
        record: bool,
    ) -> bool:
        if isinstance(effect, _Suspension):
            if record:
                self.exits.append(
                    GuardedBranchSummary(
                        _guard_stmt_ids(effect.state.path_guards),
                        "Yield",
                        effect.value,
                        effect.state,
                    )
                )
            if effect.error is not None:
                outgoing.extend(self.except_at(effect.state, edges, effect.error))
            return True
        if isinstance(effect, _Raised):
            outgoing.extend(
                self._route_raised(machine, effect.committed or incoming, edges, site, effect)
            )
            return effect.has_normal
        outgoing.extend(self.except_at(state, edges, machine.opened(site)))
        return effect != "raise"

    def _route_raised(
        self, machine: _Transfer, state: _State, edges: _Edges, site: cfg.StmtId, raised: _Raised
    ) -> list[_Successor]:
        value = raised.value
        if (advance := raised.compiler_exhaustion) is not None and edges:
            stop = _compiler_range_stop_edge(self.graph, edges[0].src, self.scope, advance)
            if stop is not None:
                return self.except_at(state, (stop,), value)
        source = machine.source_handlers
        if not raised.builtin or source is None or source[0] != self.scope.scope_id:
            return self.except_at(state, edges, value)
        handlers = source[1]
        if not _starts_with_source_type_check(edges, handlers):
            return self.except_at(state, edges, value)
        if (
            machine.options.exception_precision_mode
            is ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
        ):
            routed = _route_known_builtin_exception(
                machine, self.scope, state, value, edges, handlers
            )
            if routed is not None:
                return routed
        return self.except_at(state, edges, value.join(machine.opened(site), machine.norm))

    def except_at(self, state: _State, edges: _Edges, value: _Val) -> list[_Successor]:
        return route_exception_to_handlers(
            state, value, edges, self.scope.scope_id, self.machine.norm
        )

    def _record_exit(
        self, block: cfg.BlockId, stmt: _Stmt | None, state: _State, site: cfg.StmtId
    ) -> None:
        if isinstance(stmt, (ir.IRReturnStmt, ir.IRYieldStmt)):
            tag: _Channel = "Yield" if isinstance(stmt, ir.IRYieldStmt) else "Norm"
            read = stmt.yielded_var if isinstance(stmt, ir.IRYieldStmt) else stmt.value_var
            value = self.machine.read(state, self.scope, read, site)
            self.observe(state, stmt, value)
        elif block == self.graph.uncaught_exc_exit_block:
            tag = "Exc"
            raised = state.env_map.get((self.scope.scope_id, "$exception"))
            if raised is None and stmt is None and self.attribute_observations is not None:
                self.attribute_observations._valid = False
            value = raised if raised is not None else self.machine.opened(site)
        elif block == self.graph.normal_exit_block:
            tag = "Norm"
            value = self.machine.read(state, self.scope, None, site)
        else:
            return
        self.exits.append(
            GuardedBranchSummary(_guard_stmt_ids(state.path_guards), tag, value, state)
        )

    def finish(
        self,
        machine: _Transfer,
        block: cfg.BlockId,
        stmt: _Stmt | None,
        state: _State,
        edges: _Edges,
        *,
        record: bool,
    ) -> list[_Successor]:
        site = stmt.stmt_id if stmt is not None else self.query.root_query_stmt
        if isinstance(stmt, ir.IRRaiseStmt):
            return self._finish_raise(machine, stmt, state, edges, record=record)
        if record:
            self._record_exit(block, stmt, state, site)
        if isinstance(stmt, ir.IRReturnStmt):
            return []
        return self._finish_edges(machine, stmt, state, edges, record=record)

    def _finish_raise(
        self,
        machine: _Transfer,
        stmt: ir.IRRaiseStmt,
        state: _State,
        edges: _Edges,
        *,
        record: bool,
    ) -> list[_Successor]:
        proof = machine.explicit_raise
        if proof is not None and proof.scope_id == self.scope.scope_id and proof.terminal is stmt:
            return self._route_explicit_raise(machine, proof, state, edges, record=record)
        machine.incomplete |= machine.strict_frame
        if any(saved is stmt for saved in machine.saved_reraises):
            selected = self._route_saved_reraise(machine, stmt, state, edges, record=record)
            if selected is not None:
                return selected
        value = machine.read(state, self.scope, stmt.exc_var or "$exception", stmt.stmt_id)
        if record:
            self.observe(state, stmt, value)
        return self.except_at(state, edges, value)

    def _route_saved_reraise(
        self,
        machine: _Transfer,
        stmt: ir.IRRaiseStmt,
        state: _State,
        edges: _Edges,
        *,
        record: bool,
    ) -> list[_Successor] | None:
        source, capture = machine.source_handlers, stmt.exc_var
        if (
            machine.strict_frame
            or source is None
            or source[0] != self.scope.scope_id
            or capture is None
            or not _starts_with_source_type_check(edges, source[1])
        ):
            return None
        value = state.read_typed_exception(machine.options, self.scope.scope_id, capture)
        if value is None:
            return None
        paths = _route_known_builtin_exception(machine, self.scope, state, value, edges, source[1])
        if paths is not None and record:
            self.observe(state, stmt, value)
        return paths

    def _route_explicit_raise(
        self,
        machine: _Transfer,
        proof: _ExplicitRaise,
        state: _State,
        edges: _Edges,
        *,
        record: bool,
    ) -> list[_Successor]:
        constructor = proof.constructor
        terminal = proof.terminal.stmt_id
        if constructor is None:
            state, allocated = machine._allocate_builtin_exception(state, proof.name, terminal)
            capture = "$exception"
            captured = replace(
                state, env_map=state.env_map.put((proof.scope_id, capture), allocated)
            )
        else:
            target = constructor.target
            assert target is not None
            capture, captured = target, state
            allocated = None
        value = captured.read_typed_exception(machine.options, proof.scope_id, capture)
        routed = (
            None
            if value is None
            else self._route_verified_exception(machine, proof, state, value, edges)
        )
        if routed is None:
            if value is None:
                value = (
                    allocated
                    if allocated is not None
                    else machine.read(state, self.scope, capture, terminal)
                )
            value = value.join(machine.opened(proof.terminal.stmt_id), machine.norm)
            routed = self.except_at(state, edges, value)
        assert value is not None
        if record:
            self.observe(state, proof.terminal, value)
        return routed

    def _route_verified_exception(
        self, machine: _Transfer, proof: _ExplicitRaise, state: _State, value: _Val, edges: _Edges
    ) -> list[_Successor] | None:
        if proof.constructor is not None:
            atom = ls._unique_exact(value)
            if atom is None or machine.intern.get_atom(atom) != ids.AtomDescriptor(
                ids.AtomKind.INSTANCE,
                f"builtins.{proof.name}",
                proof.constructor.stmt_id,
                f"builtins.{proof.name}",
            ):
                return None
        return _route_known_builtin_exception(
            machine, self.scope, state, value, edges, proof.handlers
        )

    def _finish_edges(
        self,
        machine: _Transfer,
        stmt: _Stmt | None,
        state: _State,
        edges: _Edges,
        *,
        record: bool,
    ) -> list[_Successor]:
        outgoing: list[_Successor] = []
        self._pruning_environment_hash = None
        safe_truth = True
        if isinstance(stmt, ir.IRJumpCond):
            state, outgoing, safe_truth = self._truth_paths(
                machine, stmt, state, edges, record=record
            )
        for edge in edges:
            if edge.channel is cfg.EdgeChannel.EXCEPTION:
                continue
            if (
                edge.channel is cfg.EdgeChannel.YIELD_SUSPEND
                and isinstance(stmt, ops.IRYieldFromStmt)
                and machine._is_async_iteration_await(self.scope, stmt)
            ):
                # The pre-result suspension was already recorded by _route_effect.
                continue
            candidate = self._normal_edge(state, stmt, edge, safe_truth=safe_truth, record=record)
            if candidate is not None:
                if edge.channel is cfg.EdgeChannel.LOOP_BACK:
                    candidate = _trace_only_guards(candidate)
                outgoing.append((edge.dst, candidate))
        self._pruning_environment_hash = None
        return outgoing

    def _truth_paths(
        self, machine: _Transfer, stmt: ir.IRJumpCond, state: _State, edges: _Edges, *, record: bool
    ) -> tuple[_State, list[_Successor], bool]:
        has_guard = any(edge.guard_spec is not None for edge in edges)
        if not has_guard and not machine.strict_frame:
            return state, [], True
        value = machine.read(state, self.scope, stmt.cond_var, stmt.stmt_id)
        if self.guard_refiner.safe_primitive_truth(value):
            return state, [], True
        self.unmodeled_truth |= record
        machine.incomplete |= machine.strict_frame
        affected = machine._unknown_protocol_effects(
            state, self.scope, stmt.stmt_id, include_local_bindings=True
        )
        error = _port(machine.intern, ids.OpenPortKind.EXT_OPEN_TOP, stmt.stmt_id)
        return affected, self.except_at(affected, edges, error), False

    def _normal_edge(
        self,
        state: _State,
        stmt: _Stmt | None,
        edge: cfg.CFGEdge,
        *,
        safe_truth: bool,
        record: bool,
    ) -> _State | None:
        if not isinstance(stmt, ir.IRJumpCond) or edge.guard_polarity is None:
            return state
        candidate: _State | None = state
        if safe_truth:
            candidate = self._refined_guard(state, stmt, edge)
            if record and candidate != state:
                self.refinements += 1
        if candidate is None:
            return None
        if safe_truth and self.pruner is not None and self._prune(stmt, edge.guard_polarity, state):
            return None
        return self._remember_guard(candidate, state, stmt, edge, safe_truth)

    def _remember_guard(
        self,
        candidate: _State,
        incoming: _State,
        stmt: ir.IRJumpCond,
        edge: cfg.CFGEdge,
        safe_truth: bool,
    ) -> _State:
        guard = self._authored_guard(stmt, edge) if safe_truth else None
        if guard is not None and self._guard_operands_are_native(incoming, stmt, guard):
            return replace(candidate, path_guards=(*candidate.path_guards, guard))
        traced = _trace_only_guards(candidate)
        return replace(traced, path_guards=(*traced.path_guards, stmt.stmt_id))

    def _authored_guard(self, stmt: ir.IRJumpCond, edge: cfg.CFGEdge) -> cfg.EdgeGuardSpec | None:
        guard = edge.guard_spec
        if guard is None:
            return None
        target = stmt.true_target if guard.polarity else stmt.false_target
        expected = (
            ir.ScopeKind.FUNCTION,
            cfg.EdgeChannel.NORMAL,
            stmt.cond_var,
            guard.polarity,
            target,
            stmt.stmt_id,
        )
        actual = (
            self.scope.kind,
            edge.channel,
            edge.guard_var,
            edge.guard_polarity,
            edge.dst,
            guard.jump_stmt_id,
        )
        if actual != expected:
            return None
        origin = self.graph.block_index.get(edge.src)
        if origin is None or origin.stmts[-1:] != (stmt.stmt_id,):
            return None
        if not any(known is edge for known in self.graph.succs(edge.src)):
            return None
        stable = (
            self.scope.local_vars
            - self.scope.cell_vars
            - self.scope.free_vars
            - self.scope.global_vars
        )
        return guard if guard.subject_var.isidentifier() and guard.subject_var in stable else None

    def _guard_operands_are_native(
        self, state: _State, jump: ir.IRJumpCond, guard: cfg.EdgeGuardSpec
    ) -> bool:
        scope = self.scope.scope_id
        subject = state.env_map.get((scope, guard.subject_var))
        if subject is None:
            return False
        kind = guard.pred_kind
        if kind is cfg.GuardPredKind.TRUTH:
            return guard.subject_var == jump.cond_var and self.guard_refiner.safe_primitive_truth(
                subject
            )
        bound = self._guard_rhs_atom(state, guard)
        if kind in (cfg.GuardPredKind.IS_NONE, cfg.GuardPredKind.IS_NOT_NONE):
            return bound == ids.NONE_ATOM_ID and self.guard_refiner.safe_primitive_truth(subject)
        return (
            bound is not None
            and guard.cmp_op in _SIGNED_INTEGER_OPS.get(kind, ())
            and self.machine.intern.get_atom(bound).kind is ids.AtomKind.CONST_INT
            and self.machine._plain_integer(subject)
        )

    def _guard_rhs_atom(self, state: _State, guard: cfg.EdgeGuardSpec) -> ids.AtomId | None:
        if guard.rhs_var is None or guard.rhs_var not in self.scope.local_vars:
            return None
        rhs = state.env_map.get((self.scope.scope_id, guard.rhs_var))
        return ls._unique_exact(rhs) if rhs is not None else None

    def _refined_guard(
        self, state: _State, stmt: ir.IRJumpCond, edge: cfg.CFGEdge
    ) -> _State | None:
        if self._excludes_literal_class_branch(state, stmt, edge):
            return None
        options = self.machine.options
        if stmt.stmt_id in self.evaluated_selector_jumps and not options.enable_branch_refinement:
            options = replace(options, enable_branch_refinement=True)
        return self.guard_refiner.refine_edge_state(state, self.scope.scope_id, edge, options)

    def _excludes_literal_class_branch(
        self, state: _State, stmt: ir.IRJumpCond, edge: cfg.CFGEdge
    ) -> bool:
        if (
            self.machine.plain_class_entry != self.scope.scope_id
            or not self.machine.options.enable_branch_refinement
        ):
            return False
        if (
            edge.guard_spec is not None
            or edge.guard_var != stmt.cond_var
            or stmt.raw_pred_kind != "truth"
        ):
            return False
        if edge.dst != (stmt.true_target if edge.guard_polarity else stmt.false_target):
            return False
        value = state.env_map.get((self.scope.scope_id, stmt.cond_var))
        atom = ls._unique_exact(value) if value is not None else None
        if atom not in (ids.TRUE_ATOM_ID, ids.FALSE_ATOM_ID):
            return False
        return edge.guard_polarity != (atom == ids.TRUE_ATOM_ID)

    def _prune(self, stmt: ir.IRJumpCond, polarity: bool, state: _State) -> bool:
        assert self.pruner is not None
        # Both polarities can consult the same native environment during edge dispatch.
        env, previous = state.env_map, self._pruning_environment_hash
        if previous is None or previous[0] is not env:
            fingerprint = hash(env.items())
            self._pruning_environment_hash = (
                (env, fingerprint) if type(env) is ImmutableMap else None
            )
        else:
            fingerprint = previous[1]
        key = stmt.stmt_id, polarity, fingerprint
        decisions = self.pruning_decisions.setdefault(key, [])
        for seen, decision in decisions:
            if seen == state:
                return decision
        decision = self.pruner(stmt, polarity, state)
        capture = self.attribute_observations
        if (
            self.guided_entry is not None
            and capture is not None
            and capture.capture_guided_branches
        ):
            capture._guided_branches.append(GuidedBranchCheck(stmt, polarity))
        decisions.append((state, decision))
        return decision


def _has_untracked_bindings(scope: _Scope) -> bool:
    if scope.cell_vars or scope.free_vars or scope.cell_bindings or scope.free_bindings:
        return True
    return bool(set(chain.from_iterable(map(ir.stmt_write_vars, scope.stmts))) & scope.global_vars)


def _plain_method_scope(
    stmt: ir.IRFuncDef, body: _Scope, symbols: contracts.SymbolIndexView
) -> _Scope | None:
    if any((stmt.decorator_vars, stmt.is_async, stmt.is_generator, stmt.is_coroutine)):
        return None
    method = symbols.get_scope_unit(stmt.child_scope_id)
    if (
        method.parent_scope_id != body.scope_id
        or method.qualname != f"{body.qualname}.{stmt.target_var}"
    ):
        return None
    if _has_untracked_bindings(method):
        return None
    return (
        method
        if all(
            isinstance(part, ir.IRAssignConst | ir.IRCopyVar | ir.IRReturnStmt)
            and method.local_vars.issuperset(ir.stmt_read_vars(part))
            for part in method.stmts
        )
        else None
    )


def _plain_local_class(
    stmt: ir.IRClassDef,
    parent: _Scope,
    symbols: contracts.SymbolIndexView,
) -> tuple[_Scope, _PlainLocalClass] | None:
    body = symbols.get_scope_unit(stmt.child_scope_id)
    if not _plain_class_header(stmt, body, parent.scope_id):
        return None
    methods: dict[str, _Scope] = {}
    declared: set[str] = set()
    for part in body.stmts:
        if not isinstance(part, ir.IRAssignConst | ir.IRFuncDef):
            return None
        (name,) = ir.stmt_write_vars(part)
        if name.startswith("__") or name in declared:
            return None
        declared.add(name)
        if isinstance(part, ir.IRFuncDef):
            method = _plain_method_scope(part, body, symbols)
            if method is None:
                return None
            methods[name] = method
    return body, _PlainLocalClass(stmt, MappingProxyType(methods))


def _source_class_header(node: ast.stmt, stmt: ir.IRClassDef) -> bool:
    return (
        isinstance(node, ast.ClassDef)
        and (node.name, node.lineno) == (stmt.target_var, stmt.span.start_line)
        and not any(
            (node.bases, node.keywords, node.decorator_list, getattr(node, "type_params", ()))
        )
    )


def _authenticated_class_prefix(
    scope: _Scope,
    tree: Module,
    symbols: contracts.SymbolIndexView,
    intern: ids.SessionInternTable,
) -> Mapping[ids.AtomId, _PlainLocalClass]:
    leaf = scope.qualname.rsplit(".", 1)[-1]
    definition = next(
        (node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == leaf),
        None,
    )
    if definition is None:
        return {}
    classes = {}
    for stmt, node in zip(scope.stmts, definition.body, strict=False):
        if not isinstance(stmt, ir.IRClassDef) or not _source_class_header(node, stmt):
            break
        shape = _plain_local_class(stmt, scope, symbols)
        if shape is None:
            break
        body, proof = shape
        atom = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, body.qualname))
        classes[atom] = proof
    return MappingProxyType(classes)


def _call_scopes(
    cut: BackwardSlice,
    parent: cfg.ScopeId,
    symbols: contracts.SymbolIndexView,
    trusted: frozenset[ids.AtomId],
) -> dict[ids.AtomId, _Scope]:
    eligible = {}
    for scope_id in cut.included_scopes:
        scope = symbols.get_scope_unit(scope_id)
        if scope.kind is not ir.ScopeKind.FUNCTION or scope.parent_scope_id != parent:
            continue
        if _has_untracked_bindings(scope):
            continue
        if any(isinstance(stmt, ir.IRYieldStmt | ops.IRYieldFromStmt) for stmt in scope.stmts):
            continue
        atom = symbols.resolve_qualname(scope.qualname)
        if atom is not None and atom in trusted:
            eligible[atom] = scope
    return eligible


def _generator_scopes(
    cut: BackwardSlice,
    module: _Scope,
    symbols: contracts.SymbolIndexView,
    trusted: frozenset[ids.AtomId],
) -> dict[ids.AtomId, _Scope]:
    eligible = {}
    for stmt in module.stmts:
        if not isinstance(stmt, ir.IRFuncDef) or not stmt.is_generator:
            continue
        if stmt.is_async or stmt.child_scope_id not in cut.included_scopes:
            continue
        body = symbols.get_scope_unit(stmt.child_scope_id)
        atom = symbols.resolve_qualname(body.qualname)
        if atom is not None and atom in trusted and _linear_generator_body(body):
            eligible[atom] = body
    return eligible


def _summarize_flow(
    flow: _Flow, result: FixpointResult
) -> interproc.FunctionTransferSummary | None:
    if result.watchdog_hit or not result.post_fixpoint or flow.machine.incomplete:
        return None
    summary = interproc.summarize_scope_exits(
        ((exit.exit_channel, exit.return_val, exit.out_state) for exit in flow.exits),
        flow.machine.norm,
        flow.machine.options,
    )
    if summary is None:
        return None
    return replace(
        summary, write_event_sources=immutable_map_from_pairs(flow.machine.writes.items())
    )


def _evaluate_callee(
    root: _Flow,
    symbols: contracts.SymbolIndexView,
    scope: _Scope,
    entry: _State,
    resolve: interproc.ResolveSliceCall,
) -> interproc.FunctionTransferSummary | None:
    machine = replace(
        root.machine,
        incomplete=False,
        writes={},
        entry_parameters=frozenset(),
        resolve_call=resolve,
    )
    descriptor = ids.SlotDescriptor(ids.SlotKind.RET, scope.scope_id, "$return")
    callee = _Flow(
        machine,
        scope,
        symbols.get_cfg(scope.scope_id),
        root.query,
        descriptor,
        None,
        root.max_states,
    )
    return _summarize_flow(callee, callee.solve(entry, None))


def _private_builtin_root(scope: _Scope, name: str) -> bool:
    return scope.qualname.rsplit(".", 1)[-1].startswith("_") and any(
        isinstance(stmt, ir.IRCallStmt) and stmt.func_var == name for stmt in scope.stmts
    )


def _namespace_pristine(symbols: contracts.SymbolIndexView, names: frozenset[str]) -> bool:
    scopes = map(symbols.get_scope_unit, symbols.scope_ids_in_project())
    for scope in scopes:
        checked = names if scope.kind is ir.ScopeKind.MODULE else names & scope.global_vars
        if checked and any(
            not checked.isdisjoint(ir.stmt_write_vars(stmt)) for stmt in scope.stmts
        ):
            return False
    return True


def _handler_names(node: ast.ExceptHandler) -> tuple[str, ...] | None:
    if node.type is None:
        return ()
    members = node.type.elts if isinstance(node.type, ast.Tuple) else (node.type,)
    names = tuple(member.id for member in members if isinstance(member, ast.Name))
    if (
        not names
        or len(names) != len(members)
        or not all(name in _BUILTIN_EXCEPTIONS for name in names)
    ):
        return None
    return names


def _handler_labels_by_location(
    tree: Module, leaf: str
) -> dict[tuple[int, int], tuple[str, ...] | None]:
    definitions = (
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == leaf
    )
    return {
        (node.lineno, node.col_offset): _handler_names(node)
        for definition in definitions
        for node in ast.walk(definition)
        if isinstance(node, ast.ExceptHandler)
    }


def _source_handler_types(scope: _Scope, tree: Module) -> dict[cfg.BlockId, tuple[str, ...] | None]:
    catches = tuple(
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCatchExc) and stmt.exc_type_vars and stmt.target_var is not None
    )
    if not catches:
        return {}
    by_site = _handler_labels_by_location(tree, scope.qualname.rsplit(".", 1)[-1])
    return {
        cfg.BlockId(stmt.stmt_id): by_site[site]
        for stmt in catches
        if (site := (stmt.span.start_line, stmt.span.start_col)) in by_site
    }


def _local_scalar_exception_step(stmt: _Stmt, owned: frozenset[str]) -> bool:
    if not owned.issuperset(ir.stmt_write_vars(stmt)):
        return False
    if isinstance(stmt, ir.IRCatchExc):
        return True
    supported = isinstance(stmt, _EXCEPTION_STEPS) or (
        isinstance(stmt, ir.IRAllocObj) and stmt.alloc_kind == "tuple"
    )
    return supported and owned.issuperset(ir.stmt_read_vars(stmt))


def _scalar_exception_frame(scope: _Scope, saved: tuple[ir.IRRaiseStmt, ...] = ()) -> bool:
    owned = scope.local_vars - (scope.global_vars | scope.cell_vars | scope.free_vars)
    return scope.qualname.rsplit(".", 1)[-1].startswith("_") and all(
        any(site is stmt and site.exc_var in owned for site in saved)
        or _local_scalar_exception_step(stmt, owned)
        for stmt in scope.stmts
    )


def _configure_source_handlers(
    machine: _Transfer,
    scope: _Scope,
    symbols: contracts.SymbolIndexView,
    tree: Module,
    handlers: _HandlerTypes,
    saved: tuple[ir.IRRaiseStmt, ...],
) -> None:
    machine.source_handlers = scope.scope_id, dict.fromkeys(handlers)
    if not _scalar_exception_frame(scope, saved):
        return
    names = frozenset(name for members in handlers.values() if members for name in members)
    unstable = scope.local_vars | scope.cell_vars | scope.free_vars
    if not names.isdisjoint(unstable) or not _namespace_pristine(symbols, names | {"__builtins__"}):
        return
    if initialized_lexical_function_bindings(
        scope.scope_id, symbols, machine.intern, module_tree=tree
    ):
        machine.source_handlers = scope.scope_id, handlers
        machine.saved_reraises = saved


def _explicit_raise_source(scope: _Scope, tree: Module) -> tuple[ast.Try, ast.Raise] | None:
    leaf = scope.qualname.rsplit(".", 1)[-1]
    if scope.kind is not ir.ScopeKind.FUNCTION or not leaf.startswith("_"):
        return None
    definitions = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == leaf
    ]
    if len(definitions) != 1 or not definitions[0].body:
        return None
    first = definitions[0].body[0]
    match first:
        case ast.Try(body=[ast.Raise(cause=None) as raised], orelse=[], finalbody=[]):
            return first, raised
    return None


def _builtin_raise_expression(raised: ast.Raise) -> tuple[str, ast.Call | None] | None:
    match raised.exc:
        case ast.Name(id=name) if name in _BUILTIN_EXCEPTIONS:
            return name, None
        case ast.Call(func=ast.Name(id=name), args=[], keywords=[]) as constructor if (
            name in _BUILTIN_EXCEPTIONS
        ):
            return name, constructor
    return None


_SourceLocation: TypeAlias = tuple[int, int, int | None, int | None]


def _exception_source_location(node: ast.stmt | ast.expr | ast.ExceptHandler) -> _SourceLocation:
    return node.lineno, node.col_offset, node.end_lineno, node.end_col_offset


def _exception_ir_location(stmt: _Stmt) -> _SourceLocation:
    span = stmt.span
    return span.start_line, span.start_col, span.end_line, span.end_col


def _bare_handler_spans(scope: _Scope, tree: Module) -> dict[_SourceLocation, _SourceLocation]:
    leaf = scope.qualname.rsplit(".", 1)[-1]
    definitions = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == leaf
    ]
    if len(definitions) != 1 or _parameter_names(scope):
        return {}
    spans = {}
    for node in ast.walk(definitions[0]):
        match node:
            case ast.ExceptHandler(name=None, body=[ast.Raise(exc=None, cause=None) as raised]):
                if _handler_names(node):
                    spans[_exception_source_location(raised)] = _exception_source_location(node)
    return spans


def _saved_capture_edge(
    graph: cfg.ControlFlowGraph, catch: ir.IRCatchExc, raised: ir.IRRaiseStmt
) -> bool:
    capture = _statement_block(graph, catch.stmt_id)
    terminal = _statement_block(graph, raised.stmt_id)
    if capture is None or terminal is None:
        return False
    prior = graph.preds(capture.block_id)
    if not prior or any(edge.channel is not cfg.EdgeChannel.EXCEPTION for edge in prior):
        return False
    return tuple((edge.src, edge.channel) for edge in graph.preds(terminal.block_id)) == (
        (capture.block_id, cfg.EdgeChannel.NORMAL),
    )


def _saved_bare_reraises(root: _Flow, tree: Module) -> tuple[ir.IRRaiseStmt, ...]:
    scope = root.scope
    spans = _bare_handler_spans(scope, tree)
    if not spans:
        return ()
    writes = Counter(name for stmt in scope.stmts for name in ir.stmt_write_vars(stmt))
    verified = []
    for catch, raised in zip(scope.stmts, scope.stmts[1:], strict=False):
        match catch, raised:
            case (
                ir.IRCatchExc(target_var=target) as handler,
                ir.IRRaiseStmt(exc_var=str() as capture, cause_var=None) as terminal,
            ):
                if target != capture or writes[capture] != 1:
                    continue
                if spans.get(_exception_ir_location(terminal)) == _exception_ir_location(
                    handler
                ) and _saved_capture_edge(root.graph, handler, terminal):
                    verified.append(terminal)
    return tuple(verified)


def _compiled_exception_call(
    scope: _Scope, constructor: ast.Call, raised: ir.IRRaiseStmt, name: str
) -> ir.IRCallStmt | None:
    target = raised.exc_var
    if target is None or not target.startswith("$"):
        return None
    location = _exception_source_location(constructor)
    calls = [
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCallStmt)
        and _exception_ir_location(stmt) == location
        and (stmt.func_var, stmt.target) == (name, target)
        and (stmt.pos_args, stmt.kw_args, stmt.generator_body, stmt.subscript_delete)
        == ((), (), None, None)
    ]
    return calls[0] if len(calls) == 1 else None


def _compiled_explicit_raise(
    scope: _Scope, source: ast.Raise, name: str, constructor: ast.Call | None
) -> tuple[ir.IRRaiseStmt, ir.IRCallStmt | None] | None:
    location = _exception_source_location(source)
    matches = [
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRRaiseStmt) and _exception_ir_location(stmt) == location
    ]
    if len(matches) != 1 or matches[0].cause_var is not None:
        return None
    raised = matches[0]
    if constructor is None:
        return (raised, None) if raised.exc_var == name else None
    call = _compiled_exception_call(scope, constructor, raised, name)
    return (raised, call) if call is not None else None


def _plain_raise_entry(graph: cfg.ControlFlowGraph, *sites: cfg.StmtId) -> bool:
    predecessor = graph.entry_block
    if graph.preds(predecessor):
        return False
    for site in sites:
        block = _statement_block(graph, site)
        if block is None or tuple(
            (edge.src, edge.channel) for edge in graph.preds(block.block_id)
        ) != ((predecessor, cfg.EdgeChannel.NORMAL),):
            return False
        predecessor = block.block_id
    return True


def _exception_alias_cleanup(stmt: _Stmt, alias: str) -> bool:
    match stmt:
        case ir.IRCallStmt(func_var="$opaque_Delete", target=target, pos_args=(), kw_args=()):
            return target == alias
        case ir.IRRaiseStmt(exc_var=str() as name, cause_var=None):
            return name.startswith("$")
    return False


def _explicit_raise_frame(
    scope: _Scope, statements: tuple[ir.IRRaiseStmt, ir.IRCallStmt | None], protected: ast.Try
) -> bool:
    owned = scope.local_vars - (scope.global_vars | scope.cell_vars | scope.free_vars)
    aliases = {
        _exception_source_location(handler): handler.name
        for handler in protected.handlers
        if handler.name is not None
    }
    for stmt in scope.stmts:
        if stmt is statements[0] or stmt is statements[1]:
            continue
        alias = aliases.get(_exception_ir_location(stmt))
        if alias is not None and _exception_alias_cleanup(stmt, alias):
            continue
        if not _local_scalar_exception_step(stmt, owned):
            return False
    return True


def _explicit_raise_handlers(
    machine: _Transfer,
    scope: _Scope,
    symbols: contracts.SymbolIndexView,
    tree: Module,
    handlers: _HandlerTypes,
    name: str,
) -> _HandlerTypes | None:
    if None in handlers.values():
        return None
    names = frozenset(
        (name, "__builtins__", *(item for types in handlers.values() if types for item in types))
    )
    uncertain = scope.local_vars | scope.cell_vars | scope.free_vars
    if not names.isdisjoint(uncertain) or not _namespace_pristine(symbols, names):
        return None
    initialized = initialized_lexical_function_bindings(
        scope.scope_id, symbols, machine.intern, module_tree=tree
    )
    return handlers if initialized else None


def _authenticate_explicit_raise(
    root: _Flow,
    symbols: contracts.SymbolIndexView,
    sources: FrontendModuleSources,
    tree: Module,
    handlers: _HandlerTypes,
) -> _ExplicitRaise | None:
    scope = root.scope
    source = _explicit_raise_source(scope, tree)
    if source is None:
        return None
    protected, raise_node = source
    expression = _builtin_raise_expression(raise_node)
    if expression is None:
        return None
    name, constructor = expression
    statements = _compiled_explicit_raise(scope, raise_node, name, constructor)
    if statements is None or not _explicit_raise_frame(scope, statements, protected):
        return None
    raised, call = statements
    sites = (raised.stmt_id,) if call is None else (call.stmt_id, raised.stmt_id)
    if not _plain_raise_entry(root.graph, *sites):
        return None
    units = {sid: symbols.get_scope_unit(sid) for sid in symbols.scope_ids_in_project()}
    if not sources._matches_index(units):
        return None
    verified_handlers = _explicit_raise_handlers(root.machine, scope, symbols, tree, handlers, name)
    return (
        None
        if verified_handlers is None
        else _ExplicitRaise(scope.scope_id, raised, call, name, verified_handlers)
    )


def _configure_terminal_exceptions(
    root: _Flow,
    symbols: contracts.SymbolIndexView,
    sources: Mapping[cfg.ScopeId, Module] | None,
    tree: Module,
) -> None:
    handlers = _source_handler_types(root.scope, tree)
    if not handlers:
        return
    saved: tuple[ir.IRRaiseStmt, ...] = ()
    if isinstance(sources, FrontendModuleSources):
        saved = _saved_bare_reraises(root, tree)
        if saved:
            units = {sid: symbols.get_scope_unit(sid) for sid in symbols.scope_ids_in_project()}
            if not sources._matches_index(units):
                saved = ()
        root.machine.explicit_raise = _authenticate_explicit_raise(
            root, symbols, sources, tree, handlers
        )
    _configure_source_handlers(root.machine, root.scope, symbols, tree, handlers, saved)


def _configure_class_proofs(
    machine: _Transfer,
    scope: _Scope,
    symbols: contracts.SymbolIndexView,
    tree: Module | None,
) -> None:
    reflection = _private_builtin_root(scope, "getattr")
    classes = tree is not None and bool(scope.stmts) and isinstance(scope.stmts[0], ir.IRClassDef)
    if (reflection or classes) and _namespace_pristine(symbols, _REFLECTION_GLOBALS):
        if reflection:
            machine.source_entry = scope.scope_id
        if classes and tree is not None:
            _configure_plain_classes(machine, scope, symbols, tree)


def _inert_range_sibling(
    node: ast.FunctionDef | None,
    definition: ir.IRFuncDef,
    module: _Scope,
    symbols: contracts.SymbolIndexView,
    initialized: Mapping[tuple[str, str], ids.AtomId],
) -> bool:
    if node is None or not node.name.startswith("_") or not _literal_method_source(node):
        return False
    if _hidden_definition_effect(node) or definition.span != cfg.extract_ast_span(
        node, module.file_path
    ):
        return False
    body = symbols.get_scope_unit(definition.child_scope_id)
    atom = initialized[(module.module_qualname, node.name)]
    if symbols.resolve_qualname(body.qualname) != atom or _parameter_names(body):
        return False
    return _inert_range_body(node, body)


def _inert_range_body(node: ast.FunctionDef, body: _Scope) -> bool:
    match node.body, body.stmts:
        case [ast.Return(value=ast.Constant(value=expected) as literal) as statement], (
            ir.IRAssignConst(target=target, lit_val=actual, span=assigned),
            ir.IRReturnStmt(value_var=returned, span=returned_span),
        ):
            return (
                type(expected) is type(actual)
                and expected == actual
                and returned == target
                and assigned == cfg.extract_ast_span(literal, body.file_path)
                and returned_span == cfg.extract_ast_span(statement, body.file_path)
            )
    return False


def _range_siblings_are_inert(
    machine: _Transfer,
    scope: _Scope,
    module: _Scope,
    symbols: contracts.SymbolIndexView,
    tree: Module,
) -> bool:
    definitions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    initialized = machine.initialized_functions
    if set(initialized) != {(module.module_qualname, name) for name in definitions}:
        return False
    if any(not definitions.keys().isdisjoint(ir.stmt_read_vars(stmt)) for stmt in scope.stmts):
        return False
    return all(
        step.child_scope_id == scope.scope_id
        or _inert_range_sibling(
            definitions.get(step.target_var), step, module, symbols, initialized
        )
        for step in module.stmts
        if isinstance(step, ir.IRFuncDef)
    )


def _range_entry_isolated(
    machine: _Transfer, scope: _Scope, symbols: contracts.SymbolIndexView, tree: Module
) -> bool:
    view, parent = machine.graph, scope.parent_scope_id
    if view is None or parent is None:
        return False
    module = symbols.get_scope_unit(parent)
    if not module.stmts or view.callers_of_scope(scope.scope_id) != (
        (parent, module.stmts[-1].stmt_id),
    ):
        return False
    return _RANGE_CALLS.isdisjoint(scope.local_vars | scope.cell_vars | scope.free_vars) and (
        _range_siblings_are_inert(machine, scope, module, symbols, tree)
    )


def _configure_direct_builtin_proofs(
    machine: _Transfer,
    scope: _Scope,
    symbols: contracts.SymbolIndexView,
    tree: Module | None,
) -> None:
    _configure_class_proofs(machine, scope, symbols, tree)
    if not (
        tree is not None
        and _private_builtin_root(scope, "range")
        and _range_entry_isolated(machine, scope, symbols, tree)
        and _namespace_pristine(symbols, _RANGE_GLOBALS)
        and _range_scope_supported(scope)
    ):
        return
    known_handlers = _range_handler_types(scope, tree, symbols)
    if known_handlers is None:
        return
    if "ValueError" not in known_handlers:
        machine.bounded_range_entry = scope.scope_id
        return
    # Admit an exact construction error without widening loop eligibility.
    machine.range_error_entry = scope.scope_id
    handlers = _source_handler_types(scope, tree)
    if handlers:
        machine.source_handlers = scope.scope_id, handlers


def _configure_plain_classes(
    machine: _Transfer, scope: _Scope, symbols: contracts.SymbolIndexView, tree: Module
) -> None:
    if not scope.qualname.rsplit(".", 1)[-1].startswith("_") or _has_untracked_bindings(scope):
        return
    if not _has_object_writes(symbols):
        machine.plain_classes = _authenticated_class_prefix(scope, tree, symbols, machine.intern)
        if machine.plain_classes:
            machine.plain_class_entry = scope.scope_id


def _has_object_writes(
    symbols: contracts.SymbolIndexView,
    private_stores: frozenset[tuple[cfg.ScopeId, cfg.StmtId]] = frozenset(),
) -> bool:
    units = map(symbols.get_scope_unit, symbols.scope_ids_in_project())
    return any(
        isinstance(stmt, ir.IRStoreAttr)
        or (
            isinstance(stmt, ir.IRStoreSubscr)
            and (unit.scope_id, stmt.stmt_id) not in private_stores
        )
        for unit in units
        for stmt in unit.stmts
    )


def _class_namespace_isolated(
    symbols: contracts.SymbolIndexView,
    private_stores: frozenset[tuple[cfg.ScopeId, cfg.StmtId]] = frozenset(),
) -> bool:
    return _namespace_pristine(symbols, _REFLECTION_GLOBALS) and not _has_object_writes(
        symbols, private_stores
    )


def _plain_module_layout(root: _Scope, module: _Scope, tree: Module) -> bool:
    return (
        module.kind is ir.ScopeKind.MODULE
        and len(module.stmts) == len(tree.body) >= 3
        and not _parameter_names(root)
        and not any(_hidden_definition_effect(node) for node in ast.walk(tree))
    )


def _module_class_call(root: _Scope, module: _Scope, tree: Module) -> ir.IRCallStmt | None:
    if not _plain_module_layout(root, module, tree):
        return None
    definition, invocation = tree.body[-2:]
    match (definition, invocation, *module.stmts[-2:]):
        case (
            ast.FunctionDef(decorator_list=[]) as declared,
            ast.Assign(
                targets=[ast.Name()], value=ast.Call(func=ast.Name(id=name), args=[], keywords=[])
            ),
            ir.IRFuncDef(
                child_scope_id=child,
                is_async=False,
                is_generator=False,
                is_coroutine=False,
                decorator_vars=(),
            ) as declared_ir,
            ir.IRCallStmt(func_var=called, pos_args=(), kw_args=()) as invocation_ir,
        ):
            matches = (
                child == root.scope_id
                and name == called == declared.name == declared_ir.target_var
                and declared.lineno == declared_ir.span.start_line
                and invocation.lineno == invocation_ir.span.start_line
            )
            return invocation_ir if matches else None
    return None


def _module_class_definitions(
    machine: _Transfer,
    module: _Scope,
    tree: Module,
    symbols: contracts.SymbolIndexView,
    entry_name: str,
    class_count: int,
) -> dict[ids.AtomId, _PlainLocalClass]:
    candidates: dict[ids.AtomId, _PlainLocalClass] = {}
    names = set(_REFLECTION_GLOBALS) | {entry_name}
    for node, stmt in zip(tree.body[:class_count], module.stmts[:class_count], strict=True):
        if not isinstance(stmt, ir.IRClassDef) or not _source_class_header(node, stmt):
            return {}
        if stmt.target_var in names or stmt.target_var.startswith("__"):
            return {}
        shape = _plain_local_class(stmt, module, symbols)
        if shape is None:
            return {}
        body, proof = shape
        if body.qualname != f"{module.qualname}.{stmt.target_var}":
            return {}
        atom = machine.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, body.qualname))
        candidates[atom] = proof
        names.add(stmt.target_var)
    return candidates


def _open_call_target(flow: _Flow, graph: contracts.PointsToGraphView) -> bool:
    machine = flow.machine
    if flow.descriptor.kind is not ids.SlotKind.CALL_TARGET_ANCHOR:
        return False
    value = graph.get_slot_val(machine.intern.intern_slot(flow.descriptor))
    return not value.v_exact and bool(value.omega_open)


def _initialize_module_classes(
    machine: _Transfer, state: _State, module: _Scope, scope: _Scope
) -> _State:
    machine.plain_class_entry = module.scope_id
    global_reads = scope.global_vars - (scope.local_vars | scope.cell_vars | scope.free_vars)
    for atom, proof in machine.plain_classes.items():
        state, raised = machine._define_plain_class(state, module, proof.definition)
        assert not raised
        if proof.definition.target_var in global_reads:
            state = machine.write(
                state, scope, proof.definition.target_var, _Val.from_exact_atom(atom)
            )
    return state


def _module_class_frame(
    flow: _Flow, initial: _State, module: _Scope, tree: Module, symbols: contracts.SymbolIndexView
) -> _State | None:
    machine, scope = flow.machine, flow.scope
    graph = machine.graph
    if graph is None or not _open_call_target(flow, graph):
        return None
    if symbols.all_module_qualnames() != (module.module_qualname,):
        return None
    if module.scope_id not in flow.query.included_scopes or _has_untracked_bindings(scope):
        return None
    invocation = _module_class_call(scope, module, tree)
    if invocation is None or (module.scope_id, invocation.stmt_id) not in graph.callers_of_scope(
        scope.scope_id
    ):
        return None
    if not _class_namespace_isolated(symbols):
        return None
    classes = _module_class_definitions(
        machine, module, tree, symbols, invocation.func_var, len(tree.body) - 2
    )
    if not classes:
        return None
    state = replace(initial, env_map=ImmutableMap.empty(), alloc_counts=ImmutableMap.empty())
    state = machine.fresh_frame(state, scope, flow.query.root_query_stmt)
    machine.plain_classes = MappingProxyType(classes)
    state = _initialize_module_classes(machine, state, module, scope)
    machine.strict_frame = True
    # This invocation gives positive target evidence. Other callers stay open.
    machine.module_call_witness = True
    machine.plain_class_entry = scope.scope_id
    machine.source_entry = scope.scope_id
    return state


def _supports_call_frame(flow: _Flow) -> bool:
    return (
        not flow.query.is_truncated
        and flow.machine.options.interprocedural_slice_mode
        is not InterprocSliceMode.ROOT_SCOPE_ONLY
        and any(isinstance(stmt, ir.IRCallStmt) for stmt in flow.scope.stmts)
    )


def _single_visit_query_block(graph: cfg.ControlFlowGraph, site: cfg.StmtId) -> bool:
    block = _statement_block(graph, site)
    return block is not None and not graph.can_revisit(block.block_id)


def _can_stop_at_call_target(flow: _Flow, module: _Scope) -> bool:
    """Recognize a pre-invocation observation with no other route back to its site."""
    site, view = flow.query.root_query_stmt, flow.machine.graph
    slot = flow.descriptor
    if view is None or (slot.kind, slot.owner_id) != (ids.SlotKind.CALL_TARGET_ANCHOR, site):
        return False
    if view.callers_of_scope(flow.scope.scope_id) != ((module.scope_id, module.stmts[-1].stmt_id),):
        return False
    stmt = next((stmt for stmt in flow.scope.stmts if stmt.stmt_id == site), None)
    return (
        isinstance(stmt, ir.IRCallStmt)
        and (stmt.pos_args, stmt.kw_args) == ((), ())
        and view.is_all_callers_closed(flow.scope.scope_id)
        and _single_visit_query_block(flow.graph, site)
    )


def _constructor_choice(expr: ast.expr, classes: frozenset[str]) -> bool:
    if isinstance(expr, ast.IfExp):
        return (
            isinstance(expr.test, ast.Constant)
            and type(expr.test.value) is bool
            and _constructor_choice(expr.body, classes)
            and _constructor_choice(expr.orelse, classes)
        )
    return (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id in classes
        and (expr.args, expr.keywords) == ([], [])
    )


def _ordinary_member_call(expr: ast.expr, instances: set[str]) -> bool:
    return (
        isinstance(expr, ast.Call)
        and (expr.args, expr.keywords) == ([], [])
        and isinstance(expr.func, ast.Attribute)
        and isinstance(expr.func.value, ast.Name)
        and not expr.func.attr.startswith("__")
        and expr.func.value.id in instances
    )


def _ordinary_class_body(body: Sequence[ast.stmt], classes: frozenset[str]) -> bool:
    instances: set[str] = set()
    for stmt in body:
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
            return False
        target = stmt.targets[0]
        if not isinstance(target, ast.Name) or target.id in classes or target.id.startswith("__"):
            return False
        if _constructor_choice(stmt.value, classes):
            instances.add(target.id)
        elif _ordinary_member_call(stmt.value, instances):
            instances.discard(target.id)
        else:
            return False
    return bool(body)


def _literal_method_source(node: ast.stmt) -> bool:
    if not isinstance(node, ast.FunctionDef) or node.decorator_list or node.name.startswith("__"):
        return False
    body = node.body
    return (
        len(body) == 1
        and isinstance(body[0], ast.Return)
        and isinstance(body[0].value, (ast.Constant, ast.Name))
    )


def _ordinary_class_source(node: ast.stmt) -> bool:
    return isinstance(node, ast.ClassDef) and all(map(_literal_method_source, node.body))


def _private_class_body(declaration: ast.FunctionDef) -> Sequence[ast.stmt] | None:
    body = declaration.body
    if isinstance(last := body[-1], ast.Return):
        if last.value is not None and not isinstance(last.value, (ast.Name, ast.Constant)):
            return None
        return body[:-1]
    return body


def _inert_module_hook(
    tree: Module, module: _Scope, symbols: contracts.SymbolIndexView, index: int
) -> tuple[cfg.ScopeId, cfg.StmtId, ids.AtomId] | None:
    if index >= min(len(tree.body), len(module.stmts)):
        return None
    match tree.body[index], module.stmts[index]:
        case (
            ast.FunctionDef(
                name="__getattr__",
                decorator_list=[],
                args=ast.arguments(
                    args=[ast.arg(annotation=None)],
                    posonlyargs=[],
                    kwonlyargs=[],
                    vararg=None,
                    kwarg=None,
                    defaults=[],
                ),
                body=[ast.Return(value=ast.Constant(value=None))],
            ) as original,
            ir.IRFuncDef(
                target_var="__getattr__",
                decorator_vars=(),
                is_async=False,
                is_generator=False,
                is_coroutine=False,
            ) as lowered,
        ):
            child = symbols.get_scope_unit(lowered.child_scope_id)
            qualname = f"{module.qualname}.__getattr__"
            if (child.qualname, child.parent_scope_id, child.kind) != (
                qualname,
                module.scope_id,
                ir.ScopeKind.FUNCTION,
            ):
                return None
            atom = symbols.resolve_qualname(qualname)
            if atom is not None and lowered.span.start_line == original.lineno:
                return module.scope_id, lowered.stmt_id, atom
    return None


def _class_observation_boundary(flow: _Flow, classes: frozenset[str]) -> bool:
    site = flow.query.root_query_stmt
    if flow.descriptor.owner_id != site:
        return False
    stmt = next((stmt for stmt in flow.scope.stmts if stmt.stmt_id == site), None)
    if not isinstance(stmt, ir.IRCallStmt) or (stmt.pos_args, stmt.kw_args) != ((), ()):
        return False
    if not _single_visit_query_block(flow.graph, site):
        return False
    kind = flow.descriptor.kind
    constructor = stmt.func_var in classes
    flow.stop_after_constructor = kind is ids.SlotKind.PRODUCER_ANCHOR and constructor
    flow.stop_at_call_target = kind is ids.SlotKind.CALL_TARGET_ANCHOR and not constructor
    return flow.stop_after_constructor or flow.stop_at_call_target


def _class_observation_source(
    flow: _Flow, module: _Scope, tree: Module, start: int
) -> tuple[str, Sequence[ast.stmt]] | None:
    scope, view = flow.scope, flow.machine.graph
    if scope.scope_id == module.scope_id:
        return "", tree.body[start:]
    if start != len(tree.body) - 2:
        return None
    if view is None or _has_untracked_bindings(scope):
        return None
    call = _module_class_call(scope, module, tree)
    if call is None or not call.func_var.startswith("_"):
        return None
    if view.callers_of_scope(scope.scope_id) != ((module.scope_id, call.stmt_id),):
        return None
    # The checked class declarations and closed executable body below contain
    # no callback, alias or reference to the entry. The module call is its only activation.
    declaration = tree.body[-2]
    assert isinstance(declaration, ast.FunctionDef)
    body = _private_class_body(declaration)
    return (call.func_var, body) if body is not None else None


def _closed_class_ir(scope: _Scope, start: int, names: frozenset[str]) -> bool:
    attrs: set[str] = set()
    for stmt in scope.stmts[start:]:
        if isinstance(stmt, ir.IRLoadAttr):
            attrs.add(stmt.target)
        elif isinstance(stmt, ir.IRCallStmt):
            if stmt.pos_args or stmt.kw_args or stmt.func_var not in names | attrs:
                return False
        elif not isinstance(
            stmt, ir.IRAssignConst | ir.IRCopyVar | ir.IRJumpCond | ir.IRGoto | ir.IRReturnStmt
        ):
            return False
    return True


def _private_sibling_entry(
    module: _Scope,
    tree: Module,
    tail: Sequence[ast.stmt],
    symbols: contracts.SymbolIndexView,
    ordinal: int,
) -> tuple[_Scope, Sequence[ast.stmt]] | None:
    match tail, module.stmts[ordinal:]:
        case [ast.FunctionDef() as declaration, _], [ir.IRFuncDef() as lowered, _]:
            name = declaration.name
            if not name.startswith("_") or name.startswith("__"):
                return None
            scope = symbols.get_scope_unit(lowered.child_scope_id)
            if _module_class_call(scope, module, tree) is None or _has_untracked_bindings(scope):
                return None
            body = _private_class_body(declaration)
            if body is not None:
                return scope, body
    return None


def _isolated_class_sibling(
    module: _Scope, tree: Module, machine: _Transfer, symbols: contracts.SymbolIndexView
) -> bool:
    count = len(tuple(takewhile(_ordinary_class_source, tree.body)))
    if not count or any(map(_hidden_definition_effect, ast.walk(tree))):
        return False
    if count >= len(module.stmts):
        return False
    hook = _inert_module_hook(tree, module, symbols, count)
    ordinal = count + int(hook is not None)
    tail = tree.body[ordinal:]
    first = next(iter(tail), None)
    entry = first.name if isinstance(first, ast.FunctionDef) else ""
    classes = _module_class_definitions(machine, module, tree, symbols, entry, count)
    names = frozenset(proof.definition.target_var for proof in classes.values())
    if not names:
        return False
    if _ordinary_class_body(tail, names):
        return _closed_class_ir(module, ordinal, names)
    private = _private_sibling_entry(module, tree, tail, symbols, ordinal)
    if private is None:
        return _isolated_reflection_sibling(tail, module.stmts[ordinal:], classes)
    scope, body = private
    return _ordinary_class_body(body, names) and _closed_class_ir(scope, 0, names)


@dataclass(frozen=True, slots=True)
class _RegistrySource:
    name: str
    literal: ast.Dict
    writes: tuple[ast.Subscript, ...]
    read: ast.Subscript


def _registry_scalar(expr: ast.expr, scoped: set[str]) -> bool:
    if isinstance(expr, ast.Constant):
        return expr.value is None or type(expr.value) in (bool, int, str)
    return isinstance(expr, ast.Name) and expr.id in scoped


def _record_registry_scalar(stmt: ast.stmt, registry: str, scoped: set[str]) -> bool:
    match stmt:
        case ast.Assign(targets=[ast.Name(id=name)], value=value):
            if name != registry and not name.startswith("__") and _registry_scalar(value, scoped):
                scoped.add(name)
                return True
    return False


def _registry_key(expr: ast.expr | None) -> bool:
    return isinstance(expr, ast.Constant) and type(expr.value) is str


def _registry_write(stmt: ast.stmt, registry: str, scoped: set[str]) -> ast.Subscript | None:
    match stmt:
        case ast.Assign(
            targets=[ast.Subscript(value=ast.Name(id=owner), slice=key) as target], value=value
        ):
            if owner == registry and _registry_key(key) and _registry_scalar(value, scoped):
                return target
    return None


def _registry_loop_writes(
    registry: str, prelude: Sequence[ast.stmt], test: str, loop: Sequence[ast.stmt], key: ast.expr
) -> tuple[ast.Subscript, ...]:
    scoped: set[str] = set()
    if not all(_record_registry_scalar(stmt, registry, scoped) for stmt in prelude):
        return ()
    preinitialized_key = isinstance(key, ast.Name) and key.id in scoped
    if test not in scoped or not (_registry_key(key) or preinitialized_key):
        return ()
    writes = []
    for stmt in loop:
        if _record_registry_scalar(stmt, registry, scoped):
            continue
        if (target := _registry_write(stmt, registry, scoped)) is None:
            return ()
        writes.append(target)
    return tuple(writes)


def _registry_source(tree: Module) -> _RegistrySource | None:
    match tree.body:
        case [
            ast.Assign(targets=[ast.Name(id=registry)], value=ast.Dict() as literal),
            *prelude,
            ast.While(test=ast.Name(id=test), body=loop, orelse=[]),
            ast.Assign(
                targets=[ast.Name(id=result)],
                value=ast.Subscript(value=ast.Name(id=owner), slice=key) as read,
            ),
        ]:
            if owner != registry or result == registry:
                return None
            if any(name.startswith("__") for name in (registry, result)):
                return None
            if not all(map(_registry_key, literal.keys)):
                return None
            if not all(_registry_scalar(value, set()) for value in literal.values):
                return None
            writes = _registry_loop_writes(registry, prelude, test, loop, key)
            if writes:
                return _RegistrySource(registry, literal, writes, read)
    return None


def _source_expr_span(expr: ast.expr, module: _Scope) -> cfg.SourceSpan:
    return cfg.SourceSpan(
        module.file_path,
        expr.lineno,
        expr.col_offset,
        expr.end_lineno or 0,
        expr.end_col_offset or 0,
    )


def _registry_plain_ir(stmt: ir.IRStmt, name: str) -> bool:
    return isinstance(
        stmt, ir.IRAssignConst | ir.IRCopyVar | ir.IRJumpCond | ir.IRGoto
    ) and name not in ir.stmt_write_vars(stmt)


def _registry_endpoints(
    allocation: ir.IRStmt, read: ir.IRStmt, source: _RegistrySource, module: _Scope
) -> bool:
    return (
        isinstance(allocation, ir.IRAllocObj)
        and (allocation.alloc_kind, allocation.target) == ("dict", source.name)
        and allocation.span == _source_expr_span(source.literal, module)
        and isinstance(read, ir.IRLoadSubscr)
        and read.base_var == source.name
        and read.span == _source_expr_span(source.read, module)
    )


def _matching_registry_writes(
    lowered: Sequence[ir.IRStmt], name: str, pending: set[cfg.SourceSpan]
) -> frozenset[cfg.StmtId] | None:
    sites = set()
    for stmt in lowered:
        if not isinstance(stmt, ir.IRStoreSubscr) or stmt.base_var != name:
            return None
        if stmt.span not in pending:
            return None
        pending.remove(stmt.span)
        sites.add(stmt.stmt_id)
    return frozenset(sites) if not pending else None


def _registry_stores(module: _Scope, tree: Module) -> frozenset[cfg.StmtId] | None:
    source = _registry_source(tree)
    if source is None:
        return None
    effects = tuple(stmt for stmt in module.stmts if not _registry_plain_ir(stmt, source.name))
    if len(effects) < 3 or not _registry_endpoints(effects[0], effects[-1], source, module):
        return None
    pending = {_source_expr_span(expr, module) for expr in source.writes}
    return _matching_registry_writes(effects[1:-1], source.name, pending)


def _original_flat_module(unit: _Scope) -> bool:
    name = unit.module_qualname
    return (
        unit.parent_scope_id is None
        and unit.qualname == name
        and name.isidentifier()
        and unit.file_path.rsplit("/", 1)[-1] == f"{name}.py"
    )


def _indexed_cohort_names(
    modules: Mapping[cfg.ScopeId, _Scope],
    units: Mapping[cfg.ScopeId, _Scope],
    trees: Mapping[cfg.ScopeId, Module],
    symbols: contracts.SymbolIndexView,
) -> frozenset[str] | None:
    if not isinstance(trees, FrontendModuleSources) or not trees._matches_index(units):
        return None
    names = frozenset(unit.module_qualname for unit in modules.values())
    if len(names) != len(modules) or names != frozenset(symbols.all_module_qualnames()):
        return None
    return names if all(map(_original_flat_module, modules.values())) else None


def _siblings_are_isolated(
    root: cfg.ScopeId,
    modules: Mapping[cfg.ScopeId, _Scope],
    trees: Mapping[cfg.ScopeId, Module],
    machine: _Transfer,
    symbols: contracts.SymbolIndexView,
) -> bool:
    private_stores: set[tuple[cfg.ScopeId, cfg.StmtId]] = set()
    for sid, unit in modules.items():
        if sid == root:
            continue
        supported = _registry_stores(unit, trees[sid])
        if supported is not None:
            private_stores.update((sid, site) for site in supported)
        elif not _isolated_class_sibling(unit, trees[sid], machine, symbols):
            return False
    return _class_namespace_isolated(symbols, frozenset(private_stores))


def _source_inventory(
    module: _Scope,
    trees: Mapping[cfg.ScopeId, Module],
    machine: _Transfer,
    symbols: contracts.SymbolIndexView,
) -> frozenset[str] | None:
    units = {sid: symbols.get_scope_unit(sid) for sid in symbols.scope_ids_in_project()}
    modules = {sid: unit for sid, unit in units.items() if unit.kind is ir.ScopeKind.MODULE}
    if modules.keys() != trees.keys():
        return None
    if len(modules) == 1:
        return frozenset() if _class_namespace_isolated(symbols) else None
    names = _indexed_cohort_names(modules, units, trees, symbols)
    if names is None:
        return None
    return (
        names if _siblings_are_isolated(module.scope_id, modules, trees, machine, symbols) else None
    )


def _class_source_scope(flow: _Flow) -> cfg.ScopeId | None:
    scope = flow.scope
    if scope.kind is ir.ScopeKind.MODULE:
        return scope.scope_id
    if flow.machine.options.interprocedural_slice_mode is InterprocSliceMode.ROOT_SCOPE_ONLY:
        return None
    return scope.parent_scope_id


def _class_observation_module(
    flow: _Flow, trees: Mapping[cfg.ScopeId, Module] | None
) -> tuple[cfg.ScopeId, Module] | None:
    if flow.query.is_truncated or trees is None:
        return None
    if len(trees) != 1 and not isinstance(trees, FrontendModuleSources):
        return None
    module = _class_source_scope(flow)
    if module is None or module not in flow.query.included_scopes:
        return None
    tree = trees.get(module)
    if tree is None or not tree.body:
        return None
    if not isinstance(tree.body[0], ast.ClassDef):
        return None
    return module, tree


def _prepare_class_observation(
    flow: _Flow,
    initial: _State,
    symbols: contracts.SymbolIndexView,
    trees: Mapping[cfg.ScopeId, Module] | None,
) -> _State | None:
    scope, machine = flow.scope, flow.machine
    project = _class_observation_module(flow, trees)
    # A potential class frame must still be checked by the call's own solver.
    flow.ordinary_call_source = project is None
    if project is None:
        return None
    parent, tree = project
    module = symbols.get_scope_unit(parent)
    if any(map(_hidden_definition_effect, ast.walk(tree))):
        return None
    count = len(tuple(takewhile(_ordinary_class_source, tree.body)))
    hook = _inert_module_hook(tree, module, symbols, count)
    source = _class_observation_source(flow, module, tree, count + int(hook is not None))
    if source is None:
        return None
    entry, body = source
    classes = _module_class_definitions(machine, module, tree, symbols, entry, count)
    names = frozenset(proof.definition.target_var for proof in classes.values())
    if not _ordinary_class_body(body, names):
        return None
    assert trees is not None
    inventory = _source_inventory(module, trees, machine, symbols)
    if inventory is None or not _class_observation_boundary(flow, names):
        return None
    flow.source_inventory = inventory
    machine.plain_classes = classes
    initial = replace(initial, env_map=ImmutableMap.empty(), alloc_counts=ImmutableMap.empty())
    if entry:
        initial = _initialize_module_classes(machine, initial, module, scope)
    else:
        machine.plain_module_hook = hook
    machine.plain_class_entry = scope.scope_id
    machine.strict_frame = True
    return initial


def _prepare_call_frame(
    root: _Flow,
    initial: _State,
    symbols: contracts.SymbolIndexView,
    module_trees: Mapping[cfg.ScopeId, Module] | None,
) -> _State | None:
    parent = root.scope.parent_scope_id
    if module_trees is None or parent is None or not _supports_call_frame(root):
        return None
    tree = module_trees.get(parent)
    root.machine.initialized_functions = initialized_lexical_function_bindings(
        root.scope.scope_id, symbols, root.machine.intern, module_tree=tree
    )
    module = symbols.get_scope_unit(parent)
    if not root.machine.initialized_functions and tree is not None:
        return _module_class_frame(root, initial, module, tree, symbols)
    trusted = frozenset(root.machine.initialized_functions.values())
    root.machine.call_scopes = _call_scopes(root.query, parent, symbols, trusted)
    if root.scope not in root.machine.call_scopes.values():
        return None
    root.machine.generator_scopes = _generator_scopes(root.query, module, symbols, trusted)
    root.machine.strict_frame = True
    root.stop_at_call_target = _can_stop_at_call_target(root, module)
    _configure_direct_builtin_proofs(root.machine, root.scope, symbols, tree)
    entry = root.machine.fresh_frame(initial, root.scope, root.query.root_query_stmt)
    # This proved fresh frame receives only literal arguments. Flow-insensitive
    # candidate allocations are not evidence of earlier local activations.
    entry = replace(entry, alloc_counts=ImmutableMap.empty())
    for key in sorted(root.machine.entry_parameters):
        value = initial.env_map.get(key)
        if value is not None:
            entry = root.machine.write(entry, root.scope, key[1], value)
    return entry


def _solve_in_slice(
    root: _Flow,
    initial: _State,
    advisor: contracts.GatedPartitionAdvisor | None,
    features: contracts.SliceTelemetryDTO | None,
    module_trees: Mapping[cfg.ScopeId, Module] | None,
    telemetry: tm.TelemetrySink | None,
    check_chain: interproc.CheckCallChain | None,
) -> FixpointResult | SliceRefinementSummary:
    symbols = root.machine.symbols
    assert symbols is not None
    class_entry = _prepare_class_observation(root, initial, symbols, module_trees)
    if class_entry is not None:
        return root.solve(class_entry, advisor, features)
    parent = root.scope.parent_scope_id
    tree = module_trees.get(parent) if module_trees is not None and parent is not None else None
    if tree is not None:
        _configure_terminal_exceptions(root, symbols, module_trees, tree)
    entry = _prepare_call_frame(root, initial, symbols, module_trees)
    if entry is None:
        if root.guided_reuse is not None:
            return root._solve(initial, advisor, features, allow_projection=True)
        return root.solve(initial, advisor, features)
    root_result: FixpointResult | None = None
    remaining = root.max_states

    def evaluate(
        scope: _Scope,
        entry: _State,
        resolve: interproc.ResolveSliceCall,
    ) -> interproc.FunctionTransferSummary | None:
        nonlocal root_result, remaining
        if scope.scope_id == root.scope.scope_id:
            root.machine.resolve_call = resolve
            root_result = root.solve(entry, advisor, features)
            return _summarize_flow(root, root_result)
        if remaining == 0:
            return None
        remaining -= 1
        return _evaluate_callee(root, symbols, scope, entry, resolve)

    coordinator = interproc.InterprocSliceCoordinator(
        root.query, root.machine.options, check_chain=check_chain, telemetry=telemetry
    )
    coordinator.run(root.scope, entry, evaluate)
    assert root_result is not None
    return root_result


def _context_source(tree: Module, root: _Scope) -> tuple[ast.FunctionDef, str] | None:
    match tree.body:
        case [
            ast.ImportFrom(
                module="contextlib", names=[ast.alias(name="contextmanager") as imported], level=0
            ),
            ast.FunctionDef(decorator_list=[ast.Name(id=decorator)]) as wrapped,
            ast.FunctionDef(decorator_list=[]) as entry,
            ast.Assign(
                targets=[ast.Name()], value=ast.Call(func=ast.Name(id=called), args=[], keywords=[])
            ),
        ]:
            if (entry.name, decorator) != (called, imported.asname or imported.name):
                return None
            if root.qualname != f"{root.module_qualname}.{entry.name}" or _parameter_names(root):
                return None
            if any(_hidden_definition_effect(node) for node in ast.walk(tree)):
                return None
            return wrapped, decorator
    return None


def _hidden_definition_effect(node: ast.AST) -> bool:
    if isinstance(node, ast.arg):
        return node.annotation is not None
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        return bool(
            node.returns
            or node.args.defaults
            or any(node.args.kw_defaults)
            or getattr(node, "type_params", ())
        )
    return isinstance(node, ast.AnnAssign | getattr(ast, "TypeAlias", ast.AnnAssign))


def _linear_transfer_body(body: _Scope) -> bool:
    return not (body.cell_vars | body.free_vars | body.global_vars) and all(
        isinstance(stmt, _CONTEXT_BODY) for stmt in body.stmts
    )


def _linear_context_body(body: _Scope) -> bool:
    if not _linear_transfer_body(body):
        return False
    direct = [stmt for stmt in body.stmts if isinstance(stmt, ir.IRYieldStmt)]
    if len(direct) != 1 or direct[0].is_yield_from:
        return False
    yielded = direct[0]
    return not any(
        yielded.target in ir.stmt_read_vars(stmt)
        for stmt in body.stmts[body.stmts.index(yielded) + 1 :]
    )


def _linear_generator_body(body: _Scope) -> bool:
    if not _linear_transfer_body(body):
        return False
    yielded = tuple(stmt for stmt in body.stmts if isinstance(stmt, ir.IRYieldStmt))
    used = {name for stmt in body.stmts for name in ir.stmt_read_vars(stmt)}
    return bool(yielded) and all(
        not stmt.is_yield_from and stmt.target not in used for stmt in yielded
    )


def _context_decorator_proved(
    module: _Scope, name: str, decorator: str, machine: _Transfer
) -> bool:
    if machine.graph is None:
        return False
    calls = [
        stmt
        for stmt in module.stmts
        if isinstance(stmt, ir.IRCallStmt)
        and (stmt.target, stmt.func_var, stmt.pos_args, stmt.kw_args)
        == (name, decorator, ((name, False),), ())
    ]
    if len(calls) != 1:
        return False
    slot = machine.intern.intern_slot(ids.make_call_target_slot_desc(calls[0].stmt_id))
    atom = ls._unique_exact(machine.graph.get_slot_val(slot))
    expected = ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, "contextlib.contextmanager")
    return atom is not None and machine.intern.get_atom(atom) == expected


def _local_context_root(root: _Scope, name: str) -> bool:
    if root.global_vars - {name} or name in root.local_vars:
        return False
    if not all(isinstance(stmt, _CONTEXT_ROOT) for stmt in root.stmts):
        return False
    sites = [stmt for stmt in root.stmts if isinstance(stmt, ir.IRCallStmt | ops.IRWithEnter)]
    match sites:
        case [ir.IRCallStmt(func_var=called), ops.IRWithEnter(is_async=False)]:
            return called == name
    return False


def _context_factory_for(
    root: _Flow,
    symbols: contracts.SymbolIndexView,
    module_trees: Mapping[cfg.ScopeId, Module] | None,
) -> tuple[str, _Scope] | None:
    scope_id = root.scope.parent_scope_id
    if module_trees is None or scope_id is None or set(module_trees) != {scope_id}:
        return None
    module = symbols.get_scope_unit(scope_id)
    if (
        module.kind is not ir.ScopeKind.MODULE
        or root.query.is_truncated
        or root.machine.options.interprocedural_slice_mode is InterprocSliceMode.ROOT_SCOPE_ONLY
    ):
        return None
    original = _context_source(module_trees[scope_id], root.scope)
    if original is None:
        return None
    wrapped, decorator = original
    if not _local_context_root(root.scope, wrapped.name):
        return None
    return _prove_context_factory(root, module, wrapped.name, decorator, symbols)


def _prove_context_factory(
    root: _Flow, module: _Scope, name: str, decorator: str, symbols: contracts.SymbolIndexView
) -> tuple[str, _Scope] | None:
    if not _context_decorator_proved(module, name, decorator, root.machine):
        return None
    definitions = [
        stmt for stmt in module.stmts if isinstance(stmt, ir.IRFuncDef) and stmt.target_var == name
    ]
    if len(definitions) != 1:
        return None
    (definition,) = definitions
    if not definition.is_generator or definition.is_async:
        return None
    if definition.child_scope_id not in root.query.included_scopes:
        return None
    body = symbols.get_scope_unit(definition.child_scope_id)
    return (name, body) if _linear_context_body(body) else None


_ENTRY_FRAME_METHODS = (
    _Norm.normalize_atoms,
    ids.SessionInternTable.intern_port,
    _Transfer.fresh_frame,
    _Transfer.write,
)


def _native_entry_methods(machine: _Transfer) -> bool:
    norm, intern = machine.norm, machine.intern
    if (
        type(machine) is not _Transfer
        or type(norm) is not _Norm
        or type(intern) is not ids.SessionInternTable
        or norm._intern is not intern
    ):
        return False
    bound: tuple[object, ...] = (
        norm.normalize_atoms,
        intern.intern_port,
        machine.fresh_frame,
        machine.write,
    )
    return all(
        type(method) is MethodType and method.__self__ is owner and method.__func__ is original
        for method, owner, original in zip(
            bound, (norm, intern, machine, machine), _ENTRY_FRAME_METHODS, strict=True
        )
    )


def _native_entry_frame(flow: _Flow, blank: _State) -> _State | None:
    return transfer_frame_seed._native_entry_frame(flow, blank, _native_entry_methods)


def _seed_guarded_frame(flow: _Flow, view: contracts.PointsToGraphView, blank: _State) -> _State:
    return transfer_frame_seed._seed_guarded_frame(flow, view, blank, _native_entry_frame)


def _seed_slice_state(flow: _Flow, view: contracts.PointsToGraphView) -> _State:
    return transfer_frame_seed._seed_slice_state(flow, view, _seed_guarded_frame)


def _record_fixpoint_telemetry(fixed: FixpointResult, sink: tm.TelemetrySink | None) -> None:
    if sink is None:
        return
    counters = (
        ("widening_steps", fixed.widening_steps),
        ("narrowing_passes_run", fixed.narrowing_passes_run),
        ("galois_partitions_applied", fixed.galois_partitions_applied),
    )
    sink.record(
        tm.TelemetryEvent("Stage2_Local", "root_fixpoint", tm.TelemetryLevel.INFO, 0.0, counters)
    )
    if fixed.partition_merges:
        merges = (("sound_gate_merges", fixed.partition_merges),)
        sink.record(
            tm.TelemetryEvent(
                "Stage2_Local", "partition_merges", tm.TelemetryLevel.INFO, 0.0, merges
            )
        )


class LocalAbstractInterpreter:
    def interpret_slice(
        self,
        slice_obj: BackwardSlice,
        target_slot: ids.SlotId,
        sym_index: contracts.SymbolIndexView,
        pt_view: contracts.PointsToGraphView,
        intern: ids.SessionInternTable,
        norm: _Norm,
        branch_pruner: _Pruner | None = None,
        loop_summarizer: contracts.GatedLoopSummarizer | None = None,
        partition_advisor: contracts.GatedPartitionAdvisor | None = None,
        check_loop_inv_fn: _LoopCheck | None = None,
        max_states: int = 256,
        options: AbstractInterpOptions | None = None,
        collect_partition_telemetry: _PartitionCollector | None = None,
        module_trees: Mapping[cfg.ScopeId, Module] | None = None,
        telemetry: tm.TelemetrySink | None = None,
        check_chain: interproc.CheckCallChain | None = None,
        *,
        partition_replay: PartitionReplay | None = None,
        attribute_observations: AttributeObservations | None = None,
        guided_attribute_reuse: GuidedAttributeReuse | None = None,
    ) -> SliceRefinementSummary:
        """Run a bounded CFG worklist for the root scope and return observed evidence."""
        scope = sym_index.get_scope_unit(slice_obj.root_scope_id)
        graph = sym_index.get_cfg(scope.scope_id)
        descriptor = intern.get_slot(target_slot)
        machine = _Transfer(
            intern,
            norm,
            sym_index,
            pt_view,
            options=options or AbstractInterpOptions(),
            entry_parameters=_entry_parameters(scope),
        )
        budget = max(1, max_states)
        flow = _Flow(machine, scope, graph, slice_obj, descriptor, branch_pruner, budget)
        flow.partition_replay = partition_replay
        flow._bind_observations(attribute_observations, guided_attribute_reuse, telemetry)
        machine.context_factory = _context_factory_for(flow, sym_index, module_trees)
        if loop_summarizer is not None and check_loop_inv_fn is not None:
            flow.proof = loop_summarizer, check_loop_inv_fn
            flow.loop_tree = _module_source(scope, sym_index, module_trees)
        state = _seed_slice_state(flow, pt_view)
        features = None
        if collect_partition_telemetry is not None and (
            partition_advisor is not None or partition_replay is not None
        ):
            features = collect_partition_telemetry(
                slice_obj, sym_index, pt_view, budget, intern=intern, current_state_count=1
            )
        fixed = _solve_in_slice(
            flow, state, partition_advisor, features, module_trees, telemetry, check_chain
        )
        if isinstance(fixed, FixpointResult):
            return flow._finish_query(fixed, pt_view, target_slot, telemetry)
        assert flow.guided_reuse is not None
        _record_guided_projection(flow.guided_reuse, slice_obj.root_query_stmt, telemetry)
        return fixed

    def project_attribute_observation(
        self,
        observations: AttributeObservations,
        slice_obj: BackwardSlice,
        target_slot: ids.SlotId,
        pt_view: contracts.PointsToGraphView,
        *,
        accept: Callable[[SliceRefinementSummary], bool] | None = None,
    ) -> SliceRefinementSummary | None:
        """Check provisional effects before committing any new local origin identity."""
        if type(observations) is not AttributeObservations or observations._ready is None:
            return None
        receipt = observations._ready
        if receipt.guided is not None or not 0 <= target_slot < receipt.intern.slot_count():
            return None
        descriptor = receipt.intern.get_slot(target_slot)
        values = _matching_attribute_values(receipt, slice_obj, descriptor)
        if values is None:
            return None
        return _project_attribute_observation(
            observations, receipt, values, target_slot, slice_obj.root_query_stmt, pt_view, accept
        )


def _matching_attribute_values(
    receipt: _SettledAttributeObservations, cut: BackwardSlice, descriptor: ids.SlotDescriptor
) -> tuple[_Val, ...] | None:
    site = cut.root_query_stmt
    if (
        descriptor != ids.make_anchor_slot_desc(site)
        or replace(cut, root_query_stmt=receipt.query.root_query_stmt) != receipt.query
    ):
        return None
    return receipt.target_values.get(site)


def _record_guided_projection(
    reuse: GuidedAttributeReuse, site: cfg.StmtId, telemetry: tm.TelemetrySink | None
) -> None:
    source = reuse.source_site
    assert source is not None
    if telemetry is not None:
        for event in reuse._branch_events:
            telemetry.record(event)
        counters = (("source_stmt_id", source), ("target_stmt_id", site))
        telemetry.record(
            tm.TelemetryEvent(
                "Stage2_Local", "guided_attribute_projection", tm.TelemetryLevel.INFO, 0.0, counters
            )
        )


def _project_attribute_values(
    receipt: _SettledAttributeObservations,
    values: tuple[_Val, ...],
    origin: _AttributeOrigin | None,
) -> tuple[_Val, SliceRefinementSummary] | None:
    summary, target = receipt.summary, _Val.bottom()
    try:
        for value in values:
            translated = value if origin is None else origin.value(value)
            joined = _readonly_target_join(target, translated, receipt.norm)
            if joined is None:
                return None
            target = joined
        if origin is not None:
            summary = replace(
                summary,
                write_event_sources=_project_map(summary.write_event_sources, origin.value),
                branch_summaries=tuple(map(origin.branch, summary.branch_summaries)),
            )
    except _ConflictingAttributeOrigin:
        return None
    return target, summary


def _project_attribute_boundary(
    receipt: _SettledAttributeObservations,
    target: _Val,
    site: cfg.StmtId,
    view: contracts.PointsToGraphView,
    slot: ids.SlotId,
) -> _Val | None:
    intern, norm = receipt.intern, receipt.norm
    if not _open_attribute_target(target, intern, receipt.incomplete, receipt.unmodeled_truth):
        return target
    descriptor = ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, site)
    boundary = intern._port_map.get(descriptor)
    if boundary is None:
        return None
    joined = _readonly_target_join(target, view.get_slot_val(slot), norm)
    return joined if joined is None else joined.join(_Val.from_open_port(boundary), norm)


def _project_attribute_observation(
    observations: AttributeObservations,
    receipt: _SettledAttributeObservations,
    values: tuple[_Val, ...],
    slot: ids.SlotId,
    site: cfg.StmtId,
    view: contracts.PointsToGraphView,
    accept: Callable[[SliceRefinementSummary], bool] | None,
    *,
    current: Callable[[], bool] | None = None,
) -> SliceRefinementSummary | None:
    verify, intern = observations.verify_provider, receipt.intern
    descriptor = ids.OpenBoundaryPort(ids.OpenPortKind.UNBOUND_LOCAL, site)
    old = receipt.origin
    origin = None if old is None else _AttributeOrigin(old, _prospective_port(intern, descriptor))
    markers = () if origin is None else (origin.old, origin.new)
    if not verify(receipt.view, view, markers):
        return None
    collected = _project_attribute_values(receipt, values, origin)
    if collected is None:
        return None
    local, summary = collected
    target = _project_attribute_boundary(receipt, local, site, view, slot)
    if target is None:
        return None
    summary = replace(
        summary, target_slot_val=target, used_heuristic_or_open=not target.is_closed_exact()
    )
    if not _approve_attribute_projection(
        summary, receipt.view, view, markers, verify, accept, current
    ):
        return None
    if origin is not None:
        if _prospective_port(intern, descriptor) != origin.new:
            return None
        intern.intern_port(descriptor)
    return summary


def _approve_attribute_projection(
    summary: SliceRefinementSummary,
    prior: contracts.PointsToGraphView,
    view: contracts.PointsToGraphView,
    markers: tuple[ids.PortId, ...],
    verify: _CheckAttributeProvider,
    accept: Callable[[SliceRefinementSummary], bool] | None,
    current: Callable[[], bool] | None,
) -> bool:
    return (
        (accept is None or accept(summary))
        and verify(prior, view, markers)
        and (current is None or current())
    )
