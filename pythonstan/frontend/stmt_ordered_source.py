"""Authenticate operands that preserve source evaluation order."""

import ast
from collections import Counter
from collections.abc import Callable, Iterator, Sequence

from pythonstan.frontend.module_exports import extract_static_dunder_all
from pythonstan.frontend.stmt_annotations import (
    _Locate,
    _deferred_atomic,
    _eager_expr_part,
    _eager_expression,
    _eager_plain_name,
    _nearest_source_scope,
    _source_parents,
)
from pythonstan.frontend.stmt_comprehensions import _eager_filter
from pythonstan.graph import cfg_model as cfg
from pythonstan.graph.cfg_model import SourceSpan
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops


def _flat_sequence_assignment(node: ast.Assign) -> tuple[list[ast.expr], list[ast.expr]] | None:
    match node:
        case ast.Assign(
            targets=[ast.Tuple(elts=targets) | ast.List(elts=targets)],
            value=ast.Tuple(elts=values) | ast.List(elts=values),
        ) if len(targets) == len(values):
            return targets, values
    return None


def _same_source_ast(left: ast.AST, right: ast.AST) -> bool:
    return ast.dump(left, include_attributes=True) == ast.dump(right, include_attributes=True)


def _matches_operand_hoist(stmt: ast.stmt, target: ast.Name, source: ast.expr) -> bool:
    match stmt:
        case ast.Assign(targets=[ast.Name(id=name)]):
            return name == target.id and _same_source_ast(stmt.value, source)
    return False


def _operand_hoists(
    original: list[ast.expr], prepared: list[ast.expr]
) -> list[tuple[ast.Name, ast.expr]] | None:
    """Keep only a prefix whose evaluation can already have happened in source order."""
    hoisted: list[tuple[ast.Name, ast.expr]] = []
    delayed = False
    for raw, value in zip(original, prepared, strict=True):
        if _same_source_ast(raw, value):
            delayed = True
        elif delayed or not isinstance(value, ast.Name) or not value.id.startswith("$tmp_"):
            return None
        else:
            hoisted.append((value, raw))
    if len({name.id for name, _ in hoisted}) != len(hoisted):
        return None
    return hoisted


def prepared_mixed_literal_assignment(
    source: ast.Assign, prepared: ast.Assign, block: Sequence[ast.stmt], index: int
) -> tuple[list[ast.expr], list[ast.expr]] | None:
    """Match every pre-evaluated operand to its own preceding TAC assignment."""
    original, parts = _flat_sequence_assignment(source), _flat_sequence_assignment(prepared)
    if (
        original is None
        or parts is None
        or not _same_source_ast(source.targets[0], prepared.targets[0])
    ):
        return None
    targets, values = parts
    hoisted = _operand_hoists(original[1], values)
    if hoisted is None:
        return None
    preceding = block[max(0, index - len(hoisted)) : index]
    if len(preceding) != len(hoisted):
        return None
    if not all(
        _matches_operand_hoist(stmt, *item) for stmt, item in zip(preceding, hoisted, strict=True)
    ):
        return None
    return targets, values


def lower_yield_expression(
    node: ast.Yield | ast.YieldFrom | ast.Await,
    target: str,
    read: Callable[[ast.expr], str],
    locate: _Locate,
) -> ir.IRYieldStmt | ops.IRYieldFromStmt:
    """Lower ordinary yield or delegation after evaluating the operand."""
    value = read(node.value if node.value is not None else ast.Constant(None))
    if isinstance(node, ast.Yield):
        return ir.IRYieldStmt(*locate(node), target, value)
    return ops.IRYieldFromStmt(*locate(node), target, value, is_await=isinstance(node, ast.Await))


def _positional_lambda_arguments(expression: ast.expr) -> Iterator[ast.Lambda]:
    for call in ast.walk(expression):
        if isinstance(call, ast.Call):
            yield from (argument for argument in call.args if isinstance(argument, ast.Lambda))


def _single_lambda_parameter(args: ast.arguments) -> bool:
    positional = (*args.posonlyargs, *args.args)
    has_other_parameters = args.defaults or args.kwonlyargs or args.vararg or args.kwarg
    return len(positional) == 1 and not has_other_parameters


def _ordered_lambda_parts(expression: ast.Call | ast.List, callback: ast.Lambda) -> bool:
    operands = expression.elts if isinstance(expression, ast.List) else [expression]
    return all(
        part is callback or _eager_expr_part(part)
        for operand in operands for part in ast.walk(operand)
    )


def _ordered_lambda_argument(node: ast.AugAssign) -> ast.Lambda | None:
    if not isinstance(node.value, ast.Call | ast.List) or not _deferred_augmented_target(
        node.target
    ):
        return None
    callbacks = tuple(_positional_lambda_arguments(node.value))
    if len(callbacks) != 1:
        return None
    (callback,) = callbacks
    if not _single_lambda_parameter(callback.args):
        return None
    return callback if _ordered_lambda_parts(node.value, callback) else None


def source_lambda_augmentations(
    tree: ast.Module, path: str,
) -> tuple[dict[SourceSpan, tuple[str, int]], frozenset[str]]:
    """Identify ordered callbacks and recover the source module's explicit export names."""
    counts = Counter(node.lineno for node in ast.walk(tree) if isinstance(node, ast.Lambda))
    if not counts:
        return {}, frozenset()
    result = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.AugAssign):
            continue
        callback = _ordered_lambda_argument(node)
        if callback is not None and counts[callback.lineno] == 1:
            result[cfg.extract_ast_span(node, path)] = (
                ast.dump(node, include_attributes=True), callback.lineno,
            )
    exported = extract_static_dunder_all(tree) if result else None
    return result, frozenset(exported or ())


def _async_for_operand(node: ast.expr) -> bool:
    # These reads and zero-argument calls already have ordered lowering.
    if isinstance(node, ast.Name | ast.Constant):
        return True
    if isinstance(node, ast.Attribute | ast.Await):
        return _async_for_operand(node.value)
    return (
        isinstance(node, ast.Call)
        and not node.args
        and not node.keywords
        and _async_for_operand(node.func)
    )


def _async_for_target(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return True
    if isinstance(node, ast.Attribute):
        return _async_for_operand(node.value)
    return (
        isinstance(node, ast.Subscript)
        and _async_for_operand(node.value)
        and _async_for_operand(node.slice)
    )


def async_for_header(node: ast.AsyncFor) -> tuple[str, str]:
    """Fingerprints for the ordered inputs that must survive TAC preparation."""
    return (
        ast.dump(node.target, include_attributes=True),
        ast.dump(node.iter, include_attributes=True),
    )


def source_async_for_headers(
    tree: ast.Module, prepared: ast.Module, path: str
) -> dict[SourceSpan, tuple[int, str, tuple[str, str]]]:
    """Index unique source-authored async loops with supported ordered headers."""
    loops = [node for node in ast.walk(tree) if isinstance(node, ast.AsyncFor)]
    if not loops:
        return {}
    parents = _source_parents(tree)
    prepared_spans = Counter(
        cfg.extract_ast_span(node, path)
        for node in ast.walk(prepared)
        if isinstance(node, ast.AsyncFor)
    )
    headers = {}
    for loop in loops:
        span = cfg.extract_ast_span(loop, path)
        owner = _nearest_source_scope(loop, parents)
        if prepared_spans[span] != 1 or not isinstance(owner, ast.AsyncFunctionDef):
            continue
        if _async_for_target(loop.target) and _async_for_operand(loop.iter):
            headers[span] = owner.lineno, owner.name, async_for_header(loop)
    return headers


def generator_expression_loop(
    node: ast.GeneratorExp, *, allow_calls: bool = False, allow_unpack: bool = False,
) -> ast.For | None:
    """Build the deferred loop for a synchronous single-clause expression."""
    match node.generators:
        case [ast.comprehension(
            target=(ast.Name() | ast.Tuple()) as target, ifs=guards, is_async=0
        )]:
            names = _deferred_induction_names(target, allow_flat=allow_unpack)
            if not names or any(
                not _deferred_child_expression(expr, names, allow_calls)
                for expr in (node.elt, *guards)
            ):
                return None
            yielded = ast.copy_location(ast.Yield(node.elt), node.elt)
            body: list[ast.stmt] = [ast.copy_location(ast.Expr(yielded), node.elt)]
            for predicate in reversed(guards):
                body = [ast.copy_location(ast.If(predicate, body, []), predicate)]
            incoming = ast.copy_location(ast.Name(".0", ast.Load()), node)
            return ast.copy_location(ast.For(target, incoming, body, []), node)
    return None


def direct_generator_expression_loop(node: ast.GeneratorExp, target: ast.expr) -> ast.For | None:
    """Prepare the iteration frame while leaving ordered filters and yield to its consumer."""
    if not _deferred_augmented_target(target):
        return None
    match node.generators:
        case [ast.comprehension(target=ast.Name() as binding, iter=source, ifs=guards, is_async=0)]:
            if not _deferred_rhs_expression(source) or not _eager_expression(node.elt):
                return None
            if not all(map(_eager_filter, guards)):
                return None
            incoming = ast.copy_location(ast.Name(".0", ast.Load()), node)
            return ast.copy_location(ast.For(binding, incoming, [], []), node)
    return None


def _deferred_induction_names(
    target: ast.Name | ast.Tuple, *, allow_flat: bool,
) -> frozenset[str]:
    if isinstance(target, ast.Name):
        return frozenset((target.id,))
    if not allow_flat:
        return frozenset()
    names = frozenset(part.id for part in target.elts if isinstance(part, ast.Name))
    return names if len(names) == len(target.elts) else frozenset()


def _deferred_member_call(expr: ast.expr, names: frozenset[str]) -> bool:
    """Keep the sole attribute read and its direct call inside the deferred scope."""
    match expr:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=owner), attr=attr),
                      args=args, keywords=[]):
            if not _eager_plain_name(owner) or not _eager_plain_name(attr):
                return False
            return all(map(_plain_operand, args)) and (owner in names or any(
                isinstance(arg, ast.Name) and arg.id in names for arg in args))
    return False


def _plain_operand(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return _eager_plain_name(node.id)
    return _deferred_atomic(node)


def _single_comparison(node: ast.expr, names: frozenset[str]) -> bool:
    # A chain or short-circuit expression needs control flow of its own.
    match node:
        case ast.Compare(left=left, ops=[_], comparators=[right]):
            if not _deferred_member_call(right, names):
                return False
            if isinstance(left, ast.Subscript):
                return _plain_operand(left.value) and _plain_operand(left.slice)
            return _plain_operand(left)
    return False


def _deferred_child_expression(
    expression: ast.expr, names: frozenset[str], allow_calls: bool,
) -> bool:
    if allow_calls and (_deferred_member_call(expression, names) or _single_comparison(expression, names)):
        return True
    unsupported = (ast.Await, ast.BoolOp, ast.IfExp, ast.Lambda, ast.NamedExpr, ast.comprehension)
    return not any(
        isinstance(part, unsupported)
        or _foreign_generator_access(part, names)
        or (
            isinstance(part, ast.Call)
            and not (part is expression and allow_calls and _deferred_payload_call(part))
        )
        for part in ast.walk(expression)
    )


def _deferred_payload_call(node: ast.Call) -> bool:
    return (
        isinstance(node.func, ast.Name)
        and _eager_plain_name(node.func.id)
        and not node.keywords
        and all(map(_deferred_atomic, node.args))
    )


def deferred_generator_operand(node: ast.AugAssign) -> ast.GeneratorExp | None:
    """Find one deferred body inside an RHS whose other operands run in source order."""
    if not _deferred_augmented_target(node.target):
        return None
    value = node.value
    generators = [part for part in ast.walk(value) if isinstance(part, ast.GeneratorExp)]
    if not isinstance(value, ast.Call | ast.BinOp) or len(generators) != 1:
        return None
    (generator,) = generators
    match generator.generators:
        case [ast.comprehension(iter=source, is_async=0) as clause]:
            if (
                _deferred_wrapper_payload(generator.elt)
                and _deferred_none_filter(clause)
                and _deferred_rhs_expression(source)
                and _deferred_rhs_expression(value, generator)
            ):
                return generator
    return None


def _deferred_none_filter(clause: ast.comprehension) -> bool:
    """Recognize a native identity test of the induction value against None."""
    match clause.ifs:
        case []:
            return True
        case [ast.Compare(
            left=ast.Name(id=name), ops=[ast.Is() | ast.IsNot()],
            comparators=[ast.Constant(value=None)],
        )]:
            return isinstance(clause.target, ast.Name) and clause.target.id == name
    return False


def _deferred_augmented_target(target: ast.expr) -> bool:
    match target:
        case ast.Name():
            return True
        case ast.Attribute(value=ast.Name(), attr=name):
            return _eager_plain_name(name)
    return False


def _deferred_rhs_expression(node: ast.expr, generator: ast.GeneratorExp | None = None) -> bool:
    match node:
        case ast.GeneratorExp():
            return node is generator
        case ast.Attribute(value=receiver, attr=name):
            return _eager_plain_name(name) and _deferred_rhs_expression(receiver, generator)
        case ast.Call(func=callee, args=args, keywords=[]):
            supported_call = (
                isinstance(callee, ast.Name | ast.Attribute)
                if generator is None
                else len(args) <= 1
            )
            return supported_call and _deferred_rhs_operands((callee, *args), generator)
        case ast.BinOp(left=left, op=ast.Add() | ast.Mod(), right=right) if generator is not None:
            return _deferred_rhs_operands((left, right), generator)
    return _deferred_iterator_source(node) if generator is None else _deferred_atomic(node)


def _deferred_rhs_operands(
    operands: Sequence[ast.expr], generator: ast.GeneratorExp | None,
) -> bool:
    return all(_deferred_rhs_expression(part, generator) for part in operands)


def _deferred_iterator_source(node: ast.expr) -> bool:
    """Recognize structured operands evaluated before capturing the first iterator."""
    match node:
        case ast.Subscript(value=receiver, slice=ast.Slice() as key):
            operands = (receiver, key.lower, key.upper, key.step)
            return all(_deferred_rhs_expression(part) for part in operands if part is not None)
        case ast.Tuple(elts=elements) | ast.List(elts=elements):
            return all(map(_deferred_rhs_expression, elements))
    return _deferred_atomic(node)


def _deferred_wrapper_payload(node: ast.expr) -> bool:
    match node:
        case ast.BinOp(left=left, right=right):
            return _deferred_atomic(left) and _deferred_atomic(right)
        case ast.Attribute(value=ast.Name(), attr=name):
            return _eager_plain_name(name)
        case ast.Subscript(value=ast.Name(), slice=key):
            return _deferred_atomic(key)
        case ast.Call():
            return _deferred_payload_call(node)
        case ast.JoinedStr(values=fields):
            return all(map(_deferred_format_field, fields))
    return _deferred_atomic(node)


def _deferred_format_field(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=str()):
            return True
        case ast.FormattedValue(value=value, conversion=-1, format_spec=None):
            return _deferred_atomic(value)
    return False


def _foreign_generator_access(node: ast.AST, items: frozenset[str]) -> bool:
    match node:
        case ast.Attribute(value=receiver) | ast.Subscript(value=receiver):
            return not isinstance(receiver, ast.Name) or receiver.id not in items
    return False
