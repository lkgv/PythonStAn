"""Prepare lexical scopes and lower a project module to three-channel CFGs."""

from __future__ import annotations

import ast
from functools import partial
from pythonstan.frontend import cfg_stmt_lowerer as lower, stmt_handlers_oop as handlers
from pythonstan.frontend import stmt_annotations as ann, stmt_ordered_source as source_order
from pythonstan.frontend.cfg_exceptions_finally import _ContextExit, _Frame, _With
from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from typing import TYPE_CHECKING, TypeAlias, assert_never

if TYPE_CHECKING:
    from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder as _Builder

_ValueExpr: TypeAlias = (
    ast.Constant | ast.Attribute | ast.Subscript | ast.NamedExpr
    | ast.Yield | ast.YieldFrom | ast.Await
    | ast.BinOp | ast.UnaryOp | ast.Compare
)

_StoreTarget: TypeAlias = ast.Name | ast.Attribute | ast.Subscript | ast.Tuple | ast.List

def _val(self: _Builder, f: _Frame, node: ast.expr, target: str | None = None) -> str:
    if isinstance(node, ast.Name):
        if target is None:
            return node.id
        site, span = self._loc(node)
        capture = span.start_line, span.start_col, node.id
        f.emit(ir.IRCopyVar(site, span, target, node.id, capture in self._ordered_reads))
        return target
    dest = target if target is not None else self._temp()
    if isinstance(node, ast.Call):
        _call(self, f, node, dest)
    elif isinstance(node, _ValueExpr):
        f.emit(_value_record(self, f, node, dest))
    else:
        f.emit(_aggregate(self, f, node, dest))
    return dest

def _value_record(self: _Builder, f: _Frame, node: _ValueExpr, dest: str) -> ir.IRStmt:
    match node:
        case ast.Constant():
            if isinstance(node.value, (int, float, str, bytes, type(None))):
                kind = ir.LiteralKind(type(node.value).__name__)
                return ir.IRAssignConst(*self._loc(node), dest, kind, node.value)
            return _aggregate(self, f, node, dest)
        case ast.Attribute(value=value, attr=attr):
            return ir.IRLoadAttr(*self._loc(node), dest, self._val(f, value), attr)
        case ast.Subscript():
            base, key = _subscript_operands(self, f, node)
            return ir.IRLoadSubscr(*self._loc(node), dest, base, key)
        case ast.Yield() | ast.YieldFrom() | ast.Await():
            return source_order.lower_yield_expression(node, dest, partial(self._val, f), self._loc)
        case ast.BinOp() | ast.UnaryOp() | ast.Compare():
            return _scalar_value(self, f, node, dest)
        case ast.NamedExpr():
            if isinstance(node.target, ast.Name):
                bound = self._val(f, node.value, node.target.id)
                return ir.IRCopyVar(*self._loc(node), dest, bound)
            return _aggregate(self, f, node, dest)
        case _:
            assert_never(node)

def _scalar_value(
    self: _Builder, f: _Frame, node: ast.BinOp | ast.UnaryOp | ast.Compare, dest: str
) -> ir.IRStmt:
    if isinstance(node, ast.Compare) and len(node.ops) != 1:
        return _aggregate(self, f, node, dest)
    authored = (
        isinstance(node, ast.Compare)
        and cfg.extract_ast_span(node, self._path) in self._source_test_spans
    )
    return lower.lower_scalar_expression(
        node, dest,
        partial(self._val, f), self._loc,
        self._temp,
        capture=partial(self._capture_assignment_input, f) if authored else None,
    )

def _aggregate(
    self: _Builder, f: _Frame, node: ast.expr, dest: str,
) -> ir.IRAllocObj | ir.IRCallStmt:
    if isinstance(node, ast.GeneratorExp):
        return self._generator_creation(f, node, dest)
    literal = lower.lower_literal_aggregate(node, dest, partial(self._val, f), self._loc)
    if literal is not None:
        return literal
    inputs = [child for child in ast.iter_child_nodes(node) if isinstance(child, ast.expr)]
    if isinstance(node, (ast.DictComp, ast.ListComp, ast.SetComp)):
        inputs[:0] = [value for clause in node.generators for value in (clause.iter, *clause.ifs)]
    args = tuple((self._val(f, item), False) for item in inputs)
    return ir.IRCallStmt(*self._loc(node), dest, f"$opaque_{type(node).__name__}", args, ())

def _call(self: _Builder, f: _Frame, node: ast.Call, dest: str | None) -> None:
    where = getattr(node, "lineno", 0), getattr(node, "col_offset", -1)
    if not f.shadowed_super and where in self._super_sites:
        special = handlers.lower_super_call(
            node, dest, f.super_receiver, partial(self._val, f), self._loc, self._temp
        )
        if special is not None:
            f.emit(special)
            return
    func = self._val(f, node.func)
    parts = ((v.value, True) if isinstance(v, ast.Starred) else (v, False) for v in node.args)
    args = tuple((self._val(f, value), star) for value, star in parts)
    kwargs = tuple((k.arg, self._val(f, k.value)) for k in node.keywords)
    f.emit(ir.IRCallStmt(*self._loc(node), dest, func, args, kwargs))

def _capture_assignment_input(self: _Builder, f: _Frame, node: ast.expr) -> str:
    """Read a source name before a later target operand can rebind it."""
    if not isinstance(node, ast.Name) or node.id.startswith("$"):
        return self._val(f, node)
    captured = self._temp()
    f.emit(ir.IRCopyVar(*self._loc(node), captured, node.id, may_read_unbound=True))
    return captured

def _subscript_operands(
    self: _Builder, f: _Frame, node: ast.Subscript, *, storing: bool = False
) -> tuple[str, str]:
    key = node.slice
    structured = isinstance(key, ast.Tuple | ast.Slice)
    # Direct calls and assignments can occur before the raw key is materialized.
    capture = structured or isinstance(key, ast.Call | ast.NamedExpr)
    capture = capture or (storing and not isinstance(key, ast.Name | ast.Constant))
    read_receiver = self._capture_assignment_input if capture else self._val
    receiver = read_receiver(f, node.value)
    ordered = structured and any(
        isinstance(part, ast.expr)
        and not isinstance(part, ast.Name | ast.Constant | ast.Tuple | ast.Slice)
        for part in ast.walk(key)
    )
    read_key = self._subscript_index if ordered else self._val
    return receiver, read_key(f, key)

def _store(self: _Builder, f: _Frame, node: ast.expr, value: str) -> None:
    if not isinstance(node, _StoreTarget):
        self._unsupported(f, node)
        return
    match node:
        case ast.Name(id=name):
            f.emit(ir.IRCopyVar(*self._loc(node), name, value))
        case ast.Attribute(value=base, attr=attr):
            f.emit(ir.IRStoreAttr(*self._loc(node), self._val(f, base), attr, value))
        case ast.Subscript():
            base_var, index_var = _subscript_operands(self, f, node, storing=True)
            f.emit(ir.IRStoreSubscr(*self._loc(node), base_var, index_var, value))
        case ast.Tuple(elts=items) | ast.List(elts=items):
            seq, args = self._temp(), ((value, False),)
            f.emit(ir.IRCallStmt(*self._loc(node), seq, "$opaque_unpack", args, ()))
            for index, item in enumerate(items):
                dest, ordinal = self._temp(), self._val(f, ast.Constant(index))
                f.emit(ir.IRLoadSubscr(*self._loc(node), dest, seq, ordinal))
                _store(self, f, item.value if isinstance(item, ast.Starred) else item, dest)
        case _:
            assert_never(node)

def _direct_annotation(self: _Builder, f: _Frame, node: ast.AnnAssign) -> None:
    if node.value is not None:
        assign = ast.copy_location(ast.Assign([node.target], node.value), node)
        _annotation_value_write(self, f, assign)
    elif isinstance(node.target, ast.Attribute):
        self._capture_assignment_input(f, node.target.value)
    elif isinstance(node.target, ast.Subscript):
        self._capture_assignment_input(f, node.target.value)
        self._subscript_index(f, node.target.slice)
    if f.metadata[1] is not ir.ScopeKind.FUNCTION:
        _annotation_effect(self, f, node)

def _assigned_annotation(self: _Builder, f: _Frame, node: ast.Assign) -> None:
    if f.metadata[1] is ir.ScopeKind.FUNCTION or len(node.targets) != 1:
        _assignment(self, f, node)
        return
    original = self._variable_annotations.assigned.get(cfg.extract_ast_span(node, self._path))
    if original is None or ast.dump(node.targets[0]) != ast.dump(original.target):
        _assignment(self, f, node)
        return
    _annotation_value_write(self, f, node)
    _annotation_effect(self, f, original)

def _annotation_value_write(self: _Builder, f: _Frame, node: ast.Assign) -> None:
    if isinstance(node.value, ast.Name) and not node.value.id.startswith("$"):
        _store(self, f, node.targets[0], self._capture_assignment_input(f, node.value))
    else:
        _assignment(self, f, node)

def _annotation_effect(self: _Builder, f: _Frame, node: ast.AnnAssign) -> None:
    value = self._temp()
    if self._variable_annotations.postponed:
        if not node.simple:
            return
        spelling = ast.unparse(node.annotation)
        f.emit(ir.IRAssignConst(*self._loc(node.annotation), value, ir.LiteralKind.STR, spelling))
    else:
        _evaluate_annotation(self, f, node.annotation, value)
    if node.simple and isinstance(node.target, ast.Name):
        key = self._temp()
        name = self._variable_annotations.storage_key(f.source_line, node.target.id)
        f.emit(ir.IRAssignConst(*self._loc(node.target), key, ir.LiteralKind.STR, name))
        operands = ((key, False), (value, False))
        f.emit(ir.IRCallStmt(*self._loc(node), None, "$opaque_AnnotationStore", operands, ()))

def _evaluate_annotation(self: _Builder, f: _Frame, expression: ast.expr, value: str) -> None:
    reads = self._ordered_reads
    self._ordered_reads = reads | {
        (part.lineno, part.col_offset, part.id)
        for part in ast.walk(expression)
        if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load)
    }
    try:
        for stmt in ann.lower_variable_annotation(expression, value, self._path):
            self._stmt(f, stmt)
    finally:
        self._ordered_reads = reads

def _expression_statement(self: _Builder, f: _Frame, value: ast.expr) -> None:
    if isinstance(value, ast.Call):
        _call(self, f, value, None)
    else:
        self._val(f, value)

def _assignment(self: _Builder, f: _Frame, node: ast.Assign) -> None:
    match node.targets:
        case [ast.Name() as name]:
            _assign_name(self, f, node, name)
            return
        case [
            ast.Attribute(value=ast.Name())
            | ast.Subscript(value=ast.Name(), slice=ast.Name() | ast.Constant()) as simple
        ]:
            _store(self, f, simple, self._val(f, node.value))
            return
    source = self._capture_assignment_input(f, node.value)
    exact_tuple = (
        len(node.targets) == 1
        and isinstance(node.value, ast.Tuple)
        and all(isinstance(part, ast.Constant) for part in node.value.elts)
    )
    for target in node.targets:
        if (
            exact_tuple
            and isinstance(target, (ast.Tuple, ast.List))
            and all(
                isinstance(item.value if isinstance(item, ast.Starred) else item, ast.Name)
                for item in target.elts
            )
        ):
            _store_flat_unpack(self, f, target, source)
        else:
            _store(self, f, target, source)

def _assign_name(self: _Builder, f: _Frame, node: ast.Assign, target: ast.Name) -> None:
    plan = self._eager_plan(f, node)
    if plan is None:
        self._val(f, node.value, target.id)
    else:
        _store(self, f, target, self._invoke_eager_comprehension(f, plan))

def _store_flat_unpack(self: _Builder, f: _Frame, node: ast.Tuple | ast.List, source: str) -> None:
    """Finish unpacking before writing the flat lexical targets."""
    slots = tuple(self._temp() for _ in node.elts)
    starred = next(
        (index for index, item in enumerate(node.elts) if isinstance(item, ast.Starred)),
        len(slots),
    )
    star = slots[starred] if starred < len(slots) else None
    f.emit(ops.IRUnpackSeq(*self._loc(node), slots[:starred], star, slots[starred + 1 :], source))
    for item, slot in zip(node.elts, slots, strict=True):
        _store(self, f, item.value if isinstance(item, ast.Starred) else item, slot)

def _context_statement(self: _Builder, f: _Frame, node: _With) -> None:
    if isinstance(node, ast.With) or self._typed_context_protocol:
        _with(self, f, node, 0)
    else:
        self._unsupported(f, node)

def _delete(self: _Builder, f: _Frame, targets: list[ast.expr]) -> None:
    for node in targets:
        if isinstance(node, (ast.Tuple, ast.List)):
            self._delete(f, node.elts)
            continue
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Del):
            _delete_subscript(self, f, node)
            continue
        args = [part for part in ast.iter_child_nodes(node) if isinstance(part, ast.expr)]
        args.extend((ast.Constant(node.attr),) if isinstance(node, ast.Attribute) else ())
        target = node.id if isinstance(node, ast.Name) else None
        call = ast.Call(ast.Name("$opaque_Delete", ast.Load()), args, [])
        _call(self, f, ast.copy_location(call, node), target)

def _delete_subscript(self: _Builder, f: _Frame, node: ast.Subscript) -> None:
    receiver = self._capture_assignment_input(f, node.value)
    index = self._subscript_index(f, node.slice)
    legacy_base = node.value.id if isinstance(node.value, ast.Name) else receiver
    f.emit(
        ir.IRCallStmt(
            *self._loc(node), None,
            "$opaque_Delete",
            ((legacy_base, False), (index, False)),
            (),
            subscript_delete=ir.SubscriptDeleteOperands(receiver, index),
        )
    )

def _subscript_index(self: _Builder, f: _Frame, node: ast.expr) -> str:
    if not isinstance(node, ast.Tuple | ast.Slice):
        return self._capture_assignment_input(f, node)
    target = self._temp()
    read = partial(self._subscript_index, f)
    index = lower.lower_literal_aggregate(node, target, read, self._loc)
    assert index is not None
    f.emit(index)
    return target

def _async_for(self: _Builder, f: _Frame, node: ast.AsyncFor) -> None:
    span = cfg.extract_ast_span(node, self._path)
    owner = f.source_line, f.metadata[0].rpartition(".")[2]
    if not f.is_async or self._source_async_fors.get(span) != (
        *owner, source_order.async_for_header(node),
    ):
        self._unsupported(f, node)
        return
    self._for(f, node)

def _for_item(self: _Builder, f: _Frame, node: ast.For | ast.AsyncFor, iterator: str) -> str:
    raw = self._temp()
    asynchronous = isinstance(node, ast.AsyncFor)
    f.emit(ops.IRUnaryOp(
        *self._loc(node), raw, ops.UnaryOpKind.ITER_NEXT, iterator,
        is_async_iteration=asynchronous,
    ))
    if not asynchronous:
        return raw
    item = self._temp()
    f.emit(ops.IRYieldFromStmt(*self._loc(node), item, raw, is_await=True))
    return item

def _enter_context(
    self: _Builder, f: _Frame, node: _With, item: ast.withitem, asynchronous: bool
) -> tuple[str, str | None]:
    if self._typed_context_protocol:
        manager = self._val(f, item.context_expr, self._temp())
        target = self._temp() if item.optional_vars is not None else None
        f.emit(ops.IRWithEnter(*self._loc(item.context_expr), manager, target, asynchronous))
        return manager, target
    mgr, enter, exit_fn = self._val(f, item.context_expr), self._temp(), self._temp()
    f.emit(ir.IRLoadAttr(*self._loc(node), enter, mgr, "__enter__"))
    f.emit(ir.IRLoadAttr(*self._loc(node), exit_fn, mgr, "__exit__"))
    target = self._temp()
    f.emit(ir.IRCallStmt(*self._loc(node), target, enter, (), ()))
    return exit_fn, target

def _exit_context(
    self: _Builder, f: _Frame, node: ast.AST, operand: str, asynchronous: bool,
    exc: str | None = None,
) -> str | None:
    """Let typed exit choose channels; legacy exit exposes suppression as a value."""
    if self._typed_context_protocol:
        f.emit(ops.IRWithExit(*self._loc(node), operand, exc, asynchronous))
        return None
    if exc is None:
        null = self._val(f, ast.copy_location(ast.Constant(None), node))
        f.emit(ir.IRCallStmt(*self._loc(node), None, operand, ((null, False),) * 3, ()))
        return None
    ty, tb, suppressed = self._temp(), self._temp(), self._temp()
    f.emit(ir.IRLoadAttr(*self._loc(node), ty, exc, "__class__"))
    f.emit(ir.IRLoadAttr(*self._loc(node), tb, exc, "__traceback__"))
    args = ((ty, False), (exc, False), (tb, False))
    f.emit(ir.IRCallStmt(*self._loc(node), suppressed, operand, args, ()))
    return suppressed

def _with(self: _Builder, f: _Frame, node: _With, index: int) -> None:
    if index == len(node.items):
        self._block(f, node.body)
        return
    item = node.items[index]
    asynchronous = isinstance(node, ast.AsyncWith)
    operand, target = _enter_context(self, f, node, item, asynchronous)
    catch, resume = self._id(), self._id()
    outer, cleanups = f.handlers, f.cleanups
    f.handlers = ((cfg.BlockId(catch), ()),)
    f.cleanups = (*cleanups, _ContextExit(operand, outer, asynchronous))
    if item.optional_vars is not None:
        assert target is not None
        _store(self, f, item.optional_vars, target)
    _with(self, f, node, index + 1)
    f.handlers, f.cleanups = outer, cleanups
    self._exit_context(f, node, operand, asynchronous)
    f.emit(ir.IRGoto(*self._loc(node), cfg.BlockId(resume)))
    exc = self._temp()
    f.emit(ir.IRCatchExc(catch, cfg.extract_ast_span(node, self._path), exc, ()))
    suppressed = self._exit_context(f, node, operand, asynchronous, exc)
    if suppressed is not None:
        reraised = self._id()
        self._jump(f, node, suppressed, resume, reraised)
        self._label(f, node, reraised)
        f.emit(ir.IRRaiseStmt(*self._loc(node), exc))
    self._label(f, node, resume)
