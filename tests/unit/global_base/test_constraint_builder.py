"""Exercise object-private stores, producer anchors, and class constraints."""

from __future__ import annotations

from dataclasses import replace

import pytest
from tests.fixtures.contract_mocks import StubSymbolIndexView

from pythonstan.graph.cfg_model import CellId, ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.global_base.constraint_builder import (
    ConservativeConstraintBuilder,
    ConstraintKind,
    build_module_constraints,
    encode_tuple_index_key,
)
from pythonstan.tcb_core.ir_nodes import (
    IRAllocObj,
    IRAssignConst,
    IRCallStmt,
    IRCatchExc,
    IRClassDef,
    IRCopyVar,
    IRFuncDef,
    IRImportStmt,
    IRLoadAttr,
    IRLoadSubscr,
    IRReturnStmt,
    IRScopeUnit,
    IRStmt,
    IRStoreAttr,
    IRStoreSubscr,
    IRYieldStmt,
    LiteralKind,
    ParamSigSpec,
    ScopeKind,
)
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenPortKind,
    PortId,
    SessionInternTable,
    SlotDescriptor,
    SlotKind,
)
from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer

SPAN = SourceSpan("app.py", 1, 0)


def _scope(*stmts: IRStmt) -> IRScopeUnit:
    return IRScopeUnit(
        ScopeId(0),
        None,
        ScopeKind.MODULE,
        "app",
        "app",
        "app.py",
        None,
        stmts,
        frozenset(),
        frozenset(),
        (),
        (),
    )


def test_distinct_objects_never_share_wildcard_field_slots() -> None:
    scope = _scope(
        IRAllocObj(StmtId(1), SPAN, "d1", "dict"),
        IRAllocObj(StmtId(2), SPAN, "d2", "dict"),
        IRStoreSubscr(StmtId(3), SPAN, "d1", "dyn", "first"),
        IRStoreSubscr(StmtId(4), SPAN, "d2", "dyn", "second"),
        IRAssignConst(StmtId(5), SPAN, "key", LiteralKind.STR, "data"),
        IRStoreSubscr(StmtId(6), SPAN, "d1", "key", "third"),
    )
    intern = SessionInternTable()
    constraints = build_module_constraints(
        scope, StubSymbolIndexView(), intern, ConstantQuotientNormalizer(intern)
    )
    fields = {
        constraint.stmt_id: intern.get_slot(constraint.dst_slot)
        for constraint in constraints
        if constraint.kind is ConstraintKind.COPY
        and constraint.dst_slot is not None
        and intern.get_slot(constraint.dst_slot).kind is SlotKind.FIELD_ANY
    }
    assert fields[StmtId(3)].owner_id != fields[StmtId(4)].owner_id
    assert fields[StmtId(3)] == fields[StmtId(6)]
    assert {field.key_label for field in fields.values()} == {"*"}
    assert intern.get_atom(AtomId(fields[StmtId(3)].owner_id)).alloc_stmt_id == StmtId(1)
    assert intern.get_atom(AtomId(fields[StmtId(4)].owner_id)).alloc_stmt_id == StmtId(2)

    exact = [
        intern.get_slot(constraint.dst_slot)
        for constraint in constraints
        if constraint.kind is ConstraintKind.COPY
        and constraint.stmt_id == StmtId(6)
        and constraint.dst_slot is not None
        and intern.get_slot(constraint.dst_slot).kind is SlotKind.FIELD_CONST
    ]
    assert exact == [SlotDescriptor(SlotKind.FIELD_CONST, fields[StmtId(3)].owner_id, "'data'")]


def test_read_and_call_results_pass_through_independent_anchors() -> None:
    scope = _scope(
        IRLoadAttr(StmtId(1), SPAN, "member", "obj", "a"),
        IRLoadSubscr(StmtId(2), SPAN, "item", "obj", "i"),
        IRCallStmt(StmtId(3), SPAN, "response", "len", (("item", True),), ((None, "kw"),)),
        IRCallStmt(StmtId(4), SPAN, None, "len", (), ()),
        IRCallStmt(StmtId(5), SPAN, "opaque_result", "$opaque_unmodeled", (), ()),
        IRStoreAttr(StmtId(6), SPAN, "obj", "attr", "member"),
    )
    intern = SessionInternTable()
    constraints = build_module_constraints(
        scope, StubSymbolIndexView(), intern, ConstantQuotientNormalizer(intern)
    )
    targets = {
        StmtId(1): "member",
        StmtId(2): "item",
        StmtId(3): "response",
        StmtId(5): "opaque_result",
    }
    actual = [
        constraint
        for constraint in constraints
        if constraint.kind
        in {ConstraintKind.LOAD_ATTR, ConstraintKind.LOAD_SUBSCR, ConstraintKind.CALL}
    ]
    assert (
        len({constraint.anchor_slot for constraint in actual if constraint.anchor_slot is not None})
        == 4
    )
    for constraint in actual:
        anchor = constraint.anchor_slot
        if constraint.stmt_id == StmtId(4):
            assert anchor is None and constraint.dst_slot is None
            continue
        assert anchor is not None and constraint.dst_slot == anchor
        assert intern.get_slot(anchor).kind is SlotKind.PRODUCER_ANCHOR
        expected_target = intern.intern_slot(
            SlotDescriptor(SlotKind.VAR, 0, targets[constraint.stmt_id])
        )
        assert any(
            edge.kind is ConstraintKind.COPY
            and edge.src_slot == anchor
            and edge.dst_slot == expected_target
            for edge in constraints
        )
    assert actual[2].pos_arg_slots[0][1] is True and actual[2].kw_arg_slots[0][0] is None
    assert actual[0].member_name == "a" and actual[1].member_name == "*"
    builtin_names = {
        intern.get_atom(AtomId(atom)).qualname
        for item in constraints
        if item.base_val is not None
        for atom in item.base_val.v_exact
    }
    assert builtin_names == {"builtins.len", "$opaque_unmodeled"}
    assert any(
        item.kind is ConstraintKind.STORE_ATTR and item.member_name == "attr"
        for item in constraints
    )


def test_class_bases_are_ordered_and_metaclass_methods_are_called() -> None:
    intern = SessionInternTable()
    class_atom = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "app.Sub"))
    scope = _scope(
        IRClassDef(StmtId(5), SPAN, "Sub", ScopeId(2), ("Base", "Mixin"), "Meta"),
        IRClassDef(StmtId(6), SPAN, "Single", ScopeId(3), (), None),
    )
    index = StubSymbolIndexView(qualnames={"app.Sub": class_atom})
    constraints = ConservativeConstraintBuilder().build_project_constraints(
        (scope,), index, intern, ConstantQuotientNormalizer(intern)
    )
    copies = [
        item
        for item in constraints
        if item.kind is ConstraintKind.COPY and item.dst_slot is not None
    ]
    base = intern.intern_slot(SlotDescriptor(SlotKind.VAR, 0, "Base"))
    mixin = intern.intern_slot(SlotDescriptor(SlotKind.VAR, 0, "Mixin"))
    aggregate = intern.intern_slot(SlotDescriptor(SlotKind.FIELD_CONST, class_atom, "__bases__"))
    assert [item.src_slot for item in copies if item.dst_slot == aggregate] == [base, mixin]
    assert any(
        item.src_slot == mixin
        and item.dst_slot is not None
        and intern.get_slot(item.dst_slot).key_label == "tuple#1"
        for item in copies
    )
    loads = [item for item in constraints if item.kind is ConstraintKind.LOAD_ATTR]
    calls = [item for item in constraints if item.kind is ConstraintKind.CALL]
    assert [item.member_name for item in loads] == ["__new__", "__init__"]
    assert [item.src_slot for item in calls] == [item.dst_slot for item in loads]
    assert calls[0].dst_slot is not None and calls[1].dst_slot is None


def test_container_literals_keep_tuple_positions_and_key_specific_information() -> None:
    intern = SessionInternTable()
    scope = _scope(
        IRAssignConst(StmtId(1), SPAN, "key", LiteralKind.BOOL, True),
        IRAssignConst(StmtId(2), SPAN, "floatkey", LiteralKind.FLOAT, 2.0),
        IRAllocObj(StmtId(3), SPAN, "small", "tuple", ("v", "w")),
        IRAllocObj(StmtId(4), SPAN, "big", "tuple", ("v",) * 17),
        IRAllocObj(StmtId(5), SPAN, "xs", "list", ("v",)),
        IRAllocObj(StmtId(6), SPAN, "d", "dict", ("v", "w", "z"), ("key", "unknown", "floatkey")),
        IRAllocObj(StmtId(7), SPAN, "flags", "set", ("v",)),
        IRLoadSubscr(StmtId(8), SPAN, "read", "d", "floatkey"),
    )
    constraints = build_module_constraints(
        scope, StubSymbolIndexView(), intern, ConstantQuotientNormalizer(intern)
    )
    fields = [
        (item.stmt_id, intern.get_slot(item.dst_slot))
        for item in constraints
        if item.kind is ConstraintKind.COPY and item.dst_slot is not None
    ]
    assert {
        (int(site), field.key_label) for site, field in fields if field.kind is SlotKind.TUPLE_IDX
    } == {
        (3, "tuple#0"),
        (3, "tuple#1"),
    }
    assert {
        (int(site), field.key_label) for site, field in fields if field.kind is SlotKind.FIELD_CONST
    } == {
        (5, "0"),
        (6, "1"),
        (6, "2"),
    }
    assert any(
        item.kind is ConstraintKind.LOAD_SUBSCR and item.member_name == "2" for item in constraints
    )
    assert encode_tuple_index_key(3) == "tuple#3"
    with pytest.raises(ValueError, match="nonnegative"):
        encode_tuple_index_key(-1)


def test_project_bindings_preserve_imports_returns_and_lexical_cells() -> None:
    intern = SessionInternTable()
    imported = intern.intern_atom(AtomDescriptor(AtomKind.MODULE, "lib"))
    module = _scope(
        IRImportStmt(StmtId(1), SPAN, "lib", "lib", None, 0),
        IRImportStmt(StmtId(2), SPAN, "os", "os", None, 0),
        IRImportStmt(StmtId(3), SPAN, "getenv", "os", "getenv", 0),
        IRImportStmt(StmtId(4), SPAN, "missing", "third_party", None, 0),
        IRImportStmt(StmtId(5), SPAN, "relative", "", "missing", 2),
        IRFuncDef(StmtId(6), SPAN, "f", ScopeId(1), False, False),
    )
    function = replace(
        _scope(
            IRCopyVar(StmtId(7), SPAN, "capture", "param"),
            IRCopyVar(StmtId(8), SPAN, "from_global", "lib"),
            IRReturnStmt(StmtId(9), SPAN, "capture"),
            IRReturnStmt(StmtId(10), SPAN, None),
            IRYieldStmt(StmtId(11), SPAN, None, "capture"),
            IRCatchExc(StmtId(12), SPAN, "caught", ()),
        ),
        scope_id=ScopeId(1),
        parent_scope_id=ScopeId(0),
        kind=ScopeKind.FUNCTION,
        qualname="app.f",
        param_sig=ParamSigSpec(("param",), (), None, (), None, ()),
        global_vars=frozenset({"lib"}),
        cell_bindings=(("capture", CellId(5)),),
    )
    index = StubSymbolIndexView(qualnames={"app.lib": imported}, scope_units={ScopeId(0): module})
    constraints = ConservativeConstraintBuilder().build_project_constraints(
        (function, module), index, intern, ConstantQuotientNormalizer(intern)
    )
    sites = {
        item.stmt_id: item.base_val
        for item in constraints
        if item.kind is ConstraintKind.BASE_FACT and item.base_val is not None
    }
    assert sites[StmtId(1)].v_exact.contains(imported)
    kinds = {
        intern.get_port(PortId(port)).kind
        for site in (4, 5, 12)
        for port in sites[StmtId(site)].omega_open
    }
    assert {OpenPortKind.EXT_OPEN_TOP} <= kinds <= {
        OpenPortKind.EXT_OPEN_TOP,
        OpenPortKind.UNRESOLVED_CONFIG,
    }
    param = intern.intern_slot(SlotDescriptor(SlotKind.PARAM, 1, "param"))
    cell = intern.intern_slot(SlotDescriptor(SlotKind.CELL, 5, ""))
    glob = intern.intern_slot(SlotDescriptor(SlotKind.VAR, 0, "lib"))
    ret = intern.intern_slot(SlotDescriptor(SlotKind.RET, 1, "return"))
    assert any(item.src_slot == param and item.dst_slot == cell for item in constraints)
    assert any(item.stmt_id == StmtId(8) and item.src_slot == glob for item in constraints)
    assert any(item.src_slot == cell and item.dst_slot == ret for item in constraints)
