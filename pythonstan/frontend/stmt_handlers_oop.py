"""Classify exceptional transfers and definition-time object effects."""

import ast
from collections.abc import Callable, Iterator, Mapping, Sequence
from copy import copy
from dataclasses import dataclass

from pythonstan.frontend.stmt_annotations import (
    _Locate,
    _deferred_atomic,
    _eager_plain_name,
    _eager_source_owner,
    _source_parents,
)
from pythonstan.graph import cfg_model as cfg
from pythonstan.graph.cfg_model import EdgeChannel, SourceSpan
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops


_G = cfg.GuardPredKind


_HEAP_STMTS = ir.IRLoadAttr | ir.IRStoreAttr | ir.IRLoadSubscr | ir.IRStoreSubscr
_EFFECT_STMTS = ir.IRCallStmt | ir.IRRaiseStmt | ir.IRImportStmt | ir.IRClassDef
_RAISING_STMTS = _HEAP_STMTS | _EFFECT_STMTS | ops.IROpStmt


def may_raise(stmt: ir.IRStmt) -> bool:
    """Account for raising protocol calls without opening identity comparisons."""
    if isinstance(stmt, ops.IRBinOp):
        return stmt.op not in (ops.BinOpKind.IS, ops.BinOpKind.IS_NOT)
    if isinstance(stmt, ir.IRCopyVar):
        return stmt.may_read_unbound
    if isinstance(stmt, ir.IRCatchExc):
        return bool(stmt.caught_type_vars)
    return isinstance(stmt, _RAISING_STMTS)


def may_suspend_before_completion(stmt: ir.IRStmt) -> bool:
    """Recognize operations that may either complete immediately or suspend."""
    if isinstance(stmt, ops.IRUnaryOp):
        return stmt.op is ops.UnaryOpKind.AWAIT
    if isinstance(stmt, (ops.IRWithEnter, ops.IRWithExit)):
        return stmt.is_async
    return isinstance(stmt, ops.IRYieldFromStmt)


def lower_import_statements(
    node: ast.Import | ast.ImportFrom, locate: _Locate
) -> Iterator[ir.IRImportStmt]:
    """Represent star imports as imports with a private bookkeeping binding."""
    for alias in node.names:
        site, span = locate(node)
        if isinstance(node, ast.Import):
            name = alias.asname or alias.name.partition(".")[0]
            yield ir.IRImportStmt(site, span, name, alias.name, None, 0)
        else:
            name = f"$star_{site}" if alias.name == "*" else alias.asname or alias.name
            yield ir.IRImportStmt(site, span, name, node.module or "", alias.name, node.level)


def exception_exits(
    stmt: ir.IRStmt,
    handlers: tuple[tuple[cfg.BlockId, tuple[str, ...]], ...],
    uncaught: cfg.BlockId,
    guard: cfg.EdgeGuardSpec | None,
) -> Iterator[cfg.CFGEdge]:
    """Retain raising operations, protected truth tests, and generator throws."""
    truth_effect = (
        guard.pred_kind not in (_G.IS_NONE, _G.IS_NOT_NONE)
        and not (guard.pred_kind is _G.EQ_CONST and guard.cmp_op in ("is", "is_not"))
        if guard is not None
        else bool(handlers) and isinstance(stmt, ir.IRJumpCond)
    )
    injected = bool(handlers) and isinstance(stmt, ir.IRYieldStmt)
    if may_raise(stmt) or truth_effect or injected:
        src = cfg.BlockId(stmt.stmt_id)
        for dst, types in (*handlers, (uncaught, ())):
            yield cfg.CFGEdge(src, dst, EdgeChannel.EXCEPTION, caught_exc_names=types)
            if not types:
                break


def exception_type_names(node: ast.expr | None) -> tuple[str, ...]:
    """Expose each member of an ordinary exception-handler type tuple."""
    if node is None:
        return ()
    if isinstance(node, ast.Tuple) and node.elts:
        return tuple(ast.unparse(element) for element in node.elts)
    return (ast.unparse(node),)


@dataclass(frozen=True, slots=True)
class ExceptionRowSource:
    """Original ordered headers for one protected statement in a source function."""

    function_line: int
    function_name: str
    headers: tuple[tuple[int, int, str | None, str | None], ...]


def exception_row_headers(
    handlers: Sequence[ast.ExceptHandler],
) -> tuple[tuple[int, int, str | None, str | None], ...]:
    return tuple(
        (header.lineno, header.col_offset, header.name,
         ast.dump(header.type, include_attributes=True) if header.type is not None else None)
        for header in handlers
    )


def _exception_selector_part(node: ast.AST) -> bool:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return _eager_plain_name(name)
        case ast.Call(func=ast.Name() | ast.Attribute(), keywords=[]):
            return True
        case ast.BinOp(op=ast.Add()) | ast.Tuple():
            return True
        case ast.Constant():
            return _deferred_atomic(node)
    return not isinstance(node, ast.expr)


def _supported_exception_selector(node: ast.expr) -> bool:
    match node:
        case ast.IfExp(test=test, body=body, orelse=alternate):
            return all(map(_supported_exception_selector, (test, body, alternate)))
    return all(map(_exception_selector_part, ast.walk(node)))


def _supported_exception_row(node: ast.Try) -> bool:
    selectors = tuple(header.type for header in node.handlers if header.type is not None)
    computed = any(not is_named_exception_type(selector) for selector in selectors)
    return computed and all(map(_supported_exception_selector, selectors))


def source_exception_rows(tree: ast.Module, path: str) -> dict[SourceSpan, ExceptionRowSource]:
    """Index accepted whole rows without interpreting any actual selector value."""
    rows = [node for node in ast.walk(tree) if isinstance(node, ast.Try)
            and _supported_exception_row(node)]
    if not rows:
        return {}
    parents = _source_parents(tree)
    result = {}
    for row in rows:
        owner = _eager_source_owner(row, parents)
        if isinstance(owner, ast.FunctionDef):
            result[cfg.extract_ast_span(row, path)] = ExceptionRowSource(
                owner.lineno, owner.name, exception_row_headers(row.handlers),
            )
    return result


def is_named_exception_type(node: ast.expr) -> bool:
    """Recognize a name, qualified name or flat tuple of such names."""
    members = node.elts if isinstance(node, ast.Tuple) else [node]
    for member in members:
        while isinstance(member, ast.Attribute):
            member = member.value
        if not isinstance(member, ast.Name):
            return False
    return True


def _may_modify_builtins(node: ast.AST) -> bool:
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return True
    if isinstance(node, ast.Global):
        return "super" in node.names
    if isinstance(node, ast.Nonlocal):
        return "__class__" in node.names
    if isinstance(node, (ast.Attribute, ast.Constant)):
        member = node.attr if isinstance(node, ast.Attribute) else node.value
        return member in (
            "__globals__",
            "__builtins__",
            "__closure__",
            "__dict__",
            "cell_contents",
            "f_globals",
            "f_locals",
            "f_builtins",
        )
    if isinstance(node, ast.Name):
        return node.id in (
            "__builtins__",
            "globals",
            "locals",
            "exec",
            "eval",
            "__import__",
            "vars",
        )
    return False


def source_super_sites(tree: ast.Module) -> frozenset[tuple[int, int]]:
    """Select original call sites and veto explicit dynamic builtin hazards."""
    if any(_may_modify_builtins(node) for node in ast.walk(tree)):
        return frozenset()
    sites = []
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop()
        match node:
            case ast.Call(
                func=ast.Name(id="super"),
                keywords=[],
                args=[] | [ast.Name() | ast.Constant(), ast.Name() | ast.Constant()],
            ):
                sites.append((node.lineno, node.col_offset))
                pending.extend(ast.iter_child_nodes(node))
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                pending.extend(node.body)
            case (
                ast.Lambda() | ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp()
            ):
                continue
            case ast.AST():
                pending.extend(ast.iter_child_nodes(node))
    return frozenset(sites)


def lower_super_call(
    node: ast.Call,
    target: str | None,
    receiver: str | None,
    read: Callable[[ast.expr, str | None], str],
    locate: _Locate,
    fresh: Callable[[], str],
) -> ops.IRSuperResolve | None:
    """Lower an authenticated builtin call with the actual class and receiver operands."""
    if node.keywords or not isinstance(node.func, ast.Name) or node.func.id != "super":
        return None
    if not node.args and receiver is not None:
        operands = "__class__", receiver
    elif len(node.args) == 2 and not any(isinstance(arg, ast.Starred) for arg in node.args):
        lhs, rhs = node.args
        operands = read(lhs, fresh()), read(rhs, None)
    else:
        return None
    return ops.IRSuperResolve(*locate(node), target if target is not None else fresh(), *operands)


def method_receiver(
    params: ir.ParamSigSpec | None,
    bindings: tuple[tuple[str, cfg.CellId], ...],
    locals_: frozenset[str],
) -> str | None:
    """Find the first actual Python argument of a method with a class cell."""
    if params is not None and "__class__" in dict(bindings):
        positional = (*params.posonly_params, *params.pos_or_kw_params)
        if positional and positional[0] in locals_:
            return positional[0]
    return None


def parse_function_parameters(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, read: Callable[[ast.expr], str]
) -> ir.ParamSigSpec:
    """Read signature operands after their enclosing definition-time effects."""
    args = node.args
    positional = [*args.posonlyargs, *args.args]
    names = positional[len(positional) - len(args.defaults) :]
    defaults = [*zip(names, args.defaults, strict=True)]
    kw = zip(args.kwonlyargs, args.kw_defaults, strict=True)
    inputs = tuple((a.arg, read(v)) for a, v in (*defaults, *kw) if v is not None)
    pos = tuple(a.arg for a in args.posonlyargs), tuple(a.arg for a in args.args)
    vararg, kwarg = (arg.arg if arg else None for arg in (args.vararg, args.kwarg))
    kwonly = tuple(a.arg for a in args.kwonlyargs)
    return ir.ParamSigSpec(*pos, vararg, kwonly, kwarg, inputs)


_SourcePosition = tuple[int, int]
_DecoratorOrigin = tuple[tuple[ast.expr, ...], bool]
_DecoratorMap = Mapping[_SourcePosition, _DecoratorOrigin]


def _position(node: ast.stmt | ast.expr) -> _SourcePosition:
    return getattr(node, "lineno", 0), getattr(node, "col_offset", -1)


def source_decorator_sites(tree: ast.Module) -> dict[_SourcePosition, _DecoratorOrigin]:
    """Record decorator origins and whether the parent binding executes arbitrary code."""
    result = {}
    pending: list[tuple[ast.AST, bool]] = [(tree, False)]
    while pending:
        node, custom_namespace = pending.pop()
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.decorator_list:
                result[_position(node)] = tuple(node.decorator_list), custom_namespace
            custom_namespace = isinstance(node, ast.ClassDef) and bool(node.bases or node.keywords)
            pending.extend((item, custom_namespace) for item in node.body)
        else:
            pending.extend((item, custom_namespace) for item in ast.iter_child_nodes(node))
    return result


def lowered_decorator_vars(
    raw_name: str, source_decorators: tuple[ast.expr, ...], following: list[ast.stmt]
) -> tuple[str, ...]:
    """Recover metadata only from the explicit single-application TAC chain."""
    if len(following) != len(source_decorators):
        return ()
    applied = []
    previous = raw_name
    for site, stmt in zip(reversed(source_decorators), following, strict=True):
        if _position(site) != _position(stmt):
            return ()
        match stmt:
            case ast.Assign(
                targets=[ast.Name(id=target)],
                value=ast.Call(
                    func=ast.Name(id=decorator), args=[ast.Name(id=argument)], keywords=[]
                ),
            ) if argument == previous:
                applied.append(decorator)
                previous = target
            case ast.stmt():
                return ()
    return tuple(reversed(applied)) if previous == raw_name else ()


def _capture_decorator_name(node: ast.Name, call_stmt: ast.stmt) -> tuple[ast.Assign, ast.Assign]:
    label = f"$decorator_{node.lineno}_{node.col_offset}"
    saved = ast.copy_location(ast.Name(label, ast.Store()), node)
    snapshot = ast.copy_location(ast.Assign([saved], node), node)
    assert isinstance(call_stmt, ast.Assign) and isinstance(call_stmt.value, ast.Call)
    call = copy(call_stmt.value)
    call.func = ast.copy_location(ast.Name(label, ast.Load()), call.func)
    application = copy(call_stmt)
    application.value = call
    return snapshot, application


def _decorator_anchor(body: list[ast.stmt], index: int, site: _SourcePosition) -> int:
    while index > 0 and _position(body[index - 1]) >= site:
        index -= 1
    return index


_DefinitionNode = ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def _can_defer_decorator(definition: _DefinitionNode, binding: str) -> bool:
    if isinstance(definition, ast.ClassDef) or binding == definition.name:
        return False
    params = definition.args
    annotated = any(
        isinstance(node, ast.arg) and node.annotation is not None for node in ast.walk(params)
    )
    return not (
        params.defaults
        or any(params.kw_defaults)
        or annotated
        or definition.returns is not None
        or getattr(definition, "type_params", None)
    )


def _tac_snapshots(
    body: list[ast.stmt], index: int, stmt: _DefinitionNode, declared: _DecoratorOrigin
) -> Iterator[tuple[int, ast.Assign, int, ast.Assign]]:
    origin, custom_namespace = declared
    if not origin or stmt.decorator_list:
        return
    end = index + len(origin) + 1
    operands = lowered_decorator_vars(stmt.name, origin, body[index + 1 : end])
    for offset, (expr, name) in enumerate(zip(origin, operands, strict=False)):
        if not isinstance(expr, ast.Name) or expr.id != name:
            continue
        anchor = _decorator_anchor(body, index, _position(expr))
        innermost = offset + 1 == len(origin) and not custom_namespace
        if anchor == index and innermost and _can_defer_decorator(stmt, name):
            continue
        position = end - offset - 1
        saved, applied = _capture_decorator_name(expr, body[position])
        yield anchor, saved, position, applied


def freeze_tac_decorator_names(body: list[ast.stmt], declarations: _DecoratorMap) -> list[ast.stmt]:
    """Snapshot bare decorators before following decorator, base and default effects."""
    snapshots: dict[int, list[ast.Assign]] = {}
    prepared = body.copy()
    for index, stmt in enumerate(body):
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            origin = declarations.get(_position(stmt), ((), False))
            for anchor, saved, position, applied in _tac_snapshots(body, index, stmt, origin):
                snapshots.setdefault(anchor, []).append(saved)
                prepared[position] = applied
    if not snapshots:
        return body
    return [item for i, stmt in enumerate(prepared) for item in (*snapshots.get(i, ()), stmt)]
