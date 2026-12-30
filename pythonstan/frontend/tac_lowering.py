"""Build analysis-oriented three-address syntax without mutating source nodes."""

from __future__ import annotations

import ast
from collections.abc import Callable
from copy import copy
from functools import partial
from typing import TYPE_CHECKING, TypeVar, cast

from pythonstan.frontend.tac_control_sugar import (
    desugar_decorator_chain as desugar_decorator_chain,
    desugar_match_statement as lower_match_to_if_chain,
    desugar_truth_test,
    desugar_with_statement,
    is_eager_control,
    is_short_circuit_value,
    lower_augmented_control,
    lower_trystar_to_try as lower_trystar_to_try,
    lower_value_control,
)
from pythonstan.utils.ast_helpers import TempVarGenerator, VarCollector

if TYPE_CHECKING:
    from pythonstan.tcb_core.options import AbstractInterpOptions


_Def = TypeVar("_Def", bound=ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)


class _ExplicitStores(VarCollector):
    def _bind(self, name: str) -> None:
        """Collect explicit Store nodes only."""


class TACLoweringPass(ast.NodeTransformer):
    """Lower expression evaluation and definition-time effects in each statement list."""

    def __init__(
        self, file_path: str = "<source>", *, options: AbstractInterpOptions | None = None
    ) -> None:
        self._file_path = file_path
        self._options = options
        self._tmp_gen = TempVarGenerator()
        self._function_body = False
        self._written_names: frozenset[str] = frozenset()

    def lower_module(self, tree: ast.Module) -> ast.Module:
        """Lower a module with a fresh temporary namespace and preserved source order."""
        self._tmp_gen = TempVarGenerator()
        self._written_names = _ExplicitStores().collect(tree, "store")
        return ast.fix_missing_locations(ast.Module(self._lower_block(tree.body), []))

    def generic_visit(self, node: ast.AST) -> ast.AST:
        """Visit an independent shallow copy and protect the original child lists."""
        clone = copy(node)
        for field, value in ast.iter_fields(node):
            if isinstance(value, list):
                setattr(clone, field, value.copy())
            elif field == "type_comment":
                setattr(clone, field, None)
        result = super().generic_visit(clone)
        body = getattr(result, "body", None)
        if isinstance(result, (ast.stmt, ast.ExceptHandler)) and body == []:
            body.append(ast.copy_location(ast.Pass(), result))
        return result

    def _lower_block(self, body: list[ast.stmt]) -> list[ast.stmt]:
        result: list[ast.stmt] = []
        for stmt in body:
            replacement = cast("ast.stmt | list[ast.stmt]", self.visit(stmt))
            result.extend(replacement if isinstance(replacement, list) else [replacement])
        return result

    def _lower_expr_to_var(
        self, node: ast.expr, *, force: bool = False
    ) -> tuple[list[ast.stmt], ast.Name]:
        before, value = self._shallow_expr(node)
        if isinstance(value, ast.Name) and not force:
            return before, value
        load, store = self._tmp_gen.next_load_store_pair(node)
        before.append(ast.copy_location(ast.Assign(targets=[store], value=value), node))
        return before, load

    def _shallow_expr(self, node: ast.expr) -> tuple[list[ast.stmt], ast.expr]:
        if is_eager_control(node) and (not isinstance(node, ast.ListComp) or self._function_body):
            code, load = lower_value_control(node, self._tmp_gen, self._file_path, self._options)
            return self._lower_block(code), load
        before: list[ast.stmt] = []
        snapshots = any(is_eager_control(part) for part in ast.walk(node))

        def atom(expr: ast.expr, snapshot: bool = False) -> ast.expr:
            if isinstance(expr, ast.Constant):
                return copy(expr)
            if isinstance(expr, ast.Starred):
                return ast.copy_location(ast.Starred(value=atom(expr.value), ctx=expr.ctx), expr)
            leading, value = self._lower_expr_to_var(expr, force=snapshots or snapshot)
            before.extend(leading)
            return value

        result = copy(node)
        match result:
            case ast.Call():
                self._atomize_call(result, atom)
            case ast.Attribute() | ast.Subscript(slice=ast.Slice()):
                result.value = atom(result.value)
            case ast.Subscript():
                result.value, result.slice = atom(result.value), atom(result.slice)
            case ast.BinOp():
                right_is_already_atomic = isinstance(result.right, (ast.Name, ast.Constant))
                result.left = atom(result.left, snapshot=not right_is_already_atomic)
                result.right = atom(result.right)
            case ast.UnaryOp():
                result.operand = atom(result.operand)
            case ast.List() | ast.Tuple() | ast.Set():
                result.elts = list(map(atom, result.elts))
            case _:
                result = cast("ast.expr", self.generic_visit(node))
        return before, result

    def _atomize_call(self, node: ast.Call, atom: Callable[[ast.expr, bool], ast.expr]) -> None:
        # Keep native unpacking interleaved with operand evaluation.
        packed = any(isinstance(arg, ast.Starred) for arg in node.args)
        if packed or None in {key.arg for key in node.keywords}:
            return
        values = (*node.args, *(key.value for key in node.keywords))
        wrote = isinstance(node.func, ast.Name) and node.func.id in self._written_names
        snapshot = wrote and any(not isinstance(value, ast.Name | ast.Constant) for value in values)
        node.func = atom(node.func, snapshot)
        node.args = [atom(arg, snapshot) for arg in node.args]
        node.keywords = [copy(keyword) for keyword in node.keywords]
        for keyword in node.keywords:
            keyword.value = atom(keyword.value, snapshot)

    def _definition_inputs(self, node: _Def) -> tuple[list[ast.stmt], _Def]:
        before: list[ast.stmt] = []
        clone = copy(node)
        clone.decorator_list = []
        for decorator in node.decorator_list:
            leading, name = self._lower_expr_to_var(decorator)
            before.extend(leading)
            clone.decorator_list.append(name)
        if hasattr(clone, "type_params"):
            clone.type_params = []
        enclosing = self._function_body, self._written_names
        self._function_body = not isinstance(node, ast.ClassDef)
        if self._function_body:
            self._written_names |= _ExplicitStores().collect(ast.Module(node.body, []), "store")
        try:
            clone.body = self._lower_block(node.body) or [ast.copy_location(ast.Pass(), node)]
        finally:
            self._function_body, self._written_names = enclosing
        return before, clone

    def _default(self, value: ast.expr | None, before: list[ast.stmt]) -> ast.expr | None:
        if value is None or isinstance(value, ast.Constant):
            return copy(value)
        return self._lower_header_expr(value, before)

    def _arguments(self, args: ast.arguments, before: list[ast.stmt]) -> ast.arguments:
        def strip(arg: ast.arg) -> ast.arg:
            return ast.copy_location(ast.arg(arg=arg.arg, annotation=None, type_comment=None), arg)

        defaults = [self._default(value, before) for value in args.defaults]
        return ast.arguments(
            posonlyargs=[strip(arg) for arg in args.posonlyargs],
            args=[strip(arg) for arg in args.args],
            vararg=strip(args.vararg) if args.vararg is not None else None,
            kwonlyargs=[strip(arg) for arg in args.kwonlyargs],
            kw_defaults=[self._default(value, before) for value in args.kw_defaults],
            kwarg=strip(args.kwarg) if args.kwarg is not None else None,
            defaults=[value for value in defaults if value is not None],
        )

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.stmt]:
        """Move defaults to the defining scope and strip function annotation metadata."""
        before, clone = self._definition_inputs(node)
        clone.args = self._arguments(node.args, before)
        clone.returns = None
        clone.type_comment = None
        return [*before, *desugar_decorator_chain(clone, self._tmp_gen)]

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> list[ast.stmt]:
        """Evaluate bases and metaclass keywords before executing the class body."""
        before, clone = self._definition_inputs(node)
        clone.bases = [self._lower_header_expr(base, before) for base in node.bases]
        clone.keywords = [copy(keyword) for keyword in node.keywords]
        for keyword in clone.keywords:
            keyword.value = self._lower_header_expr(keyword.value, before)
        return [*before, *desugar_decorator_chain(clone, self._tmp_gen)]

    def _lower_header_expr(self, value: ast.expr, before: list[ast.stmt]) -> ast.expr:
        if isinstance(value, ast.Starred):
            return ast.copy_location(
                ast.Starred(value=self._lower_header_expr(value.value, before), ctx=value.ctx),
                value,
            )
        leading, result = self._lower_expr_to_var(value, force=True)
        before.extend(leading)
        return result

    def visit_Assign(self, node: ast.Assign) -> list[ast.stmt]:
        """Lower eager value operands before assignment."""
        before, value = self._shallow_expr(node.value)
        targets = [cast("ast.expr", self.generic_visit(target)) for target in node.targets]
        return [*before, ast.copy_location(ast.Assign(targets=targets, value=value), node)]

    def visit_AugAssign(self, node: ast.AugAssign) -> ast.AugAssign | list[ast.stmt]:
        """Capture the load and write location before a branch-bearing RHS."""
        lowered = lower_augmented_control(
            node, self._tmp_gen, partial(self._lower_expr_to_var, force=True)
        )
        return lowered if lowered is not None else cast("ast.AugAssign", self.generic_visit(node))

    def visit_AnnAssign(self, node: ast.AnnAssign) -> list[ast.stmt]:
        """Erase annotations, preserving a value write only when one is present."""
        if node.value is None:
            return []
        lowered = ast.copy_location(ast.Assign(targets=[node.target], value=node.value), node)
        return self.visit_Assign(lowered)

    def visit_Raise(self, node: ast.Raise) -> list[ast.stmt]:
        """Preserve exception and cause operand evaluation before the raise."""
        (before_exc, exc), (before_cause, cause) = (
            self._lower_expr_to_var(expr) if expr is not None else ([], None)
            for expr in (node.exc, node.cause)
        )
        lowered = ast.copy_location(ast.Raise(exc=exc, cause=cause), node)
        return [*before_exc, *before_cause, lowered]

    def visit_If(self, node: ast.If) -> list[ast.stmt]:
        """Keep predicate evaluation outside the separate branch bodies."""
        predicate = node.test
        while isinstance(predicate, ast.UnaryOp) and isinstance(predicate.op, ast.Not):
            predicate = predicate.operand
        if is_short_circuit_value(predicate):
            test, _ = self._tmp_gen.next_load_store_pair(node.test)
            before = self._lower_block(
                desugar_truth_test(node.test, test.id, self._tmp_gen.next_name)
            )
        else:
            before, test = self._lower_expr_to_var(node.test)
        branch = ast.If(
            test=test,
            body=self._lower_block(node.body) or [ast.copy_location(ast.Pass(), node)],
            orelse=self._lower_block(node.orelse),
        )
        return [*before, ast.copy_location(branch, node)]

    def visit_Expr(self, node: ast.Expr) -> list[ast.stmt]:
        """Lower eager operands of expression statements, preserving module docstrings."""
        before, value = self._shallow_expr(node.value)
        return [*before, ast.copy_location(ast.Expr(value=value), node)]

    def visit_Return(self, node: ast.Return) -> list[ast.stmt]:
        """Evaluate a return operand before emitting its terminating statement."""
        if node.value is None:
            return [copy(node)]
        before, value = self._lower_expr_to_var(node.value)
        return [*before, ast.copy_location(ast.Return(value=value), node)]

    def visit_With(self, node: ast.With | ast.AsyncWith) -> list[ast.stmt]:
        """Preserve protocol and keep later managers inside earlier scopes."""
        return [cast("ast.stmt", self.generic_visit(stmt)) for stmt in desugar_with_statement(node)]

    visit_AsyncWith = visit_With

    def visit_Match(self, node: ast.Match) -> list[ast.stmt]:
        """Visit the synthetic conditional chain through the same TAC rules."""
        return self._lower_block(lower_match_to_if_chain(node, self._tmp_gen))

    def visit_TryStar(self, node: ast.TryStar) -> list[ast.stmt]:
        """Lower a group handler through the ordinary try visitor."""
        return [cast("ast.Try", self.generic_visit(lower_trystar_to_try(node)))]

    def visit_TypeAlias(self, node: ast.AST) -> list[ast.stmt]:
        """Remove Python 3.12 type-alias metadata from the analysis syntax."""
        return []
