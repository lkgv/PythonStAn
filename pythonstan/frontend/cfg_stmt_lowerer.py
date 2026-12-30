"""Lower primitive operations and classify statement control effects for CFGs."""

import ast
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from types import MappingProxyType
from typing import Literal
from pythonstan.frontend.stmt_annotations import (
    LexicalScopeSite as LexicalScopeSite, ScopeClosureInfo as ScopeClosureInfo,
    VariableAnnotationSites as VariableAnnotationSites, _Locate,
    bind_lowered_comprehensions as bind_lowered_comprehensions,
    compute_lexical_closures as compute_lexical_closures,
    insert_direct_annotations as insert_direct_annotations,
    is_lowered_comprehension as is_lowered_comprehension,
    lower_variable_annotation as lower_variable_annotation,
    qualified_scope_name as qualified_scope_name, scope_cells as scope_cells,
    source_lexical_closures as source_lexical_closures,
    source_ordered_reads as source_ordered_reads,
    source_variable_annotations as source_variable_annotations,
)
from pythonstan.frontend.stmt_comprehensions import (
    EagerComprehension as EagerComprehension,
    source_eager_comprehensions as source_eager_comprehensions,
    source_expression_scope as source_expression_scope, source_lambda_scope as source_lambda_scope,
)
from pythonstan.frontend.stmt_handlers_oop import (
    ExceptionRowSource as ExceptionRowSource, exception_exits as exception_exits,
    exception_row_headers as exception_row_headers, exception_type_names as exception_type_names,
    freeze_tac_decorator_names as freeze_tac_decorator_names,
    is_named_exception_type as is_named_exception_type,
    lower_import_statements as lower_import_statements, lower_super_call as lower_super_call,
    lowered_decorator_vars as lowered_decorator_vars, may_raise as may_raise,
    may_suspend_before_completion as may_suspend_before_completion,
    method_receiver as method_receiver, parse_function_parameters as parse_function_parameters,
    source_decorator_sites as source_decorator_sites,
    source_exception_rows as source_exception_rows, source_super_sites as source_super_sites,
)
from pythonstan.frontend.stmt_ordered_source import (
    _flat_sequence_assignment, async_for_header as async_for_header,
    deferred_generator_operand as deferred_generator_operand,
    direct_generator_expression_loop as direct_generator_expression_loop,
    generator_expression_loop as generator_expression_loop,
    lower_yield_expression as lower_yield_expression,
    prepared_mixed_literal_assignment as prepared_mixed_literal_assignment,
    source_async_for_headers as source_async_for_headers,
    source_lambda_augmentations as source_lambda_augmentations,
)
from pythonstan.graph import cfg_model as cfg
from pythonstan.graph.cfg_model import EdgeChannel, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops


_B = ops.BinOpKind
_U = ops.UnaryOpKind
_BINARY: Mapping[type[ast.operator] | type[ast.cmpop], ops.BinOpKind] = MappingProxyType(
    {
        ast.Add: _B.ADD,
        ast.Sub: _B.SUB,
        ast.Mult: _B.MUL,
        ast.Div: _B.TRUEDIV,
        ast.FloorDiv: _B.FLOORDIV,
        ast.Mod: _B.MOD,
        ast.Pow: _B.POW,
        ast.LShift: _B.LSHIFT,
        ast.RShift: _B.RSHIFT,
        ast.BitOr: _B.BIT_OR,
        ast.BitXor: _B.BIT_XOR,
        ast.BitAnd: _B.BIT_AND,
        ast.MatMult: _B.MATMUL,
        ast.Eq: _B.EQ,
        ast.NotEq: _B.NE,
        ast.Lt: _B.LT,
        ast.LtE: _B.LE,
        ast.Gt: _B.GT,
        ast.GtE: _B.GE,
        ast.Is: _B.IS,
        ast.IsNot: _B.IS_NOT,
        ast.In: _B.IN,
        ast.NotIn: _B.NOT_IN,
    }
)
_UNARY: Mapping[type[ast.unaryop], ops.UnaryOpKind] = MappingProxyType(
    {ast.UAdd: _U.UADD, ast.USub: _U.USUB, ast.Invert: _U.INVERT, ast.Not: _U.NOT}
)
_G = cfg.GuardPredKind
_ORDER = MappingProxyType({_B.LT: ">", _B.LE: ">=", _B.GT: "<", _B.GE: "<="})


def _source_operands(test: ast.expr) -> tuple[ast.Name, ast.Constant, ops.BinOpKind, bool] | None:
    match test:
        case ast.Compare(left=ast.Name() as name, ops=[op], comparators=[ast.Constant() as lit]):
            return name, lit, _BINARY[type(op)], False
        case ast.Compare(left=ast.Constant() as lit, ops=[op], comparators=[ast.Name() as name]):
            return name, lit, _BINARY[type(op)], True
    return None


def _boolean_identity(op: ops.BinOpKind, literal: ast.Constant) -> bool:
    return type(literal.value) is bool and op in (_B.IS, _B.IS_NOT)


def _guard_kind(
    op: ops.BinOpKind, literal: ast.Constant, reversed_operands: bool
) -> tuple[cfg.GuardPredKind, str] | None:
    if literal.value is None and op in (_B.IS, _B.IS_NOT):
        return (_G.IS_NONE if op is _B.IS else _G.IS_NOT_NONE), ""
    if _boolean_identity(op, literal):
        return _G.EQ_CONST, op.value
    if type(literal.value) is not int:
        return None
    if op in (_B.EQ, _B.NE):
        return _G.EQ_CONST, op.value
    if op in _ORDER:
        return _G.CMP_ORDER, _ORDER[op] if reversed_operands else op.value
    return None


def _comparison_prefix(
    previous: Sequence[ir.IRStmt], capture_reversed: bool | None
) -> tuple[ir.IRAssignConst, ops.IRBinOp, ir.IRCopyVar | None] | None:
    if (
        previous
        and isinstance(last := previous[-1], ir.IRAssignConst)
        and last.target.startswith("$block_")
    ):
        previous = previous[:-1]
    if capture_reversed is not None:
        return _identity_prefix(previous[-3:], capture_reversed)
    match previous:
        case [*_, ir.IRAssignConst() as literal, ops.IRBinOp() as comparison]:
            return literal, comparison, None
    return None


def _identity_prefix(
    previous: Sequence[ir.IRStmt], reversed_operands: bool
) -> tuple[ir.IRAssignConst, ops.IRBinOp, ir.IRCopyVar] | None:
    if len(previous) != 3:
        return None
    first, second, comparison = previous
    literal, capture = (first, second) if reversed_operands else (second, first)
    if (
        isinstance(literal, ir.IRAssignConst)
        and isinstance(comparison, ops.IRBinOp)
        and isinstance(capture, ir.IRCopyVar)
        and capture.may_read_unbound
    ):
        return literal, comparison, capture
    return None


def _comparison_subject(
    subject: ast.Name,
    literal: ast.Constant,
    test: ast.expr,
    source: ir.IRAssignConst,
    comparison: ops.IRBinOp,
    capture: ir.IRCopyVar | None,
) -> str | None:
    if (
        type(source.lit_val) is not type(literal.value)
        or source.lit_val != literal.value
        or comparison.span != cfg.extract_ast_span(test, comparison.span.file_path)
    ):
        return None
    if capture is None:
        return subject.id
    file_path = source.span.file_path
    if (
        capture.source != subject.id
        or not capture.target.startswith("$ir_")
        or capture.span != cfg.extract_ast_span(subject, file_path)
        or source.span != cfg.extract_ast_span(literal, file_path)
        or source.lit_kind is not ir.LiteralKind.BOOL
        or source.lit_val is not literal.value
    ):
        return None
    return capture.target


def extract_guard_pred_spec(
    jump: ir.IRJumpCond,
    test: ast.expr,
    previous: Sequence[ir.IRStmt],
    stable_locals: frozenset[str],
) -> cfg.EdgeGuardSpec | None:
    """Authenticate a local predicate against the instructions already evaluated."""
    if isinstance(test, ast.Name) and test.id == jump.cond_var and test.id in stable_locals:
        return cfg.EdgeGuardSpec(jump.stmt_id, _G.TRUTH, True, test.id)
    operands = _source_operands(test)
    if operands is None:
        return None
    subject, literal, op, reversed_operands = operands
    capture_reversed = reversed_operands if _boolean_identity(op, literal) else None
    prefix = _comparison_prefix(previous, capture_reversed)
    if prefix is None or subject.id not in stable_locals:
        return None
    source, comparison, capture = prefix
    semantics = _guard_kind(op, literal, reversed_operands)
    if semantics is None:
        return None
    name = _comparison_subject(subject, literal, test, source, comparison, capture)
    if name is None:
        return None
    left, right = (source.target, name) if reversed_operands else (name, source.target)
    if (comparison.target, comparison.op, comparison.left_var, comparison.right_var) != (
        jump.cond_var,
        op,
        left,
        right,
    ):
        return None
    kind, cmp_op = semantics
    return cfg.EdgeGuardSpec(jump.stmt_id, kind, True, subject.id, source.target, cmp_op)


def scope_guard_specs(
    scope: ir.IRScopeUnit, tests: Mapping[tuple[int, int], ast.expr]
) -> dict[StmtId, cfg.EdgeGuardSpec]:
    """Associate a lexical source predicate with its local jump, when they agree."""
    if scope.kind is not ir.ScopeKind.FUNCTION:
        return {}
    stable = scope.local_vars - scope.cell_vars - scope.free_vars - scope.global_vars
    guards = {}
    for index, stmt in enumerate(scope.stmts):
        if isinstance(stmt, ir.IRJumpCond):
            test = tests.get((stmt.span.start_line, stmt.span.start_col))
            if test is not None:
                guard = extract_guard_pred_spec(
                    stmt, test, scope.stmts[max(0, index - 4) : index], stable
                )
                if guard is not None:
                    guards[stmt.stmt_id] = guard
    return guards


def lower_scalar_expression(
    node: ast.BinOp | ast.UnaryOp | ast.Compare,
    target: str,
    read: Callable[[ast.expr, str | None], str],
    locate: _Locate,
    fresh: Callable[[], str],
    *,
    capture: Callable[[ast.expr], str] | None = None,
) -> ops.IRBinOp | ops.IRUnaryOp:
    """Lower a normalized primitive expression after evaluating its operands."""
    if isinstance(node, ast.UnaryOp):
        operand = read(node.operand, None)
        return ops.IRUnaryOp(*locate(node), target, _UNARY[type(node.op)], operand)
    operator: ast.operator | ast.cmpop
    if isinstance(node, ast.BinOp):
        lhs, rhs, operator = node.left, node.right, node.op
    else:
        (operator,) = node.ops
        (rhs,) = node.comparators
        lhs = node.left
        source = _source_operands(node) if capture is not None else None
        if capture is not None and source is not None and _boolean_identity(source[2], source[1]):
            left, right = capture(lhs), capture(rhs)
            return ops.IRBinOp(*locate(node), target, _BINARY[type(operator)], left, right)
    needs_snapshot = isinstance(lhs, ast.Name) and not isinstance(rhs, (ast.Name, ast.Constant))
    left, right = read(lhs, fresh() if needs_snapshot else None), read(rhs, None)
    return ops.IRBinOp(*locate(node), target, _BINARY[type(operator)], left, right)


def _lower_literal_dictionary(
    node: ast.Dict, target: str, read: Callable[[ast.expr], str], locate: _Locate
) -> ir.IRAllocObj | None:
    if any(key is None for key in node.keys):
        return None
    entries = zip((key for key in node.keys if key is not None), node.values, strict=True)
    pairs = [(read(key), read(value)) for key, value in entries]
    keys, values = tuple(key for key, _ in pairs), tuple(value for _, value in pairs)
    return ir.IRAllocObj(*locate(node), target, "dict", values, keys)


def lower_literal_aggregate(
    node: ast.expr, target: str, read: Callable[[ast.expr], str], locate: _Locate
) -> ir.IRAllocObj | None:
    """Lower a supported literal after evaluating elements in their source order."""
    kind: Literal["list", "tuple", "set", "slice"]
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        seq: Literal["list", "tuple"] = "list" if isinstance(node, ast.List) else "tuple"
        kind = "set" if isinstance(node, ast.Set) else seq
        values = tuple(read(element) for element in node.elts)
    elif isinstance(node, ast.Slice):
        kind, parts = "slice", (node.lower, node.upper, node.step)
        values = tuple(read(part or ast.Constant(None)) for part in parts)
    elif isinstance(node, ast.Dict):
        return _lower_literal_dictionary(node, target, read, locate)
    else:
        return None
    return ir.IRAllocObj(*locate(node), target, kind, values, ())


def lower_augmented_operation(
    node: ast.AugAssign, dest: str, old: str, right: str, locate: _Locate
) -> ops.IRAugAssign:
    """Emit the inplace operation after the old value and RHS were captured."""
    return ops.IRAugAssign(*locate(node), dest, _BINARY[type(node.op)], old, right)


def _simple_assignment_operand(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Name)
        or (
            isinstance(node, ast.Constant)
            and isinstance(node.value, (int, float, str, bytes, type(None)))
        )
        or _bare_call(node)
    )


def _bare_call(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and not (node.args or node.keywords)
    )


def _flat_assignment_target(node: ast.expr) -> bool:
    match node:
        case ast.Name():
            return True
        case ast.Attribute(value=base):
            return _simple_assignment_operand(base)
        case ast.Subscript(value=base, slice=key):
            return _simple_assignment_operand(base) and _simple_assignment_operand(key)
    return False


def _flat_assignment_value(node: ast.expr) -> bool:
    if isinstance(node, ast.Tuple | ast.List):
        return not node.elts
    if isinstance(node, ast.Dict):
        return not node.keys
    return _simple_assignment_operand(node)


def source_mixed_literal_assignments(tree: ast.Module) -> dict[tuple[int, int], ast.Assign]:
    """Select original flat assignments with explicit, supported RHS operands."""
    sites = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or (parts := _flat_sequence_assignment(node)) is None:
            continue
        targets, values = parts
        names = sum(isinstance(target, ast.Name) for target in targets)
        if (
            0 < names < len(targets)
            and all(map(_flat_assignment_target, targets))
            and all(map(_flat_assignment_value, values))
        ):
            sites[node.lineno, node.col_offset] = node
    return sites


def statement_exits(
    stmt: ir.IRStmt,
    following: cfg.BlockId,
    normal: cfg.BlockId,
    order: Mapping[cfg.BlockId, int],
    guard: cfg.EdgeGuardSpec | None = None,
) -> tuple[cfg.CFGEdge, ...]:
    """Return explicit and ordinary edges, including possible suspension."""
    src = cfg.BlockId(stmt.stmt_id)
    channel = EdgeChannel.YIELD_SUSPEND if isinstance(stmt, ir.IRYieldStmt) else EdgeChannel.NORMAL
    match stmt:
        case ir.IRJumpCond():
            sides = (stmt.true_target, True), (stmt.false_target, False)
            return tuple(
                cfg.CFGEdge(
                    src,
                    d,
                    channel,
                    stmt.cond_var,
                    b,
                    guard_spec=None if guard is None else replace(guard, polarity=b),
                )
                for d, b in sides
            )
        case ir.IRGoto():
            following = stmt.target_block
            channel = EdgeChannel.LOOP_BACK if order[following] <= order[src] else channel
        case ir.IRRaiseStmt():
            return ()
    following = normal if isinstance(stmt, ir.IRReturnStmt) else following
    edge = cfg.CFGEdge(src, following, channel)
    if may_suspend_before_completion(stmt):
        return edge, cfg.CFGEdge(src, following, EdgeChannel.YIELD_SUSPEND)
    return (edge,)
