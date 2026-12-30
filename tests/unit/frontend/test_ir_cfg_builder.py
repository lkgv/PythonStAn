"""Verify scope pairing, conditional coverage, and protected context exits."""

from __future__ import annotations

import ast
from textwrap import dedent
from typing import TypeVar

import pytest

from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder, compute_lexical_closures
from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.errors import UnsupportedSyntaxFallbackError

_Stmt = TypeVar("_Stmt", bound=ir.IRStmt)


def _build(
    source: str, module: str = "sample", builder: IRAndCFGBuilder | None = None
) -> tuple[tuple[ir.IRScopeUnit, ...], tuple[cfg.ControlFlowGraph, ...]]:
    text = dedent(source)
    return (builder or IRAndCFGBuilder()).build_module(f"{module}.py", module, text, ast.parse(text))


def _statements(scope: ir.IRScopeUnit, variant: type[_Stmt]) -> list[_Stmt]:
    return [stmt for stmt in scope.stmts if isinstance(stmt, variant)]


def _calls(scope: ir.IRScopeUnit) -> dict[str, ir.IRCallStmt]:
    return {stmt.func_var: stmt for stmt in _statements(scope, ir.IRCallStmt)}


def _block(stmt: ir.IRStmt) -> cfg.BlockId:
    return cfg.BlockId(stmt.stmt_id)


def _exception_targets(graph: cfg.ControlFlowGraph, stmt: ir.IRStmt) -> dict[tuple[str, ...], cfg.BlockId]:
    return {edge.caught_exc_names: edge.dst for edge in graph.succs(_block(stmt), cfg.EdgeChannel.EXCEPTION)}


def _normal_chain(graph: cfg.ControlFlowGraph, start: cfg.BlockId) -> list[cfg.BlockId]:
    """Follow a straight-line normal path as far as its next control split."""
    path = [start]
    while len(edges := graph.succs(path[-1], cfg.EdgeChannel.NORMAL)) == 1:
        assert edges[0].dst not in path
        path.append(edges[0].dst)
    return path


def test_if_preserves_else_coverage_and_jump_polarity() -> None:
    """Give both branch targets one guarded predecessor and retain reachability."""
    (scope,), (graph,) = _build("if cond:\n    x = 1\nelse:\n    x = 2")
    jump = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond))
    assert graph.scope_id == scope.scope_id
    assert graph.preds(jump.false_target) == (
        cfg.CFGEdge(
            cfg.BlockId(jump.stmt_id), jump.false_target, cfg.EdgeChannel.NORMAL, "cond", False
        ),
    )
    assert graph.preds(jump.true_target)[0].guard_polarity is True
    result = next(
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRAssignConst) and stmt.lit_val == 2
    )
    assert cfg.BlockId(result.stmt_id) in graph.reverse_postorder()


def test_imports_and_closures_are_scope_local_and_module_runs_are_disjoint() -> None:
    """Allocate closure identities once and retain earlier module imports independently."""
    builder = IRAndCFGBuilder()
    units, graphs = _build(
        """
        import os.path
        from .part import handler as local
        def outer(p=3, /, *args, flag, k=4, **kw):
            import sys as system
            held = p
            def inner():
                nonlocal held
                return held
            return inner
    """,
        "mod_a",
        builder,
    )
    (other,), (other_graph,) = _build("from . import unrelated", "mod_b", builder)
    assert tuple(unit.scope_id for unit in units) == tuple(graph.scope_id for graph in graphs)
    root, outer, inner = units
    assert outer.kind is inner.kind is ir.ScopeKind.FUNCTION
    assert root.scope_id != other.scope_id == other_graph.scope_id
    assert root.module_qualname == "mod_a"
    assert (outer.parent_scope_id, inner.parent_scope_id) == (root.scope_id, outer.scope_id)
    assert inner.free_bindings == outer.cell_bindings
    assert inner.free_bindings[0][0] == "held"
    assert outer.param_sig is not None
    assert outer.param_sig.posonly_params == ("p",)
    assert (outer.param_sig.vararg_name, outer.param_sig.kwarg_name) == ("args", "kw")
    assert tuple(n for n, _ in outer.param_sig.default_init_vars) == ("p", "k")
    imports = _statements(root, ir.IRImportStmt)
    assert [stmt.target_var for stmt in imports] == ["os", "local"]
    assert [stmt.module_qualname for stmt in imports] == ["os.path", "part"]
    assert (imports[1].relative_level, imports[1].imported_symbol) == (1, "handler")
    assert [stmt.target_var for stmt in _statements(other, ir.IRImportStmt)] == ["unrelated"]


def test_with_enter_result_and_exception_exit_are_connected() -> None:
    """Bind the entered object and require cleanup on both protected transfer channels."""
    (scope,), (graph,) = _build("with mgr() as got:\n    body(got)")
    attrs = {stmt.attr_name: stmt.target for stmt in _statements(scope, ir.IRLoadAttr)}
    calls = _statements(scope, ir.IRCallStmt)
    entry = next(stmt for stmt in calls if stmt.func_var == attrs["__enter__"])
    assign = next(stmt for stmt in _statements(scope, ir.IRCopyVar) if stmt.target == "got")
    assert assign.source == entry.target
    body = next(stmt for stmt in calls if stmt.func_var == "body")
    (exc,) = graph.succs(cfg.BlockId(body.stmt_id), cfg.EdgeChannel.EXCEPTION)
    (catch,) = _statements(scope, ir.IRCatchExc)
    assert exc.dst == _block(catch)
    assert exc.dst != graph.uncaught_exc_exit_block
    exits = [stmt for stmt in calls if stmt.func_var == attrs["__exit__"]]
    assert len(exits) == 2
    assert all(len(stmt.pos_args) == 3 for stmt in exits)
    assert exits[-1].pos_args[1][0] == catch.target_var
    assert cfg.BlockId(exits[-1].stmt_id) in graph.reverse_postorder()


def test_loops_yields_try_and_nested_return_cleanup() -> None:
    """Retain loop, exception, suspension and return edges across nested blocks."""
    units, graphs = _build("""
        async def run(value):
            global status
            while value:
                yield value
                value = call(value)
            try:
                raise Fault() from other()
            except Fault as exc:
                handle(exc)
            except:
                skip()
            else:
                okay()
            with a(), b() as obj:
                return
        def empty():
            pass
    """)
    _, scope, empty = units
    _, graph, empty_graph = graphs
    assert empty.stmts == () and len(empty_graph.blocks) == 3
    assert [stmt.is_async for stmt in _statements(units[0], ir.IRFuncDef)] == [True, False]
    edges = [edge for block in graph.blocks for edge in graph.succs(block.block_id)]
    assert any(edge.channel is cfg.EdgeChannel.LOOP_BACK for edge in edges)
    assert any(edge.channel is cfg.EdgeChannel.YIELD_SUSPEND for edge in edges)
    assert any(edge.caught_exc_names == ("Fault",) for edge in edges)
    (ret,) = _statements(scope, ir.IRReturnStmt)
    assert graph.succs(cfg.BlockId(ret.stmt_id))[0].dst == graph.normal_exit_block
    calls = _statements(scope, ir.IRCallStmt)
    assert sum(len(stmt.pos_args) == 3 for stmt in calls) >= 5


def test_core_expressions_and_reserved_opaque_operands() -> None:
    """Represent storage and dispatch with typed statements and lexical comprehension scope."""
    (scope, cls, comp), (graph, class_graph, comp_graph) = _build("""
        class C(Base, metaclass=Meta):
            pass
        number = 1.0
        truth = False
        data = [1, 2]
        vals = (data,)
        keys = {'x'}
        mapped = {'x': b'bytes'}
        result = data[1:]
        obj.attr = data
        data[0] = obj.attr
        combined = first + second
        guessed = (temp := first)
        gathered = [handle(x) for x in data_source() if keep(x)]
        called = fn(first, *args, chosen=second, **kwargs)
    """)
    assert scope.scope_id == graph.scope_id
    assert cls.scope_id == class_graph.scope_id
    assert cls.kind is ir.ScopeKind.CLASS
    kinds = {stmt.alloc_kind for stmt in _statements(scope, ir.IRAllocObj)}
    assert kinds == {"list", "tuple", "set", "dict", "slice"}
    assert _statements(scope, ir.IRStoreAttr)
    assert _statements(scope, ir.IRStoreSubscr)
    (op,) = _statements(scope, ops.IRBinOp)
    assert op.op is ops.BinOpKind.ADD
    assert ir.stmt_read_vars(op) == ("first", "second")
    assert ir.stmt_write_vars(op) == ("combined",)
    _check_list_comprehension(scope, comp, comp_graph)
    actual = _calls(scope)["fn"]
    assert actual.pos_args == (("first", False), ("args", True))
    assert actual.kw_args == (("chosen", "second"), (None, "kwargs"))
    assert ir.stmt_read_vars(actual) == ("fn", "first", "args", "second", "kwargs")
    assert ir.stmt_write_vars(actual) == ("called",)


def _check_list_comprehension(
    module: ir.IRScopeUnit, comp: ir.IRScopeUnit, graph: cfg.ControlFlowGraph
) -> None:
    assert comp.scope_id == graph.scope_id
    assert comp.parent_scope_id == module.scope_id
    assert comp.is_comprehension
    reads = {stmt.source: stmt.target for stmt in _statements(module, ir.IRCopyVar)}
    calls = _calls(module)
    source = calls[reads["data_source"]]
    (acquire,) = _statements(module, ops.IRUnaryOp)
    assert (acquire.op, acquire.operand_var) == (ops.UnaryOpKind.ITER_INIT, source.target)
    invoke = calls["<listcomp>"]
    assert invoke.pos_args == ((acquire.target, False),)
    assert reads[invoke.target] == "gathered"
    child_reads = {stmt.source: stmt.target for stmt in _statements(comp, ir.IRCopyVar)}
    child_calls = _calls(comp)
    keep, handle = (child_calls[child_reads[name]] for name in ("keep", "handle"))
    assert keep.pos_args == handle.pos_args == (("x", False),)
    (guard,) = _statements(comp, ir.IRJumpCond)
    assert ir.stmt_read_vars(guard) == (keep.target,)
    assert _block(handle) in _normal_chain(graph, guard.true_target)
    assert _block(handle) not in _normal_chain(graph, guard.false_target)
    assert child_reads.keys().isdisjoint(reads.keys())


def test_star_import_preserves_module_membership_and_failure() -> None:
    (scope,), (graph,) = _build("from pkg import *")
    (stmt,) = _statements(scope, ir.IRImportStmt)
    assert (stmt.module_qualname, stmt.imported_symbol, stmt.relative_level) == ("pkg", "*", 0)
    assert stmt.target_var.startswith("$star_")
    assert ir.stmt_read_vars(stmt) == ()
    assert ir.stmt_write_vars(stmt) == (stmt.target_var,)
    assert stmt.span.start_line == 1
    assert _normal_chain(graph, _block(stmt))[-1] == graph.normal_exit_block
    assert _exception_targets(graph, stmt) == {(): graph.uncaught_exc_exit_block}


def test_augmented_assignment_reads_old_value_and_rebinds_target() -> None:
    (scope,), (graph,) = _build("x += y")
    capture, stmt = scope.stmts
    assert isinstance(capture, ir.IRCopyVar)
    assert isinstance(stmt, ops.IRAugAssign)
    assert capture.may_read_unbound
    assert ir.stmt_read_vars(capture) == ("x",)
    assert stmt.op is ops.BinOpKind.ADD
    assert ir.stmt_read_vars(stmt) == (capture.target, "y")
    assert ir.stmt_write_vars(stmt) == ("x",)
    assert _normal_chain(graph, _block(capture))[1:] == [_block(stmt), graph.normal_exit_block]
    exits = {(): graph.uncaught_exc_exit_block}
    assert _exception_targets(graph, capture) == _exception_targets(graph, stmt) == exits


def test_finally_routes_fallthrough_return_and_exception_through_cleanup() -> None:
    (_, scope), (_, graph) = _build("""
        def f(flag):
            try:
                if flag:
                    return result()
                ordinary()
            finally:
                cleanup()
            after()
    """)
    calls = _calls(scope)
    (catch,) = _statements(scope, ir.IRCatchExc)
    assert _exception_targets(graph, calls["ordinary"]) == {(): _block(catch)}
    cleanup = _block(calls["cleanup"])
    for start in (calls["result"], calls["ordinary"], catch):
        assert cleanup in _normal_chain(graph, _block(start))
    assert _exception_targets(graph, calls["cleanup"]) == {(): graph.uncaught_exc_exit_block}
    _check_finally_resume(scope, graph, calls)


def _check_finally_resume(
    scope: ir.IRScopeUnit, graph: cfg.ControlFlowGraph, calls: dict[str, ir.IRCallStmt]
) -> None:
    _, on_return, on_exception = _statements(scope, ir.IRJumpCond)
    assert _normal_chain(graph, _block(calls["cleanup"]))[-1] == _block(on_return)
    assert _normal_chain(graph, on_return.false_target)[-1] == _block(on_exception)
    (resumed_return,) = _statements(scope, ir.IRReturnStmt)
    (resumed_raise,) = _statements(scope, ir.IRRaiseStmt)
    (caught,) = _statements(scope, ir.IRCatchExc)
    (saved,) = _statements(scope, ir.IRCopyVar)
    assert ir.stmt_read_vars(saved) == (calls["result"].target,)
    assert ir.stmt_read_vars(resumed_return) == (saved.target,)
    assert ir.stmt_read_vars(resumed_raise) == (caught.target_var,)
    assert _block(resumed_return) in _normal_chain(graph, on_return.true_target)
    assert _block(resumed_raise) in _normal_chain(graph, on_exception.true_target)
    assert _block(calls["after"]) in _normal_chain(graph, on_exception.false_target)
    assert _normal_chain(graph, _block(resumed_return))[-1] == graph.normal_exit_block
    assert _exception_targets(graph, resumed_raise) == {(): graph.uncaught_exc_exit_block}


def test_cpython_class_cell_and_generic_scope() -> None:
    """Use CPython binding tables for class cells and 3.12's type parameter wrappers."""
    source = "class C:\n    def f(self): return __class__"
    closures = compute_lexical_closures(source, "cells.py")
    assert closures["C"].cell_vars == frozenset({"__class__"})
    assert closures["C.f"].free_vars == closures["C"].cell_vars
    if hasattr(ast, "TypeAlias"):
        generic = compute_lexical_closures("def f[T](x): return x", "generic.py")
        assert generic["f"].local_vars == frozenset({"x"})


def test_assert_message_is_evaluated_only_on_failure() -> None:
    """Preserve the failure-only message effects and AssertionError transfer."""
    (scope,), (graph,) = _build("assert check(), message()\nassert other()\ncontinue_here()")
    jumps = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond)]
    calls = {stmt.func_var: stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt)}
    message = cfg.BlockId(calls["message"].stmt_id)
    assert graph.succs(jumps[0].false_target)[0].dst == message
    assert graph.succs(jumps[0].true_target)[0].dst != message
    assert sum(isinstance(stmt, ir.IRRaiseStmt) for stmt in scope.stmts) == 2


def test_unpack_keeps_source_effects_and_targets_with_unknown_protocol() -> None:
    """Materialize each nested unpack once and expose all written destinations."""
    (scope,), _ = _build("first, (second, *rest) = source()\n[left, right] = data\n[] = empty")
    calls = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt)]
    assert sum(stmt.func_var == "source" for stmt in calls) == 1
    assert sum(stmt.func_var == "$opaque_unpack" for stmt in calls) == 4
    assigned = {stmt.target for stmt in scope.stmts if isinstance(stmt, ir.IRCopyVar)}
    assert {"first", "second", "rest", "left", "right"} <= assigned


def test_delete_preserves_receivers_and_keys_without_reading_deleted_members() -> None:
    """Expose weak name rebinding and the receiver/key pair for each mutation."""
    source = "del local, (obj.field, container[key()], owner.child.attr)"
    (scope,), (graph,) = _build(source)
    calls = _statements(scope, ir.IRCallStmt)
    effects = [stmt for stmt in calls if stmt.func_var == "$opaque_Delete"]
    assert len(effects) == 4
    assert (effects[0].target, effects[0].pos_args) == ("local", ())
    assert [stmt.target for stmt in effects[1:]] == [None, None, None]
    assert [stmt.pos_args[0][0] for stmt in effects[1:3]] == ["obj", "container"]
    key = _calls(scope)["key"]
    assert effects[2].pos_args[1][0] == key.target
    attrs = [stmt.attr_name for stmt in _statements(scope, ir.IRLoadAttr)]
    assert attrs == ["child"]
    assert not _statements(scope, ir.IRLoadSubscr)
    keys = {stmt.target: stmt.lit_val for stmt in _statements(scope, ir.IRAssignConst)}
    assert keys[effects[1].pos_args[1][0]] == "field"
    assert keys[effects[3].pos_args[1][0]] == "attr"
    assert all(
        graph.succs(cfg.BlockId(effect.stmt_id), cfg.EdgeChannel.EXCEPTION) for effect in effects
    )


def test_for_keeps_iterator_protocol_loop_guard_and_else() -> None:
    """Evaluate the iterable once and bind each candidate next value before the body."""
    source = "for item in source():\n    consume(item)\nelse:\n    finished()"
    (scope,), (graph,) = _build(source)
    calls = _calls(scope)
    assert tuple(calls) == ("source", "consume", "finished")
    acquire, advance = _statements(scope, ops.IRUnaryOp)
    assert (acquire.op, advance.op) == (ops.UnaryOpKind.ITER_INIT, ops.UnaryOpKind.ITER_NEXT)
    assert acquire.span.start_line == advance.span.start_line == 1
    assert not (acquire.is_async_iteration or advance.is_async_iteration)
    assert ir.stmt_read_vars(acquire) == (calls["source"].target,)
    assert ir.stmt_read_vars(advance) == ir.stmt_write_vars(acquire)
    (bind,) = _statements(scope, ir.IRCopyVar)
    assert ir.stmt_read_vars(bind) == ir.stmt_write_vars(advance)
    assert ir.stmt_write_vars(bind) == ("item",)
    assert calls["consume"].pos_args == (("item", False),)
    _check_for_routes(scope, graph, acquire, advance, bind, calls)


def _check_for_routes(
    scope: ir.IRScopeUnit, graph: cfg.ControlFlowGraph, acquire: ops.IRUnaryOp,
    advance: ops.IRUnaryOp, bind: ir.IRCopyVar, calls: dict[str, ir.IRCallStmt],
) -> None:
    (exhausted,) = _statements(scope, ir.IRCatchExc)
    assert exhausted.exc_type_vars == ("builtins.StopIteration",)
    assert _exception_targets(graph, advance) == {
        exhausted.exc_type_vars: _block(exhausted), (): graph.uncaught_exc_exit_block
    }
    _, head, *_ = _normal_chain(graph, _block(acquire))
    body = _normal_chain(graph, _block(advance))
    assert body[1:3] == [_block(bind), _block(calls["consume"])]
    assert _block(calls["finished"]) not in body
    assert graph.succs(body[-1]) == (cfg.CFGEdge(body[-1], head, cfg.EdgeChannel.LOOP_BACK),)
    assert _normal_chain(graph, _block(exhausted))[1] == _block(calls["finished"])


@pytest.mark.parametrize("transfer", ("break", "continue"))
def test_loop_transfers_resume_after_finally(transfer: str) -> None:
    (scope,), (graph,) = _build(f"""
        for x in xs:
            try:
                {transfer}
            finally:
                cleanup()
        else:
            exhausted()
        after()
    """)
    calls = _calls(scope)
    (marked,) = [
        stmt for stmt in _statements(scope, ir.IRAssignConst)
        if stmt.lit_val is True and stmt.target.endswith("_" + transfer)
    ]
    (dispatch,) = [stmt for stmt in _statements(scope, ir.IRJumpCond) if stmt.cond_var == marked.target]
    cleanup_path = _normal_chain(graph, _block(marked))
    assert _block(calls["cleanup"]) in cleanup_path
    assert _exception_targets(graph, calls["cleanup"]) == {(): graph.uncaught_exc_exit_block}
    resumed = _normal_chain(graph, dispatch.true_target)
    assert _block(calls["exhausted"]) not in resumed
    if transfer == "break":
        assert _block(calls["after"]) in resumed
        assert resumed[-1] == graph.normal_exit_block
    else:
        assert _block(calls["after"]) not in resumed
        acquire, _ = _statements(scope, ops.IRUnaryOp)
        head = _normal_chain(graph, _block(acquire))[1]
        assert graph.succs(resumed[-1]) == (cfg.CFGEdge(resumed[-1], head, cfg.EdgeChannel.LOOP_BACK),)


def test_async_for_awaits_advance_and_routes_only_exhaustion_to_else() -> None:
    (_, scope), (_, graph) = _build("""
        async def f():
            async for x in xs:
                consume(x)
            else:
                exhausted()
    """)
    initialize, advance = _statements(scope, ops.IRUnaryOp)
    assert (initialize.op, advance.op) == (ops.UnaryOpKind.ITER_INIT, ops.UnaryOpKind.ITER_NEXT)
    assert initialize.is_async_iteration and advance.is_async_iteration
    assert ir.stmt_read_vars(initialize) == ("xs",)
    assert ir.stmt_read_vars(advance) == ir.stmt_write_vars(initialize)
    (awaited,) = _statements(scope, ops.IRYieldFromStmt)
    assert awaited.is_await
    assert ir.stmt_read_vars(awaited) == ir.stmt_write_vars(advance)
    (bound,) = _statements(scope, ir.IRCopyVar)
    assert ir.stmt_read_vars(bound) == ir.stmt_write_vars(awaited)
    assert ir.stmt_write_vars(bound) == ("x",)
    (yield_edge,) = graph.succs(_block(awaited), cfg.EdgeChannel.YIELD_SUSPEND)
    assert yield_edge.dst == _block(bound)
    (exhausted,) = _statements(scope, ir.IRCatchExc)
    assert exhausted.exc_type_vars == ("builtins.StopAsyncIteration",)
    exits = {exhausted.exc_type_vars: _block(exhausted), (): graph.uncaught_exc_exit_block}
    assert _exception_targets(graph, advance) == _exception_targets(graph, awaited) == exits
    calls = _calls(scope)
    assert _normal_chain(graph, _block(bound))[1] == _block(calls["consume"])
    assert _normal_chain(graph, _block(exhausted))[1] == _block(calls["exhausted"])


def test_async_for_with_starred_target_remains_a_typed_residual() -> None:
    with pytest.raises(UnsupportedSyntaxFallbackError) as caught:
        _build("async def f():\n    async for item, *tail in xs: pass")
    assert (caught.value.code, caught.value.location) == ("UNSUPPORTED_SYNTAX", "sample.py:2")
    assert caught.value.detail == "AsyncFor"
