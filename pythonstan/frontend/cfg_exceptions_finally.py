"""Prepare lexical scopes and lower a project module to three-channel CFGs."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from enum import Enum
from pythonstan.frontend import stmt_handlers_oop as handlers
from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from typing import TYPE_CHECKING, TypeAlias, assert_never

if TYPE_CHECKING:
    from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder as _Builder

_Handlers: TypeAlias = tuple[tuple[cfg.BlockId, tuple[str, ...]], ...]

_With: TypeAlias = ast.With | ast.AsyncWith

_Try: TypeAlias = ast.Try | ast.TryStar

_ScopeMeta: TypeAlias = tuple[str, ir.ScopeKind, ir.ParamSigSpec | None]

_CompoundStmt: TypeAlias = (
    ast.If | ast.While | ast.For | ast.AsyncFor
    | ast.Assert | _With | _Try | ast.Delete | ast.Import | ast.ImportFrom
)

@dataclass(frozen=True, slots=True)
class _Loop:
    header: cfg.BlockId
    after: cfg.BlockId
    cleanup_depth: int

class _Completion(Enum):
    NORMAL = "normal"
    RETURN = "return"
    EXCEPTION = "exception"
    BREAK = "break"
    CONTINUE = "continue"

@dataclass(frozen=True, slots=True)
class _ContextExit:
    operand: str
    handlers: _Handlers
    asynchronous: bool

@dataclass(frozen=True, slots=True)
class _AliasExit:
    name: str
    handlers: _Handlers

@dataclass(slots=True)
class _FinallyExit:
    entry: cfg.StmtId
    handlers: _Handlers
    inherited_exception: str | None
    completions: set[_Completion] = field(default_factory=set)

    @property
    def return_latch(self) -> str:
        return f"$ret_latch_{self.entry}"

    @property
    def exception_latch(self) -> str:
        return f"$exc_latch_{self.entry}"

    def flag(self, completion: _Completion) -> str:
        return f"$finally_{self.entry}_{completion.value}"

@dataclass(frozen=True, slots=True)
class _ActiveException:
    variable: str
    may_be_absent: bool = False

@dataclass(slots=True)
class _Frame:
    scope: cfg.ScopeId
    metadata: _ScopeMeta
    cells: dict[str, cfg.CellId]
    stmts: list[ir.IRStmt] = field(default_factory=list)
    handler_map: dict[cfg.StmtId, _Handlers] = field(default_factory=dict)
    internal_guards: dict[cfg.StmtId, cfg.EdgeGuardSpec] = field(default_factory=dict)
    evaluated_guards: dict[cfg.StmtId, cfg.EdgeGuardSpec] = field(default_factory=dict)
    shadowed_super: bool = True
    super_receiver: str | None = None
    handlers: _Handlers = ()
    cleanups: tuple[_ContextExit | _AliasExit | _FinallyExit, ...] = ()
    active_exception: _ActiveException | None = None
    loop: _Loop | None = None
    source_line: int = 0
    is_async: bool = False
    compiler_dispatches: set[cfg.StmtId] = field(default_factory=set)
    compiler_locals: set[str] = field(default_factory=set)

    def emit(self, stmt: ir.IRStmt) -> None:
        self.stmts.append(stmt)
        self.handler_map[stmt.stmt_id] = self.handlers

def _return(self: _Builder, f: _Frame, node: ast.Return) -> None:
    capture = self._temp() if f.cleanups else None
    result = self._val(f, node.value, capture) if node.value is not None else None
    _leave(self, f, node, _Completion.RETURN, result)

def _leave(
    self: _Builder, f: _Frame, node: ast.stmt, completion: _Completion, result: str | None = None
) -> None:
    loop = f.loop
    depth = 0 if completion is _Completion.RETURN or loop is None else loop.cleanup_depth
    handlers = f.handlers
    for cleanup in reversed(f.cleanups[depth:]):
        f.handlers = cleanup.handlers
        if isinstance(cleanup, _FinallyExit):
            _enter_finally(self, f, node, cleanup, completion, result)
            break
        if isinstance(cleanup, _AliasExit):
            _clear_alias(self, f, node, cleanup.name)
        else:
            self._exit_context(f, node, cleanup.operand, cleanup.asynchronous)
    else:
        _complete_leave(self, f, node, completion, result)
    f.handlers = handlers

def _complete_leave(
    self: _Builder, f: _Frame, node: ast.stmt, completion: _Completion, result: str | None
) -> None:
    if completion is _Completion.RETURN:
        f.emit(ir.IRReturnStmt(*self._loc(node), result))
        return
    assert f.loop is not None
    target = f.loop.header if completion is _Completion.CONTINUE else f.loop.after
    f.emit(ir.IRGoto(*self._loc(node), target))

def _raise(self: _Builder, f: _Frame, node: ast.Raise) -> None:
    if node.exc is None:
        if f.active_exception is None:
            _raise_runtime_active(self, f, node)
        else:
            _reraise(self, f, node, f.active_exception)
        return
    exception = self._val(f, node.exc)
    cause = self._val(f, node.cause) if node.cause is not None else None
    f.emit(ir.IRRaiseStmt(*self._loc(node), exception, cause))

def _raise_runtime_active(self: _Builder, f: _Frame, node: ast.Raise) -> None:
    # This implicit operand has no lexical writer. The caller's active
    # exception is independent of this frame's last delivered exception.
    f.emit(ir.IRRaiseStmt(*self._loc(node), "$runtime_active_exception"))

def _reraise(self: _Builder, f: _Frame, node: ast.Raise, active: _ActiveException) -> None:
    if active.may_be_absent:
        null, missing = self._temp(), self._temp()
        absent, present = self._id(), self._id()
        f.emit(ir.IRAssignConst(*self._loc(node), null, ir.LiteralKind.NONE, None))
        f.emit(ops.IRBinOp(*self._loc(node), missing, ops.BinOpKind.IS, active.variable, null))
        self._jump(
            f, node, missing, absent, present,
            intrinsic=(cfg.GuardPredKind.IS_NONE, active.variable),
        )
        self._label(f, node, absent)
        _raise_runtime_active(self, f, node)
        self._label(f, node, present)
    f.emit(ir.IRRaiseStmt(*self._loc(node), active.variable))

def _compound(self: _Builder, f: _Frame, node: ast.stmt) -> None:
    if not isinstance(node, _CompoundStmt):
        self._unsupported(f, node)
        return
    _lower_compound(self, f, node)

def _lower_compound(self: _Builder, f: _Frame, node: _CompoundStmt) -> None:
    match node:
        case ast.If() | ast.While():
            self._conditional(f, node)
        case ast.For():
            self._for(f, node)
        case ast.AsyncFor():
            self._async_for(f, node)
        case ast.Assert():
            _assertion(self, f, node)
        case ast.With() | ast.AsyncWith():
            self._context_statement(f, node)
        case ast.Try() | ast.TryStar():
            _try(self, f, node)
        case ast.Delete(targets=targets):
            self._delete(f, targets)
        case ast.Import() | ast.ImportFrom():
            for imported in handlers.lower_import_statements(node, self._loc):
                f.emit(imported)
        case _:
            assert_never(node)

def _assertion(self: _Builder, f: _Frame, node: ast.Assert) -> None:
    args = [node.msg] if node.msg is not None else []
    exc = ast.Call(ast.Name("AssertionError", ast.Load()), args, [])
    failure = ast.copy_location(ast.Raise(exc, None), node)
    self._conditional(f, ast.copy_location(ast.If(node.test, [], [failure]), node))

def _try(self: _Builder, f: _Frame, node: _Try) -> None:
    if node.finalbody:
        _try_finally(self, f, node)
        return
    _try_protected(self, f, node)

def _try_protected(self: _Builder, f: _Frame, node: _Try) -> None:
    source = self._source_exception_rows.get(cfg.extract_ast_span(node, self._path))
    owner = f.source_line, f.metadata[0].rpartition(".")[2]
    if (
        isinstance(node, ast.Try)
        and source is not None
        and (source.function_line, source.function_name) == owner
        and source.headers == handlers.exception_row_headers(node.handlers)
    ):
        _try_with_selectors(self, f, node)
        return
    outer, end = f.handlers, cfg.BlockId(self._id())
    catches = [(self._id(), h, handlers.exception_type_names(h.type)) for h in node.handlers]
    f.handlers = (*((cfg.BlockId(s), kinds) for s, _, kinds in catches), *outer)
    group = self._exception_groups.get((node.lineno, node.col_offset))
    if group is not None:
        # Splitting and recombining exception groups needs a separate model.
        self._unsupported(f, group)
    self._block(f, node.body)
    f.handlers = outer
    self._block(f, node.orelse)
    for sid, handler, kinds in catches:
        f.emit(ir.IRGoto(*self._loc(node), end))
        _handle_exception(self, f, sid, handler, kinds)
    self._label(f, node, cfg.StmtId(end))

def _try_with_selectors(self: _Builder, f: _Frame, node: _Try) -> None:
    outer, previous = f.handlers, f.active_exception
    caught, end = self._id(), self._id()
    f.handlers = ((cfg.BlockId(caught), ()),)
    self._block(f, node.body)
    f.handlers = outer
    self._block(f, node.orelse)
    f.emit(ir.IRGoto(*self._loc(node), cfg.BlockId(end)))
    pending = self._temp()
    f.emit(ir.IRCatchExc(caught, cfg.extract_ast_span(node, self._path), pending, ()))
    f.active_exception = _ActiveException(pending)
    _select_handler(self, f, node, pending, end)
    f.active_exception = previous
    self._label(f, node, end)

def _select_handler(self: _Builder, f: _Frame, node: _Try, pending: str, end: cfg.StmtId) -> None:
    for handler in node.handlers:
        if handler.type is None:
            self._block(f, handler.body)
            return
        miss = self._id()
        matched = _test_exception_selector(self, f, handler.type, pending, miss)
        if handler.name is None:
            self._block(f, handler.body)
        else:
            f.emit(ir.IRCopyVar(*self._loc(handler), handler.name, matched))
            _handler_with_alias(self, f, handler, handler.name)
        f.emit(ir.IRGoto(*self._loc(handler), cfg.BlockId(end)))
        self._label(f, handler, miss)
    f.emit(ir.IRRaiseStmt(*self._loc(node), pending))

def _test_exception_selector(
    self: _Builder, f: _Frame, node: ast.expr, pending: str, miss: cfg.StmtId,
) -> str:
    selector = _selector_value(self, f, node)
    matched, null, condition = self._temp(), self._temp(), self._temp()
    success = self._id()
    # Preserve the caught exception across successful selector evaluation.
    # A selector error takes the enclosing exceptional edge before this copy.
    f.emit(ir.IRCopyVar(*self._loc(node), "$exception", pending))
    f.emit(ir.IRCatchExc(*self._loc(node), matched, (), (selector,)))
    f.emit(ir.IRAssignConst(*self._loc(node), null, ir.LiteralKind.NONE, None))
    f.emit(ops.IRBinOp(*self._loc(node), condition, ops.BinOpKind.IS, matched, null))
    self._jump(f, node, condition, miss, success, intrinsic=(cfg.GuardPredKind.IS_NONE, matched))
    self._label(f, node, success)
    return matched

def _selector_value(self: _Builder, f: _Frame, node: ast.expr) -> str:
    if not isinstance(node, ast.IfExp):
        return self._ordered_eager_value(f, node).id
    condition = _selector_value(self, f, node.test)
    yes, no, end = self._id(), self._id(), self._id()
    selected = self._temp()
    self._jump(f, node.test, condition, yes, no, evaluated_truth=True)
    self._label(f, node.body, yes)
    when_true = _selector_value(self, f, node.body)
    f.emit(ir.IRCopyVar(*self._loc(node.body), selected, when_true))
    f.emit(ir.IRGoto(*self._loc(node), cfg.BlockId(end)))
    self._label(f, node.orelse, no)
    when_false = _selector_value(self, f, node.orelse)
    f.emit(ir.IRCopyVar(*self._loc(node.orelse), selected, when_false))
    self._label(f, node, end)
    return selected

def _handle_exception(
    self: _Builder, f: _Frame, sid: cfg.StmtId, handler: ast.ExceptHandler, kinds: tuple[str, ...]
) -> None:
    previous = f.active_exception
    active = self._temp()
    span = cfg.extract_ast_span(handler, self._path)
    f.emit(ir.IRCatchExc(sid, span, handler.name or active, kinds))
    if handler.name is not None:
        f.emit(ir.IRCopyVar(*self._loc(handler), active, handler.name))
    f.active_exception = _ActiveException(active)
    if handler.type is not None and not handlers.is_named_exception_type(handler.type):
        self._unsupported(f, handler.type)
    if handler.name is None:
        self._block(f, handler.body)
    else:
        _handler_with_alias(self, f, handler, handler.name)
    f.active_exception = previous

def _clear_alias(self: _Builder, f: _Frame, node: ast.AST, name: str) -> None:
    # The existing deletion effect invalidates the old binding.
    f.emit(ir.IRCallStmt(*self._loc(node), name, "$opaque_Delete", (), ()))

def _handler_with_alias(self: _Builder, f: _Frame, node: ast.ExceptHandler, name: str) -> None:
    catch, resume = self._id(), self._id()
    outer, cleanups = f.handlers, f.cleanups
    f.handlers = ((cfg.BlockId(catch), ()),)
    f.cleanups = (*cleanups, _AliasExit(name, outer))
    self._block(f, node.body)
    f.handlers, f.cleanups = outer, cleanups
    _clear_alias(self, f, node, name)
    f.emit(ir.IRGoto(*self._loc(node), cfg.BlockId(resume)))
    pending = self._temp()
    f.emit(ir.IRCatchExc(catch, cfg.extract_ast_span(node, self._path), pending, ()))
    _clear_alias(self, f, node, name)
    f.emit(ir.IRRaiseStmt(*self._loc(node), pending))
    self._label(f, node, resume)

def _try_finally(self: _Builder, f: _Frame, node: _Try) -> None:
    catch, entry, resume = self._id(), self._id(), self._id()
    previous = f.active_exception
    inherited = previous.variable if previous is not None else None
    final = _FinallyExit(entry, f.handlers, inherited)
    f.cleanups = (*f.cleanups, final)
    f.handlers = ((cfg.BlockId(catch), ()),)
    _try_protected(self, f, node)
    # Abrupt statements in the finalizer supersede its pending completion.
    f.handlers, f.cleanups = final.handlers, f.cleanups[:-1]
    _enter_finally(self, f, node, final, _Completion.NORMAL)
    f.emit(ir.IRCatchExc(catch, cfg.extract_ast_span(node, self._path), final.exception_latch, ()))
    _enter_finally(self, f, node, final, _Completion.EXCEPTION)
    self._label(f, node, entry)
    f.active_exception = _ActiveException(final.exception_latch, may_be_absent=True)
    self._block(f, node.finalbody)
    f.active_exception = previous
    _dispatch_finally(self, f, node, final, resume)

def _latch(self: _Builder, f: _Frame, node: ast.AST, dest: str, value: str | None) -> None:
    loc = self._loc(node)
    stmt = (
        ir.IRAssignConst(*loc, dest, ir.LiteralKind.NONE, None)
        if value is None
        else ir.IRCopyVar(*loc, dest, value)
    )
    f.emit(stmt)

def _enter_finally(
    self: _Builder, f: _Frame, node: ast.stmt,
    final: _FinallyExit, completion: _Completion,
    result: str | None = None,
) -> None:
    final.completions.add(completion)
    if completion is _Completion.RETURN:
        _latch(self, f, node, final.return_latch, result)
    if completion is not _Completion.EXCEPTION:
        _latch(self, f, node, final.exception_latch, final.inherited_exception)
    for kind in _Completion:
        if kind is not _Completion.NORMAL:
            f.emit(
                ir.IRAssignConst(
                    *self._loc(node), final.flag(kind), ir.LiteralKind.BOOL, completion is kind
                )
            )
    f.emit(ir.IRGoto(*self._loc(node), cfg.BlockId(final.entry)))

def _dispatch_finally(
    self: _Builder, f: _Frame, node: _Try, final: _FinallyExit, resume: cfg.StmtId
) -> None:
    continuations = [
        (kind, self._id())
        for kind in _Completion
        if kind is not _Completion.NORMAL and kind in final.completions
    ]
    for kind, destination in continuations:
        next_test = self._id()
        flag = final.flag(kind)
        self._jump(f, node, flag, destination, next_test, intrinsic=(cfg.GuardPredKind.TRUTH, flag))
        self._label(f, node, next_test)
    f.emit(ir.IRGoto(*self._loc(node), cfg.BlockId(resume)))
    for kind, destination in continuations:
        self._label(f, node, destination)
        if kind is _Completion.EXCEPTION:
            f.emit(ir.IRRaiseStmt(*self._loc(node), final.exception_latch))
        else:
            _leave(self, f, node, kind, final.return_latch)
    self._label(f, node, resume)
