"""Guard the exceptional and resumption edges of typed IR statements."""

import ast
import asyncio
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from itertools import pairwise
from pathlib import Path
from runpy import run_path
from textwrap import dedent

import pytest

from pythonstan.frontend.entry_discovery import discover_entry_roots
from pythonstan.frontend.ir_cfg_builder import (
    IRAndCFGBuilder,
    build_three_channel_cfg,
    compute_lexical_closures,
)
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.graph.cfg_model import (
    BlockId,
    ControlFlowGraph,
    EdgeChannel,
    GuardPredKind,
    ScopeId,
    SourceSpan,
    StmtId,
    extract_ast_span,
)
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice.intern_table import (
    AtomId,
    make_anchor_slot_desc,
    make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer
from pythonstan.tcb_core.local_refine.backward_slicer import ASTDirectGraphView, BackwardSlice
from pythonstan.tcb_core.local_refine.transfer_engine import LocalAbstractInterpreter
from pythonstan.tcb_core.options import EntryPointDiscoveryMode
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

SITE = StmtId(1)
SPAN = SourceSpan("fixture.py", 1, 0)
HANDLER = StmtId(2)


@pytest.mark.parametrize("prepared", [False, True])
def test_subscript_delete_captures_receiver_before_key_and_preserves_legacy_form(
    prepared: bool,
) -> None:
    source = "try:\n    del local, (base[index()], obj.field)\nexcept LookupError:\n    pass\n"
    original = ast.parse(source)
    tree = TACLoweringPass().lower_module(original) if prepared else original
    (scope,), (cfg,) = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tree)
    effects = [
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "$opaque_Delete"
    ]
    local, subscript, attribute = effects
    assert local.target == "local" and local.subscript_delete is None
    assert attribute.pos_args[0] == ("obj", False) and attribute.subscript_delete is None
    (capture,) = [
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCopyVar) and stmt.source == "base"
    ]
    (key,) = [
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "index"
    ]
    assert key.target is not None
    assert capture.may_read_unbound and capture.stmt_id < key.stmt_id < subscript.stmt_id
    assert subscript.pos_args == (("base", False), (key.target, False))
    assert subscript.subscript_delete == ir.SubscriptDeleteOperands(capture.target, key.target)
    assert ir.stmt_read_vars(subscript) == ("$opaque_Delete", capture.target, key.target)
    assert not any(isinstance(stmt, ir.IRLoadSubscr) for stmt in scope.stmts)
    for stmt in (capture, key, *effects):
        assert any(
            edge.channel is EdgeChannel.EXCEPTION and edge.caught_exc_names == ("LookupError",)
            for edge in cfg.succs(BlockId(stmt.stmt_id))
        )


def test_subscript_delete_captures_slice_and_tuple_components_in_order() -> None:
    source = "del base[start:upper():step, last]"
    tree = TACLoweringPass().lower_module(ast.parse(source))
    (scope,), _ = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tree)
    base, start, upper, step, sliced, last, indexed, effect = scope.stmts
    assert isinstance(base, ir.IRCopyVar) and base.source == "base"
    assert isinstance(start, ir.IRCopyVar) and start.source == "start"
    assert isinstance(upper, ir.IRCallStmt) and upper.func_var == "upper"
    assert isinstance(step, ir.IRCopyVar) and step.source == "step"
    assert isinstance(sliced, ir.IRAllocObj) and sliced.alloc_kind == "slice"
    assert sliced.elem_vars == (start.target, upper.target, step.target)
    assert isinstance(last, ir.IRCopyVar) and last.source == "last"
    assert isinstance(indexed, ir.IRAllocObj) and indexed.alloc_kind == "tuple"
    assert indexed.elem_vars == (sliced.target, last.target)
    assert isinstance(effect, ir.IRCallStmt)
    assert effect.subscript_delete == ir.SubscriptDeleteOperands(base.target, indexed.target)


def test_legacy_closure_names_keep_last_definition_and_compiler_lambda_label() -> None:
    source = (
        "def same(first):\n    return lambda: first\ndef same(second):\n    return lambda: second\n"
    )
    closures = compute_lexical_closures(source, "fixture.py")
    assert tuple(closures) == ("<module>", "same", "same.<locals>.lambda")
    assert closures["same"].source_line == 3 and closures["same"].cell_vars == {"second"}
    assert closures["same.<locals>.lambda"].free_vars == {"second"}


def test_legacy_closure_projection_keeps_compiler_diagnostic_filename() -> None:
    with pytest.raises(SyntaxError) as caught:
        compute_lexical_closures("nonlocal missing", "")
    assert caught.value.filename == ""


def test_legacy_closure_projection_compiles_source_once() -> None:
    with pytest.warns((SyntaxWarning, DeprecationWarning), match="invalid escape") as captured:
        closures = compute_lexical_closures(r"value = '\q'", "fixture.py")
    assert closures["<module>"].local_vars == {"value"}
    assert len(captured) == 1


@pytest.mark.parametrize("asynchronous", [False, True])
def test_generator_creation_captures_leftmost_iterator_only(asynchronous: bool) -> None:
    prefix = "async " if asynchronous else ""
    loops = "async for" if asynchronous else "for"
    source = (
        f"{prefix}def build(fetch, later):\n"
        f"    return (item.value {loops} item in fetch() if item.enabled for _ in later())\n"
    )
    tac = TACLoweringPass().lower_module(ast.parse(source))
    (_, function), (_, cfg) = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tac)
    fetch, iterator, allocation, returned = function.stmts
    assert isinstance(fetch, ir.IRCallStmt) and fetch.func_var == "fetch"
    if asynchronous:
        assert isinstance(iterator, ir.IRCallStmt) and iterator.func_var == "$opaque_AIterInit"
        assert iterator.pos_args == ((fetch.target, False),)
    else:
        assert isinstance(iterator, ops.IRUnaryOp) and iterator.op is ops.UnaryOpKind.ITER_INIT
        assert iterator.operand_var == fetch.target
    assert isinstance(allocation, ir.IRCallStmt) and allocation.func_var == "$opaque_GeneratorExp"
    assert allocation.pos_args == ((iterator.target, False),)
    assert isinstance(returned, ir.IRReturnStmt) and returned.value_var == allocation.target
    assert {edge.channel for edge in cfg.succs(BlockId(iterator.stmt_id))} == {
        EdgeChannel.NORMAL,
        EdgeChannel.EXCEPTION,
    }


def test_generator_scope_uses_the_captured_iterator_and_real_compiler_cell() -> None:
    source = "def make(items, limit):\n    return (item for item in items if item.value > limit)\n"
    tac = TACLoweringPass().lower_module(ast.parse(source))
    (_, creator, generator), (_, _, body_cfg) = IRAndCFGBuilder().build_module(
        "fixture.py", "fixture", source, tac
    )
    acquire, allocate, returned = creator.stmts
    assert isinstance(acquire, ops.IRUnaryOp) and acquire.op is ops.UnaryOpKind.ITER_INIT
    assert isinstance(allocate, ir.IRCallStmt) and allocate.generator_body == generator.scope_id
    assert allocate.pos_args == ((acquire.target, False),)
    assert isinstance(returned, ir.IRReturnStmt) and returned.value_var == allocate.target
    assert generator.qualname == "fixture.make.<locals>.<genexpr>"
    assert generator.is_comprehension
    assert generator.parent_scope_id == creator.scope_id
    assert generator.free_bindings == creator.cell_bindings
    assert {name for name, _ in generator.free_bindings} == {"limit"}
    (iterator,) = [stmt for stmt in generator.stmts if isinstance(stmt, ops.IRUnaryOp)]
    assert iterator.op is ops.UnaryOpKind.ITER_NEXT and iterator.operand_var == ".0"
    (predicate,) = [stmt for stmt in generator.stmts if isinstance(stmt, ir.IRLoadAttr)]
    (emission,) = [stmt for stmt in generator.stmts if isinstance(stmt, ir.IRYieldStmt)]
    assert predicate.attr_name == "value" and predicate.stmt_id < emission.stmt_id
    assert any(
        edge.channel is EdgeChannel.YIELD_SUSPEND
        for edge in body_cfg.succs(BlockId(emission.stmt_id))
    )


@pytest.mark.parametrize("predicate", (False, True))
def test_simple_generator_call_remains_in_the_deferred_scope(predicate: bool) -> None:
    expression = (
        "item for item in items if callback(item, limit)"
        if predicate else "callback(item, limit) for item in items"
    )
    source = f"def make(items, callback, limit):\n    return ({expression})\n"
    tac = TACLoweringPass().lower_module(ast.parse(source))
    (_, creator, generator), (_, creation_cfg, body_cfg) = IRAndCFGBuilder().build_module(
        "fixture.py", "fixture", source, tac,
    )
    acquire, allocate, returned = creator.stmts
    assert isinstance(acquire, ops.IRUnaryOp) and acquire.op is ops.UnaryOpKind.ITER_INIT
    assert isinstance(allocate, ir.IRCallStmt) and allocate.generator_body == generator.scope_id
    assert allocate.pos_args == ((acquire.target, False),)
    assert isinstance(returned, ir.IRReturnStmt) and returned.value_var == allocate.target
    assert {edge.channel for edge in creation_cfg.succs(BlockId(acquire.stmt_id))} == {
        EdgeChannel.NORMAL, EdgeChannel.EXCEPTION,
    }
    assert generator.free_bindings == creator.cell_bindings
    assert generator.free_vars == {"callback", "limit"}
    (advance,) = [
        stmt for stmt in generator.stmts
        if isinstance(stmt, ops.IRUnaryOp) and stmt.op is ops.UnaryOpKind.ITER_NEXT
    ]
    (call,) = [stmt for stmt in generator.stmts if isinstance(stmt, ir.IRCallStmt)]
    (yielded,) = [stmt for stmt in generator.stmts if isinstance(stmt, ir.IRYieldStmt)]
    assert advance.operand_var == ".0" and advance.stmt_id < call.stmt_id < yielded.stmt_id
    assert call.func_var == "callback" and call.pos_args == (("item", False), ("limit", False))
    assert yielded.yielded_var == ("item" if predicate else call.target)
    assert [edge.dst for edge in body_cfg.succs(BlockId(call.stmt_id), EdgeChannel.EXCEPTION)] == [
        body_cfg.uncaught_exc_exit_block,
    ]
    assert body_cfg.succs(BlockId(call.stmt_id), EdgeChannel.NORMAL)
    assert body_cfg.succs(BlockId(yielded.stmt_id), EdgeChannel.YIELD_SUSPEND)


@pytest.mark.parametrize(
    "element",
    [
        "callback(*items)", "callback(other(item))", "callback(value=item)", "other.value",
        "locals()", "super()", "callback(item) > limit",
    ],
)
def test_generator_unverified_body_stays_opaque_at_creation(element: str) -> None:
    source = f"def make(items): return ({element} for item in items)"
    tac = TACLoweringPass().lower_module(ast.parse(source))
    (_, creator), _ = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tac)
    (allocation,) = [stmt for stmt in creator.stmts if isinstance(stmt, ir.IRCallStmt)]
    assert allocation.func_var == "$opaque_GeneratorExp" and allocation.generator_body is None


@pytest.mark.parametrize("predicate", (False, True))
def test_generator_callback_requires_the_original_source_call(predicate: bool) -> None:
    expression = (
        "item for item in items if callback(item)"
        if predicate else "callback(item) for item in items"
    )
    source = f"def make(items, callback):\n    return ({expression})\n"
    tac = TACLoweringPass().lower_module(ast.parse(source))
    (call,) = [node for node in ast.walk(tac) if isinstance(node, ast.Call)]
    assert isinstance(call.func, ast.Name)
    call.func.id = "replaced"
    (_, creator), _ = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tac)
    (allocation,) = [stmt for stmt in creator.stmts if isinstance(stmt, ir.IRCallStmt)]
    assert allocation.func_var == "$opaque_GeneratorExp" and allocation.generator_body is None


@pytest.mark.parametrize(
    ("stmt", "may_raise", "may_suspend"),
    (
        (ops.IRBinOp(SITE, SPAN, "out", ops.BinOpKind.FLOORDIV, "a", "b"), True, False),
        (ops.IRBinOp(SITE, SPAN, "out", ops.BinOpKind.IS, "a", "b"), False, False),
        (ops.IRBinOp(SITE, SPAN, "out", ops.BinOpKind.IS_NOT, "a", "b"), False, False),
        (ops.IRUnaryOp(SITE, SPAN, "out", ops.UnaryOpKind.TRUTH, "a"), True, False),
        (ops.IRUnaryOp(SITE, SPAN, "out", ops.UnaryOpKind.AWAIT, "a"), True, True),
        (ops.IRAugAssign(SITE, SPAN, "out", ops.BinOpKind.ADD, "a", "b"), True, False),
        (ops.IRUnpackSeq(SITE, SPAN, ("a",), "rest", ("b",), "seq"), True, False),
        (ops.IRWithEnter(SITE, SPAN, "manager", "value"), True, False),
        (ops.IRWithEnter(SITE, SPAN, "manager", "value", is_async=True), True, True),
        (ops.IRWithExit(SITE, SPAN, "manager", "error"), True, False),
        (ops.IRWithExit(SITE, SPAN, "manager", "error", is_async=True), True, True),
        (ops.IRSuperResolve(SITE, SPAN, "out", "class", "self"), True, False),
        (ops.IRYieldFromStmt(SITE, SPAN, "out", "iterable"), True, True),
        (ops.IRYieldFromStmt(SITE, SPAN, "out", "awaitable", is_await=True), True, True),
    ),
)
def test_expanded_ir_retains_only_valid_control_channels(
    stmt: ir.IRStmt, may_raise: bool, may_suspend: bool
) -> None:
    ordinary = ir.IRReturnStmt(HANDLER, SPAN, None)
    scope = ir.IRScopeUnit(
        ScopeId(1),
        None,
        ir.ScopeKind.FUNCTION,
        "fixture.f",
        "fixture",
        SPAN.file_path,
        None,
        (stmt, ordinary),
        frozenset(ir.stmt_write_vars(stmt)),
        frozenset(),
        (),
        (),
    )
    graph = build_three_channel_cfg(scope, {SITE: ((BlockId(HANDLER), ("ValueError",)),)})
    edges = graph.succs(BlockId(SITE))
    normal = [edge for edge in edges if edge.channel is EdgeChannel.NORMAL]
    raised = [edge for edge in edges if edge.channel is EdgeChannel.EXCEPTION]
    suspended = [edge for edge in edges if edge.channel is EdgeChannel.YIELD_SUSPEND]
    assert [edge.dst for edge in normal] == [BlockId(HANDLER)]
    assert [edge.dst for edge in suspended] == ([BlockId(HANDLER)] if may_suspend else [])
    assert [edge.dst for edge in raised] == (
        [BlockId(HANDLER), graph.uncaught_exc_exit_block] if may_raise else []
    )
    assert [edge.caught_exc_names for edge in raised] == (
        [("ValueError",), ()] if may_raise else []
    )


@pytest.mark.parametrize(("asynchronous", "typed"), [(False, False), (False, True), (True, True)])
@pytest.mark.parametrize(
    ("action", "result", "tail"),
    [
        ("break", "after", ["post-loop", "exit outer"]),
        ("continue", "after", ["loop else", "post-loop", "exit outer"]),
        ("return value", "inner", ["exit outer"]),
    ],
)
def test_loop_transfer_unwinds_only_exited_contexts(
    asynchronous: bool, typed: bool, action: str, result: str, tail: list[str]
) -> None:
    prefix = "async " if asynchronous else ""
    body = (
        f"{prefix}def fixture():\n"
        f"    {prefix}with outer:\n"
        "        for item in (1,):\n"
        f"            {prefix}with inner as value:\n"
        f"                {action}\n"
        "        else:\n"
        "            note('loop else')\n"
        "        note('post-loop')\n"
        "    return 'after'\n"
    )
    trace: list[str] = []

    @contextmanager
    def manager(name: str) -> Iterator[str]:
        trace.append(f"enter {name}")
        try:
            yield name
        finally:
            trace.append(f"exit {name}")

    @asynccontextmanager
    async def async_manager(name: str) -> AsyncIterator[str]:
        with manager(name) as entered:
            await asyncio.sleep(0)
            yield entered
            await asyncio.sleep(0)

    context = async_manager if asynchronous else manager
    native = {"outer": context("outer"), "inner": context("inner"), "note": trace.append}
    exec(body, native)
    observed = native["fixture"]()
    assert (asyncio.run(observed) if asynchronous else observed) == result
    assert trace == ["enter outer", "enter inner", "exit inner", *tail]

    tree = TACLoweringPass().lower_module(ast.parse(body))
    (_, scope), (_, graph) = IRAndCFGBuilder(typed_context_protocol=typed).build_module(
        "fixture.py", "fixture", body, tree
    )
    site = next(n for n, line in enumerate(body.splitlines(), 1) if line.strip() == action)
    transfer = [stmt for stmt in scope.stmts if stmt.span.start_line == site]
    if typed:
        outer, inner = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRWithEnter))
        assert outer.as_target is None and inner.as_target is not None
        cleanup = [stmt for stmt in transfer if isinstance(stmt, ops.IRWithExit)]
        assert all(stmt.is_async is asynchronous and stmt.exc_var is None for stmt in cleanup)
        for stmt in (*cleanup, outer, inner):
            edges = graph.succs(BlockId(stmt.stmt_id))
            assert any(edge.channel is EdgeChannel.EXCEPTION for edge in edges)
            assert any(edge.channel is EdgeChannel.YIELD_SUSPEND for edge in edges) is asynchronous
        outer_name, inner_name = outer.ctx_var, inner.ctx_var
        names = [stmt.ctx_var for stmt in cleanup]
    else:
        outer_name, inner_name = (
            stmt.target
            for stmt in scope.stmts
            if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name == "__exit__"
        )
        names = [
            stmt.func_var
            for stmt in transfer
            if isinstance(stmt, ir.IRCallStmt) and len(stmt.pos_args) == 3
        ]
    assert names == ([inner_name, outer_name] if action == "return value" else [inner_name])
    if action == "return value":
        assert isinstance(transfer[-1], ir.IRReturnStmt)
    else:
        assert isinstance(transfer[-1], ir.IRGoto)
        (edge,) = graph.succs(BlockId(transfer[-1].stmt_id))
        channel = EdgeChannel.LOOP_BACK if action == "continue" else EdgeChannel.NORMAL
        assert edge.channel is channel


def test_public_source_builds_scalar_ir_and_star_import(tmp_path: Path) -> None:
    (tmp_path / "provider.py").write_text("__all__ = ['known']\nknown = 3\n", encoding="utf-8")
    (tmp_path / "sample.py").write_text(
        "from provider import *\ndef calculate():\n    return 12 // -3\n", encoding="utf-8"
    )
    session = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert session.syntax_residuals == ()
    symbols = session.sym_index
    scopes = {
        symbols.get_scope_unit(sid).qualname: symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
    }
    imported = next(stmt for stmt in scopes["sample"].stmts if isinstance(stmt, ir.IRImportStmt))
    assert imported.module_qualname == "provider" and imported.imported_symbol == "*"
    assert imported.target_var.startswith("$star_")
    function = scopes["sample.calculate"]
    unary = next(stmt for stmt in function.stmts if isinstance(stmt, ops.IRUnaryOp))
    binary = next(stmt for stmt in function.stmts if isinstance(stmt, ops.IRBinOp))
    assert unary.op is ops.UnaryOpKind.USUB
    assert binary.op is ops.BinOpKind.FLOORDIV and binary.right_var == unary.target

    intern = session.intern
    norm = ConstantQuotientNormalizer(intern)
    sid = function.scope_id
    query = BackwardSlice(binary.stmt_id, sid, (sid,), (sid,), False, (), len(function.stmts))
    slot = intern.intern_slot(make_var_slot_desc(sid, binary.target))
    view = ASTDirectGraphView(symbols, intern)
    result = LocalAbstractInterpreter().interpret_slice(query, slot, symbols, view, intern, norm)
    assert result.target_slot_val.is_closed_exact()
    assert {intern.get_atom(AtomId(a)).const_val for a in result.target_slot_val.v_exact} == {-4}


@pytest.mark.parametrize(
    ("handler", "residual"),
    [("except* ValueError:", "TryStar"), ("except select_type(*errors):", "Call")],
)
def test_unmodeled_exception_selection_preserves_cleanup(
    tmp_path: Path, handler: str, residual: str
) -> None:
    source = dedent(f"""
        def fixture(error):
            try:
                raise error
            {handler}
                observed('handler')
            finally:
                observed('cleanup')
    """)
    (tmp_path / "fixture.py").write_text(source, encoding="utf-8")
    session = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert [item.node_type for item in session.syntax_residuals] == [residual]
    index = session.sym_index
    (scope,) = (
        unit
        for sid in index.scope_ids_in_project()
        if (unit := index.get_scope_unit(sid)).qualname == "fixture.fixture"
    )
    graph = index.get_cfg(scope.scope_id)
    by_id = {BlockId(stmt.stmt_id): stmt for stmt in scope.stmts}
    (opaque,) = (
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var.startswith("$opaque_SyntaxResidual_")
    )
    raised = graph.succs(BlockId(opaque.stmt_id), EdgeChannel.EXCEPTION)
    assert any(
        isinstance(catch := by_id[edge.dst], ir.IRCatchExc)
        and (catch.target_var or "").startswith("$exc_latch_")
        for edge in raised
    )
    (cleanup,) = (
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRAssignConst) and stmt.lit_val == "cleanup"
    )
    assert graph.succs(BlockId(cleanup.stmt_id), EdgeChannel.NORMAL)


def test_native_generator_close_reaches_the_protected_yield_finalizer() -> None:
    source = dedent("""
        def generate(note):
            try:
                yield 'value'
            finally:
                note('cleanup')
    """)
    events: list[str] = []
    env: dict[str, object] = {}
    exec(source, env)
    generate = env["generate"]
    assert callable(generate)
    generator = generate(events.append)
    assert next(generator) == "value" and events == []
    generator.close()
    assert events == ["cleanup"]

    tree = TACLoweringPass().lower_module(ast.parse(source))
    units, graphs = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tree)
    (scope,) = (unit for unit in units if unit.qualname == "fixture.generate")
    (graph,) = (g for g in graphs if g.scope_id == scope.scope_id)
    (pause,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRYieldStmt))
    (caught,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCatchExc))
    routes = graph.succs(BlockId(pause.stmt_id))
    assert {edge.channel for edge in routes} == {EdgeChannel.YIELD_SUSPEND, EdgeChannel.EXCEPTION}
    assert any(edge.dst == BlockId(caught.stmt_id) and not edge.caught_exc_names for edge in routes)


def test_finally_cannot_use_an_implicitly_cleared_exception_alias(tmp_path: Path) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        dedent("""
            def run():
                try:
                    try:
                        ignored = 1 // 0
                    except ZeroDivisionError as caught:
                        caught = 'stale'
                except:
                    caught = 'stale'
                finally:
                    return caught
        """),
        encoding="utf-8",
    )
    native = run_path(str(path))["run"]
    with pytest.raises(UnboundLocalError):
        native()

    session = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_smt=False
    )
    assert session.syntax_residuals == ()
    index, graph, intern = session.sym_index, session.pt_solver, session.intern
    (scope,) = (
        unit
        for sid in index.scope_ids_in_project()
        if (unit := index.get_scope_unit(sid)).qualname == "fixture.run"
    )
    (ret,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRReturnStmt))
    sid = scope.scope_id
    cut = BackwardSlice(ret.stmt_id, sid, (sid,), (sid,), False, (), len(scope.stmts))
    slot = intern.intern_slot(make_anchor_slot_desc(ret.stmt_id))
    result = LocalAbstractInterpreter().interpret_slice(
        cut, slot, index, graph, intern, session.norm
    )
    assert result.target_slot_val.omega_open


@pytest.mark.parametrize("in_finalizer", [False, True])
def test_bare_raise_without_a_lexical_exception_uses_open_caller_state(
    tmp_path: Path,
    in_finalizer: bool,
) -> None:
    path = tmp_path / "fixture.py"
    source = dedent("""
            def run():
                try:
                    ignored = 1 // 0
                except:
                    pass
        """)
    tail = (
        "    try:\n        pass\n    finally:\n        raise\n" if in_finalizer else "    raise\n"
    )
    path.write_text(source + tail, encoding="utf-8")
    native = run_path(str(path))["run"]
    with pytest.raises(RuntimeError, match="No active exception"):
        native()
    caller_error = OSError("external active exception")
    with pytest.raises(OSError) as from_caller:
        try:
            raise caller_error
        except OSError:
            native()
    assert from_caller.value is caller_error

    session = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_smt=False
    )
    assert session.syntax_residuals == ()
    index, view, intern = session.sym_index, session.pt_solver, session.intern
    (scope,) = (
        unit
        for sid in index.scope_ids_in_project()
        if (unit := index.get_scope_unit(sid)).qualname == "fixture.run"
    )
    (raise_site,) = (
        stmt.stmt_id
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRRaiseStmt) and stmt.exc_var == "$runtime_active_exception"
    )
    sid = scope.scope_id
    cut = BackwardSlice(raise_site, sid, (sid,), (sid,), False, (), len(scope.stmts))
    slot = intern.intern_slot(make_anchor_slot_desc(raise_site))
    result = LocalAbstractInterpreter().interpret_slice(
        cut, slot, index, view, intern, session.norm
    )
    raised = [
        branch.return_val for branch in result.branch_summaries if branch.exit_channel == "Exc"
    ]
    assert raised and all(value.omega_open and value.v_exact.is_empty() for value in raised)


def test_augmented_subscript_captures_location_and_old_value_before_rhs(tmp_path: Path) -> None:
    source = """\
events = []
class Receiver:
    def __getitem__(self, key):
        events.append('load')
        return 4
    def __setitem__(self, key, value):
        events.append(('store', key, value))
def receiver():
    events.append('receiver')
    return Receiver()
def index():
    events.append('index')
    return 1
def right():
    events.append('right')
    return 3
def update():
    receiver()[index()] += right()
update()
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["events"] == ["receiver", "index", "load", "right", ("store", 1, 7)]
    session = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert not session.syntax_residuals
    index = session.sym_index
    scopes = map(index.get_scope_unit, index.scope_ids_in_project())
    function = next(scope for scope in scopes if scope.qualname == "fixture.update")
    recv, key, load, rhs, update, store = function.stmts
    assert isinstance(recv, ir.IRCallStmt) and recv.func_var == "receiver"
    assert isinstance(key, ir.IRCallStmt) and key.func_var == "index"
    assert isinstance(rhs, ir.IRCallStmt) and rhs.func_var == "right"
    assert isinstance(load, ir.IRLoadSubscr) and isinstance(store, ir.IRStoreSubscr)
    assert isinstance(update, ops.IRAugAssign) and update.op is ops.BinOpKind.ADD
    assert (load.base_var, load.index_var) == (recv.target, key.target)
    assert (store.base_var, store.index_var) == (recv.target, key.target)
    assert (update.base_var, update.rhs_var) == (load.target, rhs.target)
    assert store.value_var == update.target


@pytest.mark.parametrize(("key_source", "last_key"), [("index()", "key"), (":, index()", "key[1]")])
def test_augmented_subscript_read_captures_receiver_before_index_callback(
    tmp_path: Path, key_source: str, last_key: str
) -> None:
    source = f"""\
events = []
class Receiver:
    def __init__(self, name):
        self.name = name
    def __getitem__(self, key):
        events.append(('load', self.name, {last_key}))
        return 2
holder = Receiver('old')
def index():
    global holder
    events.append('index')
    holder = Receiver('new')
    return 3
def run():
    target = 8
    target += holder[{key_source}]
    return target
observed = run()
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    native = run_path(str(path))
    assert native["observed"] == 10
    assert native["events"] == ["index", ("load", "old", 3)]
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert output.syntax_residuals == ()
    scopes = map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    scope = next(unit for unit in scopes if unit.qualname == "fixture.run")
    capture = next(
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCopyVar) and stmt.source == "holder"
    )
    callback = next(
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "index"
    )
    access = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadSubscr))
    assert capture.may_read_unbound and capture.stmt_id < callback.stmt_id < access.stmt_id
    assert access.base_var == capture.target


@pytest.mark.parametrize("access", ["absent[index()]", "holder[absent:index(), index()]"])
def test_augmented_subscript_read_lookup_can_fail_before_index_callback(
    tmp_path: Path, access: str
) -> None:
    source = f"""\
events = []
holder = []
def index():
    events.append('index')
    return 0
def run():
    value = 1
    try:
        value += {access}
    except NameError:
        events.append('lookup')
run()
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["events"] == ["lookup"]

    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert output.syntax_residuals == ()
    index = output.sym_index
    scope = next(
        unit
        for unit in map(index.get_scope_unit, index.scope_ids_in_project())
        if unit.qualname == "fixture.run"
    )
    (receiver,) = [
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCopyVar) and stmt.source == "absent"
    ]
    callbacks = [
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "index"
    ]
    assert receiver.may_read_unbound and callbacks
    assert all(receiver.stmt_id < callback.stmt_id for callback in callbacks)
    graph = index.get_cfg(scope.scope_id)
    assert any(
        edge.caught_exc_names == ("NameError",)
        for edge in graph.succs(BlockId(receiver.stmt_id), EdgeChannel.EXCEPTION)
    )


def test_augmented_name_snapshots_before_walrus_rebind() -> None:
    source = "value = 2\nvalue *= (value := 8)\n"
    tree = ast.parse(source)
    scopes, _ = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tree)
    namespace: dict[str, object] = {}
    exec(compile(source, "fixture.py", "exec"), namespace)
    assert namespace["value"] == 16
    _, old, assign, rhs, update = scopes[0].stmts
    assert isinstance(old, ir.IRCopyVar) and old.source == "value"
    assert isinstance(assign, ir.IRAssignConst) and assign.target == "value"
    assert isinstance(rhs, ir.IRCopyVar) and rhs.source == "value"
    assert isinstance(update, ops.IRAugAssign) and update.op is ops.BinOpKind.MUL
    assert (update.target, update.base_var, update.rhs_var) == ("value", old.target, rhs.target)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("    head, *middle, tail = (11, 17, 23, 29)\n    return tail\n", 29),
        (
            "    tail = 'preserved'\n"
            "    try:\n"
            "        head, *middle, tail = (11,)\n"
            "    except ValueError:\n"
            "        return tail\n"
            "    return tail\n",
            "preserved",
        ),
    ],
)
def test_literal_unpack_resolves_normal_and_arity_error_paths(
    tmp_path: Path, body: str, expected: int | str
) -> None:
    sample = tmp_path / "fixture.py"
    sample.write_text("def fixture():\n" + body + "observed = fixture()\n", encoding="utf-8")
    assert run_path(str(sample))["observed"] == expected

    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert not output.syntax_residuals
    index = output.sym_index
    scopes = map(index.get_scope_unit, index.scope_ids_in_project())
    function = next(scope for scope in scopes if scope.qualname == "fixture.fixture")
    (unpack,) = (stmt for stmt in function.stmts if isinstance(stmt, ops.IRUnpackSeq))
    assert len(unpack.before_targets) == len(unpack.after_targets) == 1
    assert unpack.star_target is not None
    returned = next(stmt for stmt in function.stmts if isinstance(stmt, ir.IRReturnStmt))
    scope_id = function.scope_id
    query = BackwardSlice(
        returned.stmt_id, scope_id, (scope_id,), (scope_id,), False, (), len(function.stmts)
    )
    slot = output.intern.intern_slot(make_var_slot_desc(scope_id, "tail"))
    graph = ASTDirectGraphView(index, output.intern)
    result = LocalAbstractInterpreter().interpret_slice(
        query, slot, index, graph, output.intern, output.norm
    )
    assert result.target_slot_val.is_closed_exact()
    assert {
        output.intern.get_atom(AtomId(atom)).const_val for atom in result.target_slot_val.v_exact
    } == {expected}


def test_unpack_with_uncertain_tuple_operands_keeps_the_open_path() -> None:
    source = "first, *middle, last = (earlier, update_global())\n"
    tree = TACLoweringPass("fixture.py").lower_module(ast.parse(source))
    (scope,), _ = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tree)
    assert not any(isinstance(stmt, ops.IRUnpackSeq) for stmt in scope.stmts)
    assert any(
        isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "$opaque_unpack"
        for stmt in scope.stmts
    )


def test_unpack_with_rebinding_subscript_target_retains_the_existing_boundary() -> None:
    source = dedent("""
        first = {0: 1}
        second = {0: 2}
        alias = first
        first[((first := second), 0)[1]], tail = (11, 17)
        observed = alias[0]
    """)
    namespace: dict[str, object] = {}
    exec(compile(source, "fixture.py", "exec"), namespace)
    assert namespace["observed"] == 11
    tree = TACLoweringPass("fixture.py").lower_module(ast.parse(source))
    (scope,), _ = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tree)
    assert not any(isinstance(stmt, ops.IRUnpackSeq) for stmt in scope.stmts)
    assert any(
        isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "$opaque_unpack"
        for stmt in scope.stmts
    )


@pytest.mark.parametrize(
    ("body", "captured_name"),
    [
        (
            "    first = {0: 1}\n"
            "    second = {0: 2}\n"
            "    alias = first\n"
            "    first[((first := second), 0)[1]] = 11\n"
            "    observed = alias[0]\n",
            "first",
        ),
        (
            "    mapping = {0: 1}\n"
            "    rhs = 11\n"
            "    mapping[(rhs := 23)] = rhs\n"
            "    observed = mapping[23]\n",
            "rhs",
        ),
        (
            "    mapping = {0: 1}\n"
            "    rhs = 11\n"
            "    mapping[(rhs := 23)] = later = rhs\n"
            "    observed = later\n",
            "rhs",
        ),
    ],
)
def test_ordinary_assignment_captures_values_before_target_rebinds(
    tmp_path: Path, body: str, captured_name: str
) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "def fixture():\n" + body + "    return observed\nnative = fixture()\n",
        encoding="utf-8",
    )
    assert run_path(str(path))["native"] == 11
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    index = output.sym_index
    scopes = map(index.get_scope_unit, index.scope_ids_in_project())
    scope = next(unit for unit in scopes if unit.qualname == "fixture.fixture")
    capture = next(
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCopyVar) and stmt.source == captured_name and stmt.may_read_unbound
    )
    store = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRStoreSubscr))
    assert capture.stmt_id < store.stmt_id
    assert capture.target in (store.base_var, store.value_var)
    returned = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRReturnStmt))
    sid = scope.scope_id
    query = BackwardSlice(returned.stmt_id, sid, (sid,), (sid,), False, (), len(scope.stmts))
    slot = output.intern.intern_slot(make_var_slot_desc(sid, "observed"))
    value = (
        LocalAbstractInterpreter()
        .interpret_slice(
            query, slot, index, ASTDirectGraphView(index, output.intern), output.intern, output.norm
        )
        .target_slot_val
    )
    assert value.is_closed_exact()
    assert {output.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact} == {11}


@pytest.mark.parametrize(
    ("assignment", "missing"),
    [("missing[(stamp := 23)] = 11", "missing"), ("mapping[(stamp := 23)] = rhs", "rhs")],
)
def test_ordinary_assignment_can_raise_before_later_index_side_effect(
    tmp_path: Path, assignment: str, missing: str
) -> None:
    source = dedent(f"""
        def fixture():
            stamp = 17
            mapping = {{}}
            try:
                {assignment}
            except UnboundLocalError:
                return stamp
            missing = {{}}
            rhs = 0
            return -1
        native = fixture()
    """)
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["native"] == 17
    tree = TACLoweringPass(str(path)).lower_module(ast.parse(source))
    scopes, cfgs = IRAndCFGBuilder().build_module(str(path), "fixture", source, tree)
    scope, graph = next(
        (scope, graph)
        for scope, graph in zip(scopes, cfgs, strict=True)
        if scope.qualname == "fixture.fixture"
    )
    capture = next(
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCopyVar) and stmt.source == missing and stmt.may_read_unbound
    )
    index_update = next(
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRAssignConst) and stmt.target == "stamp" and stmt.lit_val == 23
    )
    handler = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCatchExc))
    assert capture.stmt_id < index_update.stmt_id
    exits = graph.succs(BlockId(capture.stmt_id), EdgeChannel.EXCEPTION)
    assert BlockId(handler.stmt_id) in {edge.dst for edge in exits}


@pytest.mark.parametrize(
    ("sequence", "failure", "written", "events"),
    [
        ("tuple", False, 2, ["first", "second", "setter", "target", ("key", 2)]),
        ("list", False, 2, ["first", "second", "setter", "target", ("key", 2)]),
        ("tuple", True, 0, ["first", "second", "setter"]),
    ],
)
def test_flat_mixed_literal_assignment_preserves_native_effect_order(
    tmp_path: Path,
    sequence: str,
    failure: bool,
    written: int,
    events: list[object],
) -> None:
    left, right = ("[", "]") if sequence == "list" else ("(", ")")
    source = f"""\
events = []
original = []
prior = original
destination = {{}}
new = {{}}
def first():
    events.append("first")
    return 1
def second():
    events.append("second")
    return 2
def target():
    events.append("target")
    return destination
class Receiver:
    def __setattr__(self, name, value):
        global original, destination
        events.append("setter")
        original = 99
        destination = new
        if {failure!r}:
            raise ValueError("setter")
def update(receiver):
    keep = 0
    def key():
        events.append(("key", keep))
        return keep
    try:
        receiver.field, keep, target()[key()] = {left}first(), second(), original{right}
    except ValueError:
        return keep
    return keep
observed = update(Receiver())
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    native = run_path(str(path))
    assert native["observed"] == written and native["events"] == events
    if not failure:
        assert native["new"][2] is native["prior"]
    else:
        assert not native["new"]
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert not output.syntax_residuals
    symbols = output.sym_index
    (scope,) = [
        item
        for item in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        if item.qualname == "fixture.update"
    ]
    (store,) = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRStoreAttr)]
    at_site = [stmt for stmt in scope.stmts if stmt.span.start_line == store.span.start_line]
    first, second, capture, attr, write, destination, key, subscript = at_site
    assert isinstance(first, ir.IRCallStmt) and first.func_var == "first"
    assert isinstance(second, ir.IRCallStmt) and second.func_var == "second"
    assert isinstance(capture, ir.IRCopyVar) and capture.source == "original"
    assert capture.may_read_unbound
    assert attr is store and store.value_var == first.target
    assert isinstance(write, ir.IRCopyVar) and (write.target, write.source) == (
        "keep",
        second.target,
    )
    assert isinstance(destination, ir.IRCallStmt) and destination.func_var == "target"
    assert isinstance(key, ir.IRCallStmt) and key.func_var == "key"
    assert isinstance(subscript, ir.IRStoreSubscr) and subscript.value_var == capture.target
    assert (subscript.base_var, subscript.index_var) == (destination.target, key.target)
    graph = symbols.get_cfg(scope.scope_id)
    (handler,) = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCatchExc)]
    failing_ops = (first, second, capture, attr, destination, key, subscript)
    for stmt in failing_ops:
        exceptional = graph.succs(BlockId(stmt.stmt_id), EdgeChannel.EXCEPTION)
        assert any(edge.dst == handler.stmt_id for edge in exceptional)
    normal = graph.succs(BlockId(attr.stmt_id), EdgeChannel.NORMAL)
    assert [edge.dst for edge in normal] == [write.stmt_id]
    assert all(
        edge.dst != write.stmt_id
        for edge in graph.succs(BlockId(attr.stmt_id), EdgeChannel.EXCEPTION)
    )


def test_mixed_literal_unpack_declines_a_delayed_rhs_name(tmp_path: Path) -> None:
    source = """\
original = 10
def rebind():
    global original
    original = 99
    return 12
class Box:
    pass
def update(box):
    box.field, marker = (original, rebind())
    return marker
box = Box()
observed = update(box)
stored = box.field
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    native = run_path(str(path))
    assert (native["stored"], native["observed"], native["original"]) == (10, 12, 99)
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    index = output.sym_index
    (scope,) = [
        item
        for item in map(index.get_scope_unit, index.scope_ids_in_project())
        if item.qualname == "fixture.update"
    ]
    calls = [stmt.func_var for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt)]
    assert calls == ["rebind", "$opaque_unpack"]


@pytest.mark.parametrize("assignment", ["obj.field, local = (1,)", "obj.field, *local = (1, 2)"])
def test_mixed_literal_unpack_preserves_existing_mismatch_or_star_fallback(
    assignment: str,
) -> None:
    tree = ast.parse(assignment)
    lowered = TACLoweringPass().lower_module(tree)
    (scope,), _ = IRAndCFGBuilder().build_module("fixture.py", "fixture", assignment, lowered)
    assert any(
        isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "$opaque_unpack"
        for stmt in scope.stmts
    )


@pytest.mark.parametrize(
    ("failure", "result", "events"),
    [
        ("none", (0, 2), ["factory", "iterator", "inner", "advance", "advance", "outer"]),
        ("acquire", "raised", ["factory", "iterator"]),
        ("advance", "raised", ["factory", "iterator", "inner", "advance"]),
    ],
)
def test_augmented_deferred_argument_captures_before_iterator_acquisition(
    tmp_path: Path,
    failure: str,
    result: tuple[int, ...] | str,
    events: list[str],
) -> None:
    source = f"""\
events = []
class Items:
    def __init__(self):
        self.available = True
    def __iter__(self):
        events.append("iterator")
        if {failure!r} == "acquire":
            raise ValueError("acquisition")
        return self
    def __next__(self):
        events.append("advance")
        if {failure!r} == "advance":
            raise ValueError("body advanced")
        if not self.available:
            raise StopIteration
        self.available = False
        return 9
def replacement(value):
    raise AssertionError("callable was captured too late")
def acquire(value):
    global outer, inner
    events.append("factory")
    outer = replacement
    inner = replacement
    return Items()
def outer(value):
    events.append("outer")
    return value
def inner(value):
    events.append("inner")
    return tuple(value)
def missing_target(p):
    try:
        value += outer(inner(p for item in acquire(p)))
    except UnboundLocalError:
        return "unbound"
def update(value, p):
    try:
        value += outer(inner(p for item in acquire(p)))
    except ValueError:
        return "raised"
    return value
def ordinary(p):
    result = outer(inner(p for item in acquire(p)))
    return result
before = missing_target(2)
observed = update((0,), 2)
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    native = run_path(str(path))
    assert native["before"] == "unbound"
    assert native["observed"] == result and native["events"] == events
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert not output.syntax_residuals
    symbols = output.sym_index
    scopes = {
        unit.qualname: unit for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
    }
    ordinary = scopes["fixture.ordinary"]
    assert [stmt.func_var for stmt in ordinary.stmts if isinstance(stmt, ir.IRCallStmt)] == [
        "acquire",
        "$opaque_GeneratorExp",
        "inner",
        "outer",
    ]
    for function, error in (("missing_target", "UnboundLocalError"), ("update", "ValueError")):
        scope = scopes[f"fixture.{function}"]
        (update,) = [stmt for stmt in scope.stmts if isinstance(stmt, ops.IRAugAssign)]
        lowering = [stmt for stmt in scope.stmts if stmt.span.start_line == update.span.start_line]
        old, first, second, callee, argument, factory, acquire, creation, inner, outer, inplace = (
            lowering
        )
        assert isinstance(old, ir.IRCopyVar) and old.source == "value"
        assert isinstance(first, ir.IRCopyVar) and first.source == "outer"
        assert isinstance(second, ir.IRCopyVar) and second.source == "inner"
        assert all(stmt.may_read_unbound for stmt in (old, first, second))
        assert isinstance(callee, ir.IRCopyVar) and callee.source == "acquire"
        assert isinstance(argument, ir.IRCopyVar) and argument.source == "p"
        assert callee.may_read_unbound and argument.may_read_unbound
        assert isinstance(factory, ir.IRCallStmt) and factory.func_var == callee.target
        assert factory.pos_args == ((argument.target, False),)
        assert isinstance(acquire, ops.IRUnaryOp) and acquire.op is ops.UnaryOpKind.ITER_INIT
        assert acquire.operand_var == factory.target
        assert isinstance(creation, ir.IRCallStmt) and creation.generator_body is not None
        assert creation.pos_args == ((acquire.target, False),)
        assert isinstance(inner, ir.IRCallStmt) and inner.func_var == second.target
        assert isinstance(outer, ir.IRCallStmt) and outer.func_var == first.target
        assert inner.pos_args == ((creation.target, False),)
        assert outer.pos_args == ((inner.target, False),)
        assert inplace is update and (update.base_var, update.rhs_var) == (old.target, outer.target)
        body = symbols.get_scope_unit(creation.generator_body)
        assert body.parent_scope_id == scope.scope_id and body.is_comprehension
        assert body.param_sig is not None and body.param_sig.posonly_params == (".0",)
        assert body.free_vars == {"p"}
        (advance,) = [stmt for stmt in body.stmts if isinstance(stmt, ops.IRUnaryOp)]
        (yielded,) = [stmt for stmt in body.stmts if isinstance(stmt, ir.IRYieldStmt)]
        assert advance.op is ops.UnaryOpKind.ITER_NEXT and advance.operand_var == ".0"
        assert yielded.yielded_var == "p"
        graph = symbols.get_cfg(scope.scope_id)
        (handler,) = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCatchExc)]
        for stmt in lowering:
            edges = graph.succs(BlockId(stmt.stmt_id), EdgeChannel.EXCEPTION)
            assert any(
                edge.dst == handler.stmt_id and edge.caught_exc_names == (error,) for edge in edges
            )
        for stmt, following in pairwise(lowering):
            assert [
                edge.dst for edge in graph.succs(BlockId(stmt.stmt_id), EdgeChannel.NORMAL)
            ] == [following.stmt_id]


@pytest.mark.parametrize(
    "value",
    [
        "box(item for item in get(*callback()))",
        "box(callback(item + 1) for item in items)",
        "box(item for item in items if item)",
        "box(item for item in items[(1 if flag else 2):])",
        "box(*(item for item in items))",
        "box(key=(item for item in items))",
        "box((item for item in items), flag)",
    ],
)
def test_unsupported_deferred_augmented_plan_emits_only_the_original_residual(
    tmp_path: Path, value: str
) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        f"def update(target):\n    target += {value}\n    return target\n", encoding="utf-8"
    )
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    (residual,) = output.syntax_residuals
    assert residual.node_type == "AugAssign" and residual.scope_qualname == "fixture.update"
    index = output.sym_index
    scopes = tuple(map(index.get_scope_unit, index.scope_ids_in_project()))
    assert {scope.qualname for scope in scopes} == {"fixture", "fixture.update"}
    (function,) = [scope for scope in scopes if scope.qualname == "fixture.update"]
    opaque, returned = function.stmts
    assert (
        isinstance(opaque, ir.IRCallStmt) and opaque.func_var == "$opaque_SyntaxResidual_AugAssign"
    )
    assert isinstance(returned, ir.IRReturnStmt) and returned.value_var == "target"


def test_augmented_conditional_load_can_raise_before_rhs(tmp_path: Path) -> None:
    source = """\
calls = []
def right():
    calls.append('evaluated RHS')
    return 3
def update(condition):
    try:
        target += right() if condition else 9
    except UnboundLocalError:
        return 'unbound'
    return target
observed = update(True)
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    native = run_path(str(path))
    assert native["observed"] == "unbound" and native["calls"] == []
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    assert output.syntax_residuals == ()
    index = output.sym_index
    scope = next(
        unit
        for unit in map(index.get_scope_unit, index.scope_ids_in_project())
        if unit.qualname == "fixture.update"
    )
    (load,) = (
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCopyVar) and stmt.may_read_unbound
    )
    (condition,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond))
    (handler,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCatchExc))
    assert load.source == "target" and load.stmt_id < condition.stmt_id
    graph = index.get_cfg(scope.scope_id)
    edges = graph.succs(BlockId(load.stmt_id), EdgeChannel.EXCEPTION)
    assert (BlockId(handler.stmt_id), ("UnboundLocalError",)) in {
        (edge.dst, edge.caught_exc_names) for edge in edges
    }


@pytest.mark.parametrize("global_target", [False, True])
def test_captured_callee_read_raises_before_lazy_argument_and_preserves_handler_binding(
    tmp_path: Path, global_target: bool
) -> None:
    declaration = "global target" if global_target else "if bind: target = fallback"
    expected = "NameError" if global_target else "UnboundLocalError"
    source = dedent(f"""
        calls = []
        def argument():
            calls.append("argument")
            return 11
        def fallback(value):
            return value + 1
        def invoke(bind):
            {declaration}
            try:
                return target(argument() if True else 3)
            except {expected}:
                target = fallback
                return target(4)
        observed = invoke(False)
    """)
    path = tmp_path / "fixture.py"
    path.write_text(source)
    native = run_path(str(path))
    assert native["observed"] == 5 and native["calls"] == []
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    scope = next(
        unit
        for sid in output.sym_index.scope_ids_in_project()
        if (unit := output.sym_index.get_scope_unit(sid)).qualname == "fixture.invoke"
    )
    assert ("target" in scope.local_vars) is not global_target
    assert ("target" in scope.global_vars) is global_target
    capture = next(
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCopyVar) and stmt.source == "target"
    )
    argument = next(
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "argument"
    )
    handler = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCatchExc))
    assert capture.may_read_unbound and capture.stmt_id < argument.stmt_id
    graph = output.sym_index.get_cfg(scope.scope_id)
    assert (BlockId(handler.stmt_id), (expected,)) in {
        (edge.dst, edge.caught_exc_names)
        for edge in graph.succs(BlockId(capture.stmt_id), EdgeChannel.EXCEPTION)
    }
    handler_binding = next(
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCopyVar)
        and stmt.target == "target"
        and stmt.stmt_id > handler.stmt_id
    )
    call = next(
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "target"
    )
    assert handler_binding.source == "fallback" and handler_binding.stmt_id < call.stmt_id


def test_non_atomic_comparator_snapshots_left_operand_before_call() -> None:
    source = "answer = left < right()\n"
    scopes, _ = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, ast.parse(source))
    snapshot, call, compare = scopes[0].stmts
    assert isinstance(snapshot, ir.IRCopyVar) and snapshot.source == "left"
    assert isinstance(call, ir.IRCallStmt) and call.func_var == "right"
    assert isinstance(compare, ops.IRBinOp) and compare.op is ops.BinOpKind.LT
    assert compare.left_var == snapshot.target and compare.right_var == call.target


@pytest.mark.parametrize("awaiting", [False, True])
def test_source_delegation_emits_distinct_yield_and_exception_channels(
    tmp_path: Path, awaiting: bool
) -> None:
    construct = (
        "async def run():\n    return await" if awaiting else "def run():\n    return (yield from"
    )
    expression = " ('first', 'second')"
    source = construct + expression + ("\n" if awaiting else ")\n")
    (tmp_path / "delegate.py").write_text(source, encoding="utf-8")
    session = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert session.syntax_residuals == ()
    symbols, intern = session.sym_index, session.intern
    scopes = map(symbols.get_scope_unit, symbols.scope_ids_in_project())
    scope = next(s for s in scopes if s.qualname == "delegate.run")
    (op,) = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRYieldFromStmt))
    assert op.is_await is awaiting and op.target is not None
    sid = scope.scope_id
    view = ASTDirectGraphView(symbols, intern)
    value = LocalAbstractInterpreter().interpret_slice(
        BackwardSlice(op.stmt_id, sid, (sid,), (sid,), False, (), len(scope.stmts)),
        intern.intern_slot(make_var_slot_desc(sid, op.target)),
        symbols,
        view,
        intern,
        ConstantQuotientNormalizer(intern),
    )
    if awaiting:
        (raised,) = value.branch_summaries
        assert raised.exit_channel == "Exc" and raised.return_val.is_closed_exact()
        assert {intern.get_atom(AtomId(a)).class_qualname for a in raised.return_val.v_exact} == {
            "builtins.TypeError"
        }
    else:
        assert value.target_slot_val.is_closed_exact()
        assert {summary.exit_channel for summary in value.branch_summaries} == {"Norm", "Yield"}
        (yielded,) = (branch for branch in value.branch_summaries if branch.exit_channel == "Yield")
        assert {intern.get_atom(AtomId(a)).const_val for a in yielded.return_val.v_exact} == {
            "first",
            "second",
        }


_SUPER_SOURCE = dedent("""
    class Base:
        def work(self):
            return "base"
    class Child(Base):
        def zero(receiver, /):
            return super().work()
        def explicit(receiver):
            return super(Child, receiver).work()
    result = Child().zero(), Child().explicit()
""")


def _build_super_source(
    source: str, *, trust: bool, tac: bool = True
) -> tuple[dict[str, ir.IRScopeUnit], dict[ScopeId, ControlFlowGraph]]:
    raw = ast.parse(source)
    prepared = TACLoweringPass().lower_module(raw) if tac else raw
    units, cfgs = IRAndCFGBuilder(trusted_builtin_super=trust).build_module(
        "fixture.py", "fixture", source, prepared
    )
    return {unit.qualname: unit for unit in units}, {cfg.scope_id: cfg for cfg in cfgs}


def test_exact_sites_keep_repeated_closures_and_class_namespace_distinct() -> None:
    source = dedent("""
        def outer(a, b, flag):
            class Namespace:
                a = "class"
                def method(self): return a
            if flag:
                def f(): return a
            else:
                def f(): return b
            return f(), Namespace().method(), Namespace.a
        result = outer(1, 2, True), outer(1, 2, False)
    """)
    runtime: dict[str, object] = {}
    exec(source, runtime)
    assert runtime["result"] == ((1, 1, "class"), (2, 1, "class"))
    tac = TACLoweringPass().lower_module(ast.parse(source))
    (module, outer, cls, method, left, right), _ = IRAndCFGBuilder().build_module(
        "fixture.py", "fixture", source, tac
    )
    cells = dict(outer.cell_bindings)
    assert module.parent_scope_id is None
    assert cls.free_bindings == () and "a" in cls.local_vars
    assert dict(method.free_bindings) == {"a": cells["a"]}
    assert left.qualname == right.qualname and left.scope_id != right.scope_id
    assert dict(left.free_bindings) == {"a": cells["a"]}
    assert dict(right.free_bindings) == {"b": cells["b"]}


@pytest.mark.parametrize("wrapper", ["if", "while"])
@pytest.mark.parametrize(
    ("text", "kind", "operator"),
    [
        ("x is None", GuardPredKind.IS_NONE, ""),
        ("None is not x", GuardPredKind.IS_NOT_NONE, ""),
        ("x < 3", GuardPredKind.CMP_ORDER, "<"),
        ("3 <= x", GuardPredKind.CMP_ORDER, ">="),
        ("x != 3", GuardPredKind.EQ_CONST, "!="),
        ("3 == x", GuardPredKind.EQ_CONST, "=="),
        ("x", GuardPredKind.TRUTH, ""),
    ],
)
def test_branch_edges_describe_original_evaluated_local_operands(
    wrapper: str, text: str, kind: GuardPredKind, operator: str
) -> None:
    source = f"def run(x):\n    {wrapper} {text}:\n        return 1\n    return 2\n"
    units, cfgs = _build_super_source(source, trust=False)
    scope = units["fixture.run"]
    graph = cfgs[scope.scope_id]
    (jump,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond))
    normal = graph.succs(BlockId(jump.stmt_id), EdgeChannel.NORMAL)
    assert jump.raw_pred_kind == "truth" and jump.pred_operands == (jump.cond_var,)
    assert {(edge.dst, edge.guard_polarity) for edge in normal} == {
        (jump.true_target, True),
        (jump.false_target, False),
    }
    assert len(normal) == 2
    for edge in normal:
        guard = edge.guard_spec
        assert guard is not None
        assert (guard.jump_stmt_id, guard.pred_kind, guard.polarity) == (
            jump.stmt_id,
            kind,
            edge.guard_polarity,
        )
        assert (guard.subject_var, guard.cmp_op) == ("x", operator)
        if kind is GuardPredKind.TRUTH:
            assert guard.rhs_var is None
        else:
            (comparison,) = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRBinOp))
            assert comparison.target == jump.cond_var
            assert guard.rhs_var in (comparison.left_var, comparison.right_var)
            (literal,) = (
                stmt
                for stmt in scope.stmts
                if isinstance(stmt, ir.IRAssignConst) and stmt.target == guard.rhs_var
            )
            assert literal.lit_val == (3 if operator else None)
    exceptional = graph.succs(BlockId(jump.stmt_id), EdgeChannel.EXCEPTION)
    assert bool(exceptional) is (kind not in (GuardPredKind.IS_NONE, GuardPredKind.IS_NOT_NONE))
    assert all(edge.guard_spec is None for edge in exceptional)


@pytest.mark.parametrize("wrapper", ("if", "while"))
@pytest.mark.parametrize("tac", (True, False))
@pytest.mark.parametrize(
    ("text", "operator", "literal", "reversed_operands"),
    (
        ("flag is True", ops.BinOpKind.IS, True, False),
        ("flag is False", ops.BinOpKind.IS, False, False),
        ("True is flag", ops.BinOpKind.IS, True, True),
        ("flag is not False", ops.BinOpKind.IS_NOT, False, False),
        ("True is not flag", ops.BinOpKind.IS_NOT, True, True),
    ),
)
def test_boolean_identity_routes_missing_name_at_the_source_read(
    tmp_path: Path,
    wrapper: str,
    tac: bool,
    text: str,
    operator: ops.BinOpKind,
    literal: bool,
    reversed_operands: bool,
) -> None:
    source = (
        "def run(value, bind):\n"
        "    if bind:\n"
        "        flag = value\n"
        "    try:\n"
        f"        {wrapper} {text}:\n"
        "            return 'same'\n"
        "        return 'other'\n"
        "    except UnboundLocalError:\n"
        "        return 'missing'\n"
    )
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    run = run_path(str(path))["run"]

    class Hook:
        def __bool__(self) -> bool:
            raise AssertionError("identity must not invoke truth hooks")

        def __eq__(self, other: object) -> bool:
            raise AssertionError("identity must not invoke equality hooks")

    for value in (True, False, 1, 0, None, Hook()):
        taken = (value is literal) != (operator is ops.BinOpKind.IS_NOT)
        assert run(value, True) == ("same" if taken else "other")
    assert run(None, False) == "missing"

    units, cfgs = _build_super_source(source, trust=False, tac=tac)
    unit = units["fixture.run"]
    graph = cfgs[unit.scope_id]
    jump = next(
        stmt for stmt in unit.stmts if isinstance(stmt, ir.IRJumpCond) and stmt.span.start_line == 5
    )
    read = next(
        stmt for stmt in unit.stmts if isinstance(stmt, ir.IRCopyVar) and stmt.source == "flag"
    )
    assert read.may_read_unbound and read.span.start_line == 5
    compare = next(
        stmt
        for stmt in unit.stmts
        if isinstance(stmt, ops.IRBinOp) and stmt.target == jump.cond_var
    )
    assert compare.op is operator
    edges = graph.succs(BlockId(jump.stmt_id), EdgeChannel.NORMAL)
    assert {(edge.dst, edge.guard_polarity) for edge in edges} == {
        (jump.true_target, True),
        (jump.false_target, False),
    }
    for edge in edges:
        guard = edge.guard_spec
        assert guard is not None
        assert (guard.subject_var, guard.pred_kind, guard.polarity, guard.cmp_op) == (
            "flag",
            GuardPredKind.EQ_CONST,
            edge.guard_polarity,
            operator.value,
        )
        left, right = (
            (guard.rhs_var, read.target) if reversed_operands else (read.target, guard.rhs_var)
        )
        assert (compare.left_var, compare.right_var) == (left, right)
        actual = next(
            stmt
            for stmt in unit.stmts
            if isinstance(stmt, ir.IRAssignConst) and stmt.target == guard.rhs_var
        )
        assert actual.lit_kind is ir.LiteralKind.BOOL and actual.lit_val is literal
        assert (actual.stmt_id < read.stmt_id) is reversed_operands

    caught = graph.succs(BlockId(read.stmt_id), EdgeChannel.EXCEPTION)
    assert any("UnboundLocalError" in edge.caught_exc_names for edge in caught)
    assert all(edge.guard_spec is None for edge in caught)
    assert not graph.succs(BlockId(compare.stmt_id), EdgeChannel.EXCEPTION)
    assert not graph.succs(BlockId(jump.stmt_id), EdgeChannel.EXCEPTION)


@pytest.mark.parametrize(
    "source",
    [
        "x = 0\ndef run():\n    if x < 3: return 1\n",
        "def run(x):\n    def rebind():\n        nonlocal x\n        x = 0\n"
        "    if x < 3: return 1\n",
        "def run(x, test):\n    if x < test(): return 1\n",
        "def run(x, isinstance):\n    if isinstance(x, int): return 1\n",
        "def run(x, y):\n    if x < y: return 1\n",
        "def run(x):\n    if x < 3 and side(): return 1\n",
    ],
)
def test_unverified_conditions_keep_the_original_control_edges(source: str) -> None:
    units, cfgs = _build_super_source(source, trust=False)
    scope = units["fixture.run"]
    graph = cfgs[scope.scope_id]
    jumps = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond)]
    assert jumps
    for jump in jumps:
        normal = graph.succs(BlockId(jump.stmt_id), EdgeChannel.NORMAL)
        assert all(edge.guard_spec is None for edge in normal)
        assert {edge.guard_polarity for edge in normal} == {False, True}


def test_mismatched_tac_comparison_cannot_create_source_guard_metadata() -> None:
    source = "def run(x):\n    if x < 3: return 1\n    return 2\n"
    tac = TACLoweringPass().lower_module(ast.parse(source))
    retired = next(node for node in ast.walk(tac) if isinstance(node, ast.Compare))
    retired.ops = [ast.Gt()]
    units, graphs = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tac)
    (scope,) = (unit for unit in units if unit.qualname == "fixture.run")
    (graph,) = (graph for graph in graphs if graph.scope_id == scope.scope_id)
    (jump,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond))
    assert all(edge.guard_spec is None for edge in graph.succs(BlockId(jump.stmt_id)))


@pytest.mark.parametrize("tac", [False, True])
def test_source_super_uses_real_lexical_cell_and_first_positional_binding(tac: bool) -> None:
    namespace: dict[str, object] = {}
    exec(_SUPER_SOURCE, namespace)
    assert namespace["result"] == ("base", "base")
    units, graphs = _build_super_source(_SUPER_SOURCE, trust=True, tac=tac)
    cls = units["fixture.Child"]
    zero, explicit = (units[f"fixture.Child.{name}"] for name in ("zero", "explicit"))
    assert cls.cell_vars == zero.free_vars == frozenset({"__class__"})
    assert dict(cls.cell_bindings)["__class__"] == dict(zero.free_bindings)["__class__"]
    (proxy,) = (stmt for stmt in zero.stmts if isinstance(stmt, ops.IRSuperResolve))
    assert (proxy.current_cls_var, proxy.self_or_cls_var) == ("__class__", "receiver")
    assert {edge.channel for edge in graphs[zero.scope_id].succs(BlockId(proxy.stmt_id))} == {
        EdgeChannel.NORMAL,
        EdgeChannel.EXCEPTION,
    }
    (proxy,) = (stmt for stmt in explicit.stmts if isinstance(stmt, ops.IRSuperResolve))
    (snapshot,) = (stmt for stmt in explicit.stmts if isinstance(stmt, ir.IRCopyVar))
    assert proxy.current_cls_var == snapshot.target and snapshot.source == "Child"
    assert proxy.self_or_cls_var == "receiver"


def test_no_builtin_identity_proof_keeps_production_calls_ordinary() -> None:
    units, _ = _build_super_source(_SUPER_SOURCE, trust=False)
    for method in ("zero", "explicit"):
        statements = units[f"fixture.Child.{method}"].stmts
        assert not any(isinstance(stmt, ops.IRSuperResolve) for stmt in statements)
        assert any(
            isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "super" for stmt in statements
        )


@pytest.mark.parametrize(
    ("prefix", "method", "expected"),
    [
        ("super = fake", "def run(self): return super()", "fake"),
        ("", "def run(self, super=fake): return super()", "fake"),
        ("", "def run(self):\n        super = fake\n        return super()", "fake"),
        ("globals()['super'] = fake", "def run(self): return super()", "fake"),
        (
            "",
            "def run(self, *args): return super(*(__class__, self)).__thisclass__.__name__",
            "Child",
        ),
        (
            "def install():\n    global super\n    super = fake\ninstall()",
            "def run(self): return super()",
            "fake",
        ),
        (
            "",
            "def run(self):\n"
            "        def nested(receiver): return super()\n"
            "        return nested(self).__thisclass__.__name__",
            "Child",
        ),
    ],
)
def test_shadowed_and_non_method_calls_are_not_specialized(
    prefix: str, method: str, expected: str
) -> None:
    source = "def fake(): return 'fake'\n" + prefix + "\nclass Child:\n    " + method
    source += "\nresult = Child().run()\n"
    namespace: dict[str, object] = {}
    exec(source, namespace)
    assert namespace["result"] == expected
    units, _ = _build_super_source(source, trust=True)
    statements = [stmt for unit in units.values() for stmt in unit.stmts]
    assert not any(isinstance(stmt, ops.IRSuperResolve) for stmt in statements)
    assert any(isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "super" for stmt in statements)


@pytest.mark.parametrize("tac", [False, True])
def test_original_decorators_remain_metadata_and_execute_once(tac: bool) -> None:
    source = dedent("""
        trace = []
        def tag(name):
            trace.append("evaluate-" + name)
            def decorate(value):
                trace.append("apply-" + name)
                return value
            return decorate
        def default():
            trace.append("default")
            return 17
        @tag("outer")
        @tag("inner")
        def endpoint(value=default()):
            return value
        class Base:
            def __init_subclass__(cls, tag):
                trace.append(tag)
        @tag("class")
        class Child(Base, tag="keyword"):
            pass
        result = endpoint()
    """)
    namespace: dict[str, object] = {}
    exec(source, namespace)
    assert namespace["result"] == 17
    assert namespace["trace"] == [
        "evaluate-outer",
        "evaluate-inner",
        "default",
        "apply-inner",
        "apply-outer",
        "evaluate-class",
        "keyword",
        "apply-class",
    ]
    units, _ = _build_super_source(source, trust=False, tac=tac)
    statements = units["fixture"].stmts
    endpoint = next(
        stmt
        for stmt in statements
        if isinstance(stmt, ir.IRFuncDef) and stmt.target_var == "endpoint"
    )
    child = next(
        stmt
        for stmt in statements
        if isinstance(stmt, ir.IRClassDef) and stmt.target_var == "Child"
    )
    assert len(endpoint.decorator_vars) == 2 and len(child.decorator_vars) == 1
    assert child.metaclass_var is None and tuple(key for key, _ in child.keyword_vars) == ("tag",)
    reconstructed = (*reversed(endpoint.decorator_vars), *child.decorator_vars)
    applications = tuple(
        stmt.func_var
        for stmt in statements
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var in reconstructed
    )
    assert applications == reconstructed
    factories = [
        stmt for stmt in statements if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "tag"
    ]
    assert tuple(stmt.target for stmt in factories) == (
        *endpoint.decorator_vars,
        *child.decorator_vars,
    )
    default = next(
        stmt
        for stmt in statements
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "default"
    )
    assert factories[0].stmt_id < factories[1].stmt_id < default.stmt_id < endpoint.stmt_id


@pytest.mark.parametrize("tac", [False, True])
def test_builder_snapshots_decorator_name_before_rebinding_default(tac: bool) -> None:
    source = dedent("""
        def old(method):
            return "old"
        def new(method):
            return "new"
        decorator = old
        def switch():
            global decorator
            decorator = new
            return 2
        @decorator
        def target(value=switch()):
            return value
        result = target
    """)
    namespace: dict[str, object] = {}
    exec(source, namespace)
    assert namespace["result"] == "old"
    units, _ = _build_super_source(source, trust=False, tac=tac)
    statements = units["fixture"].stmts
    captured = next(
        stmt for stmt in statements if isinstance(stmt, ir.IRCopyVar) and stmt.source == "decorator"
    )
    switched = next(
        stmt for stmt in statements if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "switch"
    )
    target = next(
        stmt
        for stmt in statements
        if isinstance(stmt, ir.IRFuncDef) and stmt.target_var == "target"
    )
    applied = next(
        stmt
        for stmt in statements
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == captured.target
    )
    assert target.decorator_vars == (captured.target,)
    assert captured.stmt_id < switched.stmt_id < target.stmt_id < applied.stmt_id


def test_mutable_class_cell_and_lexically_enclosed_super_stay_ordinary() -> None:
    source = dedent("""
        class Base: pass
        class Child(Base):
            def reset(self):
                nonlocal __class__
                __class__ = Base
            def run(self): return super().__thisclass__.__name__
        def enclosing(super):
            class Inner:
                def run(self): return super()
            return Inner().run()
        actual = Child()
        actual.reset()
        result = actual.run(), enclosing(lambda: "shadow")
    """)
    namespace: dict[str, object] = {}
    exec(source, namespace)
    assert namespace["result"] == ("Base", "shadow")
    units, _ = _build_super_source(source, trust=True)
    targets = [units["fixture.Child.run"], units["fixture.enclosing.<locals>.Inner.run"]]
    for unit in targets:
        assert not any(isinstance(stmt, ops.IRSuperResolve) for stmt in unit.stmts)
        assert any(
            isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "super" for stmt in unit.stmts
        )


def test_normalized_decorators_use_values_captured_before_other_applications() -> None:
    source = dedent("""
        def top(value): return "old"
        def replacement(value): return "new"
        def bottom(value):
            global top
            top = replacement
            return value
        for index in (0,):
            @top
            @bottom
            def target(): pass
        result = target
    """)
    namespace: dict[str, object] = {}
    exec(source, namespace)
    assert namespace["result"] == "old"
    units, _ = _build_super_source(source, trust=False)
    statements = units["fixture"].stmts
    definition = next(
        stmt
        for stmt in statements
        if isinstance(stmt, ir.IRFuncDef) and stmt.target_var == "target"
    )
    captured = [
        stmt
        for stmt in statements
        if isinstance(stmt, ir.IRCopyVar) and stmt.source in ("top", "bottom")
    ]
    (original,) = captured
    assert original.source == "top" and definition.decorator_vars == (original.target, "bottom")
    applied = [
        stmt
        for stmt in statements
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var in definition.decorator_vars
    ]
    assert [stmt.func_var for stmt in applied] == list(reversed(definition.decorator_vars))
    assert all(stmt.stmt_id < definition.stmt_id for stmt in captured)
    assert all(stmt.stmt_id > definition.stmt_id for stmt in applied)


@pytest.mark.parametrize("prepared", [False, True])
def test_async_for_awaits_one_advance_before_assigning_and_guards_only_advancement(
    prepared: bool,
) -> None:
    source = dedent("""
        async def fixture(acquire, box, key, body, exhausted, cleanup, abort, skip):
            try:
                async for box[key()] in await acquire():
                    try:
                        if abort:
                            break
                        if skip:
                            continue
                        body()
                    finally:
                        cleanup()
                else:
                    exhausted()
            except StopAsyncIteration:
                raise
    """)
    original = ast.parse(source)
    tree = TACLoweringPass().lower_module(original) if prepared else original
    (_, scope), (_, graph) = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tree)
    init, advance = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRUnaryOp))
    assert init.is_async_iteration and init.op is ops.UnaryOpKind.ITER_INIT
    assert advance.is_async_iteration and advance.op is ops.UnaryOpKind.ITER_NEXT
    acquire, key, body, cleanup, exhausted = (
        next(
            stmt
            for stmt in scope.stmts
            if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == name
        )
        for name in ("acquire", "key", "body", "cleanup", "exhausted")
    )
    assert (
        sum(isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "acquire" for stmt in scope.stmts)
        == 1
    )
    receiver_await, item_await = (
        stmt for stmt in scope.stmts if isinstance(stmt, ops.IRYieldFromStmt)
    )
    assert receiver_await.is_await and receiver_await.subiter_var == acquire.target
    assert init.operand_var == receiver_await.target and advance.operand_var == init.target
    assert item_await.is_await and item_await.subiter_var == advance.target
    assert len({init.target, advance.target, item_await.target}) == 3
    assert advance.span == item_await.span
    assert scope.stmts[scope.stmts.index(advance) + 1] is item_await
    assert [edge.dst for edge in graph.succs(BlockId(advance.stmt_id), EdgeChannel.NORMAL)] == [
        BlockId(item_await.stmt_id)
    ]

    (capture,) = [
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCopyVar) and stmt.source == "box"
    ]
    (store,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRStoreSubscr))
    assert capture.may_read_unbound and capture.target == store.base_var
    assert store.index_var == key.target and store.value_var == item_await.target
    assert acquire.stmt_id < receiver_await.stmt_id < init.stmt_id
    assert item_await.stmt_id < capture.stmt_id < key.stmt_id < store.stmt_id < body.stmt_id
    assert {
        (edge.channel, edge.dst)
        for edge in graph.succs(BlockId(item_await.stmt_id))
        if edge.channel is not EdgeChannel.EXCEPTION
    } == {
        (EdgeChannel.NORMAL, BlockId(capture.stmt_id)),
        (EdgeChannel.YIELD_SUSPEND, BlockId(capture.stmt_id)),
    }

    stopped = ("builtins.StopAsyncIteration",)
    (stop,) = (
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCatchExc) and stmt.exc_type_vars == stopped
    )
    assert stop.target_var is None and stop.caught_type_vars == ()
    assert stop.span == item_await.span
    stop_block = BlockId(stop.stmt_id)
    assert {(edge.src, edge.channel) for edge in graph.preds(stop_block)} == {
        (BlockId(advance.stmt_id), EdgeChannel.EXCEPTION),
        (BlockId(item_await.stmt_id), EdgeChannel.EXCEPTION),
    }
    advance_exits = graph.succs(BlockId(advance.stmt_id), EdgeChannel.EXCEPTION)
    await_exits = graph.succs(BlockId(item_await.stmt_id), EdgeChannel.EXCEPTION)
    assert advance_exits[0].dst == await_exits[0].dst == stop_block
    assert [(edge.dst, edge.caught_exc_names) for edge in advance_exits[1:]] == [
        (edge.dst, edge.caught_exc_names) for edge in await_exits[1:]
    ]
    for stmt in (acquire, receiver_await, init, capture, key, store, body, cleanup, exhausted):
        assert stop_block not in {edge.dst for edge in graph.succs(BlockId(stmt.stmt_id))}
    assert [edge.dst for edge in graph.succs(stop_block, EdgeChannel.NORMAL)] == [
        BlockId(exhausted.stmt_id)
    ]


@pytest.mark.parametrize(
    "change", ["iterable", "target", "scope", "duplicate", "unsupported-operand"]
)
def test_async_for_admission_rejects_unsupported_or_rewritten_source_header(change: str) -> None:
    iterable = "left or right" if change == "unsupported-operand" else "left"
    source = f"async def fixture(left, right):\n    async for item in {iterable}:\n        pass\n"
    tree = TACLoweringPass().lower_module(ast.parse(source))
    (function,) = tree.body
    assert isinstance(function, ast.AsyncFunctionDef)
    (loop,) = function.body
    assert isinstance(loop, ast.AsyncFor)
    if change == "iterable":
        loop.iter = ast.copy_location(ast.Name("right", ast.Load()), loop.iter)
    elif change == "target":
        loop.target = ast.copy_location(ast.Name("other", ast.Store()), loop.target)
    elif change == "scope":
        tree.body[0] = ast.copy_location(
            ast.FunctionDef(function.name, function.args, function.body, [], None, None),
            function,
        )
    elif change == "duplicate":
        function.body.append(loop)

    def residual(node: ast.AST, site: tuple[StmtId, SourceSpan], kind: str) -> ir.IRCallStmt:
        assert node is loop and kind == "AsyncFor"
        return ir.IRCallStmt(*site, None, "$opaque_SyntaxResidual_AsyncFor", (), ())

    (_, scope), _ = IRAndCFGBuilder(residual).build_module("fixture.py", "fixture", source, tree)
    assert not any(isinstance(stmt, ops.IRUnaryOp) for stmt in scope.stmts)
    boundaries = [stmt.func_var for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt)]
    assert boundaries == ["$opaque_SyntaxResidual_AsyncFor"] * (2 if change == "duplicate" else 1)


def test_unhandled_statement_retains_the_residual_and_following_code(
    tmp_path: Path,
) -> None:
    source = dedent("""
        async def fixture(stream):
            keep = 11
            item = 3
            async for item, *tail in stream:
                written = item
            after = keep
            return item

        def sibling():
            return 17
    """)
    tree = TACLoweringPass("fixture.py").lower_module(ast.parse(source))

    def residual_factory(
        node: ast.AST, site: tuple[StmtId, SourceSpan], kind: str
    ) -> ir.IRCallStmt:
        assert isinstance(node, ast.AsyncFor)
        return ir.IRCallStmt(*site, None, f"$opaque_SyntaxResidual_{kind}", (), ())

    builder = IRAndCFGBuilder(residual_factory)
    units, graphs = builder.build_module("fixture.py", "fixture", source, tree)
    assert [scope.qualname for scope in units] == ["fixture", "fixture.fixture", "fixture.sibling"]
    scope, graph = units[1], graphs[1]
    (residual,) = (
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "$opaque_SyntaxResidual_AsyncFor"
    )
    after = next(
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCopyVar) and stmt.target == "after"
    )
    assert after.source == "keep" and BlockId(after.stmt_id) in graph.reverse_postorder()
    assert graph.succs(BlockId(residual.stmt_id), EdgeChannel.EXCEPTION)

    (tmp_path / "fixture.py").write_text(source, encoding="utf-8")
    result = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert [row.node_type for row in result.syntax_residuals] == ["AsyncFor"]


@pytest.mark.parametrize(
    ("failure", "tail", "items"),
    [
        ("none", ["advance", "wrap", "iadd", "set:first"], [19]),
        ("body", ["caught:StopIteration"], []),
        ("iadd", ["advance", "wrap", "iadd", "caught:RuntimeError"], [19]),
        ("setter", ["advance", "wrap", "iadd", "set:first", "caught:ValueError"], [19]),
    ],
)
@pytest.mark.parametrize("tuple_induction", [False, True])
def test_eager_rhs_keeps_capture_scope_and_exception_order(
    tmp_path: Path, failure: str, tail: list[str], items: list[int], tuple_induction: bool
) -> None:
    induction = "k, tag" if tuple_induction else "k"
    returned_row = "(9, 3)" if tuple_induction else "9"
    source = f"""\
events = []
class Accumulator:
    def __init__(self):
        self.items = []
    def __iadd__(self, value):
        events.append("iadd")
        self.items.extend(value)
        if {failure!r} == "iadd":
            raise RuntimeError
        return self
class Owner:
    def __init__(self, label):
        self.label = label
        self.old = Accumulator()
    @property
    def value(self):
        events.append("get:" + self.label)
        return self.old
    @value.setter
    def value(self, item):
        events.append("set:" + self.label)
        if {failure!r} == "setter":
            raise ValueError
        self.old = item
class Items:
    def __iter__(self):
        global target, wrapper
        events.append("iterator")
        target, wrapper = second, replacement
        self.available = True
        return self
    def __next__(self):
        events.append("advance")
        if not self.available:
            raise StopIteration
        self.available = False
        return {returned_row}
def acquire():
    events.append("factory")
    return Items()
def replacement(_):
    raise AssertionError("wrapper captured too late")
def wrapper(rows):
    events.append("wrap")
    return rows
def payload(item, bias):
    events.append("body")
    if {failure!r} == "body":
        raise StopIteration
    return item + bias
def update():
    bias = 10
    k = "host"
    try:
        target.value += wrapper([payload(k, bias) for {induction} in acquire()])
    except (StopIteration, RuntimeError, ValueError) as err:
        events.append("caught:" + type(err).__name__)
    return k
first, second = Owner("first"), Owner("second")
target = first
alias = first.old
observed = update()
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    native = run_path(str(path))
    assert native["observed"] == "host" and native["alias"].items == items
    assert native["second"].old.items == []
    assert native["events"] == ["get:first", "factory", "iterator", "advance", "body", *tail]
    session = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert not session.syntax_residuals
    index = session.sym_index
    scopes = {
        unit.qualname: unit for unit in map(index.get_scope_unit, index.scope_ids_in_project())
    }
    host = scopes["fixture.update"]
    child = scopes["fixture.update.<locals>.<listcomp>"]
    assert child.parent_scope_id == host.scope_id and child.is_comprehension
    assert child.param_sig is not None and child.param_sig.posonly_params == (".0",)
    assert child.free_vars == {"bias"} and child.global_vars == {"payload"}
    assert child.free_bindings == host.cell_bindings
    assert "k" in child.local_vars and "k" not in child.free_vars
    (node,) = (part for part in ast.walk(ast.parse(source)) if isinstance(part, ast.AugAssign))
    (
        base,
        getter,
        wrapper,
        factory,
        call_factory,
        iterator,
        definition,
        invoke,
        call_wrapper,
        inplace,
        setter,
    ) = (stmt for stmt in host.stmts if stmt.span.start_line == node.lineno)
    assert isinstance(base, ir.IRCopyVar) and base.source == "target"
    assert isinstance(getter, ir.IRLoadAttr) and getter.base_var == base.target
    assert isinstance(wrapper, ir.IRCopyVar) and wrapper.source == "wrapper"
    assert isinstance(factory, ir.IRCopyVar) and factory.source == "acquire"
    assert isinstance(call_factory, ir.IRCallStmt) and call_factory.func_var == factory.target
    assert isinstance(iterator, ops.IRUnaryOp) and iterator.op is ops.UnaryOpKind.ITER_INIT
    assert iterator.operand_var == call_factory.target
    assert isinstance(definition, ir.IRFuncDef) and definition.child_scope_id == child.scope_id
    assert isinstance(invoke, ir.IRCallStmt) and invoke.func_var == definition.target_var
    assert invoke.pos_args == ((iterator.target, False),)
    assert isinstance(call_wrapper, ir.IRCallStmt) and call_wrapper.func_var == wrapper.target
    assert call_wrapper.pos_args == ((invoke.target, False),)
    assert isinstance(inplace, ops.IRAugAssign) and (inplace.base_var, inplace.rhs_var) == (
        getter.target,
        call_wrapper.target,
    )
    assert isinstance(setter, ir.IRStoreAttr) and (setter.base_var, setter.value_var) == (
        getter.base_var,
        inplace.target,
    )
    host_graph = index.get_cfg(host.scope_id)
    assert [
        edge.dst for edge in host_graph.succs(BlockId(inplace.stmt_id), EdgeChannel.NORMAL)
    ] == [BlockId(setter.stmt_id)]
    assert BlockId(setter.stmt_id) not in {
        edge.dst for edge in host_graph.succs(BlockId(inplace.stmt_id), EdgeChannel.EXCEPTION)
    }
    (advance,) = (stmt for stmt in child.stmts if isinstance(stmt, ops.IRUnaryOp))
    assert advance.op is ops.UnaryOpKind.ITER_NEXT and advance.operand_var == ".0"
    if tuple_induction:
        (unpack,) = (stmt for stmt in child.stmts if isinstance(stmt, ops.IRUnpackSeq))
        assert unpack.source_var == advance.target and len(unpack.before_targets) == 2
        copies = child.stmts[child.stmts.index(unpack) + 1 : child.stmts.index(unpack) + 3]
        assert [
            (stmt.target, stmt.source) for stmt in copies if isinstance(stmt, ir.IRCopyVar)
        ] == list(zip(("k", "tag"), unpack.before_targets, strict=True))
        assert "tag" in child.local_vars and "tag" not in host.local_vars
    (catch,) = (stmt for stmt in child.stmts if isinstance(stmt, ir.IRCatchExc))
    child_graph = index.get_cfg(child.scope_id)
    assert [
        edge.src for edge in child_graph.preds(BlockId(catch.stmt_id), EdgeChannel.EXCEPTION)
    ] == [BlockId(advance.stmt_id)]
    user_calls = [
        stmt
        for stmt in child.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.stmt_id not in child.compiler_only_dispatch_ids
    ]
    (body_call,) = user_calls
    assert [
        edge.dst for edge in child_graph.succs(BlockId(body_call.stmt_id), EdgeChannel.EXCEPTION)
    ] == [child_graph.uncaught_exc_exit_block]
    assert len(child.compiler_only_dispatch_ids) == 2
    if sys.version_info >= (3, 12):
        assert child.eager_call_owner == host.scope_id
        assert host.compiler_only_dispatch_ids == {invoke.stmt_id}
    else:
        assert child.eager_call_owner is None and not host.compiler_only_dispatch_ids


@pytest.mark.parametrize(
    ("rows", "failure", "expected"),
    [
        (
            [("skip", 0), ("pass", 2), ("fallback", 0)],
            False,
            [
                "first:skip",
                "first:pass",
                "second:2",
                "truth:2",
                "last:pass",
                "payload:2",
                "first:fallback",
                "second:0",
                "truth:0",
                "rescue:fallback",
                "last:fallback",
                "payload:0",
                "wrapper",
            ],
        ),
        ([("short",)], False, ["ValueError"]),
        ([("long", 1, 2)], False, ["ValueError"]),
        ([("pass", 2)], True, ["first:pass", "second:2", "truth:2", "StopIteration"]),
    ],
)
def test_eager_filters_follow_typed_unpack_and_preserve_truth_exceptions(
    tmp_path: Path, rows: list[tuple[str | int, ...]], failure: bool, expected: list[str]
) -> None:
    source = f"""\
events = []
class Truth:
    def __init__(self, value): self.value = value
    def __bool__(self):
        events.append("truth:" + str(self.value))
        if {failure!r}: raise StopIteration
        return self.value != 0
def first(key):
    events.append("first:" + key)
    return key != "skip"
def second(value):
    events.append("second:" + str(value))
    return Truth(value)
def rescue(key):
    events.append("rescue:" + key)
    return True
def last(key):
    events.append("last:" + key)
    return True
def payload(value):
    events.append("payload:" + str(value))
    return value
def wrapper(result):
    events.append("wrapper")
    return result
def entry(rows):
    result = []
    try:
        result += wrapper([
            payload(value) for key, value in rows
            if first(key) and (second(value) or rescue(key)) if last(key)
        ])
    except (ValueError, StopIteration) as error:
        events.append(type(error).__name__)
    return result
observed = entry({rows!r})
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    native = run_path(str(path))
    assert native["events"] == expected
    assert native["observed"] == ([2, 0] if "wrapper" in expected else [])

    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert not output.syntax_residuals
    symbols = output.sym_index
    (child,) = (
        unit
        for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        if unit.is_comprehension
    )
    graph = symbols.get_cfg(child.scope_id)
    (unpack,) = (stmt for stmt in child.stmts if isinstance(stmt, ops.IRUnpackSeq))
    (advance,) = (
        stmt
        for stmt in child.stmts
        if isinstance(stmt, ops.IRUnaryOp) and stmt.op is ops.UnaryOpKind.ITER_NEXT
    )
    assert unpack.source_var == advance.target
    assert [edge.dst for edge in graph.succs(BlockId(unpack.stmt_id), EdgeChannel.EXCEPTION)] == [
        graph.uncaught_exc_exit_block
    ]
    jumps = [stmt for stmt in child.stmts if isinstance(stmt, ir.IRJumpCond)]
    first, second, rescue, last = jumps
    assert unpack.stmt_id < first.stmt_id < second.stmt_id < rescue.stmt_id < last.stmt_id
    assert first.false_target == rescue.false_target == last.false_target
    assert second.true_target == rescue.true_target
    assert len({first.true_target, second.false_target, last.true_target}) == 3
    for jump in jumps:
        edges = graph.succs(BlockId(jump.stmt_id), EdgeChannel.NORMAL)
        assert all(
            edge.guard_spec is not None
            and edge.guard_spec.pred_kind is GuardPredKind.TRUTH
            and edge.guard_spec.subject_var == jump.cond_var
            for edge in edges
        )
        assert [edge.dst for edge in graph.succs(BlockId(jump.stmt_id), EdgeChannel.EXCEPTION)] == [
            graph.uncaught_exc_exit_block
        ]
    (catch,) = (stmt for stmt in child.stmts if isinstance(stmt, ir.IRCatchExc))
    assert [edge.src for edge in graph.preds(BlockId(catch.stmt_id), EdgeChannel.EXCEPTION)] == [
        BlockId(advance.stmt_id)
    ]


def test_eager_rhs_compiler_symbols_distinguish_unicode_same_line_siblings() -> None:
    source = (
        "def update(rows):\n"
        "    value = 'é'; result = []; result += [f(x, value) for x in rows]; "
        "result += [g(y) for y in rows]\n"
        "    return result\n"
    )
    tree = ast.parse(source)
    tac = TACLoweringPass().lower_module(tree)
    (_, host, first, second), _ = IRAndCFGBuilder().build_module(
        "fixture.py", "fixture", source, tac
    )
    assert first.qualname.endswith("<listcomp>") and second.qualname.endswith("<listcomp>#2")
    assert first.parent_scope_id == second.parent_scope_id == host.scope_id
    assert first.free_vars == {"value"} and second.free_vars == frozenset()
    assert first.global_vars == {"f"} and second.global_vars == {"g"}
    children = [node for node in ast.walk(tree) if isinstance(node, ast.ListComp)]
    spans = [extract_ast_span(node, "fixture.py") for node in children]
    allocs = [
        next(stmt for stmt in child.stmts if isinstance(stmt, ir.IRAllocObj))
        for child in (first, second)
    ]
    assert [item.span for item in allocs] == spans and spans[0].start_col != spans[1].start_col


def test_eager_rhs_refuses_a_same_span_tac_payload_replacement() -> None:
    source = "def update(rows, p):\n    out = []\n    out += [p(x) for x in rows]\n    return out\n"
    tree = ast.parse(source)
    tac = TACLoweringPass().lower_module(tree)
    (region,) = (node for node in ast.walk(tac) if isinstance(node, ast.ListComp))
    region.elt = ast.copy_location(ast.Constant(0), region.elt)
    residuals = []

    def residual(node: ast.AST, location: tuple[StmtId, SourceSpan], kind: str) -> ir.IRCallStmt:
        residuals.append(kind)
        return ir.IRCallStmt(*location, None, "$opaque_SyntaxResidual", (), ())

    (_, host), _ = IRAndCFGBuilder(residual).build_module("fixture.py", "fixture", source, tac)
    assert residuals == ["AugAssign"]
    assert not host.compiler_only_dispatch_ids


@pytest.mark.parametrize("side_first", [False, True])
@pytest.mark.parametrize("side_raises", [False, True])
def test_composed_eager_update_preserves_operands_receiver_and_raises(
    side_first: bool,
    side_raises: bool,
) -> None:
    eager = "wrapper([prefix + item for item in acquire() if keep(item)])"
    rhs = f"side() + {eager}" if side_first else f"{eager} + side()"
    source = f"side_raises = {side_raises!r}\n" + dedent("""
        events = []
        class Fragment:
            def __init__(self, name):
                self.name = name
            def __add__(self, other):
                events.append(("binary", self.name, other.name))
                return NotImplemented
            def __radd__(self, other):
                events.append(("reflected", other.name, self.name))
                return other.name + self.name
        class Inside(Fragment):
            pass
        class Outside(Fragment):
            pass
        class Old:
            def __iadd__(self, new):
                events.append(("inplace", new))
                return NotImplemented
            def __add__(self, new):
                events.append(("fallback", new))
                return new
        class Holder:
            saved = None
            @property
            def value(self):
                events.append("get")
                return Old()
            @value.setter
            def value(self, new):
                self.saved = new
                events.append(("store", new))
        first, replacement = Holder(), Holder()
        holder = first
        def wrapper(items):
            events.append(("wrapper", items))
            return Inside("inner")
        def replacement_wrapper(items):
            raise AssertionError("eager operands lost their captured wrapper")
        def acquire():
            global holder, wrapper
            events.append("acquire")
            holder, wrapper = replacement, replacement_wrapper
            return ("keep", "skip")
        def keep(item):
            events.append(("predicate", item))
            return item == "keep"
        def side():
            events.append("side")
            if side_raises:
                raise LookupError("side")
            return Outside("outer")
        def run():
            prefix = "saved:"
            holder.value += RHS
            return prefix
        try:
            run()
        except LookupError:
            events.append("caught")
        original_result = first.saved
        replacement_result = replacement.saved
        """).replace("RHS", rhs)
    native: dict[str, object] = {}
    exec(compile(source, "<authored compositional eager update>", "exec"), native)
    eager_effects = [
        "acquire",
        ("predicate", "keep"),
        ("predicate", "skip"),
        ("wrapper", ["saved:keep"]),
    ]
    expected: list[object] = ["get"]
    if side_first:
        expected.append("side")
    if not (side_first and side_raises):
        expected.extend(eager_effects)
    if not side_first:
        expected.append("side")
    left, right = ("outer", "inner") if side_first else ("inner", "outer")
    update = left + right
    if side_raises:
        expected.append("caught")
    else:
        expected.extend(
            [
                ("binary", left, right),
                ("reflected", left, right),
                ("inplace", update),
                ("fallback", update),
                ("store", update),
            ]
        )
    assert native["events"] == expected
    assert native["original_result"] == (None if side_raises else update)
    assert native["replacement_result"] is None and "item" not in native

    original = ast.parse(source)
    prepared = TACLoweringPass().lower_module(original)
    scopes, graphs = IRAndCFGBuilder().build_module("sample.py", "sample", source, prepared)
    (host,) = (unit for unit in scopes if unit.qualname == "sample.run")
    (child,) = (unit for unit in scopes if unit.is_comprehension)
    assert child.parent_scope_id == host.scope_id and child.free_vars == {"prefix"}
    assert dict(child.free_bindings)["prefix"] == dict(host.cell_bindings)["prefix"]
    captures = {stmt.source: stmt.target for stmt in host.stmts if isinstance(stmt, ir.IRCopyVar)}
    calls = {stmt.func_var: stmt for stmt in host.stmts if isinstance(stmt, ir.IRCallStmt)}
    wrap, acquire, side_call = (calls[captures[name]] for name in ("wrapper", "acquire", "side"))
    build = calls["<listcomp>"]
    (combine,) = [stmt for stmt in host.stmts if isinstance(stmt, ops.IRBinOp)]
    (place,) = [stmt for stmt in host.stmts if isinstance(stmt, ops.IRAugAssign)]
    (getter,) = [stmt for stmt in host.stmts if isinstance(stmt, ir.IRLoadAttr)]
    (setter,) = [stmt for stmt in host.stmts if isinstance(stmt, ir.IRStoreAttr)]
    assert getter.base_var == setter.base_var == captures["holder"]
    assert combine.op is ops.BinOpKind.ADD and place.op is ops.BinOpKind.ADD
    expected_vars = (
        (side_call.target, wrap.target) if side_first else (wrap.target, side_call.target)
    )
    assert (combine.left_var, combine.right_var) == expected_vars
    assert (place.base_var, place.rhs_var, setter.value_var) == (
        getter.target,
        combine.target,
        place.target,
    )
    assert wrap.pos_args == ((build.target, False),)
    order = (side_call, acquire, build, wrap) if side_first else (acquire, build, wrap, side_call)
    for prev, following in pairwise((getter, *order, combine, place, setter)):
        assert prev.stmt_id < following.stmt_id
    cfg = graphs[scopes.index(host)]
    for step in (*order, combine, place):
        failure = cfg.succs(BlockId(step.stmt_id), EdgeChannel.EXCEPTION)
        assert {edge.dst for edge in failure} == {cfg.uncaught_exc_exit_block}


@pytest.mark.parametrize(
    "source, change_tail",
    [
        ("def run():\n    result += wrap([x for x in rows]) + suffix()", True),
        ("def run():\n    result += wrap([x for x in rows]) + wrap([x for x in rows])", False),
        ("result += [x for x in rows] + suffix()", False),
    ],
)
def test_composed_eager_update_rejects_unproved_region_or_host(
    source: str, change_tail: bool
) -> None:
    tac = TACLoweringPass().lower_module(ast.parse(source))
    if change_tail:
        (tail,) = (
            node for node in ast.walk(tac) if isinstance(node, ast.Name) and node.id == "suffix"
        )
        tail.id = "different"
    residuals = []

    def residual(node: ast.AST, location: tuple[StmtId, SourceSpan], kind: str) -> ir.IRCallStmt:
        residuals.append(kind)
        return ir.IRCallStmt(*location, None, "$opaque_SyntaxResidual", (), ())

    scopes, _ = IRAndCFGBuilder(residual).build_module("sample.py", "sample", source, tac)
    assert residuals == ["AugAssign"]
    assert not any(unit.is_comprehension for unit in scopes)


@pytest.mark.parametrize(
    ("fails", "rebinds", "arity"),
    [(False, True, 2), (True, False, 2), (True, True, 2), (False, False, 1)],
)
def test_module_eager_rhs_preserves_old_binding_until_normal_store(
    tmp_path: Path, fails: bool, rebinds: bool, arity: int
) -> None:
    rows = [("first", "tag"), ("second", "tag")[:arity]]
    source = f"""\
key = "module key"
events = []
values = {rows!r}
original = values
replacement = [("other", "rows")]
def payload(item, kind):
    global values
    events.append((key, item, kind))
    if {rebinds!r} and item == "first":
        values = replacement
    if {fails!r} and item == "second":
        raise StopIteration
    return item.upper(), kind
try:
    values += [payload(key, kind) for key, kind in values]
except StopIteration:
    caught = "payload"
except ValueError:
    caught = "unpack"
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    native = run_path(str(path))
    completes = not fails and arity == 2
    calls = [("module key", entry[0], entry[1]) for entry in rows if len(entry) == 2]
    assert native["events"] == calls
    assert native["key"] == "module key" and "kind" not in native
    assert native["original"] == rows + ([("FIRST", "tag"), ("SECOND", "tag")] if completes else [])
    expected = "replacement" if fails and rebinds else "original"
    assert native["values"] is native[expected]
    assert native.get("caught") == ("payload" if fails else "unpack" if arity == 1 else None)

    original = ast.parse(source)
    scopes, cfgs = IRAndCFGBuilder().build_module(
        "fixture.py", "fixture", source, TACLoweringPass().lower_module(original)
    )
    host, _, child = scopes
    assert child.parent_scope_id == host.scope_id and child.is_comprehension
    assert child.local_vars >= {".0", "key", "kind"} and not child.free_vars
    assert child.global_vars == {"payload"}
    assert "key" in host.local_vars and "kind" not in host.local_vars
    assert "key" in host.global_vars and "kind" not in host.global_vars
    (advance,) = [stmt for stmt in child.stmts if isinstance(stmt, ops.IRUnaryOp)]
    (unpack,) = [stmt for stmt in child.stmts if isinstance(stmt, ops.IRUnpackSeq)]
    assert advance.op is ops.UnaryOpKind.ITER_NEXT and advance.target == unpack.source_var
    assert [edge.dst for edge in cfgs[2].succs(BlockId(unpack.stmt_id), EdgeChannel.EXCEPTION)] == [
        cfgs[2].uncaught_exc_exit_block
    ]

    (inplace,) = [stmt for stmt in host.stmts if isinstance(stmt, ops.IRAugAssign)]
    (load,) = [
        stmt
        for stmt in host.stmts
        if isinstance(stmt, ir.IRCopyVar) and stmt.target == inplace.base_var
    ]
    (iterator,) = [stmt for stmt in host.stmts if isinstance(stmt, ops.IRUnaryOp)]
    (define,) = [
        stmt
        for stmt in host.stmts
        if isinstance(stmt, ir.IRFuncDef) and stmt.child_scope_id == child.scope_id
    ]
    (invoke,) = [
        stmt
        for stmt in host.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == define.target_var
    ]
    assert load.source == inplace.target == "values"
    assert load.stmt_id < iterator.stmt_id < invoke.stmt_id < inplace.stmt_id
    assert invoke.target == inplace.rhs_var and invoke.pos_args == ((iterator.target, False),)
    call_site = BlockId(invoke.stmt_id)
    assert [edge.dst for edge in cfgs[0].succs(call_site, EdgeChannel.NORMAL)] == [
        BlockId(inplace.stmt_id)
    ]
    errors = cfgs[0].succs(call_site, EdgeChannel.EXCEPTION)
    assert errors and all(edge.dst != BlockId(inplace.stmt_id) for edge in errors)


@pytest.mark.parametrize("fails", [False, True])
def test_module_wrapped_eager_formatting_precedes_inplace_fallback(fails: bool) -> None:
    source = f"fails = {fails!r}\n" + dedent("""
        events = []
        class Original:
            def __iadd__(self, rhs):
                events.append(("inplace", rhs))
                return NotImplemented
            def __add__(self, rhs):
                events.append(("binary", rhs))
                return rhs
        class Key:
            def __format__(self, spec):
                events.append(("format", spec))
                return "key"
        class Label:
            pass
        class Value:
            def __getattribute__(self, name):
                if name == "__class__":
                    events.append("class lookup")
                    if fails:
                        raise StopIteration("payload")
                    return Label
                return object.__getattribute__(self, name)
        class Rows:
            def items(self):
                global output
                events.append("items")
                output = "rebound"
                return [(Key(), Value())]
        key = "outer"
        output = Original()
        try:
            output += "|".join([f"<{key}:{val.__class__.__name__.lower()}>"
                                for key, val in Rows().items()])
        except StopIteration:
            events.append("payload escaped")
        """)
    native: dict[str, object] = {}
    exec(compile(source, "<authored eager formatting>", "exec"), native)
    prefix = ["items", ("format", ""), "class lookup"]
    if fails:
        assert native["output"] == "rebound"
        assert native["events"] == [*prefix, "payload escaped"]
    else:
        assert native["output"] == "<key:label>"
        assert native["events"] == [*prefix, ("inplace", "<key:label>"), ("binary", "<key:label>")]
    assert native["key"] == "outer" and "val" not in native

    prepared = TACLoweringPass().lower_module(ast.parse(source))
    units, graphs = IRAndCFGBuilder().build_module("sample.py", "sample", source, prepared)
    root, root_cfg = units[0], graphs[0]
    (child,) = (unit for unit in units if unit.is_comprehension)
    child_cfg = graphs[units.index(child)]
    assert child.parent_scope_id == root.scope_id
    assert child.local_vars >= {".0", "key", "val"} and not child.free_vars
    assert "key" in root.local_vars and "val" not in root.local_vars | root.global_vars
    (old,) = (
        stmt for stmt in root.stmts if isinstance(stmt, ir.IRCopyVar) and stmt.source == "output"
    )
    (join,) = (
        stmt for stmt in root.stmts if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name == "join"
    )
    (items,) = (
        stmt for stmt in root.stmts if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name == "items"
    )
    (apply_join,) = (
        stmt
        for stmt in root.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == join.target
    )
    (invoke,) = (
        stmt
        for stmt in root.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "<listcomp>"
    )
    (update,) = (stmt for stmt in root.stmts if isinstance(stmt, ops.IRAugAssign))
    assert (
        old.may_read_unbound
        and update.base_var == old.target
        and update.rhs_var == apply_join.target
    )
    assert apply_join.pos_args == ((invoke.target, False),)
    assert (
        old.stmt_id
        < join.stmt_id
        < items.stmt_id
        < invoke.stmt_id
        < apply_join.stmt_id
        < update.stmt_id
    )
    fields = [
        stmt
        for stmt in child.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "$opaque_FormattedValue"
    ]
    names = [
        stmt
        for stmt in child.stmts
        if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name != "append"
    ]
    assert [stmt.attr_name for stmt in names] == ["__class__", "__name__", "lower"]
    first, last = fields
    (lowering,) = (
        stmt
        for stmt in child.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == names[-1].target
    )
    assert first.pos_args == (("key", False),) and last.pos_args == ((lowering.target, False),)
    assert first.stmt_id < names[0].stmt_id < lowering.stmt_id < last.stmt_id
    for stmt in (*fields, *names, lowering):
        assert {
            edge.dst for edge in child_cfg.succs(BlockId(stmt.stmt_id), EdgeChannel.EXCEPTION)
        } == {
            child_cfg.uncaught_exc_exit_block,
        }
    for stmt in (join, invoke, apply_join):
        edges = root_cfg.succs(BlockId(stmt.stmt_id), EdgeChannel.EXCEPTION)
        assert edges and all(edge.dst != BlockId(update.stmt_id) for edge in edges)


@pytest.mark.parametrize("mode", ["skip", "consume", "payload_error"])
def test_deferred_formatting_captures_receiver_and_waits_for_consumption(mode: str) -> None:
    source = f"mode = {mode!r}\n" + dedent("""
        events = []
        class Holder:
            @property
            def value(self):
                events.append("get")
                return "initial:"
            @value.setter
            def value(self, new):
                events.append(("set", new))
        class Field:
            def __format__(self, spec):
                events.append(("format", spec))
                if mode == "payload_error":
                    raise StopIteration("payload")
                return "field"
        class Rows:
            def __iter__(self):
                events.append("iter")
                return iter([Field()])
        def update(receiver):
            prefix = "before"
            def consume(source):
                nonlocal prefix
                prefix = "after"
                events.append("wrapper")
                return "skipped" if mode == "skip" else next(source)
            receiver.value += consume(f"{prefix}:{item}" for item in Rows())
        try:
            update(Holder())
        except RuntimeError:
            events.append("runtime error")
        """)
    native: dict[str, object] = {}
    exec(compile(source, "<authored deferred formatting>", "exec"), native)
    expected = {
        "skip": [("set", "initial:skipped")],
        "consume": [("format", ""), ("set", "initial:after:field")],
        "payload_error": [("format", ""), "runtime error"],
    }
    assert native["events"] == ["get", "iter", "wrapper", *expected[mode]]
    prepared = TACLoweringPass().lower_module(ast.parse(source))
    units, graphs = IRAndCFGBuilder().build_module("sample.py", "sample", source, prepared)
    (host,) = (scope for scope in units if scope.qualname == "sample.update")
    (child,) = (scope for scope in units if scope.is_comprehension)
    assert child.parent_scope_id == host.scope_id and child.eager_call_owner is None
    assert child.free_vars == {"prefix"} and child.local_vars >= {".0", "item"}
    assert dict(child.free_bindings)["prefix"] == dict(host.cell_bindings)["prefix"]
    (getter,) = (
        stmt for stmt in host.stmts if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name == "value"
    )
    (setter,) = (stmt for stmt in host.stmts if isinstance(stmt, ir.IRStoreAttr))
    (create,) = (
        stmt
        for stmt in host.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.generator_body == child.scope_id
    )
    (update,) = (stmt for stmt in host.stmts if isinstance(stmt, ops.IRAugAssign))
    (apply,) = (
        stmt
        for stmt in host.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.target == update.rhs_var
    )
    assert getter.base_var == setter.base_var and getter.target == update.base_var
    assert apply.pos_args == ((create.target, False),)
    assert getter.stmt_id < create.stmt_id < apply.stmt_id < update.stmt_id < setter.stmt_id
    assert all(
        not isinstance(stmt, ir.IRCallStmt) or stmt.func_var != "$opaque_FormattedValue"
        for stmt in host.stmts
    )
    formatted = [
        stmt
        for stmt in child.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "$opaque_FormattedValue"
    ]
    assert [stmt.pos_args for stmt in formatted] == [(("prefix", False),), (("item", False),)]
    (advance,) = (stmt for stmt in child.stmts if isinstance(stmt, ops.IRUnaryOp))
    (yielded,) = (stmt for stmt in child.stmts if isinstance(stmt, ir.IRYieldStmt))
    assert (
        advance.op is ops.UnaryOpKind.ITER_NEXT
        and advance.stmt_id < formatted[0].stmt_id < formatted[1].stmt_id < yielded.stmt_id
    )
    child_cfg = graphs[units.index(child)]
    assert all(
        {edge.dst for edge in child_cfg.succs(BlockId(stmt.stmt_id), EdgeChannel.EXCEPTION)}
        == {
            child_cfg.uncaught_exc_exit_block,
        }
        for stmt in formatted
    )


@pytest.mark.parametrize("payload", ('f"{item!r}"', 'f"{item:{spec()}}"'))
@pytest.mark.parametrize("eager", [False, True])
def test_wrapped_formatted_update_declines_explicit_conversion_or_spec(
    payload: str, eager: bool,
) -> None:
    rhs = f"[{payload} for _, item in rows]" if eager else f"{payload} for item in rows"
    source = f'output += "|".join({rhs})\n'
    residuals = []

    def residual(node: ast.AST, location: tuple[StmtId, SourceSpan], kind: str) -> ir.IRCallStmt:
        residuals.append(kind)
        return ir.IRCallStmt(*location, None, "$opaque_SyntaxResidual", (), ())

    prepared = TACLoweringPass().lower_module(ast.parse(source))
    units, _ = IRAndCFGBuilder(residual).build_module("sample.py", "sample", source, prepared)
    assert residuals == ["AugAssign"]
    assert not any(scope.is_comprehension for scope in units)


@pytest.mark.parametrize(
    "source",
    [
        "class Host:\n    values += [f(x, y) for x, y in rows]",
        "async def host():\n    values += [f(x, y) for x, y in rows]",
        "values += [f(x, y) for x, y in rows if allowed(x)]",
        "values += wrapped([f(x, y) for x, y in rows])",
        "holder.values += [f(x, y) for x, y in rows]",
        "values += [f(x, locals()) for x, y in rows]",
        "values += [f(x) for x in rows]",
    ],
)
def test_module_eager_rhs_rejects_unsupported_hosts_or_capture(source: str) -> None:
    residuals = []

    def residual(node: ast.AST, location: tuple[StmtId, SourceSpan], kind: str) -> ir.IRCallStmt:
        residuals.append(kind)
        return ir.IRCallStmt(*location, None, "$opaque_SyntaxResidual", (), ())

    tree = ast.parse(source)
    scopes, _ = IRAndCFGBuilder(residual).build_module(
        "fixture.py", "fixture", source, TACLoweringPass().lower_module(tree)
    )
    assert residuals == ["AugAssign"]
    assert not any(scope.is_comprehension for scope in scopes)


def test_eager_rhs_preserves_inherited_cells_and_keyword_filter_order(tmp_path: Path) -> None:
    source = """\
events = []
def record(key, *, local, inherited, flag):
    events.append((key, local, inherited, flag))
    return key
def outer():
    _pythonstan_eager_binding_0 = "grandparent"
    def enclosing():
        def update(rows):
            threshold = 1
            prior = [value for value in (5,)]
            values = []
            values += [
                record(key, local=threshold, inherited=_pythonstan_eager_binding_0, flag=9)
                for key, rank in rows
                if rank > threshold
            ]
            return prior, values, threshold
        return update
    return enclosing()
observed = outer()((("skip", 0), ("take", 2), ("last", 4)))
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    native = run_path(str(path))
    assert native["observed"] == ([5], ["take", "last"], 1)
    assert native["events"] == [("take", 1, "grandparent", 9), ("last", 1, "grandparent", 9)]

    tree = ast.parse(source)
    scopes, cfgs = IRAndCFGBuilder().build_module(
        "fixture.py", "fixture", source, TACLoweringPass().lower_module(tree)
    )
    (outer,) = [scope for scope in scopes if scope.qualname == "fixture.outer"]
    (update,) = [scope for scope in scopes if scope.qualname.endswith(".<locals>.update")]
    (child,) = [scope for scope in scopes if scope.qualname.endswith(".<listcomp>#2")]
    assert child.parent_scope_id == update.scope_id and child.is_comprehension
    free = dict(child.free_bindings)
    assert free == {
        "threshold": dict(update.cell_bindings)["threshold"],
        "_pythonstan_eager_binding_0": dict(outer.cell_bindings)["_pythonstan_eager_binding_0"],
    }
    assert (
        dict(update.free_bindings)["_pythonstan_eager_binding_0"]
        == free["_pythonstan_eager_binding_0"]
    )
    assert child.local_vars >= {".0", "key", "rank"} and child.global_vars == {"record"}
    assert not {"key", "rank"} & update.local_vars

    (compare,) = [stmt for stmt in child.stmts if isinstance(stmt, ops.IRBinOp)]
    (branch,) = [stmt for stmt in child.stmts if isinstance(stmt, ir.IRJumpCond)]
    (call,) = [
        stmt
        for stmt in child.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.stmt_id not in child.compiler_only_dispatch_ids
    ]
    assert compare.target == branch.cond_var and compare.stmt_id < branch.stmt_id < call.stmt_id
    assert [name for name, _ in call.kw_args] == ["local", "inherited", "flag"]
    graph = next(graph for graph in cfgs if graph.scope_id == child.scope_id)
    assert {
        edge.guard_polarity for edge in graph.succs(BlockId(branch.stmt_id), EdgeChannel.NORMAL)
    } == {
        False,
        True,
    }


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("[record(k) for k in (1, 2) if 0 < k < 2]", [1]),
        ("[record(k + rank) for k in (1, 2) for rank in (10, 20)]", [11, 21, 12, 22]),
        ("[record(k + rank) for [k, rank] in ((1, 2),)]", [3]),
        ("[record(k) for k, k in ((1, 2),)]", [2]),
        ("locals()['wrap']([record(k) for k in (1, 2)])", [1, 2]),
    ],
)
def test_eager_rhs_refusal_keeps_adjacent_supported_statements(
    tmp_path: Path, expression: str, expected: list[int]
) -> None:
    source = f"""\
events = []
def record(value):
    events.append(value)
    return value
def update(wrap):
    values = []
    values += {expression}
    later = []
    later += [record(k) for k in (9,)]
    return values, later
observed = update(lambda values: values)
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    native = run_path(str(path))
    assert native["observed"] == (expected, [9])
    assert native["events"] == [*expected, 9]

    tree = ast.parse(source)
    residuals = []

    def residual(node: ast.AST, location: tuple[StmtId, SourceSpan], kind: str) -> ir.IRCallStmt:
        residuals.append((kind, location[1]))
        return ir.IRCallStmt(*location, None, "$opaque_SyntaxResidual", (), ())

    scopes, _ = IRAndCFGBuilder(residual).build_module(
        "fixture.py", "fixture", source, TACLoweringPass().lower_module(tree)
    )
    unsupported, supported = sorted(
        (node for node in ast.walk(tree) if isinstance(node, ast.AugAssign)),
        key=lambda node: node.lineno,
    )
    assert residuals == [("AugAssign", extract_ast_span(unsupported, "fixture.py"))]
    (child,) = [scope for scope in scopes if scope.is_comprehension]
    assert child.qualname.endswith(".<listcomp>#2")
    assert all(stmt.span.start_line == supported.lineno for stmt in child.stmts)


def test_deferred_augmented_unpack_and_outer_call_order_match_native(tmp_path: Path) -> None:
    source = dedent("""
        import builtins
        events = []

        def replaced(items):
            raise AssertionError("loaded the callable after evaluating its argument")

        def enumerate(items):
            events.append("enumerate")
            return builtins.enumerate(items)

        def sum(items):
            events.append("sum")
            return builtins.sum(items)

        class Pixels:
            def histogram(self):
                global enumerate, sum
                events.append("histogram")
                enumerate = replaced
                sum = replaced
                return (3, 4)

        def update(total, pixels):
            total += sum(index * number for index, number in enumerate(pixels.histogram()))
            return total

        observed = update(8, Pixels())
        """)
    path = tmp_path / "sample.py"
    path.write_text(source)
    native = run_path(str(path))
    assert native["observed"] == 12 and native["events"] == ["histogram", "enumerate", "sum"]
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert not output.syntax_residuals
    scopes = {unit.qualname: unit for unit in (
        output.sym_index.get_scope_unit(sid) for sid in output.sym_index.scope_ids_in_project()
    )}
    host = scopes["sample.update"]
    region, = [stmt for stmt in host.stmts if isinstance(stmt, ops.IRAugAssign)]
    captures = {stmt.source: stmt for stmt in host.stmts if isinstance(stmt, ir.IRCopyVar)}
    creation, = [
        stmt for stmt in host.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.generator_body is not None
    ]
    wrapper, = [
        stmt for stmt in host.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == captures["sum"].target
    ]
    outer, = [
        stmt for stmt in host.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == captures["enumerate"].target
    ]
    lookup, = [
        stmt for stmt in host.stmts
        if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name == "histogram"
    ]
    assert captures["total"].may_read_unbound
    assert captures["total"].stmt_id < captures["sum"].stmt_id < captures["enumerate"].stmt_id
    assert captures["enumerate"].stmt_id < lookup.stmt_id < outer.stmt_id < creation.stmt_id
    assert creation.stmt_id < wrapper.stmt_id < region.stmt_id
    body = scopes["sample.update.<locals>.<genexpr>"]
    assert body.scope_id == creation.generator_body and body.parent_scope_id == host.scope_id
    unpack, = [stmt for stmt in body.stmts if isinstance(stmt, ops.IRUnpackSeq)]
    product, = [stmt for stmt in body.stmts if isinstance(stmt, ops.IRBinOp)]
    assert product.op is ops.BinOpKind.MUL and unpack.stmt_id < product.stmt_id
    graph = output.sym_index.get_cfg(body.scope_id)
    for stmt in (unpack, product):
        assert {edge.dst for edge in graph.succs(
            BlockId(stmt.stmt_id), EdgeChannel.EXCEPTION
        )} == {graph.uncaught_exc_exit_block}


@pytest.mark.parametrize(
    ("wrapper", "item", "payload", "items", "typed"),
    [
        ("sum", "entry", 'entry["size"]', "entries", ir.IRLoadSubscr),
        ("tuple", "value", "type(value)", "values", ir.IRCallStmt),
        ("box", "item", "callback(item)", "get(callback())", ir.IRCallStmt),
    ],
)
def test_deferred_wrappers_retain_their_source_payload(
    wrapper: str, item: str, payload: str, items: str, typed: type,
) -> None:
    source = f"def update(total):\n    total += {wrapper}({payload} for {item} in {items})\n"
    prepared = TACLoweringPass().lower_module(ast.parse(source))
    scopes, _ = IRAndCFGBuilder().build_module("sample.py", "sample", source, prepared)
    actual, = [scope for scope in scopes if scope.is_comprehension]
    matched, = [stmt for stmt in actual.stmts if isinstance(stmt, typed)]
    yielded, = [stmt for stmt in actual.stmts if isinstance(stmt, ir.IRYieldStmt)]
    assert matched.stmt_id < yielded.stmt_id


def test_next_resumes_deferred_payload_inside_augmented_rhs(tmp_path: Path) -> None:
    source = dedent("""
        calls = []

        def callback(item):
            calls.append(item)
            return item + 1

        def update(total, items):
            total += next(callback(item) for item in items)
            return total

        observed = update(10, (3, 7))
        """)
    path = tmp_path / "sample.py"
    path.write_text(source)
    native = run_path(str(path))
    assert (native["observed"], native["calls"]) == (14, [3])
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    assert not output.syntax_residuals
    raw = output.pt_solver.call_edges_by_statement()
    assert any(edge.callee_qualname == "sample.update.<locals>.<genexpr>" for _, edge in raw)
    assert any(edge.caller_scope == "sample.update.<locals>.<genexpr>"
               and edge.callee_qualname == "sample.callback" for _, edge in raw)


@pytest.mark.parametrize(
    ("failure", "outcome", "events"),
    [
        ("none", "base[ab]", ["read", "lookup", "acquire", "iter", "consume", "a", "b", "write"]),
        ("lookup", "base", ["read", "lookup"]),
        ("iter", "base", ["read", "lookup", "acquire", "iter"]),
        ("payload", "base", ["read", "lookup", "acquire", "iter", "consume", "a"]),
    ],
)
def test_deferred_attribute_update_and_nested_calls_keep_native_order(
    tmp_path: Path, failure: str, outcome: str, events: list[str],
) -> None:
    source = (
        f"failure = {failure!r}\n"
        + dedent("""
        events = []
        class Output:
            stored = 'base'
            @property
            def text(self):
                events.append('read')
                return self.stored
            @text.setter
            def text(self, value):
                events.append('write')
                self.stored = value
        class Item:
            def __init__(self, value):
                self.value = value
            @property
            def payload(self):
                events.append(self.value)
                if failure == 'payload':
                    raise LookupError('payload')
                return self.value
        class Items:
            def __iter__(self):
                events.append('iter')
                if failure == 'iter':
                    raise LookupError('iteration')
                return iter((Item('a'), Item('b')))
        def acquire():
            events.append('acquire')
            return Items()
        class Consumer:
            @property
            def consume(self):
                events.append('lookup')
                if failure == 'lookup':
                    raise LookupError('lookup')
                def run(items):
                    events.append('consume')
                    return ''.join(items)
                return run
        def update(receiver, consumer):
            try:
                receiver.text += (
                    '[' + consumer.consume(item.payload for item in acquire()).strip() + ']'
                )
            except LookupError:
                return receiver.stored
            return receiver.stored
        observed = update(Output(), Consumer())
        """)
    )
    path = tmp_path / "sample.py"
    path.write_text(source)
    native = run_path(str(path))
    assert native["observed"] == outcome and native["events"] == events
    result = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert not result.syntax_residuals
    index = result.sym_index
    scopes = {
        unit.qualname: unit
        for unit in map(index.get_scope_unit, index.scope_ids_in_project())
    }
    host = scopes["sample.update"]
    graph = index.get_cfg(host.scope_id)
    operation, = [stmt for stmt in host.stmts if isinstance(stmt, ops.IRAugAssign)]
    reads = [
        stmt for stmt in host.stmts
        if operation.span.start_line <= stmt.span.start_line <= operation.span.end_line
    ]
    old, consumer, stripped = [stmt for stmt in reads if isinstance(stmt, ir.IRLoadAttr)]
    store, = [stmt for stmt in reads if isinstance(stmt, ir.IRStoreAttr)]
    acquisition, creation, call, trim = [stmt for stmt in reads if isinstance(stmt, ir.IRCallStmt)]
    iter_init, = [stmt for stmt in reads if isinstance(stmt, ops.IRUnaryOp)]
    assert (old.attr_name, consumer.attr_name, stripped.attr_name) == ("text", "consume", "strip")
    assert old.base_var == store.base_var and old.target == operation.base_var
    assert operation.target == store.value_var
    assert call.func_var == consumer.target and call.pos_args == ((creation.target, False),)
    assert trim.func_var == stripped.target and stripped.base_var == call.target
    assert iter_init.operand_var == acquisition.target
    assert creation.pos_args == ((iter_init.target, False),)
    ordered = (
        old, consumer, acquisition, iter_init, creation, call, stripped, trim, operation, store,
    )
    assert all(left.stmt_id < right.stmt_id for left, right in pairwise(ordered))
    for stmt in (old, consumer, acquisition, iter_init, call, stripped, trim, operation, store):
        assert any(edge.caught_exc_names == ("LookupError",) for edge in
                   graph.succs(BlockId(stmt.stmt_id), EdgeChannel.EXCEPTION))
    body = scopes["sample.update.<locals>.<genexpr>"]
    payload, = [stmt for stmt in body.stmts if isinstance(stmt, ir.IRLoadAttr)]
    yielded, = [stmt for stmt in body.stmts if isinstance(stmt, ir.IRYieldStmt)]
    assert body.scope_id == creation.generator_body
    assert payload.attr_name == "payload" and yielded.yielded_var == payload.target


def test_next_resumes_deferred_attribute_payload_inside_nested_augment(tmp_path: Path) -> None:
    source = dedent("""
        events = []
        class Item:
            def __init__(self, label):
                self.label = label
            @property
            def payload(self):
                events.append(self.label)
                return self.label
        def update(old, items):
            old += "[" + next(item.payload for item in items).strip() + "]"
            return old
        observed = update("result", (Item(" a "), Item("b")))
        """)
    path = tmp_path / "sample.py"
    path.write_text(source)
    native = run_path(str(path))
    assert (native["observed"], native["events"]) == ("result[a]", [" a "])
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    assert not output.syntax_residuals
    raw = output.pt_solver.call_edges_by_statement()
    assert any(edge.callee_qualname == "sample.update.<locals>.<genexpr>" for _, edge in raw)


@pytest.mark.parametrize(("operator", "result", "calls"), [
    ("is not", "clip_tokenx0", ["token"]),
    ("is", "clip_None", []),
])
def test_deferred_augmented_filter_uses_native_none_identity(
    tmp_path: Path, operator: str, result: str, calls: list[str],
) -> None:
    source = dedent(f"""
        calls = []
        class Token:
            def __bool__(self):
                raise AssertionError("runtime truth should not be consulted")
            def __eq__(self, other):
                raise AssertionError("runtime equality should not be consulted")
            def __str__(self):
                calls.append("token")
                return "token"
        def update(width, custom, height):
            suffix = "clip"
            suffix += "_%s" % "x".join(
                str(x) for x in [width, custom, height] if x {operator} None
            )
            return suffix
        observed = update(None, Token(), 0)
        """)
    path = tmp_path / "sample.py"
    path.write_text(source)
    native = run_path(str(path))
    assert (native["observed"], native["calls"]) == (result, calls)
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False,
    )
    assert not output.syntax_residuals
    index = output.sym_index
    body, = [index.get_scope_unit(sid) for sid in index.scope_ids_in_project()
             if index.get_scope_unit(sid).is_comprehension]
    graph = index.get_cfg(body.scope_id)
    tested, = [stmt for stmt in body.stmts if isinstance(stmt, ops.IRBinOp)]
    conditional, = [stmt for stmt in body.stmts if isinstance(stmt, ir.IRJumpCond)]
    render, = [stmt for stmt in body.stmts if isinstance(stmt, ir.IRCallStmt)]
    emitted, = [stmt for stmt in body.stmts if isinstance(stmt, ir.IRYieldStmt)]
    expected_operator = ops.BinOpKind.IS_NOT if operator == "is not" else ops.BinOpKind.IS
    assert tested.op is expected_operator and tested.left_var == "x"
    assert conditional.cond_var == tested.target and tested.stmt_id < conditional.stmt_id
    position = {stmt.stmt_id: i for i, stmt in enumerate(body.stmts)}
    assert position[conditional.true_target] < position[render.stmt_id] < position[emitted.stmt_id]
    assert position[emitted.stmt_id] < position[conditional.false_target]
    edges = graph.succs(BlockId(conditional.stmt_id), EdgeChannel.NORMAL)
    assert {edge.guard_polarity for edge in edges} == {True, False}


def test_deferred_augmented_flat_unpack_does_not_expand_ordinary_generator_scope() -> None:
    source = dedent("""
        def ordinary(rows):
            return sum(i * value for i, value in rows)

        def augmented(total, rows):
            total += sum(i * value for i, value in rows)
            return total
        """)
    prepared = TACLoweringPass().lower_module(ast.parse(source))
    scopes, _ = IRAndCFGBuilder().build_module("sample.py", "sample", source, prepared)
    assert tuple(unit.qualname for unit in scopes if unit.is_comprehension) == (
        "sample.augmented.<locals>.<genexpr>",
    )


def test_eager_annotation_call_follows_value_and_uses_its_active_exception_handler() -> None:
    source = (
        "try:\n"
        "    item: annotation() = value()\n"
        "except ValueError:\n"
        "    recover()\n"
        "after()\n"
    )
    prepared = TACLoweringPass().lower_module(ast.parse(source))
    (scope,), (graph,) = IRAndCFGBuilder().build_module("sample.py", "sample", source, prepared)
    calls = {s.func_var: s for s in scope.stmts if isinstance(s, ir.IRCallStmt)}
    value, annotation = calls["value"], calls["annotation"]
    setup, store = (calls[name] for name in ("$opaque_AnnotationSetup", "$opaque_AnnotationStore"))
    assert value.target == "item"
    assert setup.stmt_id < value.stmt_id < annotation.stmt_id < store.stmt_id
    for statement in (value, annotation, store):
        edges = graph.succs(BlockId(statement.stmt_id), EdgeChannel.EXCEPTION)
        assert any(edge.caught_exc_names == ("ValueError",) for edge in edges)
    assert (annotation.target, False) in store.pos_args


def test_eager_annotation_keeps_the_value_name_read_exception() -> None:
    source = "item: annotation() = missing\n"
    prepared = TACLoweringPass().lower_module(ast.parse(source))
    (scope,), (graph,) = IRAndCFGBuilder().build_module("sample.py", "sample", source, prepared)
    read, = [
        s for s in scope.stmts if isinstance(s, ir.IRCopyVar) and s.source == "missing"
    ]
    store, = [
        s for s in scope.stmts if isinstance(s, ir.IRCopyVar) and s.target == "item"
    ]
    annotation, = [
        s for s in scope.stmts if isinstance(s, ir.IRCallStmt) and s.func_var == "annotation"
    ]
    assert read.may_read_unbound and read.stmt_id < store.stmt_id < annotation.stmt_id
    errors = graph.succs(BlockId(read.stmt_id), EdgeChannel.EXCEPTION)
    assert {edge.dst for edge in errors} == {graph.uncaught_exc_exit_block}


@pytest.mark.parametrize("postponed", [False, True])
def test_variable_annotation_scope_and_postponement_match_native(postponed: bool) -> None:
    future = "from __future__ import annotations as feature\n" if postponed else ""
    source = future + dedent("""
        events = []
        def record(name):
            events.append(name)
            return 7
        x: record("module annotation") = record("module value")
        class Container:
            before = record("class start")
            bare: record("class annotation")
            after = record("class end")
        def local():
            x: record("local annotation") = record("local value")
        local()
        """)
    namespace: dict[str, object] = {}
    exec(compile(source, "<authored-annotations>", "exec"), namespace)
    expected = ["module value", "class start", "class end", "local value"]
    if not postponed:
        expected.insert(1, "module annotation")
        expected.insert(3, "class annotation")
    assert namespace["events"] == expected
    prepared = TACLoweringPass().lower_module(ast.parse(source))
    scopes, _ = IRAndCFGBuilder().build_module("sample.py", "sample", source, prepared)
    constants = {
        unit.qualname: {
            stmt.lit_val for stmt in unit.stmts
            if isinstance(stmt, ir.IRAssignConst) and stmt.lit_kind is ir.LiteralKind.STR
        }
        for unit in scopes
    }
    assert "module value" in constants["sample"] and "local value" in constants["sample.local"]
    assert "local annotation" not in constants["sample.local"]
    if postponed:
        assert "module annotation" not in constants["sample"]
        assert "class annotation" not in constants["sample.Container"]
        assert "record('module annotation')" in constants["sample"]
        assert "record('class annotation')" in constants["sample.Container"]
    else:
        assert "module annotation" in constants["sample"]
        assert "class annotation" in constants["sample.Container"]


def test_annotation_short_circuit_has_a_normal_bypass_and_a_raising_rhs() -> None:
    source = "marker: (int and (1 / 0)) = 0\n"
    prepared = TACLoweringPass().lower_module(ast.parse(source))
    (scope,), (graph,) = IRAndCFGBuilder().build_module("sample.py", "sample", source, prepared)
    branch, = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond)]
    division, = [
        stmt for stmt in scope.stmts
        if isinstance(stmt, ops.IRBinOp) and stmt.op is ops.BinOpKind.TRUEDIV
    ]
    assert branch.stmt_id < division.stmt_id
    normal = graph.succs(BlockId(branch.stmt_id), EdgeChannel.NORMAL)
    successors = {edge.guard_polarity: edge.dst for edge in normal}
    assert set(successors) == {True, False}

    def reachable(start: BlockId) -> set[BlockId]:
        pending = [start]
        visited: set[BlockId] = set()
        while pending:
            current = pending.pop()
            if current not in visited:
                visited.add(current)
                pending.extend(edge.dst for edge in graph.succs(current, EdgeChannel.NORMAL))
        return visited

    operation = BlockId(division.stmt_id)
    assert operation in reachable(successors[True])
    assert operation not in reachable(successors[False])
    raised = graph.succs(operation, EdgeChannel.EXCEPTION)
    assert any(edge.dst == graph.uncaught_exc_exit_block for edge in raised)


def test_annotation_evaluation_reaches_the_actual_global_call_binder(tmp_path: Path) -> None:
    source = (
        "def value(): return 7\n"
        "def annotation(): return 'tag'\n"
        "marker: annotation() = value()\n"
    )
    (tmp_path / "sample.py").write_text(source)
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    raw = output.pt_solver.call_edges_by_statement()
    value, = [site for site, edge in raw if edge.callee_qualname == "sample.value"]
    eager, = [site for site, edge in raw if edge.callee_qualname == "sample.annotation"]
    assert value < eager
    assert not output.pt_solver.is_all_callers_closed(
        next(sid for sid in output.sym_index.scope_ids_in_project()
             if output.sym_index.get_scope_unit(sid).qualname == "sample.annotation")
    )


@pytest.mark.parametrize("postponed", [False, True])
def test_private_annotation_keys_use_the_original_enclosing_class(postponed: bool) -> None:
    future = "from __future__ import annotations\n" if postponed else ""
    source = future + dedent("""
        __module_key: int = 5

        class __Outer:
            __outer_key: int = 7

            class ___Inner:
                __secret: str = "ok"
                __stable__: int
                public: int = 3

        class ____:
            __key: int

        result = (
            list(__annotations__),
            list(__Outer.__annotations__),
            list(__Outer._Outer___Inner.__annotations__),
            list(____.__annotations__),
        )
        """)
    native: dict[str, object] = {}
    exec(compile(source, "<authored annotation names>", "exec"), native)
    prepared = TACLoweringPass().lower_module(ast.parse(source))
    scopes, _ = IRAndCFGBuilder().build_module("sample.py", "sample", source, prepared)
    names: list[list[object]] = []
    for scope in scopes:
        constants = {s.target: s.lit_val for s in scope.stmts if isinstance(s, ir.IRAssignConst)}
        names.append([
            constants[s.pos_args[0][0]] for s in scope.stmts
            if isinstance(s, ir.IRCallStmt) and s.func_var == "$opaque_AnnotationStore"
        ])
    assert tuple(names) == native["result"] == (
        ["__module_key"],
        ["_Outer__outer_key"],
        ["_Inner__secret", "__stable__", "public"],
        ["__key"],
    )


def test_opaque_annotation_store_passes_the_private_key_to_its_exceptional_path() -> None:
    source = dedent("""
        events = []
        class Registry(dict):
            def __setitem__(self, name, value):
                events.append(name)
                if name == "_Guard__rank":
                    raise LookupError(name)
        try:
            class Guard:
                __annotations__ = Registry()
                __rank: int = 7
        except LookupError:
            events.append("caught")
        """)
    native: dict[str, object] = {}
    exec(compile(source, "<authored annotation registry>", "exec"), native)
    assert native["events"] == ["_Guard__rank", "caught"]
    prepared = TACLoweringPass().lower_module(ast.parse(source))
    scopes, graphs = IRAndCFGBuilder().build_module("sample.py", "sample", source, prepared)
    guard_idx, = [i for i, scope in enumerate(scopes) if scope.qualname == "sample.Guard"]
    guard, graph = scopes[guard_idx], graphs[guard_idx]
    store, = [
        node for node in guard.stmts
        if isinstance(node, ir.IRCallStmt) and node.func_var == "$opaque_AnnotationStore"
    ]
    key, = [
        node.lit_val for node in guard.stmts
        if isinstance(node, ir.IRAssignConst) and node.target == store.pos_args[0][0]
    ]
    assert key == "_Guard__rank"
    errors = graph.succs(BlockId(store.stmt_id), EdgeChannel.EXCEPTION)
    assert {edge.dst for edge in errors} == {graph.uncaught_exc_exit_block}


@pytest.mark.parametrize(
    ("mode", "result", "last"),
    [
        ("consume", "base-a", "a"),
        ("retain", "base-retained", "consume"),
        ("bound", "base", "upper"),
        ("subscript", "base", ("original", 1, 4, 2)),
        ("iterator", "base", "iterator"),
        ("payload", "base", "a"),
    ],
)
def test_deferred_slice_acquires_iterator_after_ordered_receiver_and_bounds(
    tmp_path: Path, mode: str, result: str, last: object,
) -> None:
    source = f"mode = {mode!r}\n" + dedent("""
        events = []
        class Rows:
            def __iter__(self):
                events.append("iterator")
                if mode == "iterator":
                    raise LookupError("iterate")
                return iter(("a", "b"))
        class Source:
            def __init__(self, label):
                self.label = label
            def __getitem__(self, key):
                events.append((self.label, key.start, key.stop, key.step))
                if mode == "subscript":
                    raise LookupError("subscript")
                return Rows()
        selected = Source("original")
        class Registry:
            @property
            def active(self):
                events.append("receiver")
                return selected
        class Consumer:
            @property
            def consume(self):
                events.append("lookup")
                def invoke(bindings):
                    events.append("consume")
                    return "retained" if mode == "retain" else next(bindings)
                return invoke
        def lower():
            global selected
            selected = Source("replacement")
            events.append("lower")
            return 1
        def upper():
            events.append("upper")
            if mode == "bound":
                raise LookupError("bound")
            return 4
        def stride():
            events.append("stride")
            return 2
        def render(item):
            events.append(item)
            if mode == "payload":
                raise LookupError("payload")
            return item
        def update(registry, consumer):
            target = "base"
            try:
                target += "-" + consumer.consume(
                    render(part) for part in registry.active[lower():upper():stride()]
                )
            except LookupError:
                pass
            return target
        observed = update(Registry(), Consumer())
        """)
    path = tmp_path / "fixture.py"
    path.write_text(source)
    native = run_path(str(path))
    ordered_events = [
        "lookup", "receiver", "lower", "upper", "stride",
        ("original", 1, 4, 2), "iterator", "consume", "a",
    ]
    assert native["observed"] == result
    assert native["events"] == ordered_events[:ordered_events.index(last) + 1]

    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False,
    )
    assert not output.syntax_residuals
    index = output.sym_index
    scopes = {
        unit.qualname: unit
        for unit in map(index.get_scope_unit, index.scope_ids_in_project())
    }
    host = scopes["fixture.update"]
    operation, = [stmt for stmt in host.stmts if isinstance(stmt, ops.IRAugAssign)]
    steps = [
        stmt for stmt in host.stmts
        if operation.span.start_line <= stmt.span.start_line <= operation.span.end_line
    ]
    old, = [stmt for stmt in steps if isinstance(stmt, ir.IRCopyVar) and stmt.source == "target"]
    lookup, receiver = [stmt for stmt in steps if isinstance(stmt, ir.IRLoadAttr)]
    begin, end, step, creation, invoke = [stmt for stmt in steps if isinstance(stmt, ir.IRCallStmt)]
    key, = [stmt for stmt in steps if isinstance(stmt, ir.IRAllocObj)]
    subscript, = [stmt for stmt in steps if isinstance(stmt, ir.IRLoadSubscr)]
    acquire, = [stmt for stmt in steps if isinstance(stmt, ops.IRUnaryOp)]
    combine, = [stmt for stmt in steps if isinstance(stmt, ops.IRBinOp)]
    assert (lookup.attr_name, receiver.attr_name) == ("consume", "active")
    assert key.alloc_kind == "slice" and key.elem_vars == (begin.target, end.target, step.target)
    assert (subscript.base_var, subscript.index_var) == (receiver.target, key.target)
    assert (acquire.op, acquire.operand_var) == (ops.UnaryOpKind.ITER_INIT, subscript.target)
    assert creation.pos_args == ((acquire.target, False),)
    assert invoke.func_var == lookup.target and invoke.pos_args == ((creation.target, False),)
    assert (combine.op, combine.right_var) == (ops.BinOpKind.ADD, invoke.target)
    assert (operation.base_var, operation.rhs_var) == (old.target, combine.target)
    order = (old, lookup, receiver, begin, end, step, key, subscript, acquire, creation,
             invoke, combine, operation)
    assert all(left.stmt_id < right.stmt_id for left, right in pairwise(order))
    graph = index.get_cfg(host.scope_id)
    for stmt in (old, lookup, receiver, begin, end, step, subscript, acquire, invoke, combine):
        assert any(edge.caught_exc_names == ("LookupError",) for edge in
                   graph.succs(BlockId(stmt.stmt_id), EdgeChannel.EXCEPTION))

    body = scopes["fixture.update.<locals>.<genexpr>"]
    assert creation.generator_body == body.scope_id
    payload, = [stmt for stmt in body.stmts if isinstance(stmt, ir.IRCallStmt)]
    advance, = [stmt for stmt in body.stmts if isinstance(stmt, ops.IRUnaryOp)]
    emitted, = [stmt for stmt in body.stmts if isinstance(stmt, ir.IRYieldStmt)]
    assert payload.func_var == "render" and emitted.yielded_var == payload.target
    assert advance.op is ops.UnaryOpKind.ITER_NEXT and advance.operand_var == ".0"
    body_graph = index.get_cfg(body.scope_id)
    assert any(edge.caught_exc_names == ("builtins.StopIteration",) for edge in
               body_graph.succs(BlockId(advance.stmt_id), EdgeChannel.EXCEPTION))
    payload_errors = body_graph.succs(BlockId(payload.stmt_id), EdgeChannel.EXCEPTION)
    assert {edge.dst for edge in payload_errors} == {body_graph.uncaught_exc_exit_block}


@pytest.mark.parametrize(("mode", "result", "effects"), [
    ("render", "base", ["iter", "lookup"]),
    ("mapping", "base", ["iter", "lookup", "keys", "key"]),
    ("duplicate", "base", ["iter", "lookup", "keys", "key"]),
    ("ok", "base-x", ["iter", "lookup", "keys", "key", "call"]),
])
def test_eager_keyword_mapping_expands_after_callee_and_before_call(
    tmp_path: Path, mode: str, result: str, effects: list[str],
) -> None:
    source = f"mode = {mode!r}\n" + dedent("""
        events = []
        class Source:
            def __iter__(self):
                events.append("iter")
                return iter(("x",))
        class Mapping:
            def keys(self):
                events.append("keys")
                return ["item" if mode == "duplicate" else "prefix"]
            def __getitem__(self, key):
                events.append("key")
                if mode == "mapping":
                    raise LookupError(key)
                return "-"
        class Renderer:
            @property
            def render(self):
                events.append("lookup")
                if mode == "render":
                    raise LookupError("render")
                def convert(item, *, prefix):
                    events.append("call")
                    return prefix + item
                return convert
        def update(renderer, items, mapping):
            target = "base"
            try:
                target += "".join([renderer.render(part, **mapping) for part in items])
            except (LookupError, TypeError):
                pass
            return target
        observed = update(Renderer(), Source(), Mapping())
        """)
    path = tmp_path / "fixture.py"
    path.write_text(source)
    native = run_path(str(path))
    assert (native["observed"], native["events"]) == (result, effects)

    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False,
    )
    assert not output.syntax_residuals
    index = output.sym_index
    scopes = tuple(map(index.get_scope_unit, index.scope_ids_in_project()))
    host, = [scope for scope in scopes if scope.qualname == "fixture.update"]
    body, = [scope for scope in scopes if scope.is_comprehension]
    lookup, = [
        stmt for stmt in body.stmts
        if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name == "render"
    ]
    mapping, = [
        stmt for stmt in body.stmts if isinstance(stmt, ir.IRCopyVar) and stmt.source == "mapping"
    ]
    invoke, = [
        stmt for stmt in body.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == lookup.target
    ]
    assert body.parent_scope_id == host.scope_id
    assert {"renderer", "mapping"} <= body.free_vars
    assert dict(host.cell_bindings)["mapping"] == dict(body.free_bindings)["mapping"]
    assert invoke.pos_args == (("part", False),) and invoke.kw_args == ((None, mapping.target),)
    assert lookup.stmt_id < mapping.stmt_id < invoke.stmt_id
    graph = index.get_cfg(body.scope_id)
    assert {edge.dst for edge in graph.succs(BlockId(invoke.stmt_id), EdgeChannel.EXCEPTION)} == {
        graph.uncaught_exc_exit_block
    }


@pytest.mark.parametrize("arguments", ["**first, **follow()", "**first, label=follow()"])
def test_eager_keyword_mapping_before_later_evaluation_retains_residual(
    tmp_path: Path, arguments: str,
) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(dedent(f"""
        def update(target, items, first):
            target += "".join([render(item, {arguments}) for item in items])
            return target
        """))
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False,
    )
    residual, = output.syntax_residuals
    assert residual.scope_qualname == "fixture.update" and residual.node_type == "AugAssign"


@pytest.mark.parametrize(("mode", "result", "suffix"), [
    ("next", "base:new:a", ["join", "new:a"]),
    ("later", "base:retained", ["join", "after:b"]),
    ("error", "base", ["join", "new:a"]),
    ("arguments", "base", []),
])
def test_augmented_callback_creation_retains_closure_and_ordinary_call_order(
    tmp_path: Path, mode: str, result: str, suffix: list[str],
) -> None:
    source = f"mode = {mode!r}\n" + dedent("""
        events = []
        saved = []
        class Receiver:
            @property
            def join(self):
                events.append("lookup")
                def finish(items):
                    events.append("join")
                    return "".join(items)
                return finish
        def render(prefix, item):
            events.append(prefix + ":" + item)
            if mode == "error":
                raise LookupError("callback")
            return ":" + prefix + ":" + item
        def update(receiver, consume, entries):
            value = "base"
            prefix = "old"
            map = consume
            def arguments():
                nonlocal prefix, map
                events.append("arguments")
                prefix = "new"
                map = None
                if mode == "arguments":
                    raise LookupError("arguments")
                return entries
            try:
                value += receiver.join(map(lambda part: render(prefix, part), arguments()))
            except LookupError:
                pass
            prefix = "after"
            return value
        def consume(callback, items):
            events.append("map")
            if mode == "later":
                saved.append(callback)
                return (":retained",)
            return map(callback, items)
        observed = update(Receiver(), consume, ("a",))
        if mode == "later":
            saved[0]("b")
        """)
    path = tmp_path / "fixture.py"
    path.write_text(source)
    native = run_path(str(path))
    prefix = ["lookup", "arguments"] if mode == "arguments" else ["lookup", "arguments", "map"]
    assert (native["observed"], native["events"]) == (result, prefix + suffix)

    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False,
    )
    assert not output.syntax_residuals
    index = output.sym_index
    units = tuple(map(index.get_scope_unit, index.scope_ids_in_project()))
    host, = [scope for scope in units if scope.qualname == "fixture.update"]
    body, = [scope for scope in units if scope.qualname == "fixture.update.<locals>.<lambda>"]
    augmented, = [stmt for stmt in host.stmts if isinstance(stmt, ops.IRAugAssign)]
    operations = [stmt for stmt in host.stmts if stmt.span.start_line == augmented.span.start_line]
    born, = [stmt for stmt in operations if isinstance(stmt, ir.IRFuncDef)]
    assert born.child_scope_id == body.scope_id and born.target_var == "<lambda>"
    assert body.parent_scope_id == host.scope_id and body.free_vars == frozenset({"prefix"})
    assert dict(host.cell_bindings)["prefix"] == dict(body.free_bindings)["prefix"]
    captures = {stmt.source: stmt.target for stmt in operations if isinstance(stmt, ir.IRCopyVar)}
    lookup, = [stmt for stmt in operations if isinstance(stmt, ir.IRLoadAttr)]
    arguments, consume, wrapper = [stmt for stmt in operations if isinstance(stmt, ir.IRCallStmt)]
    assert arguments.func_var == captures["arguments"] and consume.func_var == captures["map"]
    assert consume.pos_args == ((born.target_var, False), (arguments.target, False))
    assert wrapper.func_var == lookup.target and wrapper.pos_args == ((consume.target, False),)
    assert lookup.stmt_id < born.stmt_id < arguments.stmt_id < consume.stmt_id < wrapper.stmt_id
    assert (augmented.base_var, augmented.rhs_var) == (captures["value"], wrapper.target)
    payload, = [stmt for stmt in body.stmts if isinstance(stmt, ir.IRCallStmt)]
    returned, = [stmt for stmt in body.stmts if isinstance(stmt, ir.IRReturnStmt)]
    assert returned.value_var == payload.target
    body_captures = {stmt.source for stmt in body.stmts if isinstance(stmt, ir.IRCopyVar)}
    assert {"render", "prefix", "part"} <= body_captures


@pytest.mark.parametrize("operand", [
    "join(map(lambda value=read(): value, items))",
    "join(map(lambda value: first if flag else second, items))",
    "join(map(lambda value: value, items)); other(lambda value: value)",
])
def test_unsupported_augmented_lambda_keeps_the_source_residual(
    tmp_path: Path, operand: str,
) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(f"def update(target):\n    target += {operand}\n    return target\n")
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False,
    )
    residual, = output.syntax_residuals
    assert residual.scope_qualname == "fixture.update" and residual.node_type == "AugAssign"
    index = output.sym_index
    scopes = tuple(map(index.get_scope_unit, index.scope_ids_in_project()))
    assert not any(scope.qualname.endswith(".<lambda>") for scope in scopes)


def test_augmented_lambda_uses_a_real_callable_under_ordinary_dispatch(tmp_path: Path) -> None:
    source = dedent("""
        def render(item):
            return item + "!"
        def consume(callback, value):
            return (callback(value),)
        def update(value):
            text = "base"
            text += ".".join(consume(lambda item: render(item), value))
            return text
        observed = update("x")
        """)
    path = tmp_path / "fixture.py"
    path.write_text(source)
    assert run_path(str(path))["observed"] == "basex!"
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    assert not output.syntax_residuals
    edges = {(edge.caller_scope, edge.callee_qualname)
             for _, edge in output.pt_solver.call_edges_by_statement()}
    assert ("fixture.update", "fixture.consume") in edges
    assert ("fixture.consume", "fixture.update.<locals>.<lambda>") in edges
    assert ("fixture.update.<locals>.<lambda>", "fixture.render") in edges


def test_augmented_lambda_refuses_a_changed_same_span_prepared_callback() -> None:
    source = dedent("""
        def update(target, values):
            target += "".join(map(lambda item: item, values))
            return target
        """)
    path = "fixture.py"
    prepared = TACLoweringPass().lower_module(ast.parse(source))
    callback, = [node for node in ast.walk(prepared) if isinstance(node, ast.Lambda)]
    original_span = extract_ast_span(callback, path)
    callback.body = ast.copy_location(ast.Constant("replacement"), callback.body)
    assert extract_ast_span(callback, path) == original_span
    residuals: list[str] = []

    def residual(
        node: ast.AST, loc: tuple[StmtId, SourceSpan], kind: str,
    ) -> ir.IRCallStmt:
        residuals.append(kind)
        return ir.IRCallStmt(*loc, None, "$opaque_SyntaxResidual_AugAssign", (), ())

    builder = IRAndCFGBuilder(on_residual=residual)
    scopes, _ = builder.build_module(path, "fixture", source, prepared)
    assert residuals == ["AugAssign"]
    assert not any(scope.qualname.endswith(".<lambda>") for scope in scopes)


@pytest.mark.parametrize(("mode", "effects"), [
    ("disabled", []),
    ("failure", ["read", "first", "include", "late:request"]),
    ("enabled", ["read", "first", "include", "second", "iadd", "write", "late:request"]),
])
def test_guarded_route_list_defers_callback_and_preserves_earlier_rhs_effects(
    tmp_path: Path, mode: str, effects: list[str],
) -> None:
    source = f"mode = {mode!r}\n" + dedent("""
        events = []
        escaped = []
        class Bag:
            def __iadd__(self, values):
                events.append("iadd")
                return self
        class Destination:
            def __init__(self):
                self.stored = Bag()
            @property
            def routes(self):
                events.append("read")
                return self.stored
            @routes.setter
            def routes(self, value):
                events.append("write")
                self.stored = value
        def register(name, callback, *, route_name=None):
            events.append(name)
            if route_name == "first":
                escaped.append(callback)
            return callback
        def update(destination):
            label = "early"
            def include():
                nonlocal label
                label = "late"
                events.append("include")
                if mode == "failure":
                    raise LookupError("include")
                return "child"
            def view(prefix, request):
                events.append(prefix + ":" + request)
            try:
                if mode != "disabled":
                    destination.routes += [
                        register("first", lambda request: view(label, request), route_name="first"),
                        register("second", include()),
                    ]
            except LookupError:
                pass
        update(Destination())
        if escaped:
            escaped[0]("request")
        """)
    path = tmp_path / "fixture.py"
    path.write_text(source)
    assert run_path(str(path))["events"] == effects
    result = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False,
    )
    assert not result.syntax_residuals
    index = result.sym_index
    scopes = tuple(map(index.get_scope_unit, index.scope_ids_in_project()))
    host, = [unit for unit in scopes if unit.qualname == "fixture.update"]
    child, = [unit for unit in scopes if unit.qualname == "fixture.update.<locals>.<lambda>"]
    assert child.free_vars == {"label", "view"}
    assert all(dict(host.cell_bindings)[name] == dict(child.free_bindings)[name]
               for name in child.free_vars)
    aug, = [stmt for stmt in host.stmts if isinstance(stmt, ops.IRAugAssign)]
    steps = [stmt for stmt in host.stmts if aug.span.start_line <= stmt.span.start_line
             <= aug.span.end_line]
    getter, = [stmt for stmt in steps if isinstance(stmt, ir.IRLoadAttr)]
    setter, = [stmt for stmt in steps if isinstance(stmt, ir.IRStoreAttr)]
    born, = [stmt for stmt in steps if isinstance(stmt, ir.IRFuncDef)]
    first, include, second = [stmt for stmt in steps if isinstance(stmt, ir.IRCallStmt)]
    values, = [stmt for stmt in steps if isinstance(stmt, ir.IRAllocObj)]
    assert born.child_scope_id == child.scope_id and (born.target_var, False) in first.pos_args
    assert (include.target, False) in second.pos_args
    assert values.alloc_kind == "list" and values.elem_vars == (first.target, second.target)
    assert getter.target == aug.base_var and values.target == aug.rhs_var
    assert getter.base_var == setter.base_var and aug.target == setter.value_var
    order = (getter, born, first, include, second, values, aug, setter)
    assert all(left.stmt_id < right.stmt_id for left, right in pairwise(order))
    graph = index.get_cfg(host.scope_id)
    for stmt in (getter, first, include, second, aug, setter):
        assert any(edge.caught_exc_names == ("LookupError",) for edge in
                   graph.succs(BlockId(stmt.stmt_id), EdgeChannel.EXCEPTION))


@pytest.mark.parametrize("enabled", [True, False])
def test_module_route_lambda_is_private_and_uses_late_global_lookup(
    tmp_path: Path, enabled: bool,
) -> None:
    source = f"enabled = {enabled!r}\n" + dedent("""
        events = []
        routes = []
        def path(name, callback):
            events.append(name)
            return callback
        def render(request, *, content_type):
            events.append("old")
        if enabled:
            routes += [path("robots.txt", lambda request: render(request, content_type="plain"))]
        def replacement(request, *, content_type):
            events.append((request, content_type))
        render = replacement
        """)
    path = tmp_path / "provider.py"
    path.write_text(source)
    native = run_path(str(path))
    assert "<lambda>" not in native
    if enabled:
        native["routes"][0]("request")
    expected = ["robots.txt", ("request", "plain")] if enabled else []
    assert native["events"] == expected

    consumer = tmp_path / "consumer.py"
    consumer.write_text(dedent("""
        import provider
        from provider import *
        observed = getattr(provider, "<lambda>", None)
        """))
    result = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    assert not result.syntax_residuals
    index, intern = result.sym_index, result.intern
    scopes = tuple(map(index.get_scope_unit, index.scope_ids_in_project()))
    host, = [unit for unit in scopes if unit.qualname == "provider"]
    child, = [unit for unit in scopes if unit.qualname == "provider.<lambda>"]
    assert child.parent_scope_id == host.scope_id and "render" in child.global_vars
    assert not child.cell_vars and not child.free_vars
    exports = index.get_module_export_table("provider")
    assert exports is not None and "<lambda>" not in exports.defined_public_names
    roots = discover_entry_roots(EntryPointDiscoveryMode.FRAMEWORK_AWARE_ROOTS, index, intern)
    assert all(root.target_scope_id != child.scope_id for root in roots)
    observe, = [unit for unit in scopes if unit.qualname == "consumer"]
    assert not index.resolve_scope_import(observe.scope_id, "<lambda>")
    get, = [stmt for stmt in observe.stmts if isinstance(stmt, ir.IRCallStmt)
            and stmt.func_var == "getattr"]
    found = result.pt_solver.get_slot_val(intern.intern_slot(make_anchor_slot_desc(get.stmt_id)))
    assert index.resolve_qualname(child.qualname) not in found.all_known_atoms()
    assert found.omega_open
    augmented, = [stmt for stmt in host.stmts if isinstance(stmt, ops.IRAugAssign)]
    condition, = [stmt for stmt in host.stmts if isinstance(stmt, ir.IRJumpCond)]
    arms = index.get_cfg(host.scope_id).succs(BlockId(condition.stmt_id), EdgeChannel.NORMAL)
    assert {edge.guard_polarity for edge in arms} == {True, False}
    positions = {stmt.stmt_id: position for position, stmt in enumerate(host.stmts)}
    assert positions[condition.true_target] < positions[augmented.stmt_id]
    assert positions[augmented.stmt_id] < positions[condition.false_target]
    callback_call, = [stmt for stmt in child.stmts if isinstance(stmt, ir.IRCallStmt)]
    key, = callback_call.kw_args
    assert key[0] == "content_type"


def test_module_route_lambda_conflicting_with_static_export_stays_residual(tmp_path: Path) -> None:
    source = dedent("""
        def path(name, callback):
            return callback
        routes = []
        routes += [path("robots.txt", lambda request: request)]
        __all__ = ["<lambda>"]
        """)
    path = tmp_path / "fixture.py"
    path.write_text(source)
    assert "<lambda>" not in run_path(str(path))
    result = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    residual, = result.syntax_residuals
    assert residual.node_type == "AugAssign"
    assert result.sym_index.resolve_qualname("fixture.<lambda>") is None


def test_module_route_can_invoke_its_private_lambda_through_the_real_binding(
    tmp_path: Path,
) -> None:
    source = dedent("""
        def render(request):
            return request + "!"
        def path(name, callback):
            return callback(name)
        routes = []
        routes += [path("robots", lambda request: render(request))]
        """)
    path = tmp_path / "fixture.py"
    path.write_text(source)
    assert run_path(str(path))["routes"] == ["robots!"]
    result = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    assert not result.syntax_residuals
    edges = {(edge.caller_scope, edge.callee_qualname)
             for _, edge in result.pt_solver.call_edges_by_statement()}
    assert ("fixture", "fixture.path") in edges
    assert ("fixture.path", "fixture.<lambda>") in edges
    assert ("fixture.<lambda>", "fixture.render") in edges


@pytest.mark.parametrize(("mode", "items", "error", "cause"), [
    ("complete", ["seed", "a", "b"], None, None),
    ("iterator", ["seed"], "StopIteration", None),
    ("predicate", ["seed", "a"], "RuntimeError", "StopIteration"),
    ("payload", ["seed", "a"], "RuntimeError", "StopIteration"),
    ("other", ["seed", "a"], "LookupError", None),
    ("retained", "custom result", None, None),
])
def test_direct_generator_augmentation_keeps_filter_order_and_partial_mutation(
    tmp_path: Path, mode: str, items: object, error: str | None, cause: str | None,
) -> None:
    source = f"mode = {mode!r}\n" + dedent("""
        events = []
        captured = []
        class Truth:
            def __init__(self, key):
                self.key = key
            def __bool__(self):
                events.append("truth:" + self.key)
                if self.key == "b" and mode == "predicate":
                    raise StopIteration("predicate")
                return self.key != "skip"
        class Item:
            def __init__(self, key):
                self.key = key
            def accept(self):
                events.append("accept:" + self.key)
                return Truth(self.key)
            def prepare(self):
                events.append("prepare:" + self.key)
                return self
            def finish(self):
                events.append("finish:" + self.key)
                if self.key == "b" and mode == "payload":
                    raise StopIteration("payload")
                if self.key == "b" and mode == "other":
                    raise LookupError("payload")
                return self.key
        class Input:
            def __iter__(self):
                events.append("iterator")
                if mode == "iterator":
                    raise StopIteration("iterator")
                return iter((Item("skip"), Item("a"), Item("b")))
        class Retain:
            def __iadd__(self, other):
                events.append("iadd")
                return NotImplemented
            def __add__(self, other):
                events.append("add")
                captured.append(other)
                return "custom result"
        def source():
            events.append("source")
            return Input()
        def collect(target):
            unused = (x for x in ())
            alias = target
            observed_error = observed_cause = None
            try:
                target += (item.prepare().finish() for item in source() if item.accept())
            except (RuntimeError, StopIteration, LookupError) as error:
                observed_error = type(error).__name__
                if error.__cause__ is not None:
                    observed_cause = type(error.__cause__).__name__
            return target, alias, observed_error, observed_cause
        seed = Retain() if mode == "retained" else ["seed"]
        observed = collect(seed)
        before_resume = tuple(events)
        first = next(captured[0]) if mode == "retained" else None
        """)
    path = tmp_path / "fixture.py"
    path.write_text(source)
    native = run_path(str(path))
    target, alias, observed_error, observed_cause = native["observed"]
    assert (target, observed_error, observed_cause) == (items, error, cause)
    assert alias is native["seed"]
    first = ["accept:skip", "truth:skip", "accept:a", "truth:a", "prepare:a", "finish:a"]
    second = ["accept:b", "truth:b", "prepare:b", "finish:b"]
    if mode == "retained":
        assert native["before_resume"] == ("source", "iterator", "iadd", "add")
        assert native["events"] == ["source", "iterator", "iadd", "add", *first]
        assert native["first"] == "a"
    else:
        assert target is alias
        body = [] if mode == "iterator" else first + second[:2 if mode == "predicate" else 4]
        assert native["events"] == ["source", "iterator", *body]

    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False,
    )
    assert not output.syntax_residuals
    index = output.sym_index
    scopes = {scope.qualname: scope
              for scope in map(index.get_scope_unit, index.scope_ids_in_project())}
    host = scopes["fixture.collect"]
    earlier, = [stmt for stmt in host.stmts
                if isinstance(stmt, ir.IRCallStmt) and stmt.target == "unused"]
    assert earlier.generator_body is not None
    augment, = [stmt for stmt in host.stmts if isinstance(stmt, ops.IRAugAssign)]
    start = augment.span.start_line
    at_site = [stmt for stmt in host.stmts if stmt.span.start_line == start]
    read, = [
        stmt for stmt in at_site if isinstance(stmt, ir.IRCopyVar) and stmt.source == "target"
    ]
    source_call, creation = [stmt for stmt in at_site if isinstance(stmt, ir.IRCallStmt)]
    iterator, = [stmt for stmt in at_site if isinstance(stmt, ops.IRUnaryOp)]
    assert source_call.target == iterator.operand_var and iterator.op is ops.UnaryOpKind.ITER_INIT
    assert creation.generator_body is not None and creation.generator_body != earlier.generator_body
    child = index.get_scope_unit(creation.generator_body)
    assert child.parent_scope_id == host.scope_id and child.is_comprehension
    assert child.qualname == index.get_scope_unit(earlier.generator_body).qualname
    assert creation.pos_args == ((iterator.target, False),)
    assert (augment.base_var, augment.rhs_var) == (read.target, creation.target)
    host_order = (read, source_call, iterator, creation, augment)
    assert all(left.stmt_id < right.stmt_id for left, right in pairwise(host_order))
    branch, = [stmt for stmt in child.stmts if isinstance(stmt, ir.IRJumpCond)]
    members = [stmt for stmt in child.stmts if isinstance(stmt, ir.IRLoadAttr)]
    calls = [stmt for stmt in child.stmts if isinstance(stmt, ir.IRCallStmt)]
    advance, = [stmt for stmt in child.stmts if isinstance(stmt, ops.IRUnaryOp)]
    yielded, = [stmt for stmt in child.stmts if isinstance(stmt, ir.IRYieldStmt)]
    assert [stmt.attr_name for stmt in members] == ["accept", "prepare", "finish"]
    assert [stmt.func_var for stmt in calls] == [stmt.target for stmt in members]
    assert branch.cond_var == calls[0].target and yielded.yielded_var == calls[-1].target
    assert members[-1].base_var == calls[1].target
    positions = {stmt.stmt_id: n for n, stmt in enumerate(child.stmts)}
    assert positions[branch.true_target] < positions[members[1].stmt_id]
    assert positions[yielded.stmt_id] < positions[branch.false_target]
    graph = index.get_cfg(child.scope_id)
    assert advance.op is ops.UnaryOpKind.ITER_NEXT
    assert any(edge.caught_exc_names == ("builtins.StopIteration",) for edge in
               graph.succs(BlockId(advance.stmt_id), EdgeChannel.EXCEPTION))
    for call in calls:
        assert {edge.dst for edge in graph.succs(BlockId(call.stmt_id), EdgeChannel.EXCEPTION)} == {
            graph.uncaught_exc_exit_block
        }


def test_direct_generator_augmentation_rejects_changed_prepared_operands() -> None:
    source = dedent("""
        def collect(target, items):
            target += (item.method().finish() for item in items if item.accept())
            return target
        """)
    prepared = TACLoweringPass().lower_module(ast.parse(source))
    aug, = [node for node in ast.walk(prepared) if isinstance(node, ast.AugAssign)]
    assert isinstance(aug.target, ast.Name)
    aug.target = ast.copy_location(ast.Name("different", ast.Store()), aug.target)
    residuals: list[str] = []

    def residual(
        node: ast.AST, loc: tuple[StmtId, SourceSpan], kind: str,
    ) -> ir.IRCallStmt:
        residuals.append(kind)
        return ir.IRCallStmt(*loc, None, "$opaque_SyntaxResidual_AugAssign", (), ())

    builder = IRAndCFGBuilder(on_residual=residual)
    units, _ = builder.build_module("fixture.py", "fixture", source, prepared)
    assert residuals == ["AugAssign"]
    assert not any(unit.is_comprehension for unit in units)


@pytest.mark.parametrize(("items", "failure", "expected", "effects"), [
    ([], None, [], ["source"]),
    ([0, 2, 3], None, [3, 4], ["source", ("keep", 0), ("keep", 2), ("handle", 2),
                                ("keep", 3), ("handle", 3)]),
    ([2, 3], "keep", "ValueError", ["source", ("keep", 2)]),
    ([2, 3], "handle", "StopIteration", ["source", ("keep", 2), ("handle", 2)]),
])
def test_eager_assignment_keeps_callback_effects_inside_iteration(
    tmp_path: Path, items: list[int], failure: str | None, expected: object, effects: list[object],
) -> None:
    source = f"items = {items!r}\nfailure = {failure!r}\n" + dedent("""
        events = []
        def source():
            events.append("source")
            return items
        def keep(value):
            events.append(("keep", value))
            if failure == "keep":
                raise ValueError("keep")
            return value > 0
        def handle(value):
            events.append(("handle", value))
            if failure == "handle":
                raise StopIteration("payload")
            return value + 1
        try:
            gathered = [handle(x) for x in source() if keep(x)]
        except (ValueError, StopIteration) as error:
            gathered = type(error).__name__
        """)
    fixture = tmp_path / "fixture.py"
    fixture.write_text(source)
    native = run_path(str(fixture))
    assert native["gathered"] == expected and native["events"] == effects and "x" not in native

    result = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False,
    )
    assert not result.syntax_residuals
    index = result.sym_index
    scopes = {scope.qualname: scope for scope in map(index.get_scope_unit, index.scope_ids_in_project())}
    host, child = scopes["fixture"], scopes["fixture.<listcomp>"]
    assert child.parent_scope_id == host.scope_id and child.is_comprehension
    assert "x" in child.local_vars and "x" not in host.local_vars | host.global_vars
    acquire, = (stmt for stmt in host.stmts if isinstance(stmt, ops.IRUnaryOp))
    site = acquire.span.start_line
    acquire_call, invoke = (stmt for stmt in host.stmts if
                            isinstance(stmt, ir.IRCallStmt) and stmt.span.start_line == site)
    assert (acquire.op, acquire.operand_var) == (ops.UnaryOpKind.ITER_INIT, acquire_call.target)
    assert acquire_call.func_var != "$opaque_ListComp" and invoke.func_var == "<listcomp>"
    assert invoke.pos_args == ((acquire.target, False),)
    read_names = {stmt.target: stmt.source for stmt in child.stmts if isinstance(stmt, ir.IRCopyVar)}
    keep, handle, append = (stmt for stmt in child.stmts if isinstance(stmt, ir.IRCallStmt))
    assert (read_names[keep.func_var], read_names[handle.func_var]) == ("keep", "handle")
    assert keep.pos_args == handle.pos_args == (("x", False),)
    assert append.pos_args == ((handle.target, False),)
    step, = (stmt for stmt in child.stmts if isinstance(stmt, ops.IRUnaryOp))
    assert (step.op, step.operand_var) == (ops.UnaryOpKind.ITER_NEXT, ".0")
    branch, = (stmt for stmt in child.stmts if isinstance(stmt, ir.IRJumpCond))
    position = {stmt.stmt_id: n for n, stmt in enumerate(child.stmts)}
    assert branch.cond_var == keep.target
    assert position[branch.true_target] < position[handle.stmt_id]
    assert position[append.stmt_id] < position[branch.false_target]
    graph = index.get_cfg(child.scope_id)
    assert any(edge.caught_exc_names == ("builtins.StopIteration",) for edge in
               graph.succs(BlockId(step.stmt_id), EdgeChannel.EXCEPTION))
    for call in (keep, handle, append):
        assert {edge.dst for edge in graph.succs(BlockId(call.stmt_id), EdgeChannel.EXCEPTION)} == {
            graph.uncaught_exc_exit_block,
        }


def test_eager_assignment_declines_changed_prepared_comprehension() -> None:
    source = "gathered = [handle(x) for x in source() if keep(x)]\n"
    tree = TACLoweringPass().lower_module(ast.parse(source))
    payload = next(node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == "handle")
    payload.id = "different"
    (host,), _ = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tree)
    names = {stmt.func_var for stmt in host.stmts if isinstance(stmt, ir.IRCallStmt)}
    assert {"different", "$opaque_ListComp"} <= names
    assert "handle" not in names and "<listcomp>" not in names


@pytest.mark.parametrize(("mode", "control", "alias_deleted"), [
    ("true", ["decide", "first", "first body"], True),
    ("false", ["decide", "alternate", "first body"], True),
    ("miss", ["decide", "first", "sibling"], True),
    ("malformed", ["decide", "first", "invalid"], False),
    ("condition-error", ["decide", "replacement"], False),
    ("truth-error", ["decide", "truth", "replacement"], False),
    ("selector-error", ["decide", "first", "replacement"], False),
    ("reraise", ["decide", "first", "first body", "original"], True),
])
def test_source_exception_selector_producer_preserves_conditional_and_sibling_order(
    tmp_path: Path, mode: str, control: list[str], alias_deleted: bool,
) -> None:
    source = f"mode = {mode!r}\n" + dedent("""
        from sys import exception
        events = []
        Rebound = KeyError
        def probe():
            pending = ValueError("pending")
            prior = OSError("prior")
            marker = object()
            alias = marker
            def event(name):
                events.append((name, exception() is pending and alias is marker))
            class Truth:
                def __bool__(self):
                    event("truth")
                    raise LookupError
            def decide():
                event("decide")
                if mode == "condition-error":
                    raise LookupError
                if mode == "truth-error":
                    return Truth()
                return mode != "false"
            def first():
                global Rebound
                event("first")
                if mode == "selector-error":
                    raise LookupError
                if mode == "malformed":
                    Rebound = 42
                    return (ValueError,)
                Rebound = TypeError
                return (KeyError,) if mode == "miss" else (ValueError,)
            def alternate():
                event("alternate")
                return ValueError
            try:
                raise prior
            except OSError:
                try:
                    try:
                        raise pending
                    except (first() + (Rebound,) if decide() else (alternate(),)) as alias:
                        events.append(("first body", alias is pending and exception() is pending))
                        alias = None
                        if mode == "reraise":
                            raise
                    except ValueError as alias:
                        events.append(("sibling", alias is pending and exception() is pending))
                except TypeError as error:
                    events.append(("invalid", error.__context__ is pending))
                except LookupError as error:
                    events.append(("replacement", error.__context__ is pending))
                except ValueError as original:
                    events.append(("original", original is pending))
                try:
                    events.append(("alias original", alias is marker))
                except UnboundLocalError:
                    events.append(("alias deleted", True))
                events.append(("prior restored", exception() is prior))
        probe()
        """)
    path = tmp_path / "fixture.py"
    path.write_text(source)
    native = run_path(str(path))
    final_events = ["alias deleted" if alias_deleted else "alias original", "prior restored"]
    assert native["events"] == [(event, True) for event in (*control, *final_events)]

    result = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False,
    )
    assert not result.syntax_residuals
    index = result.sym_index
    host, = (unit for unit in map(index.get_scope_unit, index.scope_ids_in_project())
             if unit.qualname == "fixture.probe")
    graph = index.get_cfg(host.scope_id)
    positions = {stmt.stmt_id: position for position, stmt in enumerate(host.stmts)}
    markers = [stmt for stmt in host.stmts if isinstance(stmt, ir.IRCatchExc)
               and stmt.caught_type_vars]
    assert len(markers) == 2
    first, sibling = markers
    restore = host.stmts[positions[first.stmt_id] - 1]
    assert isinstance(restore, ir.IRCopyVar) and restore.target == "$exception"
    pending, = [stmt for stmt in host.stmts if isinstance(stmt, ir.IRCatchExc)
                and stmt.target_var == restore.source]
    assert not pending.exc_type_vars and not pending.caught_type_vars
    assert any(edge.channel is EdgeChannel.EXCEPTION and not edge.caught_exc_names
               for edge in graph.preds(BlockId(pending.stmt_id)))
    saved_before_sibling = host.stmts[positions[sibling.stmt_id] - 1]
    assert isinstance(saved_before_sibling, ir.IRCopyVar)
    assert saved_before_sibling.source == restore.source
    assert saved_before_sibling.target == "$exception"

    target, = first.caught_type_vars
    actions = [stmt for stmt in host.stmts if first.span.start_line == stmt.span.start_line]
    selected = [
        stmt for stmt in actions if isinstance(stmt, ir.IRCopyVar) and stmt.target == target
    ]
    assert len(selected) == 2 and all(stmt.stmt_id < first.stmt_id for stmt in selected)
    branch, = [stmt for stmt in actions if isinstance(stmt, ir.IRJumpCond)
               and any(edge.guard_spec is not None
                       and edge.guard_spec.pred_kind is GuardPredKind.TRUTH
                       for edge in graph.succs(BlockId(stmt.stmt_id)))]
    gate_edges = graph.succs(BlockId(branch.stmt_id), EdgeChannel.NORMAL)
    gate_arms = {edge.guard_polarity: edge.dst for edge in gate_edges}
    assert gate_arms == {True: branch.true_target, False: branch.false_target}
    assert positions[branch.true_target] < positions[selected[0].stmt_id]
    assert positions[selected[0].stmt_id] < positions[branch.false_target]
    assert positions[branch.false_target] < positions[selected[1].stmt_id]
    throws = graph.succs(BlockId(first.stmt_id), EdgeChannel.EXCEPTION)
    assert any(edge.caught_exc_names == ("TypeError",) for edge in throws)
    assert all(edge.dst != sibling.stmt_id for edge in throws)
    assert any(edge.caught_exc_names == ("LookupError",)
               for edge in graph.succs(BlockId(branch.stmt_id), EdgeChannel.EXCEPTION))

    for marker in markers:
        assert marker.target_var is not None
        matched, = [stmt for stmt in host.stmts if isinstance(stmt, ir.IRCopyVar)
                    and (stmt.target, stmt.source) == ("alias", marker.target_var)]
        guard, = [
            stmt for stmt in host.stmts if isinstance(stmt, ir.IRJumpCond)
            and any(edge.guard_spec is not None and (
                edge.guard_spec.pred_kind, edge.guard_spec.subject_var
            ) == (GuardPredKind.IS_NONE, marker.target_var)
                    for edge in graph.succs(BlockId(stmt.stmt_id)))
        ]
        assert positions[marker.stmt_id] < positions[guard.stmt_id] < positions[matched.stmt_id]
        assert positions[guard.false_target] < positions[matched.stmt_id]
        assert positions[matched.stmt_id] < positions[guard.true_target]
        cleanups = [stmt for stmt in host.stmts if isinstance(stmt, ir.IRCallStmt)
                    and stmt.func_var == "$opaque_Delete" and stmt.target == "alias"]
        assert any(
            positions[matched.stmt_id] < positions[stmt.stmt_id] < positions[guard.true_target]
            for stmt in cleanups
        )

    reraises = [stmt for stmt in host.stmts if isinstance(stmt, ir.IRRaiseStmt)
                and stmt.exc_var == restore.source]
    assert len(reraises) == 2


def test_exception_selector_rejects_a_changed_same_span_prepared_header() -> None:
    source = dedent("""
        def probe():
            try:
                raise ValueError
            except selected() as alias:
                return alias
            except LookupError:
                return 1
        """)
    path = "fixture.py"
    tree = TACLoweringPass().lower_module(ast.parse(source))
    sibling, = [node for node in ast.walk(tree)
                if isinstance(node, ast.ExceptHandler) and node.name is None]
    assert sibling.type is not None
    sibling.type = ast.copy_location(ast.Name("Changed", ast.Load()), sibling.type)
    residuals: list[str] = []

    def residual(
        node: ast.AST, loc: tuple[StmtId, SourceSpan], kind: str,
    ) -> ir.IRCallStmt:
        residuals.append(kind)
        return ir.IRCallStmt(*loc, None, "$opaque_SyntaxResidual_Call", (), ())

    builder = IRAndCFGBuilder(on_residual=residual)
    scopes, _ = builder.build_module(path, "fixture", source, tree)
    assert residuals == ["Call"]
    assert not any(isinstance(stmt, ir.IRCatchExc) and stmt.caught_type_vars
                   for unit in scopes for stmt in unit.stmts)
