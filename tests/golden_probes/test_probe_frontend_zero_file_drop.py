"""Compare concrete context-manager CFG paths with native Python execution."""

from __future__ import annotations

import ast
import asyncio
import inspect
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from runpy import run_path
from textwrap import dedent
from types import FrameType
from typing import cast

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.graph.cfg_model import BlockId, ControlFlowGraph, EdgeChannel, GuardPredKind
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice.intern_table import AtomId, SlotDescriptor, SlotKind
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

_Trace = list[tuple[str, ...]]


class _TrapTruth:
    def __bool__(self) -> bool:
        raise ArithmeticError("exit truth")


@dataclass
class _Manager:
    label: str
    trace: _Trace
    entry_fails: bool = False
    exit_fails: bool = False
    suppress: bool = False
    truth_trap: bool = False

    def __enter__(self) -> str:
        self.trace.append(("enter", self.label))
        if self.entry_fails:
            raise LookupError(self.label)
        return self.label

    def __exit__(
        self, typ: type[BaseException] | None, exc: object, traceback: object
    ) -> bool | _TrapTruth:
        self.trace.append(("exit", self.label, typ.__name__ if typ else "clean"))
        if self.exit_fails:
            raise OSError(self.label)
        return _TrapTruth() if self.truth_trap else self.suppress

    async def __aenter__(self) -> str:
        self.trace.append(("await-enter", self.label))
        await asyncio.sleep(0)
        return self.__enter__()

    async def __aexit__(
        self, typ: type[BaseException] | None, exc: object, traceback: object
    ) -> bool | _TrapTruth:
        self.trace.append(("await-exit", self.label))
        await asyncio.sleep(0)
        return self.__exit__(typ, exc, traceback)


class _ContextReplay:
    """Run the concrete hook/CFG subset used in these independent probes."""

    def __init__(self, graph: ControlFlowGraph, env: dict[str, object]) -> None:
        self.graph = graph
        self.env = env
        self.exits: dict[str, Callable[..., object]] = {}

    async def enter(self, stmt: ops.IRWithEnter) -> None:
        receiver = self.env[stmt.ctx_var]
        enter = getattr(type(receiver), "__aenter__" if stmt.is_async else "__enter__")
        self.exits[stmt.ctx_var] = getattr(
            type(receiver), "__aexit__" if stmt.is_async else "__exit__"
        )
        value = enter(receiver)
        if stmt.is_async:
            value = await value
        if stmt.as_target is not None:
            self.env[stmt.as_target] = value

    async def exit(self, stmt: ops.IRWithExit) -> None:
        pending = self.env[stmt.exc_var] if stmt.exc_var is not None else None
        assert pending is None or isinstance(pending, BaseException)
        args = (
            (type(pending), pending, pending.__traceback__)
            if pending is not None
            else (None, None, None)
        )
        value = self.exits.pop(stmt.ctx_var)(self.env[stmt.ctx_var], *args)
        if stmt.is_async:
            assert inspect.isawaitable(value)
            value = await value
        if pending is not None and not value:
            raise pending

    def successor(
        self,
        block: BlockId,
        channel: EdgeChannel,
        polarity: bool | None = None,
        pending: BaseException | None = None,
    ) -> BlockId:
        channels = (
            (EdgeChannel.NORMAL, EdgeChannel.LOOP_BACK)
            if channel is EdgeChannel.NORMAL
            else (channel,)
        )
        edges = tuple(
            edge
            for edge in self.graph.succs(block)
            if edge.channel in channels and edge.guard_polarity is polarity
        )
        if pending is not None and channel is EdgeChannel.EXCEPTION:
            names = {
                name
                for cls in type(pending).__mro__
                for name in (cls.__name__, f"{cls.__module__}.{cls.__qualname__}")
            }
            return next(
                edge.dst
                for edge in edges
                if not edge.caught_exc_names or names.intersection(edge.caught_exc_names)
            )
        (edge,) = edges
        return edge.dst

    def advance_iterator(self, stmt: ops.IRUnaryOp) -> None:
        operand = self.env[stmt.operand_var]
        if stmt.op is ops.UnaryOpKind.ITER_INIT:
            self.env[stmt.target] = iter(cast(Iterable[object], operand))
        else:
            assert stmt.op is ops.UnaryOpKind.ITER_NEXT
            self.env[stmt.target] = next(cast(Iterator[object], operand))

    def bind(self, stmt: ir.IRStmt) -> bool:
        match stmt:
            case ir.IRAssignConst(target=target, lit_val=literal):
                self.env[target] = literal
            case ir.IRCopyVar(target=target, source=source):
                self.env[target] = self.env[source]
            case ir.IRLoadAttr(target=target, base_var=base, attr_name=name):
                self.env[target] = getattr(self.env[base], name)
            case ir.IRStoreAttr(base_var=base, attr_name=name, value_var=source):
                setattr(self.env[base], name, self.env[source])
            case ops.IRBinOp(target=target, op=ops.BinOpKind.IS, left_var=lhs, right_var=rhs):
                self.env[target] = self.env[lhs] is self.env[rhs]
            case _:
                return False
        return True

    def invoke(self, stmt: ir.IRCallStmt) -> None:
        if stmt.func_var == "$opaque_Delete":
            assert stmt.target is not None and not stmt.pos_args and not stmt.kw_args
            self.env.pop(stmt.target, None)
            return
        call = self.env[stmt.func_var]
        assert callable(call) and not stmt.kw_args
        assert not any(starred for _, starred in stmt.pos_args)
        result = call(*(self.env[arg] for arg, _ in stmt.pos_args))
        if stmt.target is not None:
            self.env[stmt.target] = result

    async def execute(self, stmt: ir.IRStmt, pending: BaseException | None) -> None:
        match stmt:
            case ops.IRWithEnter():
                await self.enter(stmt)
            case ops.IRWithExit():
                await self.exit(stmt)
            case ir.IRCatchExc(target_var=target):
                assert pending is not None
                if target is not None:
                    self.env[target] = pending
            case ir.IRCallStmt():
                self.invoke(stmt)
            case ir.IRRaiseStmt(exc_var=name):
                value = (
                    pending
                    if name is None or name == "$runtime_active_exception"
                    else self.env[name]
                )
                if value is None:
                    raise RuntimeError("No active exception to reraise")
                assert isinstance(value, BaseException)
                raise value
            case ir.IRGoto() | ir.IRJumpCond():
                return
            case item:
                if not self.bind(item):
                    raise AssertionError(f"unhandled probe instruction {item!r}")

    async def run(self, scope: ir.IRScopeUnit) -> object:
        by_id = {BlockId(stmt.stmt_id): stmt for stmt in scope.stmts}
        block = self.successor(self.graph.entry_block, EdgeChannel.NORMAL)
        pending: BaseException | None = None
        for _ in range(4 * len(scope.stmts)):
            if block == self.graph.uncaught_exc_exit_block:
                assert pending is not None
                raise pending
            if block == self.graph.normal_exit_block:
                return None
            stmt = by_id[block]
            if isinstance(stmt, ir.IRReturnStmt):
                return self.env[stmt.value_var] if stmt.value_var is not None else None
            channel = EdgeChannel.NORMAL
            polarity = None
            try:
                if isinstance(stmt, ops.IRUnaryOp):
                    self.advance_iterator(stmt)
                else:
                    await self.execute(stmt, pending)
                if isinstance(stmt, ir.IRCatchExc):
                    pending = None
                if isinstance(stmt, ir.IRJumpCond):
                    polarity = bool(self.env[stmt.cond_var])
            except (
                ArithmeticError,
                LookupError,
                OSError,
                RuntimeError,
                StopIteration,
                ValueError,
            ) as exc:
                pending, channel = exc, EdgeChannel.EXCEPTION
            block = self.successor(block, channel, polarity, pending)
        raise AssertionError("context-manager CFG did not finish")


def _lower(source: str) -> tuple[ir.IRScopeUnit, ControlFlowGraph]:
    tree = ast.parse(source)
    tac = TACLoweringPass().lower_module(tree)
    units, graphs = IRAndCFGBuilder(typed_context_protocol=True).build_module(
        "fixture.py", "fixture", source, tac
    )
    (unit,) = (unit for unit in units if unit.qualname == "fixture.run")
    (graph,) = (graph for graph in graphs if graph.scope_id == unit.scope_id)
    return unit, graph


_FINALLY_SOURCE = dedent("""
    def run():
        try:
            note('body')
            if choose('return-body'):
                return holder.value
            fail('body')
        except (LookupError, ValueError) as caught:
            note('handler')
            if choose('return-handler'):
                return caught
            fail('handler')
        else:
            note('else')
            fail('else')
        finally:
            holder.value = 'changed'
            note('cleanup')
            fail('cleanup')
            if choose('override'):
                return 'override'
            if choose('reraise'):
                raise
        note('after')
        return 'normal'
""")


@dataclass
class _Payload:
    value: str = "before"


def _observed_value(call: Callable[[], object]) -> tuple[object, ...]:
    try:
        result = call()
    except (ArithmeticError, LookupError, OSError, RuntimeError, ValueError) as error:
        return ("raised", type(error), error.args)
    if isinstance(result, BaseException):
        return ("returned exception", type(result), result.args)
    return ("returned", result)


@pytest.mark.parametrize(
    ("decisions", "faults", "events", "expected"),
    [
        ((), {}, ("body", "else", "cleanup", "after"), ("returned", "normal")),
        (("return-body",), {}, ("body", "cleanup"), ("returned", "before")),
        (
            ("return-handler",),
            {"body": ValueError},
            ("body", "handler", "cleanup"),
            ("returned exception", ValueError, ("body",)),
        ),
        (
            (),
            {"body": LookupError},
            ("body", "handler", "cleanup", "after"),
            ("returned", "normal"),
        ),
        ((), {"body": OSError}, ("body", "cleanup"), ("raised", OSError, ("body",))),
        ((), {"else": OSError}, ("body", "else", "cleanup"), ("raised", OSError, ("else",))),
        (
            (),
            {"body": LookupError, "handler": OSError},
            ("body", "handler", "cleanup"),
            ("raised", OSError, ("handler",)),
        ),
        (("override",), {"body": OSError}, ("body", "cleanup"), ("returned", "override")),
        (
            ("return-body",),
            {"cleanup": ArithmeticError},
            ("body", "cleanup"),
            ("raised", ArithmeticError, ("cleanup",)),
        ),
        (("reraise",), {"body": OSError}, ("body", "cleanup"), ("raised", OSError, ("body",))),
        (
            ("truth-error",),
            {},
            ("body", "cleanup"),
            ("raised", ArithmeticError, ("exit truth",)),
        ),
        (
            ("reraise",),
            {},
            ("body", "else", "cleanup"),
            ("raised", RuntimeError, ("No active exception to reraise",)),
        ),
    ],
)
def test_shared_finally_routes_each_concrete_completion(
    decisions: tuple[str, ...],
    faults: dict[str, type[Exception]],
    events: tuple[str, ...],
    expected: tuple[object, ...],
) -> None:
    trace: list[str] = []
    holder = _Payload()

    def fail(site: str) -> None:
        if site in faults:
            raise faults[site](site)

    def choose(action: str) -> bool | _TrapTruth:
        if action == "return-body" and "truth-error" in decisions:
            return _TrapTruth()
        return action in decisions

    env: dict[str, object] = {
        "note": trace.append,
        "choose": choose,
        "fail": fail,
        "holder": holder,
    }
    namespace = env.copy()
    exec(_FINALLY_SOURCE, namespace)
    native = namespace["run"]
    assert callable(native)
    assert _observed_value(native) == expected
    assert tuple(trace) == events and holder.value == "changed"

    trace.clear()
    holder.value = "before"
    scope, graph = _lower(_FINALLY_SOURCE)
    replay = _ContextReplay(graph, env)
    assert _observed_value(lambda: asyncio.run(replay.run(scope))) == expected
    assert tuple(trace) == events and holder.value == "changed"
    assert not any(block.is_loop_header for block in graph.blocks)
    (store,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRStoreAttr))
    assert store.attr_name == "value"
    assert any(
        isinstance(stmt, ir.IRReturnStmt) and (stmt.value_var or "").startswith("$ret_latch_")
        for stmt in scope.stmts
    )


@pytest.mark.parametrize("breaks", [False, True])
@pytest.mark.parametrize("loop", ["while more():", "for item in items:"])
def test_finally_unwinds_contexts_in_order_for_loop_transfers(breaks: bool, loop: str) -> None:
    source = dedent(f"""
        def run():
            {loop}
                with outer:
                    try:
                        with inner:
                            note('body')
                            if skip():
                                continue
                            break
                    finally:
                        note('finally')
            else:
                note('else')
            note('after')
    """)
    results = []
    for replaying in (False, True):
        trace: _Trace = []
        checks = iter((True, True, False))
        skips = iter((True, not breaks))

        def note(site: str, log: _Trace = trace) -> None:
            log.append((site,))

        env: dict[str, object] = {
            "more": checks.__next__,
            "skip": skips.__next__,
            "items": (0, 1),
            "outer": _Manager("outer", trace),
            "inner": _Manager("inner", trace),
            "note": note,
        }
        if replaying:
            scope, graph = _lower(source)
            assert asyncio.run(_ContextReplay(graph, env).run(scope)) is None
            assert sum(block.is_loop_header for block in graph.blocks) == 1
        else:
            exec(source, env)
            native = env["run"]
            assert callable(native) and native() is None
        results.append(trace)
    iteration = [
        ("enter", "outer"),
        ("enter", "inner"),
        ("body",),
        ("exit", "inner", "clean"),
        ("finally",),
        ("exit", "outer", "clean"),
    ]
    tail = [("after",)] if breaks else [("else",), ("after",)]
    assert results[0] == results[1] == iteration * 2 + tail


def test_finally_bare_raise_restores_lexical_exception_after_an_inner_handler() -> None:
    source = dedent("""
        def run(origin, inner):
            try:
                raise origin
            finally:
                try:
                    raise inner
                except ValueError as caught:
                    caught = None
                raise
    """)
    namespace: dict[str, object] = {}
    exec(source, namespace)
    run = namespace["run"]
    assert callable(run)
    scope, graph = _lower(source)
    for replaying in (False, True):
        outer, inner = OSError("original"), ValueError("nested")
        with pytest.raises(OSError) as raised:
            if replaying:
                replay = _ContextReplay(graph, {"origin": outer, "inner": inner})
                asyncio.run(replay.run(scope))
            else:
                run(outer, inner)
        assert raised.value is outer


@pytest.mark.parametrize("loop", ["while entered():", "for item in items:"])
def test_finalizer_break_supersedes_the_pending_return(loop: str) -> None:
    source = dedent(f"""
        def run():
            {loop}
                try:
                    return 'discarded'
                finally:
                    note('cleanup')
                    break
            else:
                note('else')
            note('after')
            return 'survived'
    """)
    trace: list[str] = []
    env: dict[str, object] = {"entered": lambda: True, "items": (0,), "note": trace.append}
    namespace = env.copy()
    exec(source, namespace)
    native = namespace["run"]
    assert callable(native) and native() == "survived"
    assert trace == ["cleanup", "after"]
    trace.clear()
    scope, graph = _lower(source)
    assert asyncio.run(_ContextReplay(graph, env).run(scope)) == "survived"
    assert trace == ["cleanup", "after"]


def test_nested_finalizers_forward_the_same_snapshotted_return() -> None:
    source = dedent("""
        def run():
            item = 'before'
            try:
                try:
                    return item
                finally:
                    item = 'after-inner'
                    note('inner')
            finally:
                note(item)
    """)
    trace: list[str] = []
    env: dict[str, object] = {"note": trace.append}
    namespace = env.copy()
    exec(source, namespace)
    native = namespace["run"]
    assert callable(native) and native() == "before"
    assert trace == ["inner", "after-inner"]
    trace.clear()
    scope, graph = _lower(source)
    assert asyncio.run(_ContextReplay(graph, env).run(scope)) == "before"
    assert trace == ["inner", "after-inner"]
    assert not any(block.is_loop_header for block in graph.blocks)


def test_rich_comparison_result_truth_remains_exceptional_native_control() -> None:
    source = (
        "def run(x):\n"
        "    try:\n        if x < 3: return 'yes'\n        return 'no'\n"
        "    except ArithmeticError:\n        return 'raised'\n"
    )
    events: list[str] = []

    class Rich:
        def __lt__(self, other: int) -> _TrapTruth:
            events.append(f"compare {other}")
            return _TrapTruth()

    namespace: dict[str, object] = {}
    exec(source, namespace)
    native = namespace["run"]
    assert callable(native)
    assert [native(value) for value in (2, 3, Rich())] == ["yes", "no", "raised"]
    assert events == ["compare 3"]
    scope, graph = _lower(source)
    (comparison,) = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRBinOp))
    (jump,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond))
    (caught,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCatchExc))
    assert comparison.target == jump.cond_var
    for producer in (comparison.stmt_id, jump.stmt_id):
        exceptional = graph.succs(BlockId(producer), EdgeChannel.EXCEPTION)
        assert any(
            edge.dst == BlockId(caught.stmt_id) and edge.caught_exc_names == ("ArithmeticError",)
            for edge in exceptional
        )
    normal = graph.succs(BlockId(jump.stmt_id), EdgeChannel.NORMAL)
    assert {edge.guard_polarity for edge in normal} == {False, True}
    assert all(
        (guard := edge.guard_spec) is not None
        and (guard.pred_kind, guard.cmp_op) == (GuardPredKind.CMP_ORDER, "<")
        for edge in normal
    )


def _scope_source(asynchronous: bool, action: str, *, assigning: bool = False) -> str:
    prefix = "async " if asynchronous else ""
    binding = "holder.item" if assigning else "b"
    return (
        f"{prefix}def run():\n"
        "    global inner\n"
        f"    {prefix}with outer as a, inner as {binding}:\n"
        "        note(a, b)\n"
        "        inner = other\n"
        f"        {action}\n"
        "    note('after')\n"
        "    return 'after'\n"
    )


def _environment(case: str, trace: _Trace) -> dict[str, object]:
    def note(*items: str) -> None:
        trace.append(("body", *items))

    class Holder:
        @property
        def item(self) -> str:
            return "unchanged"

        @item.setter
        def item(self, value: str) -> None:
            trace.append(("assign", value))
            raise ValueError("assignment failed")

    return {
        "note": note,
        "holder": Holder(),
        "outer": _Manager(
            "outer", trace, suppress=case in {"entry-error", "outer-suppresses", "exit-suppressed"}
        ),
        "inner": _Manager(
            "inner",
            trace,
            entry_fails=case == "entry-error",
            exit_fails=case in {"exit-error", "exit-suppressed"},
            suppress=case == "inner-suppresses",
            truth_trap=case in {"ignore-clean-result", "truth-error"},
        ),
        "other": _Manager("other", trace),
        "failure": ValueError("body error"),
    }


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize(
    ("case", "action"),
    [
        ("normal", "pass"),
        ("return", "return b"),
        ("entry-error", "pass"),
        ("target-error", "pass"),
        ("outer-suppresses", "raise failure"),
        ("inner-suppresses", "raise failure"),
        ("body-propagates", "raise failure"),
        ("exit-error", "return b"),
        ("exit-suppressed", "return b"),
        ("ignore-clean-result", "pass"),
        ("truth-error", "raise failure"),
    ],
)
def test_typed_context_cfg_matches_native_resources_and_cleanup(
    asynchronous: bool, case: str, action: str
) -> None:
    source = _scope_source(asynchronous, action, assigning=case == "target-error")
    scope, graph = _lower(source)
    operations = [s for s in scope.stmts if isinstance(s, (ops.IRWithEnter, ops.IRWithExit))]
    entries = [s for s in operations if isinstance(s, ops.IRWithEnter)]
    assert len(entries) == 2 and entries[0].ctx_var != entries[1].ctx_var
    for stmt in operations:
        assert stmt.is_async is asynchronous
        channels = {edge.channel for edge in graph.succs(BlockId(stmt.stmt_id))}
        expected = {EdgeChannel.NORMAL, EdgeChannel.EXCEPTION}
        if asynchronous:
            expected.add(EdgeChannel.YIELD_SUSPEND)
        assert channels == expected

    async def observe(replay: bool) -> tuple[object, _Trace]:
        trace: _Trace = []
        env = _environment(case, trace)
        try:
            if replay:
                returned = await _ContextReplay(graph, env).run(scope)
            else:
                exec(source, env)
                run = env["run"]
                assert callable(run)
                returned = run()
                if inspect.isawaitable(returned):
                    returned = await returned
        except (ArithmeticError, LookupError, OSError, ValueError) as exc:
            returned = type(exc).__name__, str(exc)
        return returned, trace

    assert asyncio.run(observe(True)) == asyncio.run(observe(False))


def test_default_builder_preserves_existing_synchronous_call_graph_producers() -> None:
    source = "def run():\n    with manager as value:\n        return value\n"
    tree = TACLoweringPass().lower_module(ast.parse(source))
    units, _ = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tree)
    (unit,) = (unit for unit in units if unit.qualname == "fixture.run")
    names = {stmt.attr_name for stmt in unit.stmts if isinstance(stmt, ir.IRLoadAttr)}
    assert {"__enter__", "__exit__"} <= names
    assert not any(isinstance(stmt, (ops.IRWithEnter, ops.IRWithExit)) for stmt in unit.stmts)


@pytest.mark.parametrize("asynchronous", [False, True])
def test_manager_expression_runs_once_and_exit_is_selected_before_body(
    asynchronous: bool,
) -> None:
    prefix = "async " if asynchronous else ""
    source = (
        f"{prefix}def run():\n"
        f"    {prefix}with acquire() as resource:\n"
        "        replace_exit()\n"
        "        return resource\n"
    )
    scope, graph = _lower(source)

    async def observe(replay: bool) -> _Trace:
        trace: _Trace = []

        class Subject(_Manager):
            pass

        def acquire() -> Subject:
            trace.append(("acquire",))
            return Subject("subject", trace)

        def replacement(*_: object) -> bool:
            trace.append(("incorrect new exit",))
            return False

        async def replacement_async(*values: object) -> bool:
            return replacement(*values)

        def replace_exit() -> None:
            attribute = "__aexit__" if asynchronous else "__exit__"
            setattr(Subject, attribute, replacement_async if asynchronous else replacement)

        env: dict[str, object] = {"acquire": acquire, "replace_exit": replace_exit}
        if replay:
            returned = await _ContextReplay(graph, env).run(scope)
        else:
            exec(source, env)
            run = env["run"]
            assert callable(run)
            returned = run()
            if inspect.isawaitable(returned):
                returned = await returned
        assert returned == "subject"
        assert trace.count(("acquire",)) == 1
        assert trace[-1] == ("exit", "subject", "clean")
        return trace

    assert asyncio.run(observe(True)) == asyncio.run(observe(False))


@pytest.mark.parametrize("action", ["break", "exhausted"])
def test_loop_jump_unwinds_only_the_managers_inside_the_loop(action: str) -> None:
    source = """\
def run():
    with outer:
        while ready():
            with middle, inner:
                if repeat():
                    continue
                if finish():
                    break
                note('body tail')
        else:
            note('loop else')
        note('after loop')
"""
    scope, graph = _lower(source)
    transfers = {
        stmt.span.start_line: graph.succs(BlockId(stmt.stmt_id))[0].channel
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRGoto)
    }
    assert transfers[6] is EdgeChannel.LOOP_BACK
    assert transfers[8] is EdgeChannel.NORMAL

    async def observe(replay: bool) -> _Trace:
        trace: _Trace = []
        env = _environment("normal", trace)
        rounds = iter((True, True, False))
        repeat = iter((True, False))
        env.update(
            middle=_Manager("middle", trace),
            ready=lambda: next(rounds),
            repeat=lambda: next(repeat),
            finish=lambda: action == "break",
        )
        if replay:
            await _ContextReplay(graph, env).run(scope)
        else:
            exec(source, env)
            run = env["run"]
            assert callable(run)
            run()
        return trace

    native = asyncio.run(observe(False))
    assert native == asyncio.run(observe(True))
    assert (("body", "loop else") in native) is (action == "exhausted")
    assert native[-2:] == [("body", "after loop"), ("exit", "outer", "clean")]


def test_for_else_transfers_keep_the_lexically_enclosing_loop() -> None:
    source = """\
def run(outer, inner):
    for item in outer:
        for other in inner:
            if other:
                continue
            break
        else:
            continue
        note('after inner')
    else:
        note('outer else')
    note('after outer')
"""
    scope, graph = _lower(source)
    transfers = {
        stmt.span.start_line: graph.succs(BlockId(stmt.stmt_id))[0]
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRGoto)
    }
    inner_continue, inner_break, outer_continue = (transfers[line] for line in (5, 6, 8))
    assert inner_continue.channel is outer_continue.channel is EdgeChannel.LOOP_BACK
    assert inner_continue.dst != outer_continue.dst
    assert inner_break.channel is EdgeChannel.NORMAL
    by_block = {BlockId(stmt.stmt_id): stmt for stmt in scope.stmts}
    after = graph.succs(inner_break.dst, EdgeChannel.NORMAL)[0].dst
    assert by_block[after].span.start_line == 9


@pytest.mark.parametrize("action", ["break", "exhausted", "advance-error"])
def test_for_else_exits_on_actual_iterator_exhaustion(action: str) -> None:
    source = """\
def run():
    for item in sequence:
        note(item)
        if stop():
            break
    else:
        note('loop else')
    note('after loop')
"""
    scope, graph = _lower(source)
    init, advance = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRUnaryOp))
    assert init.op is ops.UnaryOpKind.ITER_INIT and advance.op is ops.UnaryOpKind.ITER_NEXT
    assert advance.operand_var == init.target
    caught = graph.succs(BlockId(advance.stmt_id), EdgeChannel.EXCEPTION)
    assert [edge.caught_exc_names for edge in caught] == [("builtins.StopIteration",), ()]
    assert all(not edge.caught_exc_names for edge in graph.succs(BlockId(init.stmt_id)))

    async def observe(replay: bool) -> _Trace:
        trace: _Trace = []
        values = iter(("one", "two"))

        class Sequence:
            def __iter__(self) -> Iterator[str]:
                trace.append(("iter",))
                return self

            def __next__(self) -> str:
                trace.append(("next",))
                try:
                    return next(values)
                except StopIteration:
                    if action == "advance-error":
                        raise ValueError("broken iterator") from None
                    raise

        env = _environment("normal", trace)
        env.update(sequence=Sequence(), stop=lambda: action == "break")
        try:
            if replay:
                await _ContextReplay(graph, env).run(scope)
            else:
                exec(source, env)
                run = env["run"]
                assert callable(run)
                run()
        except ValueError as exc:
            trace.append(("error", str(exc)))
        return trace

    native = asyncio.run(observe(False))
    assert native == asyncio.run(observe(True))
    assert native.count(("iter",)) == 1
    assert (("body", "loop else") in native) is (action == "exhausted")


@pytest.mark.parametrize("tuple_induction", [False, True])
def test_eager_rhs_public_export_preserves_source_and_protocol_callers(
    tmp_path: Path, tuple_induction: bool
) -> None:
    returned_row = "(17, 2)" if tuple_induction else "17"
    clauses = (
        "k, tag in values if first_guard(k) and second_guard(tag)"
        if tuple_induction
        else ("k in values")
    )
    guards = (
        "def first_guard(value): return True\ndef second_guard(value): return True\n"
        if tuple_induction
        else ""
    )
    source = f"""\
class Rows:
    def __iter__(self):
        self.available = True
        return self
    def __next__(self):
        if not self.available:
            raise StopIteration
        self.available = False
        return {returned_row}
{guards}def payload(value):
    return value
def entry(values):
    real = []
    out = []
    out += [payload(k) for {clauses}]; real.append(23)
    return out, real
observed = entry(Rows())
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    calls: list[tuple[str, str]] = []

    def observe(frame: FrameType, event: str, arg: object) -> None:
        if frame.f_code.co_filename != str(path):
            return
        if event == "c_call" and getattr(arg, "__qualname__", None) == "list.append":
            calls.append((frame.f_code.co_name, "list.append"))
        if event == "call" and frame.f_back is not None:
            name = frame.f_code.co_name
            if name in {"payload", "__iter__", "__next__", "first_guard", "second_guard"}:
                calls.append((frame.f_back.f_code.co_name, name))

    previous = sys.getprofile()
    sys.setprofile(observe)
    try:
        native = run_path(str(path))
    finally:
        sys.setprofile(previous)
    assert native["observed"] == ([17], [23])
    inner = "entry" if sys.version_info >= (3, 12) else "<listcomp>"
    guard_names = ("first_guard", "second_guard") if tuple_induction else ()
    guard_calls = [(inner, name) for name in guard_names]
    assert calls == [
        ("entry", "__iter__"),
        (inner, "__next__"),
        *guard_calls,
        (inner, "payload"),
        (inner, "__next__"),
        ("entry", "list.append"),
    ]

    output = DemandDrivenOrchestrator().run_project(str(tmp_path))
    assert not output.syntax_residuals
    index = output.sym_index
    (child,) = (
        unit
        for sid in index.scope_ids_in_project()
        if (unit := index.get_scope_unit(sid)).is_comprehension
    )
    assert child.parent_scope_id is not None
    host = index.get_scope_unit(child.parent_scope_id)
    assert host.qualname == "fixture.entry"
    binder = output.intern.intern_slot(SlotDescriptor(SlotKind.PARAM, child.scope_id, ".0"))
    assert output.pt_solver.get_slot_val(binder).v_exact
    raw = output.pt_solver.call_edges()
    appends = [edge for edge in raw if edge.callee_qualname == "builtins.list.append"]
    assert {edge.caller_scope for edge in appends} == {host.qualname, child.qualname}
    assert len({edge.callsite_line for edge in appends}) == 1
    assert any(edge.callee_qualname == child.qualname for edge in raw)
    visible = CallGraphClient().extract_call_graph(output)
    expected_child = host.qualname if sys.version_info >= (3, 12) else child.qualname
    actual = {(edge.caller_scope, edge.callee_qualname) for edge in visible}
    assert (host.qualname, "fixture:Rows.__iter__") in actual
    assert (expected_child, "fixture:Rows.__next__") in actual
    assert (expected_child, "fixture:payload") in actual
    if tuple_induction:
        assert (expected_child, "fixture:first_guard") in actual
        assert (expected_child, "fixture:second_guard") in actual
    assert [
        (edge.caller_scope, edge.callsite_line)
        for edge in visible
        if edge.callee_qualname == "builtins.list.append"
    ] == [(host.qualname, appends[0].callsite_line)]
    if sys.version_info >= (3, 12):
        assert not any("<listcomp>" in edge.callee_qualname for edge in visible)

    records = TypeInferenceClient().extract_project_types(output)
    assert not any(
        row.var_location == ".0" or row.var_location.startswith("<listcomp>") for row in records
    )
    private = {"k", "tag"} if tuple_induction else {"k"}
    assert not any(row.lexical_scope == "entry" and row.var_location in private for row in records)
    assert any(
        row.lexical_scope == child.qualname.removeprefix("fixture.") and row.var_location == "k"
        for row in records
    )


def test_module_eager_rhs_exports_native_calls_and_preserves_callback_global(
    tmp_path: Path,
) -> None:
    source = """\
key = 37
class Rows:
    def __iter__(self):
        self.pending = True
        return self
    def __next__(self):
        if not self.pending:
            raise StopIteration
        self.pending = False
        return ("inner key", 9)
def payload(item, suffix):
    return (key, item, suffix)
values = []
real = []
values += [payload(key, suffix) for key, suffix in Rows()]; real.append(2)
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    trace: list[tuple[str, str]] = []

    def observe(frame: FrameType, event: str, _arg: object) -> None:
        prior = frame.f_back
        if event == "call" and prior is not None and frame.f_code.co_filename == str(path):
            trace.append((prior.f_code.co_name, frame.f_code.co_name))

    previous = sys.getprofile()
    sys.setprofile(observe)
    try:
        native = run_path(str(path))
    finally:
        sys.setprofile(previous)
    inner = "<module>" if sys.version_info >= (3, 12) else "<listcomp>"
    assert native["values"] == [(37, "inner key", 9)]
    assert native["real"] == [2] and native["key"] == 37 and "suffix" not in native
    assert ("<module>", "__iter__") in trace
    assert [(caller, callee) for caller, callee in trace if callee in {"__next__", "payload"}] == [
        (inner, "__next__"),
        (inner, "payload"),
        (inner, "__next__"),
    ]

    output = DemandDrivenOrchestrator().run_project(str(tmp_path))
    assert not output.syntax_residuals
    units = [
        output.sym_index.get_scope_unit(sid) for sid in output.sym_index.scope_ids_in_project()
    ]
    (host,) = [unit for unit in units if unit.kind is ir.ScopeKind.MODULE]
    (child,) = [unit for unit in units if unit.is_comprehension]
    (callback,) = [unit for unit in units if unit.qualname == "fixture.payload"]
    assert host.qualname == "fixture" and child.parent_scope_id == host.scope_id
    assert "key" in callback.global_vars and "key" not in callback.local_vars
    module_key = output.intern.intern_slot(SlotDescriptor(SlotKind.VAR, host.scope_id, "key"))
    key = output.pt_solver.get_slot_val(module_key)
    assert key.is_closed_exact()
    assert {output.intern.get_atom(AtomId(atom)).const_val for atom in key.v_exact} == {37}
    binder = output.intern.intern_slot(SlotDescriptor(SlotKind.PARAM, child.scope_id, ".0"))
    assert output.pt_solver.get_slot_val(binder).v_exact

    visible = CallGraphClient().extract_call_graph(output)
    caller = host.qualname if sys.version_info >= (3, 12) else child.qualname
    pairs = {(edge.caller_scope, edge.callee_qualname) for edge in visible}
    assert (host.qualname, "fixture:Rows.__iter__") in pairs
    assert (caller, "fixture:Rows.__next__") in pairs
    assert (caller, "fixture:payload") in pairs
    assert [
        edge.caller_scope for edge in visible if edge.callee_qualname == "builtins.list.append"
    ] == [host.qualname]
    records = TypeInferenceClient().extract_project_types(output)
    assert not any(
        row.var_location == ".0" or row.var_location.startswith("<listcomp>") for row in records
    )
    assert {row.lexical_scope for row in records if row.var_location == "suffix"} == {
        "<listcomp>",
        "payload",
    }
