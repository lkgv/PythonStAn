"""Check every core instruction's operands, bindings, and immutability."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, fields
from typing import cast, get_args

import pytest

from pythonstan.graph.cfg_model import BlockId, CellId, ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core import ir_nodes, ir_ops
from pythonstan.tcb_core.ir_nodes import (
    IRAllocObj,
    IRAssignConst,
    IRCallStmt,
    IRCatchExc,
    IRClassDef,
    IRCopyVar,
    IRFuncDef,
    IRGoto,
    IRImportStmt,
    IRJumpCond,
    IRLoadAttr,
    IRLoadSubscr,
    IRRaiseStmt,
    IRReturnStmt,
    IRScopeUnit,
    IRStmt,
    IRStoreAttr,
    IRStoreSubscr,
    IRYieldStmt,
    LiteralKind,
    ParamSigSpec,
    ScopeKind,
    stmt_read_vars,
    stmt_write_vars,
)

SPAN = SourceSpan("module.py", 3, 4, 3, 10)
ID = StmtId(1)
CASES: tuple[tuple[IRStmt, tuple[str, ...], tuple[str, ...]], ...] = (
    (IRAssignConst(ID, SPAN, "value", LiteralKind.INT, 17), (), ("value",)),
    (IRCopyVar(ID, SPAN, "new", "old"), ("old",), ("new",)),
    (
        IRAllocObj(ID, SPAN, "mapping", "dict", ("first", "second"), ("key1", "first")),
        ("first", "second", "key1"),
        ("mapping",),
    ),
    (IRLoadAttr(ID, SPAN, "target", "base", "attribute"), ("base",), ("target",)),
    (IRStoreAttr(ID, SPAN, "base", "attribute", "value"), ("base", "value"), ()),
    (IRLoadSubscr(ID, SPAN, "target", "base", "index"), ("base", "index"), ("target",)),
    (IRStoreSubscr(ID, SPAN, "base", "index", "base"), ("base", "index"), ()),
    (
        IRCallStmt(
            ID,
            SPAN,
            "result",
            "callable",
            (("a", False), ("args", True), ("callable", False)),
            (("x", "only_keyword"), (None, "kwargs"), ("y", "a")),
        ),
        ("callable", "a", "args", "only_keyword", "kwargs"),
        ("result",),
    ),
    (IRReturnStmt(ID, SPAN, "result"), ("result",), ()),
    (IRYieldStmt(ID, SPAN, "received", "yielded", True), ("yielded",), ("received",)),
    (IRRaiseStmt(ID, SPAN, "error", "cause"), ("error", "cause"), ()),
    (
        IRJumpCond(ID, SPAN, "condition", "==", ("left", "right", "left"), BlockId(2), BlockId(3)),
        ("condition", "left", "right"),
        (),
    ),
    (IRGoto(ID, SPAN, BlockId(2)), (), ()),
    (IRCatchExc(ID, SPAN, "error", ("E1", "E2", "E1")), ("E1", "E2"), ("error",)),
    (IRImportStmt(ID, SPAN, "alias", "module", "symbol", 1), (), ("alias",)),
    (IRFuncDef(ID, SPAN, "generator", ScopeId(9), True, True), (), ("generator",)),
    (IRClassDef(ID, SPAN, "klass", ScopeId(10), ("base",), "meta"), ("base", "meta"), ("klass",)),
    (ir_ops.IRBinOp(ID, SPAN, "sum", ir_ops.BinOpKind.ADD, "left", "right"),
     ("left", "right"), ("sum",)),
    (ir_ops.IRUnaryOp(ID, SPAN, "iterator", ir_ops.UnaryOpKind.ITER_INIT, "source"),
     ("source",), ("iterator",)),
    (ir_ops.IRAugAssign(ID, SPAN, "target", ir_ops.BinOpKind.ADD, "old", "rhs"),
     ("old", "rhs"), ("target",)),
    (ir_ops.IRUnpackSeq(ID, SPAN, ("head",), "tail", ("last",), "source"),
     ("source",), ("head", "tail", "last")),
    (ir_ops.IRWithEnter(ID, SPAN, "ctx", "bound", True), ("ctx",), ("bound",)),
    (ir_ops.IRWithExit(ID, SPAN, "ctx", "error", True), ("ctx", "error"), ()),
    (ir_ops.IRSuperResolve(ID, SPAN, "proxy", "owner", "receiver"),
     ("owner", "receiver"), ("proxy",)),
    (ir_ops.IRYieldFromStmt(ID, SPAN, "received", "subiter"), ("subiter",), ("received",)),
)


@pytest.mark.parametrize(("stmt", "reads", "writes"), CASES)
def test_statement_operands_and_immutable_fields(
    stmt: IRStmt, reads: tuple[str, ...], writes: tuple[str, ...]
) -> None:
    assert stmt_read_vars(stmt) == reads
    assert stmt_write_vars(stmt) == writes
    assert stmt.span is SPAN
    assert tuple(field.name for field in fields(stmt)[:2]) == ("stmt_id", "span")
    assert not hasattr(stmt, "__dict__")
    with pytest.raises(FrozenInstanceError):
        stmt.stmt_id = StmtId(10)


def test_all_and_only_the_specified_variants_are_supported() -> None:
    assert len(get_args(IRStmt)) == len(CASES) == 25
    assert set(get_args(IRStmt)) == {type(stmt) for stmt, _, _ in CASES}
    assert "IRAnno" not in vars(ir_nodes)
    assert ir_nodes.SourceSpan is SourceSpan
    assert tuple(literal.value for literal in LiteralKind) == (
        "int",
        "float",
        "str",
        "bool",
        "NoneType",
        "bytes",
    )


@pytest.mark.parametrize(
    ("stmt", "reads", "writes"),
    [
        (IRAllocObj(ID, SPAN, "value", "list"), (), ("value",)),
        (IRReturnStmt(ID, SPAN, None), (), ()),
        (IRRaiseStmt(ID, SPAN, None), (), ()),
        (IRRaiseStmt(ID, SPAN, "cause", "cause"), ("cause",), ()),
        (IRCallStmt(ID, SPAN, None, "callee", (), ()), ("callee",), ()),
        (IRYieldStmt(ID, SPAN, None, "item"), ("item",), ()),
        (IRCatchExc(ID, SPAN, None, ()), (), ()),
        (IRClassDef(ID, SPAN, "type", ScopeId(2), (), None), (), ("type",)),
    ],
)
def test_absent_optional_variables_keep_no_operand(
    stmt: IRStmt, reads: tuple[str, ...], writes: tuple[str, ...]
) -> None:
    assert stmt_read_vars(stmt) == reads
    assert stmt_write_vars(stmt) == writes


def test_scope_retains_signature_and_lexical_cells() -> None:
    statements = tuple(stmt for stmt, _, _ in CASES)
    signature = ParamSigSpec(("p",), ("q",), "args", ("name",), "kwargs", (("q", "q_default"),))
    scope = IRScopeUnit(
        ScopeId(1),
        ScopeId(0),
        ScopeKind.FUNCTION,
        "module.callable",
        "module",
        "module.py",
        signature,
        statements,
        frozenset({"p", "q", "captured"}),
        frozenset({"global_name"}),
        (("captured", CellId(10)),),
        (("enclosing", CellId(11)),),
    )
    assert scope.param_sig is signature
    assert signature.posonly_params == ("p",)
    assert signature.kwonly_params == ("name",)
    assert scope.stmts is statements
    assert scope.cell_bindings == (("captured", CellId(10)),)
    assert scope.free_bindings == (("enclosing", CellId(11)),)
    assert scope.kind.value == "function"
    with pytest.raises(FrozenInstanceError):
        signature.kwarg_name = "other"
    with pytest.raises(FrozenInstanceError):
        scope.kind = ScopeKind.MODULE


def test_dispatch_rejects_values_outside_the_statement_union() -> None:
    invalid = cast("IRStmt", "legacy_statement")
    with pytest.raises(AssertionError, match="Expected code to be unreachable"):
        stmt_read_vars(invalid)
    with pytest.raises(AssertionError, match="Expected code to be unreachable"):
        stmt_write_vars(invalid)
