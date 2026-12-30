"""Verify channel separation, trusted protocol metadata and option-controlled slots."""

from __future__ import annotations

from dataclasses import dataclass, replace

import pytest

from pythonstan.graph.cfg_model import ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core import ir_ops as ops
from pythonstan.tcb_core.global_base.container_iter_processor import (
    CallbackFlow,
    ContainerAndIterProcessor,
    DictEntry,
    SuspensionChannel,
    SuspensionKind,
    SuspensionPhase,
    SuspensionSummary,
    suspension_kind,
    suspension_slot,
)
from pythonstan.tcb_core.ir_nodes import IRFuncDef
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal as Value,
)
from pythonstan.tcb_core.options import ContainerSensitivityMode, PointerAnalysisOptions

SITE = StmtId(5)
SPAN = SourceSpan("module.py", 2, 0)
NONE = Value.from_exact_atom(ids.NONE_ATOM_ID)
EMPTY = Value.bottom()


def _id(value: Value) -> ids.AtomId:
    assert len(value.v_exact) == 1 and value.is_closed_exact()
    return ids.AtomId(next(iter(value.v_exact)))


@dataclass(frozen=True)
class _Runtime:
    intern: ids.SessionInternTable
    norm: ConstantQuotientNormalizer

    def processor(self, opts: PointerAnalysisOptions | None = None) -> ContainerAndIterProcessor:
        return ContainerAndIterProcessor(opts or PointerAnalysisOptions(), self.intern, self.norm)

    def atom(
        self, kind: ids.AtomKind, name: str, literal: str | bytes | int | None = None
    ) -> Value:
        return Value.from_exact_atom(
            self.intern.intern_atom(ids.AtomDescriptor(kind, name, const_val=literal))
        )

    def container(self, name: str) -> ids.AtomId:
        return self.intern.intern_atom(
            ids.AtomDescriptor(ids.AtomKind.INSTANCE, name, class_qualname=f"builtins.{name}")
        )

    def names(self, value: Value) -> set[str]:
        return {self.intern.get_atom(ids.AtomId(atom)).qualname for atom in value.all_known_atoms()}


@pytest.fixture
def runtime() -> _Runtime:
    intern = ids.SessionInternTable()
    return _Runtime(intern, ConstantQuotientNormalizer(intern))


@pytest.mark.parametrize(
    ("is_async", "is_gen", "is_coro", "expected"),
    [
        (False, False, False, None),
        (False, True, False, SuspensionKind.GENERATOR),
        (True, True, False, SuspensionKind.ASYNC_GENERATOR),
        (True, False, False, SuspensionKind.COROUTINE),
        (False, False, True, SuspensionKind.COROUTINE),
    ],
)
def test_classify_definition_flags(
    is_async: bool, is_gen: bool, is_coro: bool, expected: SuspensionKind | None
) -> None:
    definition = IRFuncDef(SITE, SPAN, "f", ScopeId(0), is_async, is_gen, is_coroutine=is_coro)
    assert suspension_kind(definition) is expected


def test_channel_slots_are_object_private() -> None:
    assert {
        suspension_slot(ids.AtomId(11), channel).key_label for channel in SuspensionChannel
    } == {
        "$yield",
        "$return",
        "$raise",
        "$send",
    }
    one = suspension_slot(ids.AtomId(11), SuspensionChannel.YIELD)
    other = suspension_slot(ids.AtomId(12), SuspensionChannel.YIELD)
    assert one != other and one.kind is other.kind is ids.SlotKind.FIELD_CONST


def test_generator_next_can_yield_or_finish_without_returning_stop_value(runtime: _Runtime) -> None:
    processor = runtime.processor()
    obj = processor.make_call_result(SITE, "f", SuspensionKind.GENERATOR)
    item = runtime.atom(ids.AtomKind.CONST_INT, "7", 7)
    exception = runtime.atom(ids.AtomKind.INSTANCE, "builtins.OSError")
    summary = SuspensionSummary(SuspensionKind.GENERATOR, item, NONE, exception)
    summaries = {_id(obj): summary}
    iteration = ops.IRUnaryOp(SITE, SPAN, "dest", ops.UnaryOpKind.ITER_INIT, "src")
    assert processor.handle_iter_and_generator(iteration, obj, summaries).normal == obj
    step = replace(iteration, op=ops.UnaryOpKind.ITER_NEXT)
    advanced = processor.handle_iter_and_generator(step, obj, summaries)
    assert advanced.normal == item and advanced.may_complete and advanced.yielded == EMPTY
    assert advanced.sent == NONE
    assert runtime.names(advanced.raised) == {"builtins.StopIteration", "builtins.OSError"}
    active = processor.handle_iter_and_generator(
        step, obj, {_id(obj): replace(summary, returned=EMPTY)}
    )
    assert active.raised == exception and not active.may_complete


def test_unknown_missing_and_heuristic_generator_alternatives_remain_open(
    runtime: _Runtime,
) -> None:
    processor = runtime.processor()
    obj = processor.make_call_result(SITE, "f", SuspensionKind.GENERATOR)
    item = runtime.atom(ids.AtomKind.CONST_INT, "7", 7)
    exception = runtime.atom(ids.AtomKind.INSTANCE, "builtins.OSError")
    summary = SuspensionSummary(SuspensionKind.GENERATOR, item, NONE, exception)
    statement = ops.IRYieldFromStmt(SITE, SPAN, "dest", "src")
    foreign = runtime.atom(ids.AtomKind.INSTANCE, "foreign")
    mixed = obj.join(foreign, runtime.norm)
    bound = processor.handle_iter_and_generator(
        statement,
        mixed,
        {_id(obj): summary, _id(foreign): summary},
    )
    assert bound.normal.v_exact.contains(ids.NONE_ATOM_ID) and bound.normal.omega_open
    assert bound.yielded.v_exact.contains(_id(item)) and bound.yielded.omega_open
    assert bound.raised.v_exact.contains(_id(exception)) and bound.raised.omega_open
    inherited = runtime.intern.intern_port(
        ids.OpenBoundaryPort(ids.OpenPortKind.DYNAMIC_EVAL, StmtId(81))
    )
    obj_with_open = obj.join(Value.from_open_port(inherited), runtime.norm)
    partial = processor.handle_iter_and_generator(statement, obj_with_open, {_id(obj): summary})
    assert partial.normal.omega_open.contains(inherited)
    assert partial.yielded.omega_open.contains(inherited)
    assert partial.raised.omega_open.contains(inherited)
    heuristic = Value(v_heur=obj.v_exact)
    for value in (EMPTY, heuristic, foreign):
        result = processor.handle_iter_and_generator(statement, value, {})
        assert result.normal.omega_open and not result.normal.v_exact


def test_await_does_not_own_exceptions_or_delegate_unsupported_synchronous_values(
    runtime: _Runtime,
) -> None:
    processor = runtime.processor()
    obj = processor.make_call_result(SITE, "f", SuspensionKind.COROUTINE)
    failed = runtime.atom(ids.AtomKind.INSTANCE, "builtins.ValueError")
    summary = SuspensionSummary(
        SuspensionKind.COROUTINE, EMPTY, EMPTY, failed, phase=SuspensionPhase.FRESH
    )
    await_stmt = ops.IRYieldFromStmt(SITE, SPAN, "dest", "src", is_await=True)
    transfer = processor.handle_iter_and_generator(await_stmt, obj, {_id(obj): summary})
    assert transfer.normal == transfer.yielded == EMPTY
    assert transfer.raised == failed and not transfer.may_complete
    unsupported = processor.handle_iter_and_generator(
        replace(await_stmt, is_await=False), obj, {_id(obj): summary}
    )
    assert unsupported.yielded.omega_open and unsupported.raised.omega_open


def test_async_wrapper_accounts_for_premature_and_repeated_yields(runtime: _Runtime) -> None:
    processor = runtime.processor()
    obj = processor.make_call_result(SITE, "async_body", SuspensionKind.ASYNC_GENERATOR)
    mgr = processor.make_call_result(SITE, "manager", SuspensionKind.ASYNC_CONTEXT_MANAGER)
    conn = runtime.atom(ids.AtomKind.INSTANCE, "Conn")
    exception = runtime.atom(ids.AtomKind.INSTANCE, "BodyFault")
    body = SuspensionSummary(SuspensionKind.ASYNC_GENERATOR, conn, NONE, EMPTY)
    wrapper = SuspensionSummary(
        SuspensionKind.ASYNC_CONTEXT_MANAGER,
        EMPTY,
        EMPTY,
        EMPTY,
        wrapped_generator=_id(obj),
        phase=SuspensionPhase.FRESH,
    )
    summaries = {_id(obj): body, _id(mgr): wrapper}
    enter = ops.IRWithEnter(SITE, SPAN, "mgr", "conn", is_async=True)
    projected = processor.handle_with_protocol(enter, mgr, summaries)
    assert projected.normal == conn and runtime.names(projected.raised) == {"builtins.RuntimeError"}
    for summary in (replace(wrapper, wrapped_generator=None), replace(wrapper, phase=None)):
        unresolved = processor.handle_with_protocol(enter, mgr, {_id(obj): body, _id(mgr): summary})
        assert unresolved.normal.omega_open
    unresolved = processor.handle_with_protocol(enter, mgr, {_id(mgr): wrapper})
    assert unresolved.normal.omega_open
    wrong_mode = processor.handle_with_protocol(replace(enter, is_async=False), mgr, summaries)
    assert wrong_mode.normal.omega_open

    leaving = ops.IRWithExit(SITE, SPAN, "mgr", "exc", is_async=True)
    summaries[_id(mgr)] = replace(wrapper, phase=SuspensionPhase.ENTERED)
    both = processor.handle_with_protocol(leaving, mgr, summaries, exception=exception)
    assert both.normal == NONE
    assert runtime.names(both.raised) == {"builtins.RuntimeError", "BodyFault"}
    lost_exc = processor.handle_with_protocol(leaving, mgr, summaries)
    assert lost_exc.raised.omega_open
    summaries[_id(obj)] = replace(body, may_suppress_exception=False, may_yield_after_resume=False)
    propagated = processor.handle_with_protocol(leaving, mgr, summaries, exception=exception)
    assert propagated.normal == EMPTY and propagated.raised == exception
    summaries[_id(obj)] = replace(body, may_propagate_exception=False, may_yield_after_resume=False)
    suppressed = processor.handle_with_protocol(leaving, mgr, summaries, exception=exception)
    assert suppressed.normal == NONE and suppressed.raised == EMPTY


def test_all_four_container_options_bound_precise_partitions(runtime: _Runtime) -> None:
    full = runtime.processor()
    owner = runtime.container("dict")
    key = runtime.atom(ids.AtomKind.CLASS, "CmdA")
    other = runtime.atom(ids.AtomKind.FUNCTION, "cmd_b")
    plain = runtime.atom(ids.AtomKind.CONST_STR, "'plain'", "plain")
    fallback = ids.make_field_slot_desc(owner, None)
    exact = full.dict_partition(owner, key, (), trusted_identity=True)
    assert exact.kind is ids.SlotKind.DICT_IDENTITY_KEY
    assert full.dict_partition(owner, other, (exact,), trusted_identity=True) != exact
    assert full.dict_partition(owner, key, ()) == fallback
    assert full.dict_partition(owner, key.join(other, runtime.norm), ()) == fallback
    assert (
        runtime.processor(PointerAnalysisOptions(enable_dict_identity_keys=False)).dict_partition(
            owner,
            key,
            (),
            trusted_identity=True,
        )
        == fallback
    )
    middle = runtime.processor(
        PointerAnalysisOptions(
            container_sensitivity=ContainerSensitivityMode.TUPLE_EXACT_DICT_CONST
        )
    )
    assert middle.dict_partition(owner, key, (), trusted_identity=True) == fallback
    assert middle.dict_partition(owner, plain, ()).kind is ids.SlotKind.FIELD_CONST
    small = runtime.processor(
        PointerAnalysisOptions(max_tuple_exact_slots=2, max_dict_exact_keys=1)
    )
    assert small.dict_partition(owner, key, (exact,), trusted_identity=True) == exact
    assert small.dict_partition(owner, plain, (exact,)) == fallback
    tuple_owner = runtime.container("tuple")
    assert full.tuple_partition(tuple_owner, -1, 3) == ids.SlotDescriptor(
        ids.SlotKind.TUPLE_IDX,
        tuple_owner,
        "tuple#2",
    )
    assert small.tuple_partition(tuple_owner, 0, 3) == ids.make_field_slot_desc(tuple_owner, None)
    assert small.tuple_partition(tuple_owner, -4, 3) is None
    coarse = runtime.processor(
        PointerAnalysisOptions(container_sensitivity=ContainerSensitivityMode.COARSE_ELEM)
    )
    assert coarse.dict_partition(owner, plain, ()) == fallback
    assert coarse.tuple_partition(tuple_owner, 1, 2) == ids.make_field_slot_desc(tuple_owner, None)


def test_dictionary_key_equality_and_unknown_literals(runtime: _Runtime) -> None:
    processor = runtime.processor()
    owner = runtime.container("dict")
    one = runtime.atom(ids.AtomKind.CONST_INT, "1", 1)
    assert processor.dict_partition(owner, one, ()) == processor.dict_partition(
        owner, Value.from_exact_atom(ids.TRUE_ATOM_ID), ()
    )
    assert processor.dict_partition(owner, NONE, ()).key_label == "None"
    absent_literal = runtime.atom(ids.AtomKind.CONST_STR, "builtins.str")
    assert processor.dict_partition(owner, absent_literal, ()).kind is ids.SlotKind.FIELD_ANY


def test_dict_methods_require_precise_entry_and_keep_live_owner(runtime: _Runtime) -> None:
    processor = runtime.processor()
    owner = runtime.container("dict")
    key = runtime.atom(ids.AtomKind.CLASS, "Cmd")
    value = runtime.atom(ids.AtomKind.FUNCTION, "handler")
    default = runtime.atom(ids.AtomKind.FUNCTION, "fallback")
    slot = processor.dict_partition(owner, key, (), trusted_identity=True)
    known = DictEntry(slot, value, may_be_absent=False)
    uncertain = replace(known, may_be_absent=True)
    hit = processor.handle_container_method(SITE, owner, "get", (key, default), entry=known)
    assert hit.normal == value and hit.raised == EMPTY
    assert processor.handle_container_method(
        SITE, owner, "get", (key,), entry=uncertain
    ).normal == (value.join(NONE, runtime.norm))
    setter = processor.handle_container_method(
        SITE, owner, "setdefault", (key, default), entry=uncertain
    )
    assert setter.normal == value.join(default, runtime.norm) and setter.writes == (
        (slot, default),
    )
    popped = processor.handle_container_method(SITE, owner, "pop", (key,), entry=uncertain)
    assert popped.normal == value and popped.may_remove == slot
    assert runtime.names(popped.raised) == {"builtins.KeyError"}
    fallback = ids.make_field_slot_desc(owner, None)
    unsupported = processor.handle_container_method(
        SITE,
        owner,
        "get",
        (key,),
        entry=DictEntry(fallback, value),
    )
    assert unsupported.normal.omega_open and unsupported.raised.omega_open
    different_key = runtime.atom(ids.AtomKind.CLASS, "Other")
    mismatch = processor.handle_container_method(SITE, owner, "get", (different_key,), entry=known)
    assert mismatch.normal.omega_open and not mismatch.normal.v_exact
    for name in ("keys", "values", "items"):
        view = processor.handle_container_method(SITE, owner, name, ()).normal
        descriptor = runtime.intern.get_atom(_id(view))
        assert descriptor.kind is ids.AtomKind.DICT_VIEW and descriptor.receiver_atom == owner
        assert descriptor.class_qualname == f"builtins.dict_{name}"
    out = processor.handle_container_method(SITE, runtime.container("list"), "append", (value,))
    assert out.normal == NONE and out.writes[0][1] == value


def test_composed_builtin_iteration_retains_positions_and_callback_arguments(
    runtime: _Runtime,
) -> None:
    processor = runtime.processor()
    item = runtime.atom(ids.AtomKind.CONST_STR, "'item'", "item")
    other = runtime.atom(ids.AtomKind.CONST_INT, "7", 7)
    callback = runtime.atom(ids.AtomKind.FUNCTION, "callback")
    zipped = processor.project_builtin_iteration(SITE, "zip", (item, other))
    assert runtime.intern.get_atom(_id(zipped.normal)).class_qualname == "builtins.tuple"
    assert [(slot.key_label, value) for slot, value in zipped.writes] == [
        ("tuple#0", item),
        ("tuple#1", other),
    ]
    enumerated = processor.project_builtin_iteration(SITE, "enumerate", (item,))
    assert [value for _, value in enumerated.writes] == [
        Value.from_exact_atom(ids.INT_TOP_ID),
        item,
    ]
    assert processor.project_builtin_iteration(SITE, "zip", (item, EMPTY)).normal == EMPTY
    assert processor.project_builtin_iteration(SITE, "zip", ()).normal == EMPTY
    assert processor.project_builtin_iteration(SITE, "iter", (item,)).normal == item
    mapped = processor.project_builtin_iteration(
        SITE,
        "map",
        (item, other),
        callback=callback,
        callback_result=other,
    )
    assert mapped.normal == other and mapped.callback == CallbackFlow(callback, (item, other))
    unknown_map = processor.project_builtin_iteration(SITE, "map", (item,), callback=callback)
    assert unknown_map.normal.omega_open and unknown_map.raised.omega_open
    filtered = processor.project_builtin_iteration(SITE, "filter", (item,), callback=callback)
    assert filtered.normal == item and filtered.callback == CallbackFlow(callback, (item,))
    no_predicate = processor.project_builtin_iteration(SITE, "filter", (item,))
    assert no_predicate.normal == item and no_predicate.callback is None
    assert processor.project_builtin_iteration(SITE, "map", (EMPTY,)).normal == EMPTY
    inactive = processor.project_builtin_iteration(SITE, "map", (item,))
    assert inactive.normal.omega_open and inactive.callback is None
    assert processor.project_builtin_iteration(SITE, "unknown", (item,)).normal.omega_open


def test_builtin_iteration_keeps_aligned_rows_at_one_consumer(runtime: _Runtime) -> None:
    processor = runtime.processor()
    first = (runtime.atom(ids.AtomKind.CONST_STR, "'first'", "first"), NONE)
    second = (NONE, runtime.atom(ids.AtomKind.CONST_STR, "'second'", "second"))
    left = processor.project_builtin_iteration(SITE, "zip", first, row_key="factory:0")
    right = processor.project_builtin_iteration(SITE, "zip", second, row_key="factory:1")
    assert _id(left.normal) != _id(right.normal)
    for projected, expected in ((left, first), (right, second)):
        assert tuple(value for _, value in projected.writes) == expected
        assert all(slot.owner_id == _id(projected.normal) for slot, _ in projected.writes)
    assert processor.project_builtin_iteration(SITE, "zip", first, row_key="factory:0") == left
