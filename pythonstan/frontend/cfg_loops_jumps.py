"""Prepare lexical scopes and lower a project module to three-channel CFGs."""

from __future__ import annotations

import ast
import sys
from collections.abc import Callable
from copy import copy
from dataclasses import dataclass
from functools import partial
from pythonstan.frontend import (
    cfg_exceptions_finally as flow, stmt_annotations as ann, stmt_ordered_source as source_order,
    cfg_protocols_async as protocol, stmt_comprehensions as comp, stmt_handlers_oop as handlers,
)
from pythonstan.frontend.cfg_exceptions_finally import _Completion, _Frame, _Loop
from pythonstan.frontend.cfg_stmt_lowerer import EagerComprehension
from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder as _Builder

@dataclass(frozen=True, slots=True)
class _GeneratorScopePlan:
    name: str
    loop: ast.For
    ordered_body: ast.GeneratorExp | None = None

def _generator_source_shapes(
    self: _Builder, tree: ast.Module,
) -> tuple[dict[cfg.SourceSpan, str], dict[cfg.SourceSpan, str]]:
    generators, updates = {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.GeneratorExp):
            generators[cfg.extract_ast_span(node, self._path)] = ast.dump(
                node, include_attributes=True,
            )
        elif isinstance(node, ast.AugAssign) and isinstance(node.value, ast.GeneratorExp):
            updates[cfg.extract_ast_span(node, self._path)] = ast.dump(
                node, include_attributes=True,
            )
    return generators, updates

def _generator_creation(
    self: _Builder, f: _Frame, node: ast.GeneratorExp,
    dest: str,
    plan: _GeneratorScopePlan | None = None,
    *,
    ordered_source: bool = False,
) -> ir.IRCallStmt:
    """Capture the leftmost iterator before the deferred body can run."""
    outer = node.generators[0]
    source = (
        self._ordered_eager_value(f, outer.iter).id
        if ordered_source
        else self._val(f, outer.iter)
    )
    iterator = self._temp()
    loc = self._loc(outer.iter)
    if outer.is_async:
        f.emit(ir.IRCallStmt(*loc, iterator, "$opaque_AIterInit", ((source, False),), ()))
    else:
        f.emit(ops.IRUnaryOp(*loc, iterator, ops.UnaryOpKind.ITER_INIT, source))
    plan = plan or _generator_scope_plan(self, f, node)
    body = _generator_scope(self, f, node, plan) if plan is not None else None
    return ir.IRCallStmt(
        *self._loc(node), dest,
        "$opaque_GeneratorExp",
        ((iterator, False),),
        (),
        generator_body=body,
    )

def _generator_scope_plan(
    self: _Builder, f: _Frame, node: ast.GeneratorExp, *, in_augmented_rhs: bool = False
) -> _GeneratorScopePlan | None:
    if self._generator_lines[node.lineno] != 1:
        return None
    origin = self._source_generators.get(cfg.extract_ast_span(node, self._path))
    allow_calls = origin is not None and origin == ast.dump(node, include_attributes=True)
    if in_augmented_rhs and not allow_calls:
        return None
    loop = source_order.generator_expression_loop(
        node, allow_calls=allow_calls, allow_unpack=in_augmented_rhs
    )
    if loop is None:
        return None
    name = ann.qualified_scope_name(
        f.metadata[0], f.metadata[1] is ir.ScopeKind.FUNCTION, "<genexpr>"
    )
    if (name, node.lineno, ir.ScopeKind.FUNCTION) not in self._closures:
        return None
    return _GeneratorScopePlan(name, loop)

def _generator_scope(
    self: _Builder, f: _Frame, node: ast.GeneratorExp, plan: _GeneratorScopePlan
) -> cfg.ScopeId:
    parameters = ir.ParamSigSpec((".0",), (), None, (), None, ())
    return self._scope(
        [plan.loop], f, (plan.name, ir.ScopeKind.FUNCTION, parameters), node.lineno,
        is_comprehension=True,
        ordered_generator=plan if plan.ordered_body is not None else None,
    )

def _direct_generator_plan(
    self: _Builder, f: _Frame, stmt: ast.AugAssign, generator: ast.GeneratorExp,
) -> _GeneratorScopePlan | None:
    if (f.metadata[1] is not ir.ScopeKind.FUNCTION or self._generator_lines[generator.lineno] != 1):
        return None
    source = self._direct_generator_updates.get(cfg.extract_ast_span(stmt, self._path))
    if source is None or source != ast.dump(stmt, include_attributes=True):
        return None
    host = f.metadata[0], f.source_line, f.metadata[1]
    closure = comp.source_expression_scope(self._closures, host, generator.lineno, "genexpr")
    if closure is None or not closure.free_vars <= f.cells.keys():
        return None
    loop = source_order.direct_generator_expression_loop(generator, stmt.target)
    return _GeneratorScopePlan(closure.qualname, loop, generator) if loop is not None else None

def _ordered_generator_iteration(self: _Builder, f: _Frame, plan: _GeneratorScopePlan) -> None:
    node, target = plan.ordered_body, plan.loop.target
    assert node is not None and isinstance(target, ast.Name)
    induction = frozenset((target.id,))
    after = _ordered_filters(self, f, node, induction)
    payload = self._ordered_eager_value(f, node.elt, induction).id
    f.emit(ir.IRYieldStmt(*self._loc(node.elt), None, payload))
    if after is not None:
        self._label(f, node, after)

def _transfer_loop(self: _Builder, f: _Frame, node: ast.Break | ast.Continue) -> None:
    if f.loop is None:
        self._unsupported(f, node)
        return
    completion = _Completion.CONTINUE if isinstance(node, ast.Continue) else _Completion.BREAK
    flow._leave(self, f, node, completion)

def _eager_augmented_assignment(self: _Builder, f: _Frame, node: ast.AugAssign) -> bool:
    plan = self._eager_plan(f, node)
    if plan is None:
        return False
    read = partial(self._ordered_eager_value, f, eager=plan)
    self._apply_ordered_augmentation(f, node, plan.statement.value, read)
    return True

def _eager_plan(
    self: _Builder, f: _Frame, node: ast.Assign | ast.AugAssign,
) -> EagerComprehension | None:
    plan = self._eager_comprehensions.get(cfg.extract_ast_span(node, self._path))
    if plan is None or plan.host != (f.metadata[0], f.source_line, f.metadata[1]):
        return None
    if not plan.closure.free_vars <= f.cells.keys():
        return None
    expected = ast.dump(plan.statement, include_attributes=True)
    if ast.dump(node, include_attributes=True) != expected:
        return None
    return plan

def _eager_target(self: _Builder, f: _Frame, target: ast.expr) -> ast.expr:
    if isinstance(target, ast.Attribute):
        captured = self._ordered_eager_value(f, target.value)
        return ast.copy_location(ast.Attribute(captured, target.attr, target.ctx), target)
    return target

def _ordered_eager_value(
    self: _Builder, f: _Frame, node: ast.expr, induction: frozenset[str] = frozenset(),
    deferred: _GeneratorScopePlan | None = None,
    eager: EagerComprehension | None = None,
    lambda_scope: str | None = None,
) -> ast.Name:
    if isinstance(node, ast.Name):
        target = node.id if node.id in induction else self._capture_assignment_input(f, node)
    elif eager is not None and node is eager.region:
        target = self._invoke_eager_comprehension(f, eager)
    elif deferred is not None and isinstance(node, ast.GeneratorExp):
        target = self._temp()
        f.emit(self._generator_creation(f, node, target, deferred, ordered_source=True))
    elif lambda_scope is not None and isinstance(node, ast.Lambda):
        target = _ordered_lambda(self, f, node, lambda_scope)
    else:
        read = partial(
            self._ordered_eager_value, f, induction=induction, deferred=deferred, eager=eager,
            lambda_scope=lambda_scope,
        )
        frozen = copy(node)
        for attribute, value in ast.iter_fields(node):
            setattr(frozen, attribute, _capture_eager_operand(value, read))
        target = self._val(f, frozen)
    return ast.copy_location(ast.Name(target, ast.Load()), node)

def _ordered_lambda(self: _Builder, f: _Frame, node: ast.Lambda, name: str) -> str:
    parameters = handlers.parse_function_parameters(node, partial(self._val, f))
    child = self._scope(
        [], f, (name, ir.ScopeKind.FUNCTION, parameters), node.lineno, ordered_return=node.body,
    )
    target = name.rpartition(".")[2]
    f.compiler_locals.add(target)
    f.emit(ir.IRFuncDef(*self._loc(node), target, child, False))
    return target

def _capture_eager_operand(value: object, read: Callable[[ast.expr], ast.Name]) -> object:
    if isinstance(value, ast.expr):
        return read(value)
    if isinstance(value, ast.keyword):
        operand = read(value.value)
        return ast.copy_location(ast.keyword(value.arg, operand), value)
    if isinstance(value, list):
        return [_capture_eager_operand(part, read) for part in value]
    return value

def _invoke_eager_comprehension(self: _Builder, f: _Frame, plan: EagerComprehension) -> str:
    source = self._ordered_eager_value(f, plan.iterable).id
    iterator = self._temp()
    f.emit(ops.IRUnaryOp(*self._loc(plan.iterable), iterator, ops.UnaryOpKind.ITER_INIT, source))
    scope = _eager_comprehension_scope(self, f, plan)
    function, result = plan.closure.qualname.rpartition(".")[2], self._temp()
    f.compiler_locals.add(function)
    f.emit(ir.IRFuncDef(*self._loc(plan.region), function, scope, False))
    site, span = self._loc(plan.region)
    f.emit(ir.IRCallStmt(site, span, result, function, ((iterator, False),), ()))
    if sys.version_info >= (3, 12):
        f.compiler_dispatches.add(site)
    return result

def _eager_comprehension_scope(
    self: _Builder, host: _Frame, plan: EagerComprehension,
) -> cfg.ScopeId:
    info = plan.closure
    scope = cfg.ScopeId(self._next_scope_id)
    self._next_scope_id += 1
    kind = ir.ScopeKind.FUNCTION
    params = ir.ParamSigSpec((".0",), (), None, (), None, ())
    free = {name: host.cells[name] for name in sorted(info.free_vars)}
    frame = _Frame(scope, (info.qualname, kind, params), free)
    accumulator = self._temp()
    frame.emit(ir.IRAllocObj(*self._loc(plan.region), accumulator, "list"))
    iterator = ast.copy_location(ast.Name(".0", ast.Load()), plan.region)
    loop = ast.copy_location(ast.For(plan.induction, iterator, [], []), plan.region)
    self._for(frame, loop, iteration=partial(self._eager_iteration, frame, plan, accumulator))
    frame.emit(ir.IRReturnStmt(*self._loc(plan.region), accumulator))
    synthetic = frozenset(
        var for stmt in frame.stmts for var in ir.stmt_write_vars(stmt) if var.startswith("$")
    )
    unit = ir.IRScopeUnit(
        scope, host.scope,
        kind,
        f"{self._module}.{info.qualname}",
        self._module, self._path,
        params, tuple(frame.stmts),
        info.local_vars | synthetic,
        info.global_vars, (),
        tuple(free.items()),
        free_vars=info.free_vars,
        is_comprehension=True,
        eager_call_owner=host.scope if sys.version_info >= (3, 12) else None,
        compiler_only_dispatch_ids=frozenset(frame.compiler_dispatches),
    )
    self._publish_scope(unit, frame, False)
    return scope

def _ordered_filters(
    self: _Builder, f: _Frame, region: ast.ListComp | ast.GeneratorExp, induction: frozenset[str],
) -> cfg.StmtId | None:
    filters = region.generators[0].ifs
    if not filters:
        return None
    after = self._id()
    for predicate in filters:
        accepted = self._id()
        _eager_condition(self, f, predicate, induction, accepted, after)
        self._label(f, predicate, accepted)
    return after

def _eager_iteration(self: _Builder, f: _Frame, plan: EagerComprehension, accumulator: str) -> None:
    after = _ordered_filters(self, f, plan.region, plan.induction_names)
    payload = plan.region.elt
    value = self._ordered_eager_value(f, payload, plan.induction_names).id
    function = self._temp()
    lookup, call = self._loc(payload), self._loc(payload)
    f.emit(ir.IRLoadAttr(*lookup, function, accumulator, "append"))
    f.emit(ir.IRCallStmt(*call, None, function, ((value, False),), ()))
    f.compiler_dispatches.update((lookup[0], call[0]))
    if after is not None:
        self._label(f, plan.region, after)

def _eager_condition(
    self: _Builder,
    f: _Frame,
    test: ast.expr,
    induction: frozenset[str],
    yes: cfg.StmtId,
    no: cfg.StmtId,
) -> None:
    if isinstance(test, ast.BoolOp):
        conjunction = isinstance(test.op, ast.And)
        for part in test.values[:-1]:
            following = self._id()
            accepted, rejected = (following, no) if conjunction else (yes, following)
            _eager_condition(self, f, part, induction, accepted, rejected)
            self._label(f, part, following)
        _eager_condition(self, f, test.values[-1], induction, yes, no)
        return
    cond = self._ordered_eager_value(f, test, induction).id
    self._jump(f, test, cond, yes, no, evaluated_truth=True)

def _deferred_augmented_assignment(self: _Builder, f: _Frame, node: ast.AugAssign) -> bool:
    if isinstance(node.value, ast.GeneratorExp):
        plan = _direct_generator_plan(self, f, node, node.value)
    else:
        generator = source_order.deferred_generator_operand(node)
        if generator is None:
            return False
        plan = _generator_scope_plan(self, f, generator, in_augmented_rhs=True)
    if plan is None:
        return False
    read = partial(self._ordered_eager_value, f, deferred=plan)
    self._apply_ordered_augmentation(f, node, node.value, read)
    return True

def _conditional(self: _Builder, f: _Frame, node: ast.If | ast.While) -> None:
    head, when_true, when_false, join = (self._id() for _ in range(4))
    self._label(f, node, head)
    cond = self._val(f, node.test)
    self._jump(f, node, cond, when_true, when_false)
    self._label(f, node, when_true)
    if isinstance(node, ast.While):
        _loop_body(self, f, node, head, join)
    else:
        self._block(f, node.body)
        f.emit(ir.IRGoto(*self._loc(node), cfg.BlockId(join)))
    self._label(f, node, when_false)
    self._block(f, node.orelse)
    self._label(f, node, join)

def _loop_body(
    self: _Builder,
    f: _Frame,
    node: ast.For | ast.AsyncFor | ast.While,
    head: cfg.StmtId,
    after: cfg.StmtId,
) -> None:
    outer = f.loop
    f.loop = _Loop(cfg.BlockId(head), cfg.BlockId(after), len(f.cleanups))
    self._block(f, node.body)
    f.loop = outer
    f.emit(ir.IRGoto(*self._loc(node), cfg.BlockId(head)))

def _for(
    self: _Builder, f: _Frame, node: ast.For | ast.AsyncFor,
    *,
    iteration: Callable[[], None] | None = None,
) -> None:
    asynchronous = isinstance(node, ast.AsyncFor)
    source = self._val(f, node.iter)
    iterator = source
    if asynchronous or source != ".0":
        iterator = self._temp()
        f.emit(
            ops.IRUnaryOp(
                *self._loc(node.iter), iterator,
                ops.UnaryOpKind.ITER_INIT, source,
                is_async_iteration=asynchronous,
            )
        )
    head, exhausted, after = self._id(), self._id(), self._id()
    self._label(f, node, head)
    previous = f.handlers
    stopped = ("builtins.StopAsyncIteration" if asynchronous else "builtins.StopIteration",)
    f.handlers = ((cfg.BlockId(exhausted), stopped), *previous)
    item = protocol._for_item(self, f, node, iterator)
    f.handlers = previous
    if isinstance(node.target, ast.Tuple) and (iteration is not None or source == ".0"):
        protocol._store_flat_unpack(self, f, node.target, item)
    else:
        protocol._store(self, f, node.target, item)
    if iteration is None:
        _loop_body(self, f, node, head, after)
    else:
        iteration()
        f.emit(ir.IRGoto(*self._loc(node), cfg.BlockId(head)))
    f.emit(ir.IRCatchExc(exhausted, cfg.extract_ast_span(node, self._path), None, stopped))
    self._block(f, node.orelse)
    self._label(f, node, after)

def _jump(
    self: _Builder, f: _Frame, node: ast.AST,
    cond: str, yes: cfg.StmtId, no: cfg.StmtId,
    *,
    intrinsic: tuple[cfg.GuardPredKind, str] | None = None,
    evaluated_truth: bool = False,
) -> None:
    loc = self._loc(node)
    dst = cfg.BlockId(yes), cfg.BlockId(no)
    f.emit(ir.IRJumpCond(*loc, cond, "truth", (cond,), *dst))
    if intrinsic is not None:
        kind, subject = intrinsic
        f.internal_guards[loc[0]] = cfg.EdgeGuardSpec(loc[0], kind, True, subject)
    if evaluated_truth:
        truth = cfg.GuardPredKind.TRUTH
        f.evaluated_guards[loc[0]] = cfg.EdgeGuardSpec(loc[0], truth, True, cond)
