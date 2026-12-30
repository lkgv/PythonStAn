"""Compare the M60 protocol projection with CPython's lazy execution."""

from __future__ import annotations

import asyncio
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import replace

import pytest

from pythonstan.graph.cfg_model import SourceSpan, StmtId
from pythonstan.tcb_core import ir_ops as ops
from pythonstan.tcb_core.global_base.container_iter_processor import (
    ContainerAndIterProcessor,
    SuspensionKind,
    SuspensionPhase,
    SuspensionSummary,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.options import PointerAnalysisOptions

SPAN = SourceSpan("probe.py", 1, 0)
EMPTY = ProductLatticeVal.bottom()
NONE = ProductLatticeVal.from_exact_atom(ids.NONE_ATOM_ID)


def _processor() -> tuple[ContainerAndIterProcessor, ids.SessionInternTable]:
    intern = ids.SessionInternTable()
    return ContainerAndIterProcessor(
        PointerAnalysisOptions(), intern, ConstantQuotientNormalizer(intern)
    ), intern


def _atom(intern: ids.SessionInternTable, kind: ids.AtomKind, name: str) -> ProductLatticeVal:
    return ProductLatticeVal.from_exact_atom(intern.intern_atom(ids.AtomDescriptor(kind, name)))


def _id(value: ProductLatticeVal) -> ids.AtomId:
    assert len(value.v_exact) == 1 and value.is_closed_exact()
    return ids.AtomId(next(iter(value.v_exact)))


class Conn:
    def query(self) -> str:
        return "query result"


def test_contextmanager_projection_matches_native_as_target() -> None:
    events = []

    @contextmanager
    def db() -> Iterator[Conn]:
        events.append("entered")
        try:
            yield Conn()
        finally:
            events.append("exited")

    manager = db()
    assert events == []
    with manager as connection:
        assert connection.query() == "query result"
        native_type = type(connection).__name__
    assert events == ["entered", "exited"]

    processor, intern = _processor()
    generator = processor.make_call_result(StmtId(1), "probe.db.body", SuspensionKind.GENERATOR)
    receiver = processor.make_call_result(StmtId(2), "probe.db", SuspensionKind.CONTEXT_MANAGER)
    payload = _atom(intern, ids.AtomKind.INSTANCE, f"probe.{native_type}")
    body = SuspensionSummary(
        SuspensionKind.GENERATOR,
        payload,
        NONE,
        EMPTY,
        may_return_before_yield=False,
        may_yield_after_resume=False,
    )
    wrapper = SuspensionSummary(
        SuspensionKind.CONTEXT_MANAGER,
        EMPTY,
        EMPTY,
        EMPTY,
        wrapped_generator=_id(generator),
        phase=SuspensionPhase.FRESH,
    )
    summaries = {_id(generator): body, _id(receiver): wrapper}
    enter = processor.handle_with_protocol(
        ops.IRWithEnter(StmtId(3), SPAN, "manager", "connection"), receiver, summaries
    )
    assert enter.normal == payload and enter.raised == EMPTY and enter.may_complete
    summaries[_id(receiver)] = replace(wrapper, phase=SuspensionPhase.ENTERED)
    leave = processor.handle_with_protocol(
        ops.IRWithExit(StmtId(4), SPAN, "manager", None), receiver, summaries
    )
    assert leave.normal == NONE and leave.raised == EMPTY
    repeated = processor.handle_with_protocol(
        ops.IRWithEnter(StmtId(5), SPAN, "manager", "connection"), receiver, summaries
    )
    assert repeated.normal.omega_open and repeated.raised.omega_open
    with pytest.raises(AttributeError), manager:
        pytest.fail("a contextlib generator wrapper cannot be entered twice")


def test_yield_from_delegates_send_without_using_it_as_the_return() -> None:
    events = []

    def subgen() -> Generator[str, str, int]:
        message = yield "item"
        events.append(message)
        return 41

    def outer() -> Generator[str, str, int]:
        return (yield from subgen())

    generator = outer()
    assert events == [] and next(generator) == "item"
    with pytest.raises(StopIteration) as completed:
        generator.send("message")
    assert events == ["message"] and completed.value.value == 41

    processor, intern = _processor()
    lazy = processor.make_call_result(StmtId(1), "probe.subgen", SuspensionKind.GENERATOR)
    item = _atom(intern, ids.AtomKind.CONST_STR, repr("item"))
    sent = _atom(intern, ids.AtomKind.CONST_STR, repr("message"))
    returned = _atom(intern, ids.AtomKind.CONST_INT, repr(completed.value.value))
    assert lazy not in {item, sent, returned}
    transfer = processor.handle_iter_and_generator(
        ops.IRYieldFromStmt(StmtId(2), SPAN, "dest", "lazy"),
        lazy,
        {_id(lazy): SuspensionSummary(SuspensionKind.GENERATOR, item, returned, EMPTY)},
        sent=sent,
    )
    assert (transfer.yielded, transfer.sent, transfer.normal, transfer.raised) == (
        item,
        sent,
        returned,
        EMPTY,
    )


def test_await_projects_return_and_checks_coroutine_reuse() -> None:
    async def child() -> int:
        return 42

    async def outer() -> int:
        return await child()

    expected = asyncio.run(outer())
    used = child()
    assert asyncio.run(used) == expected
    with pytest.raises(RuntimeError, match="reuse"):
        asyncio.run(used)

    processor, intern = _processor()
    lazy = processor.make_call_result(StmtId(1), "probe.child", SuspensionKind.COROUTINE)
    result = _atom(intern, ids.AtomKind.CONST_INT, repr(expected))
    assert intern.get_atom(_id(lazy)).kind is ids.AtomKind.COROUTINE
    statement = ops.IRUnaryOp(StmtId(2), SPAN, "dest", ops.UnaryOpKind.AWAIT, "lazy")
    summary = SuspensionSummary(
        SuspensionKind.COROUTINE, EMPTY, result, EMPTY, phase=SuspensionPhase.FRESH
    )
    awaited = processor.handle_iter_and_generator(statement, lazy, {_id(lazy): summary})
    assert awaited.normal == result and awaited.yielded == awaited.raised == EMPTY
    maybe_reused = processor.handle_iter_and_generator(
        statement, lazy, {_id(lazy): replace(summary, phase=None)}
    )
    assert maybe_reused.normal == result
    assert intern.get_atom(_id(maybe_reused.raised)).class_qualname == "builtins.RuntimeError"
