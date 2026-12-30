"""Verify compiler async iteration and model suspended local activation."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import chain, dropwhile
from typing import (
    TYPE_CHECKING,
    Literal,
    TypeAlias,
)

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import (
    ir_nodes as ir,
    ir_ops as ops,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import (
    ProductLatticeVal as _Val,
)
from pythonstan.tcb_core.local_refine import (
    local_state as ls,
)
from pythonstan.tcb_core.local_refine.transfer_frame_seed import (
    _statement_block,
    _trace_only_guards,
)
from pythonstan.utils.immutable_map import (
    ImmutableMap,
    ImmutableSet,
    immutable_map_from_pairs,
)

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.transfer_engine import (
        _Transfer,
    )


_State: TypeAlias = ls.LocalExecState
_Scope: TypeAlias = ir.IRScopeUnit
_Stmt: TypeAlias = ir.IRStmt


_Terminal: TypeAlias = ir.IRReturnStmt | ir.IRRaiseStmt | ir.IRYieldStmt | ir.IRJumpCond


_Channel: TypeAlias = Literal["Norm", "Exc", "Yield"]


_Action: TypeAlias = Literal["enter_or_next", "close_or_exit", "throw_exc"]


_Edges: TypeAlias = Sequence[cfg.CFGEdge]


@dataclass(frozen=True, slots=True)
class _Raised:
    value: _Val
    has_normal: bool
    committed: _State | None = None
    builtin: bool = False
    compiler_exhaustion: ops.IRUnaryOp | None = None


def _async_iteration_entry(
    graph: cfg.ControlFlowGraph,
    init: ops.IRUnaryOp,
    header: ir.IRAssignConst,
    advance: ops.IRUnaryOp,
) -> bool:
    if header.target != f"$block_{header.stmt_id}" or header.span != advance.span:
        return False
    if any(_statement_block(graph, stmt.stmt_id) is None for stmt in (init, header, advance)):
        return False
    preheader, head, first = (cfg.BlockId(stmt.stmt_id) for stmt in (init, header, advance))
    incoming = tuple(
        edge for edge in graph.preds(head) if edge.channel is not cfg.EdgeChannel.LOOP_BACK
    )
    entry = (cfg.CFGEdge(preheader, head, cfg.EdgeChannel.NORMAL),)
    step = (cfg.CFGEdge(head, first, cfg.EdgeChannel.NORMAL),)
    return (
        incoming == entry
        and graph.succs(preheader) == entry + graph.succs(preheader, cfg.EdgeChannel.EXCEPTION)
        and graph.preds(first) == graph.succs(head) == step
    )


def _async_await_resume_edges(
    graph: cfg.ControlFlowGraph,
    awaiting: cfg.BlockId,
    following: cfg.StmtId,
) -> tuple[cfg.CFGEdge, ...]:
    completed = cfg.BlockId(following)
    resume = tuple(
        cfg.CFGEdge(awaiting, completed, channel)
        for channel in (cfg.EdgeChannel.NORMAL, cfg.EdgeChannel.YIELD_SUSPEND)
    )
    if _statement_block(graph, following) is None or graph.preds(completed) != resume:
        return ()
    return resume


def _async_advance_edges(
    graph: cfg.ControlFlowGraph,
    advance: ops.IRUnaryOp,
    awaiting: ops.IRYieldFromStmt,
    following: cfg.StmtId,
    stops: Mapping[cfg.BlockId, cfg.SourceSpan],
) -> bool:
    if any(_statement_block(graph, stmt.stmt_id) is None for stmt in (advance, awaiting)):
        return False
    first, second = cfg.BlockId(advance.stmt_id), cfg.BlockId(awaiting.stmt_id)
    link = (cfg.CFGEdge(first, second, cfg.EdgeChannel.NORMAL),)
    if graph.preds(second) != link:
        return False
    before, after = (graph.succs(site, cfg.EdgeChannel.EXCEPTION) for site in (first, second))
    resume = _async_await_resume_edges(graph, second, following)
    return (
        graph.succs(first) == link + before
        and bool(resume)
        and graph.succs(second) == resume + after
        and _async_exhaustion_edges(graph, awaiting.span, before, after, stops)
    )


def _async_exhaustion_edges(
    graph: cfg.ControlFlowGraph,
    span: cfg.SourceSpan,
    before: _Edges,
    after: _Edges,
    stops: Mapping[cfg.BlockId, cfg.SourceSpan],
) -> bool:
    if len(before) < 2 or before[-1].caught_exc_names:
        return False
    catch = before[0].dst
    if before[0].caught_exc_names != ("builtins.StopAsyncIteration",) or stops.get(catch) != span:
        return False
    if [(edge.dst, edge.caught_exc_names) for edge in before] != [
        (edge.dst, edge.caught_exc_names) for edge in after
    ]:
        return False
    return graph.preds(catch) == (before[0], after[0])


def _async_advance_operands(
    init: ops.IRUnaryOp,
    advance: ops.IRUnaryOp,
    awaiting: ops.IRYieldFromStmt,
    writes: Mapping[str, int],
) -> bool:
    names = {advance.operand_var, advance.target, awaiting.target}
    return (
        init.target == advance.operand_var
        and init.operand_var != init.target
        and advance.span == awaiting.span
        and advance.target == awaiting.subiter_var
        and len(names) == 3
        and all(
            name is not None and name.startswith("$ir_") and writes[name] == 1 for name in names
        )
    )


def _async_stop_spans(
    scope: _Scope,
    graph: cfg.ControlFlowGraph,
) -> dict[cfg.BlockId, cfg.SourceSpan]:
    return {
        cfg.BlockId(stmt.stmt_id): stmt.span
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCatchExc)
        and stmt.target_var is None
        and not stmt.caught_type_vars
        and stmt.exc_type_vars == ("builtins.StopAsyncIteration",)
        and _statement_block(graph, stmt.stmt_id) is not None
    }


def _compiled_async_awaits(
    scope: _Scope,
    graph: cfg.ControlFlowGraph,
) -> frozenset[ops.IRYieldFromStmt]:
    stops = _async_stop_spans(scope, graph)
    if not stops:
        return frozenset()
    writes = Counter(name for stmt in scope.stmts for name in ir.stmt_write_vars(stmt))
    awaits = set()
    for index in range(3, len(scope.stmts) - 1):
        match scope.stmts[index - 3 : index + 1]:
            case (
                ops.IRUnaryOp(op=ops.UnaryOpKind.ITER_INIT, is_async_iteration=True) as init,
                ir.IRAssignConst(lit_kind=ir.LiteralKind.NONE, lit_val=None) as header,
                ops.IRUnaryOp(op=ops.UnaryOpKind.ITER_NEXT, is_async_iteration=True) as advance,
                ops.IRYieldFromStmt(is_await=True) as awaiting,
            ):
                following = scope.stmts[index + 1].stmt_id
                if (
                    _async_advance_operands(init, advance, awaiting, writes)
                    and _async_iteration_entry(graph, init, header, advance)
                    and _async_advance_edges(graph, advance, awaiting, following, stops)
                ):
                    awaits.add(awaiting)
    return frozenset(awaits)


@dataclass(frozen=True, slots=True)
class _Suspension:
    value: _Val
    state: _State
    error: _Val | None = None


# Legacy True retains both paths; "raise" has no normal successor.
_Raises: TypeAlias = bool | Literal["raise"] | _Raised | _Suspension


_ResumeOutcome: TypeAlias = tuple[_Val, _State, ls.GenActivationPhase, _Channel]


def _single_activation_phase(state: _State, generator: ids.AtomId) -> ls.GenActivationPhase | None:
    phases = state.gen_phase_map.get(generator)
    if (
        state.alloc_counts.get(generator) is ls.AllocCount.ONE
        and phases is not None
        and len(phases) == 1
    ):
        return phases.to_tuple()[0]
    return None


def _single_context_phase(state: _State, generator: ids.AtomId, phase: ls.GenPhaseKind) -> bool:
    activation = _single_activation_phase(state, generator)
    return activation is not None and activation.phase is phase


def _closed_context_exit(value: _Val, result: ls.ThreeChannelExit, entering: bool) -> _State | None:
    if result.exception is not None or not value.is_closed_exact():
        return None
    normal, yielded = result.normal, result.suspended_yield
    expected, unexpected = (yielded, normal) if entering else (normal, yielded)
    return expected if unexpected is None else None


def _saved_generator_env(state: _State, scope: _Scope) -> ImmutableMap[str, _Val]:
    return immutable_map_from_pairs(
        (name, value) for (sid, name), value in state.env_map.items() if sid == scope.scope_id
    )


def _create_activation(state: _State, body: _Scope, generator: ids.AtomId, bound: _State) -> _State:
    phase = ls.GenActivationPhase(
        ls.GenPhaseKind.CREATED, saved_env=_saved_generator_env(bound, body)
    )
    previous = state.gen_phase_map.get(generator) or ImmutableSet.empty()
    phases = previous.union(ImmutableSet.singleton(phase))
    recorded = ls.record_allocation(state, generator)
    return replace(recorded, gen_phase_map=recorded.gen_phase_map.put(generator, phases))


def _suspended_phase(state: _State, scope: _Scope, site: cfg.StmtId) -> ls.GenActivationPhase:
    return ls.GenActivationPhase(
        ls.GenPhaseKind.SUSPENDED, site, _saved_generator_env(state, scope)
    )


def _activation_statements(scope: _Scope, site: cfg.StmtId | None) -> Iterator[_Stmt]:
    stmts = iter(scope.stmts)
    if site is None:
        return stmts
    resume = next(dropwhile(lambda stmt: stmt.stmt_id != site, stmts), None)
    return chain((resume,), stmts) if isinstance(resume, ops.IRYieldFromStmt) else stmts


def _observe_delegated_activation(
    machine: _Transfer,
    scope: _Scope,
    site: cfg.StmtId,
    action: _Action,
    effect: _Suspension,
    side_exits: list[_ResumeOutcome],
) -> _Val:
    opaque = machine.opened(site)
    if action != "close_or_exit":
        phase = _suspended_phase(effect.state, scope, site)
        yielded = effect.value.join(opaque, machine.norm)
        side_exits.append((yielded, effect.state, phase, "Yield"))
    if effect.error is not None:
        stopped = ls.GenActivationPhase(ls.GenPhaseKind.EXHAUSTED)
        side_exits.append((effect.error, effect.state, stopped, "Exc"))
    return opaque


def _resume_effect(
    machine: _Transfer,
    scope: _Scope,
    site: cfg.StmtId,
    action: _Action,
    incoming: _State,
    state: _State,
    effect: _Raises,
    result: _Val,
    side_exits: list[_ResumeOutcome],
) -> tuple[_Val, _ResumeOutcome | None]:
    stopped = ls.GenActivationPhase(ls.GenPhaseKind.EXHAUSTED)
    if isinstance(effect, _Raised):
        failure: _ResumeOutcome = effect.value, effect.committed or incoming, stopped, "Exc"
        if not effect.has_normal:
            return result, failure
        side_exits.append(failure)
    elif isinstance(effect, _Suspension):
        value = _observe_delegated_activation(machine, scope, site, action, effect, side_exits)
        return result.join(value, machine.norm), None
    elif effect:
        value = result.join(machine.opened(site), machine.norm)
        return value, (value, state, stopped, "Exc") if effect == "raise" else None
    return result, None


def _can_resume(phase: ls.GenActivationPhase, action: _Action) -> bool:
    return phase.phase is ls.GenPhaseKind.SUSPENDED or (
        phase.phase is ls.GenPhaseKind.CREATED and action == "enter_or_next"
    )


def _resume_terminal(
    machine: _Transfer,
    scope: _Scope,
    stmt: _Terminal | ir.IRGoto,
    state: _State,
    result: _Val,
    action: _Action,
    channel: _Channel,
) -> _ResumeOutcome:
    if isinstance(stmt, ir.IRYieldStmt) and action == "enter_or_next":
        phase = _suspended_phase(state, scope, stmt.stmt_id)
        yielded = machine.read(state, scope, stmt.yielded_var, stmt.stmt_id)
        return result.join(yielded, machine.norm), state, phase, "Yield"
    stopped = ls.GenActivationPhase(ls.GenPhaseKind.EXHAUSTED)
    if isinstance(stmt, ir.IRReturnStmt):
        returned = machine.read(state, scope, stmt.value_var, stmt.stmt_id)
        return result.join(returned, machine.norm), state, stopped, channel
    opaque = result.join(machine.opened(stmt.stmt_id), machine.norm)
    return opaque, state, stopped, "Exc"


def _resume(
    machine: _Transfer,
    phase: ls.GenActivationPhase,
    scope: _Scope,
    state: _State,
    action: _Action,
    side_exits: list[_ResumeOutcome],
) -> _ResumeOutcome:
    if not _can_resume(phase, action):
        channel: _Channel = "Norm" if action == "close_or_exit" else "Exc"
        return _Val.bottom(), state, ls.GenActivationPhase(ls.GenPhaseKind.EXHAUSTED), channel
    state = _trace_only_guards(state)
    for name, value in phase.saved_env.items():
        state = machine.write(state, scope, name, value)
    stmts = _activation_statements(scope, phase.resume_stmt_id)
    result = _Val.bottom()
    channel = "Exc" if action == "throw_exc" else "Norm"
    for stmt in stmts:
        if isinstance(stmt, _Terminal | ir.IRGoto):
            return _resume_terminal(machine, scope, stmt, state, result, action, channel)
        incoming = state
        state, uncertain = machine.transfer(state, scope, stmt)
        result, failure = _resume_effect(
            machine, scope, stmt.stmt_id, action, incoming, state, uncertain, result, side_exits
        )
        if failure is not None:
            return failure
    return result, state, ls.GenActivationPhase(ls.GenPhaseKind.EXHAUSTED), channel
