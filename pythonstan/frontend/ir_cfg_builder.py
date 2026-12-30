"""Prepare lexical scopes and lower a project module to three-channel CFGs."""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Callable, Mapping
from functools import partial
from pythonstan.frontend import (
    cfg_exceptions_finally as flow, cfg_loops_jumps as jump, cfg_protocols_async as protocol,
    cfg_stmt_lowerer as lower, stmt_annotations as ann, stmt_comprehensions as comp,
    stmt_handlers_oop as handler_ops, stmt_ordered_source as source_order,
)
from pythonstan.frontend.cfg_exceptions_finally import _Frame, _Handlers, _ScopeMeta
from pythonstan.frontend.cfg_loops_jumps import _GeneratorScopePlan
from pythonstan.frontend.cfg_stmt_lowerer import (
    ScopeClosureInfo as ScopeClosureInfo, compute_lexical_closures as compute_lexical_closures,
)
from pythonstan.graph import cfg_model as cfg
from pythonstan.graph.cfg_model import EdgeChannel
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.errors import UnsupportedSyntaxFallbackError
from typing import TypeAlias, assert_never

_Definition: TypeAlias = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef

_Residual = Callable[[ast.AST, tuple[cfg.StmtId, cfg.SourceSpan], str], ir.IRCallStmt]

_SimpleStmt: TypeAlias = (
    ast.Assign | ast.AugAssign | ast.Expr
    | ast.Return | ast.Break | ast.Continue | ast.Raise
    | ast.Pass | ast.Global | ast.Nonlocal
)

def build_three_channel_cfg(
    scope: ir.IRScopeUnit, handler_map: Mapping[cfg.StmtId, _Handlers],
    source_tests: Mapping[tuple[int, int], ast.expr] | None = None,
    *,
    internal_guards: Mapping[cfg.StmtId, cfg.EdgeGuardSpec] | None = None,
    evaluated_guards: Mapping[cfg.StmtId, cfg.EdgeGuardSpec] | None = None,
) -> cfg.ControlFlowGraph:
    """Build guarded blocks and normal, exception, loop, and suspension edges."""
    ids = [cfg.BlockId(stmt.stmt_id) for stmt in scope.stmts]
    normal = cfg.BlockId(max(ids, default=cfg.ENTRY_BLOCK_ID) + 1)
    uncaught = cfg.BlockId(normal + 1)
    order = {bid: i for i, bid in enumerate((*ids, normal, uncaught))}
    entry = cfg.ENTRY_BLOCK_ID if cfg.ENTRY_BLOCK_ID not in order else cfg.BlockId(min(ids) - 1)
    edges = [cfg.CFGEdge(entry, (ids or [normal])[0], EdgeChannel.NORMAL)]
    guards = lower.scope_guard_specs(scope, source_tests) if source_tests is not None else {}
    if evaluated_guards is not None:
        guards.update(evaluated_guards)
    internal = internal_guards or {}
    pairs = zip(scope.stmts, (*ids[1:], normal) if ids else (), strict=True)
    for stmt, following in pairs:
        intrinsic = internal.get(stmt.stmt_id)
        guard = intrinsic or guards.get(stmt.stmt_id)
        edges.extend(lower.statement_exits(stmt, following, normal, order, guard))
        if intrinsic is None:
            handlers = handler_map.get(stmt.stmt_id, ())
            edges.extend(handler_ops.exception_exits(stmt, handlers, uncaught, guard))
    return cfg.build_statement_cfg(scope.scope_id, entry, normal, uncaught, ids, edges)

class IRAndCFGBuilder:
    """Allocate identities per project and pair each emitted scope with its own CFG."""

    _async_for = protocol._async_for
    _capture_assignment_input = protocol._capture_assignment_input
    _conditional = jump._conditional
    _context_statement = protocol._context_statement
    _delete = protocol._delete
    _eager_iteration = jump._eager_iteration
    _eager_plan = jump._eager_plan
    _exit_context = protocol._exit_context
    _for = jump._for
    _generator_creation = jump._generator_creation
    _invoke_eager_comprehension = jump._invoke_eager_comprehension
    _jump = jump._jump
    _ordered_eager_value = jump._ordered_eager_value
    _ordered_generator_iteration = jump._ordered_generator_iteration
    _subscript_index = protocol._subscript_index
    _val = protocol._val

    def __init__(
        self, on_residual: _Residual | None = None,
        *,
        trusted_builtin_super: bool = False,
        typed_context_protocol: bool = False,
    ) -> None:
        """Configure builtin identity evidence and the selected protocol consumer."""
        self._next_stmt_id = self._next_scope_id = self._next_cell_id = 0
        self._on_residual = on_residual
        self._trusted_builtin_super = trusted_builtin_super
        self._typed_context_protocol = typed_context_protocol

    def build_module(
        self, loaded_path: str, module_qualname: str, source_code: str, tac_tree: ast.Module
    ) -> tuple[tuple[ir.IRScopeUnit, ...], tuple[cfg.ControlFlowGraph, ...]]:
        """Lower the module with the selected unsupported-syntax policy."""
        self._path, self._module = loaded_path, module_qualname
        source_tree = ast.parse(source_code, loaded_path)
        self._closures = ann.source_lexical_closures(source_tree, source_code, loaded_path)
        self._eager_comprehensions = comp.source_eager_comprehensions(
            source_tree, tac_tree, source_code, loaded_path, self._closures
        )
        self._variable_annotations = ann.source_variable_annotations(source_tree, loaded_path)
        self._lambda_augmentations, self._lambda_exports = source_order.source_lambda_augmentations(
            source_tree, loaded_path,
        )
        self._source_generators, self._direct_generator_updates = (
            jump._generator_source_shapes(self, source_tree)
        )
        self._generator_lines = Counter(span.start_line for span in self._source_generators)
        self._source_cells: dict[tuple[cfg.ScopeId, str], cfg.CellId] = {}
        self._ordered_reads = ann.source_ordered_reads(source_tree)
        self._mixed_literal_assignments = lower.source_mixed_literal_assignments(source_tree)
        self._source_exception_rows = handler_ops.source_exception_rows(source_tree, loaded_path)
        self._source_async_fors = source_order.source_async_for_headers(source_tree, tac_tree, loaded_path)
        self._source_tests = {
            (node.lineno, node.col_offset): node.test
            for node in ast.walk(source_tree)
            if isinstance(node, (ast.If, ast.While))
        }
        self._source_test_spans = frozenset(
            cfg.extract_ast_span(test, loaded_path) for test in self._source_tests.values()
        )
        self._exception_groups = {
            (node.lineno, node.col_offset): node
            for node in ast.walk(source_tree)
            if isinstance(node, ast.TryStar)
        }
        self._decorator_sites = handler_ops.source_decorator_sites(source_tree)
        self._super_sites = (
            handler_ops.source_super_sites(source_tree)
            if self._trusted_builtin_super
            and "super" not in self._closures["<module>", 0, ir.ScopeKind.MODULE].local_vars
            else frozenset()
        )
        self._result: list[tuple[ir.IRScopeUnit, cfg.ControlFlowGraph]] = []
        self._scope(tac_tree.body, None, ("<module>", ir.ScopeKind.MODULE, None))
        scopes, cfgs = zip(*sorted(self._result, key=lambda pair: pair[0].scope_id), strict=True)
        return scopes, cfgs

    def _scope(
        self, body: list[ast.stmt], parent: _Frame | None,
        meta: _ScopeMeta, source_line: int = 0,
        *,
        is_comprehension: bool = False, is_async: bool = False,
        ordered_return: ast.expr | None = None,
        ordered_generator: _GeneratorScopePlan | None = None,
    ) -> cfg.ScopeId:
        name, kind, params = meta
        info = ann.bind_lowered_comprehensions(
            self._closures[name, source_line, kind], body, self._closures
        )
        scope = cfg.ScopeId(self._next_scope_id)
        self._next_scope_id += 1
        parent_scope, inherited = (None, {}) if parent is None else (parent.scope, parent.cells)
        owned, frees = ann.scope_cells(info, inherited, self._source_cells, self._next_cell_id)
        self._next_cell_id += len(owned)
        frame = _Frame(
            scope, meta, {**dict(frees), **owned}, source_line=source_line, is_async=is_async
        )
        is_class = kind is ir.ScopeKind.CLASS
        frame.shadowed_super = is_class or "super" in (info.local_vars | info.free_vars)
        if parent is not None and parent.metadata[1] is ir.ScopeKind.CLASS:
            frame.super_receiver = handler_ops.method_receiver(params, frees, info.local_vars)
        self._scope_statements(frame, body, ordered_return, ordered_generator)
        writes = (var for stmt in frame.stmts for var in ir.stmt_write_vars(stmt))
        synthetic = frozenset(var for var in writes if var.startswith("$"))
        qualname = self._module if name == "<module>" else f"{self._module}.{name}"
        identity = scope, parent_scope, kind, qualname
        lexical = (
            info.local_vars | synthetic | frame.compiler_locals,
            info.global_vars,
            tuple(owned.items()),
            frees,
        )
        fields = (*identity, self._module, self._path, params, tuple(frame.stmts), *lexical)
        unit = ir.IRScopeUnit(
            *fields,
            cell_vars=info.cell_vars,
            free_vars=info.free_vars,
            is_comprehension=is_comprehension,
            compiler_only_dispatch_ids=frozenset(frame.compiler_dispatches),
        )
        self._publish_scope(unit, frame, not is_class)
        return scope

    def _scope_statements(
        self, f: _Frame, body: list[ast.stmt], ordered_return: ast.expr | None,
        ordered_generator: _GeneratorScopePlan | None,
    ) -> None:
        if ordered_generator is not None:
            self._for(
                f, ordered_generator.loop,
                iteration=partial(self._ordered_generator_iteration, f, ordered_generator),
            )
            return
        if ordered_return is not None:
            result = self._ordered_eager_value(f, ordered_return).id
            f.emit(ir.IRReturnStmt(*self._loc(ordered_return), result))
            return
        if f.metadata[1] is not ir.ScopeKind.FUNCTION:
            sites = self._variable_annotations
            if f.source_line in sites.setup_suites:
                span = cfg.SourceSpan(self._path, max(f.source_line, 1), 0)
                f.emit(ir.IRCallStmt(self._id(), span, None, "$opaque_AnnotationSetup", (), ()))
            body = ann.insert_direct_annotations(body, sites.bare.get(f.source_line, ()))
        self._block(f, body)

    def _publish_scope(self, unit: ir.IRScopeUnit, frame: _Frame, source_matches: bool) -> None:
        guards = self._source_tests if source_matches else None
        graph = build_three_channel_cfg(
            unit, frame.handler_map,
            guards,
            internal_guards=frame.internal_guards,
            evaluated_guards=frame.evaluated_guards,
        )
        self._result.append((unit, graph))

    def _id(self) -> cfg.StmtId:
        self._next_stmt_id += 1
        return cfg.StmtId(self._next_stmt_id - 1)

    def _temp(self) -> str:
        return f"$ir_{self._id()}"

    def _loc(self, node: ast.AST) -> tuple[cfg.StmtId, cfg.SourceSpan]:
        return self._id(), cfg.extract_ast_span(node, self._path)

    def _unsupported(self, f: _Frame, node: ast.AST) -> None:
        kind = type(node).__name__
        if self._on_residual is None:
            site = f"{self._path}:{cfg.extract_ast_span(node, self._path).start_line}"
            raise UnsupportedSyntaxFallbackError("UNSUPPORTED_SYNTAX", site, kind)
        f.emit(self._on_residual(node, self._loc(node), kind))

    def _label(self, f: _Frame, node: ast.AST, label: cfg.StmtId) -> None:
        loc = label, cfg.extract_ast_span(node, self._path)
        f.emit(ir.IRAssignConst(*loc, f"$block_{label}", ir.LiteralKind.NONE, None))

    def _block(self, f: _Frame, body: list[ast.stmt]) -> None:
        body = handler_ops.freeze_tac_decorator_names(body, self._decorator_sites)
        for i, stmt in enumerate(body):
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                sites, _ = self._decorator_sites.get((stmt.lineno, stmt.col_offset), ((), False))
                following = body[i + 1 : i + 1 + len(sites)]
                decorators = handler_ops.lowered_decorator_vars(stmt.name, sites, following)
                self._definition(f, stmt, decorators)
            elif not isinstance(stmt, ast.Assign) or not self._mixed_literal_assignment(
                f, stmt, body, i
            ):
                self._stmt(f, stmt)

    def _mixed_literal_assignment(
        self, f: _Frame, node: ast.Assign, body: list[ast.stmt], index: int
    ) -> bool:
        where = getattr(node, "lineno", 0), getattr(node, "col_offset", -1)
        source = self._mixed_literal_assignments.get(where)
        if source is None:
            return False
        plan = source_order.prepared_mixed_literal_assignment(source, node, body, index)
        if plan is None:
            return False
        targets, values = plan
        captured = tuple(self._capture_assignment_input(f, value) for value in values)
        for target, value in zip(targets, captured, strict=True):
            protocol._store(self, f, target, value)
        return True

    def _stmt(self, f: _Frame, node: ast.stmt) -> None:
        if isinstance(node, ast.AnnAssign):
            protocol._direct_annotation(self, f, node)
            return
        if not isinstance(node, _SimpleStmt):
            flow._compound(self, f, node)
            return
        match node:
            case ast.Assign():
                protocol._assigned_annotation(self, f, node)
            case ast.AugAssign():
                self._augmented_assignment(f, node)
            case ast.Expr(value=value):
                protocol._expression_statement(self, f, value)
            case ast.Return():
                flow._return(self, f, node)
            case ast.Break() | ast.Continue():
                jump._transfer_loop(self, f, node)
            case ast.Raise():
                flow._raise(self, f, node)
            case ast.Pass() | ast.Global() | ast.Nonlocal():
                return
            case _:
                assert_never(node)

    def _augmented_assignment(self, f: _Frame, node: ast.AugAssign) -> None:
        if self._ordered_augmentation(f, node):
            return
        # These operands need their own CFG or deferred execution boundary.
        if any(
            isinstance(part, (ast.BoolOp, ast.IfExp, ast.Lambda, ast.comprehension))
            or (isinstance(part, ast.Compare) and len(part.ops) > 1)
            for part in ast.walk(node)
        ):
            self._unsupported(f, node)
            return
        target: ast.expr = node.target
        if isinstance(target, (ast.Attribute, ast.Subscript)):
            name = ast.Name(self._val(f, target.value, self._temp()), ast.Load())
            if isinstance(target, ast.Attribute):
                location: ast.expr = ast.Attribute(name, target.attr, target.ctx)
            else:
                index = ast.Name(self._val(f, target.slice, self._temp()), ast.Load())
                location = ast.Subscript(name, index, target.ctx)
            target = ast.copy_location(location, target)
        old = self._val(f, target, self._temp())
        right = self._val(f, node.value)
        dest = target.id if isinstance(target, ast.Name) else self._temp()
        f.emit(lower.lower_augmented_operation(node, dest, old, right, self._loc))
        if not isinstance(target, ast.Name):
            protocol._store(self, f, target, dest)

    def _ordered_augmentation(self, f: _Frame, node: ast.AugAssign) -> bool:
        return (
            jump._eager_augmented_assignment(self, f, node)
            or jump._deferred_augmented_assignment(self, f, node)
            or self._lambda_augmented_assignment(f, node)
        )

    def _lambda_augmented_assignment(self, f: _Frame, node: ast.AugAssign) -> bool:
        source = self._lambda_augmentations.get(cfg.extract_ast_span(node, self._path))
        if source is None or source[0] != ast.dump(node, include_attributes=True):
            return False
        host = f.metadata[0], f.source_line, f.metadata[1]
        closure = comp.source_lambda_scope(self._closures, host, source[1], self._lambda_exports)
        if closure is None or not closure.free_vars <= f.cells.keys():
            return False
        read = partial(self._ordered_eager_value, f, lambda_scope=closure.qualname)
        self._apply_ordered_augmentation(f, node, node.value, read)
        return True

    def _apply_ordered_augmentation(
        self, f: _Frame, node: ast.AugAssign, value: ast.expr,
        read: Callable[[ast.expr], ast.Name],
    ) -> None:
        target = jump._eager_target(self, f, node.target)
        old = self._ordered_eager_value(f, target).id
        result = read(value).id
        dest = target.id if isinstance(target, ast.Name) else self._temp()
        f.emit(lower.lower_augmented_operation(node, dest, old, result, self._loc))
        if not isinstance(target, ast.Name):
            protocol._store(self, f, target, dest)

    def _definition(self, f: _Frame, node: _Definition, tac_decorators: tuple[str, ...]) -> None:
        child = ann.qualified_scope_name(
            f.metadata[0], f.metadata[1] is ir.ScopeKind.FUNCTION, node.name
        )
        kind = ir.ScopeKind.CLASS if isinstance(node, ast.ClassDef) else ir.ScopeKind.FUNCTION
        if (child, node.lineno, kind) not in self._closures:
            self._unsupported(f, node)
            return
        captured = tuple(self._val(f, decorator, self._temp()) for decorator in node.decorator_list)
        decorators = captured or tac_decorators
        if isinstance(node, ast.ClassDef):
            if not self._class_definition(f, node, child, decorators):
                return
        else:
            signature = handler_ops.parse_function_parameters(node, partial(self._val, f))
            asynchronous = isinstance(node, ast.AsyncFunctionDef)
            cid = self._scope(
                node.body, f, (child, ir.ScopeKind.FUNCTION, signature), node.lineno,
                is_async=asynchronous,
            )
            yielding = any(isinstance(stmt, ir.IRYieldStmt) for stmt in self._result[-1][0].stmts)
            flags = asynchronous, yielding
            f.emit(
                ir.IRFuncDef(*self._loc(node), node.name, cid, *flags, decorator_vars=decorators)
            )
        for decorator in reversed(captured):
            f.emit(ir.IRCallStmt(*self._loc(node), node.name, decorator, ((node.name, False),), ()))

    def _class_definition(
        self, f: _Frame, node: ast.ClassDef, name: str, decorators: tuple[str, ...]
    ) -> bool:
        if any(keyword.arg is None for keyword in node.keywords):
            self._unsupported(f, node)
            return False
        bases = tuple(self._val(f, value) for value in node.bases)
        keys = tuple((k.arg, self._val(f, k.value)) for k in node.keywords if k.arg is not None)
        cid = self._scope(node.body, f, (name, ir.ScopeKind.CLASS, None), node.lineno)
        f.emit(
            ir.IRClassDef(
                *self._loc(node), node.name,
                cid, bases,
                dict(keys).get("metaclass"),
                keyword_vars=keys,
                decorator_vars=decorators,
            )
        )
        return True
