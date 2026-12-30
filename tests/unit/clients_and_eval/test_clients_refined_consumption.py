"""Exercise call-boundary evidence attached to expanded IR operation sites."""

from __future__ import annotations

import asyncio
import inspect
import sys
from dataclasses import replace
from pathlib import Path
from runpy import run_path
from textwrap import dedent
from types import FrameType

import pytest

from pythonstan.clients_and_eval.call_graph_client import (
    CallGraphClient,
    NormalizedCallEdge,
    canonical_call_pair,
)
from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
from pythonstan.clients_and_eval.soundness_diff_guard import SoundnessDiffGuard
from pythonstan.clients_and_eval.type_inference_client import (
    NormalizedTypeRecord,
    TypeInferenceClient,
    compute_type_recall_and_coverage,
    format_atom_runtime_type,
    mode_a_call_targets,
    project_session_output,
)
from pythonstan.frontend import ir_cfg_builder
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes, ir_ops
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.global_base.fast_path import QueryTargetKind, collect_session_queries
from pythonstan.tcb_core.global_base.incremental_solver import EdgeKind, IncrementalPointsToSolver
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    make_call_target_slot_desc,
    make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.untrusted_llm.non_pruning_triage import NonPruningTriageBypass, TriageScoreRecord
from pythonstan.utils.immutable_map import ImmutableMap

_CALL_GRAPH = CallGraphClient()
_SYNC_HOOKS = ("fixture:Resource.__enter__", "fixture:Resource.__exit__")


def _analyze(root: Path, source: str, *, mode_a: bool = False) -> SessionOutput:
    (root / "fixture.py").write_text(source, encoding="utf-8")
    run = DemandDrivenOrchestrator().run_project
    return run(str(root), enable_local_refine=mode_a, enable_backfill=not mode_a)


@pytest.mark.parametrize("consumer", ("next(stream, None)", "sorted(stream)", "None"))
@pytest.mark.parametrize("items", ((), (37,)))
def test_deferred_lexical_seed_yields_to_indexed_generator_call(
    tmp_path: Path, items: tuple[int, ...], consumer: str
) -> None:
    source = f"""\
seen = []
def check(value):
    seen.append(value)
    return value
items = {items!r}
stream = (check(item) for item in items)
answer = {consumer}
"""
    witnessed = bool(items) and consumer != "None"
    output = _analyze(tmp_path, source)
    assert not output.syntax_residuals
    native = run_path(str(tmp_path / "fixture.py"))
    assert native["seen"] == ([37] if witnessed else [])

    def callback(edge: NormalizedCallEdge) -> bool:
        pair = canonical_call_pair(edge.caller_scope, edge.callee_qualname)
        return pair[1] == "fixture.check" and edge.callsite_line == 6

    raw = [edge for _, edge in output.pt_solver.call_edges_by_statement() if callback(edge)]
    assert [edge.provenance for edge in raw] == (["Exact"] if witnessed else [])
    public = _CALL_GRAPH.extract_call_graph(output, current=True)
    (edge,) = filter(callback, public)
    assert edge.provenance == ("Exact" if witnessed else "HeuristicSeed")
    ranked = _CALL_GRAPH.extract_ranked_call_graph(output, NonPruningTriageBypass(), current=True)
    assert {row.edge for row in ranked} == public


def test_escaped_deferred_callable_remains_possible_without_raw_resume(tmp_path: Path) -> None:
    source = """\
def check(value): return value + 1
def make(items):
    return (check(item) for item in items)
"""
    output = _analyze(tmp_path, source)
    assert not output.syntax_residuals
    make = run_path(str(tmp_path / "fixture.py"))["make"]
    assert next(make([37])) == 38
    raw = output.pt_solver.call_edges_by_statement()
    assert all(
        canonical_call_pair(edge.caller_scope, edge.callee_qualname)[1] != "fixture.check"
        for _, edge in raw
    )
    public = _CALL_GRAPH.extract_call_graph(output, current=True)
    (edge,) = (edge for edge in public if edge.callee_qualname == "fixture:check")
    assert edge.callsite_line == 3 and edge.provenance == "HeuristicSeed"
    assert _CALL_GRAPH.caller_open_boundaries(output, current=True)[edge.caller_scope]


def test_mode_a_consumer_requires_the_published_snapshot(tmp_path: Path) -> None:
    source = (
        "def a(): return 11\ndef b(): return 23\ndef __getattr__(name): return None\n"
        "def _go():\n    selected = a if True else b\n    probe = selected()\n_go()\n"
    )
    output = _analyze(tmp_path, source, mode_a=True)
    view, intern = output.pt_solver, output.intern
    queries = collect_session_queries(output.sym_index, view, intern, 100)
    (site,) = (query for query in queries if query.target_kind is QueryTargetKind.CALL_CALLEE)
    record = output.mode_a_overlays.get(site.stmt_id)
    assert record is not None
    anchors = (site.target_slot,)
    expected = frozenset({"fixture:a"}), frozenset({"fixture:b"})
    assert mode_a_call_targets(output, site.stmt_id, anchors, record) == expected
    revised = replace(record, tamper_epoch=record.tamper_epoch + 1)
    assert mode_a_call_targets(output, site.stmt_id, anchors, revised) is None
    contextual = intern.intern_slot(replace(intern.get_slot(site.target_slot), version_tag=(1,)))
    assert mode_a_call_targets(output, site.stmt_id, (*anchors, contextual), record) is None


def test_mode_a_bound_consumer_requires_fresh_receiver_and_constructor_evidence(
    tmp_path: Path,
) -> None:
    source = (
        "class A:\n    def run(self): return 11\nclass B:\n    def run(self): return 23\n"
        "def __getattr__(name): return None\n"
        "x = A() if True else B()\nprobe = x.run()\n"
    )
    output = _analyze(tmp_path, source, mode_a=True)
    ((site, receipt),) = output.mode_a_overlays.items()
    original = {"fixture:A.run", "fixture:B.run"}

    def exported(snapshot: SessionOutput) -> set[str]:
        edges = _CALL_GRAPH.extract_call_graph(snapshot)
        return {edge.callee_qualname for edge in edges if edge.callsite_line == 7}

    assert exported(output) == {"fixture:A.run"}
    ((allocation, _, constructor, _),) = receipt.allocations
    without_receiver = replace(output, refined_queries=output.refined_queries.remove(allocation))
    assert exported(without_receiver) == original
    invalid = replace(receipt, constructors=((allocation, AtomId(0), constructor, AtomId(0)),))
    changed = replace(output, mode_a_overlays=output.mode_a_overlays.put(site, invalid))
    assert exported(changed) == original


def _operation(output: SessionOutput) -> ir_ops.IRBinOp:
    return next(
        stmt
        for sid in output.sym_index.scope_ids_in_project()
        for stmt in output.sym_index.get_scope_unit(sid).stmts
        if isinstance(stmt, ir_ops.IRBinOp) and stmt.op is ir_ops.BinOpKind.ADD
    )


def test_native_overloading_remains_open_without_a_claimed_operator_edge(tmp_path: Path) -> None:
    source = """\
def callback():
    return 41
class External:
    def __add__(self, other):
        return callback()
left = External()
answer = left + 4
"""
    namespace: dict[str, object] = {}
    exec(compile(source, "fixture.py", "exec"), namespace)
    assert namespace["answer"] == 41
    output = _analyze(tmp_path, source)
    statement = _operation(output)
    assert statement.span.start_line == 7
    assert _CALL_GRAPH.caller_open_boundaries(output)["fixture"]
    edges = _CALL_GRAPH.extract_call_graph(output)
    assert all(not edge.callee_qualname.startswith("$opaque_") for edge in edges)


def test_identity_comparisons_need_no_dispatch_anchors(tmp_path: Path) -> None:
    output = _analyze(tmp_path, "obj = 7\nsame = obj is obj\na = obj is not obj\n")
    assert _CALL_GRAPH.caller_open_boundaries(output)["fixture"] is False
    assert _CALL_GRAPH.extract_call_graph(output) == frozenset()


@pytest.mark.parametrize(
    ("evidence", "open_caller"),
    [
        *((case, True) for case in ("missing", "bottom", "other-site", "open")),
        *((case, True) for case in ("partially-resolved", "heuristic", "python", "context-open")),
        ("native", False),
    ],
)
def test_implicit_operation_requires_its_own_closed_native_anchor(
    tmp_path: Path, evidence: str, open_caller: bool
) -> None:
    output = _analyze(tmp_path, "left = 1\nanswer = left + 4\n")
    site = _operation(output).stmt_id
    intern = output.intern
    solver = type(output.pt_solver)(intern, output.norm, output.sym_index, output.tamper_indexer)
    kind = AtomKind.FUNCTION if evidence == "python" else AtomKind.BUILTIN_FUNC
    name = "fixture.External.__add__" if evidence == "python" else "builtins.int.__add__"
    resolved = ProductLatticeVal.from_exact_atom(intern.intern_atom(AtomDescriptor(kind, name)))
    unresolved = ProductLatticeVal.from_open_port(
        intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, site))
    )
    if evidence != "missing":
        anchor_site = StmtId(site + 100) if evidence == "other-site" else site
        anchor = make_call_target_slot_desc(anchor_site)
        slot = intern.intern_slot(anchor)
        value = {
            "open": unresolved,
            "partially-resolved": resolved.join(unresolved, output.norm),
            "heuristic": ProductLatticeVal(v_heur=resolved.v_exact),
            "bottom": ProductLatticeVal.bottom(),
        }.get(evidence, resolved)
        solver.add_base_fact(slot, value)
        if evidence == "context-open":
            context_slot = intern.intern_slot(replace(anchor, version_tag=(1,)))
            solver.add_base_fact(context_slot, unresolved)
    solver.solve_to_fixpoint()
    fixture = replace(output, pt_solver=solver)
    assert _CALL_GRAPH.caller_open_boundaries(fixture)["fixture"] is open_caller
    assert _CALL_GRAPH.extract_call_graph(fixture) == frozenset()


def _caller_edges(output: SessionOutput, caller: str = "fixture.entry") -> list[NormalizedCallEdge]:
    return [edge for edge in _CALL_GRAPH.extract_call_graph(output) if edge.caller_scope == caller]


def _hook_hints(output: SessionOutput, caller: str = "fixture.entry") -> dict[str, str]:
    edges = _caller_edges(output, caller)
    hooks = (edge for edge in edges if edge.callee_qualname.endswith(("__enter__", "__exit__")))
    return {edge.callee_qualname: edge.provenance for edge in hooks}


_CONTEXT = """\
class Resource:
    def __enter__(self): return self
    def __exit__(self, typ, val, tb): return False
    async def __aenter__(self): return self
    async def __aexit__(self, typ, val, tb): return False
    @property
    def prop(self): return 3
{prefix}def entry():
    {prefix}with Resource() as held:
        return held.prop
"""


def _native_calls(source: str) -> set[str]:
    result = set()
    filename = "context_probe.py"

    def observe(frame: FrameType, event: str, arg: object) -> None:
        if event == "call" and frame.f_code.co_filename == filename:
            result.add(frame.f_code.co_qualname)

    before = sys.getprofile()
    namespace: dict[str, object] = {}
    try:
        sys.setprofile(observe)
        exec(compile(source, filename, "exec"), namespace)
        entry = namespace["entry"]
        assert callable(entry)
        value = entry()
        result_value = asyncio.run(value) if inspect.iscoroutine(value) else value
        assert result_value == 3
    finally:
        sys.setprofile(before)
    return {name for name in result if name.startswith("Resource.")}


@pytest.mark.parametrize("asynchronous", [False, True])
def test_source_context_hooks_match_native_and_preserve_legacy_sync_edges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, asynchronous: bool
) -> None:
    source = _CONTEXT.format(prefix="async " if asynchronous else "")
    expected = {f"fixture:{name}" for name in _native_calls(source)}
    method_prefix = "a" if asynchronous else ""
    hooks = {f"fixture:Resource.__{method_prefix}{kind}__" for kind in ("enter", "exit")}
    assert expected == hooks | {"fixture:Resource.prop"}
    typed = _analyze(tmp_path, source)
    edges = _caller_edges(typed)
    known = {edge.callee_qualname for edge in edges}
    assert hooks <= known
    selected = (edge for edge in edges if edge.callee_qualname in hooks)
    hook_edges = [(edge.callsite_line, edge.callee_qualname) for edge in selected]
    assert len(set(hook_edges)) == len(hook_edges)
    assert _CALL_GRAPH.caller_open_boundaries(typed)["fixture.entry"]
    if not asynchronous:
        builder = ir_cfg_builder.IRAndCFGBuilder
        monkeypatch.setattr(
            ir_cfg_builder, "IRAndCFGBuilder", lambda callback, **_: builder(callback)
        )
        legacy = _analyze(tmp_path, source)
        assert known == {edge.callee_qualname for edge in _caller_edges(legacy)}
        assert expected <= known


@pytest.mark.parametrize(
    ("evidence", "is_open", "tag"),
    [
        ("closed", False, "Exact"),
        *((case, True, None) for case in ("bottom", "other-site", "open")),
        *((case, True, None) for case in ("unprojectable", "opaque")),
        ("heuristic", True, "HeuristicSeed"),
        *((case, True, "Exact") for case in ("partial", "same-target-mixed", "context-open")),
        *((case, True, "Exact") for case in ("receiver-open", "receiver-bottom")),
    ],
)
def test_context_call_site_requires_real_projectable_anchor_and_receiver_evidence(
    tmp_path: Path, evidence: str, is_open: bool, tag: str | None
) -> None:
    original = _analyze(tmp_path, "with received:\n    pass\n")
    intern, norm = original.intern, original.norm
    solver = type(original.pt_solver)(intern, norm, original.sym_index, original.tamper_indexer)
    (sid,) = original.sym_index.scope_ids_in_project()
    statements = original.sym_index.get_scope_unit(sid).stmts
    (enter,) = (stmt for stmt in statements if isinstance(stmt, ir_ops.IRWithEnter))
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, enter.stmt_id))
    opened = ProductLatticeVal.from_open_port(port)
    manager = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "fixture.Resource instance"))
    value = ProductLatticeVal.from_exact_atom(manager)
    receiver = intern.intern_slot(make_var_slot_desc(sid, enter.ctx_var))
    if evidence != "receiver-bottom":
        solver.add_base_fact(
            receiver, value.join(opened, norm) if evidence == "receiver-open" else value
        )
    exit_hook = AtomDescriptor(AtomKind.BOUND_METHOD, "builtins.test_exit", receiver_atom=manager)
    exit_value = ProductLatticeVal.from_exact_atom(intern.intern_atom(exit_hook))
    for stmt in statements:
        if isinstance(stmt, ir_ops.IRWithExit):
            slot = intern.intern_slot(make_call_target_slot_desc(stmt.stmt_id))
            solver.add_base_fact(slot, exit_value)
    kind = AtomKind.INSTANCE if evidence == "unprojectable" else AtomKind.FUNCTION
    name = "$opaque_test_enter" if evidence == "opaque" else "fixture:Resource.__enter__"
    resolved = ProductLatticeVal.from_exact_atom(intern.intern_atom(AtomDescriptor(kind, name)))
    value = {
        "bottom": ProductLatticeVal.bottom(),
        "open": opened,
        "partial": resolved.join(opened, norm),
        "heuristic": ProductLatticeVal(v_heur=resolved.v_exact),
    }.get(evidence, resolved)
    if evidence == "same-target-mixed":
        alternate = intern.intern_atom(
            AtomDescriptor(AtomKind.BOUND_METHOD, name, receiver_atom=manager)
        )
        value = replace(value, v_heur=AdaptiveBitSet.singleton(alternate))
    site = StmtId(enter.stmt_id + 100) if evidence == "other-site" else enter.stmt_id
    anchor = make_call_target_slot_desc(site)
    solver.add_base_fact(intern.intern_slot(anchor), value)
    if evidence == "context-open":
        slot = intern.intern_slot(replace(anchor, version_tag=(1,)))
        solver.add_base_fact(slot, opened)
    solver.solve_to_fixpoint()
    fixture = replace(original, pt_solver=solver)
    assert _CALL_GRAPH.caller_open_boundaries(fixture)["fixture"] is is_open
    edges = _CALL_GRAPH.extract_call_graph(fixture)
    yielded = {edge.callee_qualname: edge.provenance for edge in edges}
    enter_edges = [edge for edge in edges if edge.callee_qualname.endswith("__enter__")]
    assert len(enter_edges) == int(tag is not None)
    expected_enter = {"fixture:Resource.__enter__": tag} if tag is not None else {}
    assert yielded == {"builtins.test_exit": "Exact"} | expected_enter


@pytest.mark.parametrize("kind", [AtomKind.INSTANCE, AtomKind.CLASS])
def test_only_a_solved_instance_can_supply_an_open_lexical_hook_hint(
    tmp_path: Path, kind: AtomKind
) -> None:
    source = _CONTEXT.split("{prefix}def entry():", 1)[0] + "with received:\n    pass\n"
    original = _analyze(tmp_path, source)
    intern = original.intern
    solver = type(original.pt_solver)(
        intern, original.norm, original.sym_index, original.tamper_indexer
    )
    scopes = map(original.sym_index.get_scope_unit, original.sym_index.scope_ids_in_project())
    scope = next(scope for scope in scopes if scope.qualname == "fixture")
    (enter,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir_ops.IRWithEnter))
    receiver = intern.intern_slot(make_var_slot_desc(scope.scope_id, enter.ctx_var))
    atom = intern.intern_atom(AtomDescriptor(kind, "observed", class_qualname="fixture.Resource"))
    solver.add_base_fact(receiver, ProductLatticeVal.from_exact_atom(atom))
    solver.solve_to_fixpoint()
    fixture = replace(original, pt_solver=solver)
    expected = dict.fromkeys(_SYNC_HOOKS, "HeuristicSeed") if kind is AtomKind.INSTANCE else {}
    assert _hook_hints(fixture, "fixture") == expected
    assert _CALL_GRAPH.caller_open_boundaries(fixture)["fixture"]


def test_context_instance_shadow_does_not_certify_native_hook_dispatch(tmp_path: Path) -> None:
    source = _CONTEXT.format(prefix="").replace(
        "    with Resource() as held:",
        "    manager = Resource()\n    manager.__enter__ = lambda: None\n    with manager as held:",
    )
    assert _native_calls(source) == {"Resource.__enter__", "Resource.__exit__", "Resource.prop"}
    output = _analyze(tmp_path, source)
    known = {edge.callee_qualname for edge in _caller_edges(output)}
    assert set(_SYNC_HOOKS) <= known
    assert _CALL_GRAPH.caller_open_boundaries(output)["fixture.entry"]


def test_open_constructor_supplies_only_an_inherited_context_hook_hint(tmp_path: Path) -> None:
    source = "def initialize(): return None\n" + _CONTEXT.format(prefix="").replace(
        "class Resource:\n", "class Resource:\n    marker = initialize()\n"
    ).replace("def entry():", "class Child(Resource): pass\ndef entry():").replace(
        "with Resource()", "manager = Child()\n    with manager"
    )
    assert _native_calls(source) == {"Resource.__enter__", "Resource.__exit__", "Resource.prop"}
    output = _analyze(tmp_path, source)
    assert _hook_hints(output) == dict.fromkeys(_SYNC_HOOKS, "HeuristicSeed")
    assert _CALL_GRAPH.caller_open_boundaries(output)["fixture.entry"]


def test_typed_iteration_exports_inherited_hook_with_open_allocation(tmp_path: Path) -> None:
    source = """\
def marker(): return None
class Parent:
    flag = marker()
    def __iter__(self): return iter([17])
class Child(Parent): pass
def entry():
    for item in Child():
        return item
observed = entry()
"""
    native: dict[str, object] = {}
    exec(source, native)
    assert native["observed"] == 17
    output = _analyze(tmp_path, source)
    hook = "fixture:Parent.__iter__"
    hooks = {edge.provenance for edge in _caller_edges(output) if edge.callee_qualname == hook}
    assert hooks == {"HeuristicSeed"}
    assert _CALL_GRAPH.caller_open_boundaries(output)["fixture.entry"]


@pytest.mark.parametrize("evidence", ("missing", "receiver", "anchor", "other-site"))
def test_async_iteration_projects_only_observed_hook_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, evidence: str
) -> None:
    # Use the registered IR boundary while the async frontend is a separate prerequisite.
    source = """\
class Stream:
    def __iter__(self): return self
    def __next__(self): return 1
    def __aiter__(self): return self
    async def __anext__(self): return 17
def observed(): return None
def entry(received):
    observed()
    for item in received:
        return item
"""
    publish = ir_cfg_builder.IRAndCFGBuilder._publish_scope

    def publish_flagged_iteration(
        builder: ir_cfg_builder.IRAndCFGBuilder,
        scope: ir_nodes.IRScopeUnit,
        frame: ir_cfg_builder._Frame,
        source_matches: bool,
    ) -> None:
        if scope.qualname == "fixture.entry":
            scope = replace(
                scope,
                stmts=tuple(
                    replace(stmt, is_async_iteration=True)
                    if isinstance(stmt, ir_ops.IRUnaryOp)
                    and stmt.op in (ir_ops.UnaryOpKind.ITER_INIT, ir_ops.UnaryOpKind.ITER_NEXT)
                    else stmt
                    for stmt in scope.stmts
                ),
            )
        publish(builder, scope, frame, source_matches)

    monkeypatch.setattr(ir_cfg_builder.IRAndCFGBuilder, "_publish_scope", publish_flagged_iteration)
    output = _analyze(tmp_path, source)
    solver, intern = output.pt_solver, output.intern
    assert output._publication is not None and solver.settled_publication() is not None
    scopes = map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    entry = next(scope for scope in scopes if scope.qualname == "fixture.entry")
    acquire, advance = (stmt for stmt in entry.stmts if isinstance(stmt, ir_ops.IRUnaryOp))
    assert acquire.is_async_iteration and advance.is_async_iteration
    assert (acquire.op, advance.op) == (ir_ops.UnaryOpKind.ITER_INIT, ir_ops.UnaryOpKind.ITER_NEXT)
    assert advance.operand_var == acquire.target
    cfg = output.sym_index.get_cfg(entry.scope_id)
    assert {acquire.stmt_id, advance.stmt_id} <= {
        site for block in cfg.blocks for site in block.stmts
    }

    expected = set()
    for stmt, method in ((acquire, "__aiter__"), (advance, "__anext__")):
        # Independently supply the view's receiver or call-target witness without a live sync call.
        if evidence == "receiver":
            descriptor = AtomDescriptor(
                AtomKind.INSTANCE, "fixture.Stream", class_qualname="fixture.Stream"
            )
            slot = replace(make_var_slot_desc(entry.scope_id, stmt.operand_var), version_tag=(7,))
            expected.add(
                NormalizedCallEdge(
                    "fixture",
                    entry.qualname,
                    stmt.span.start_line,
                    f"fixture:Stream.{method}",
                    "HeuristicSeed",
                )
            )
        elif evidence in ("anchor", "other-site"):
            descriptor = AtomDescriptor(AtomKind.FUNCTION, f"fixture.Stream.{method}")
            site = stmt.stmt_id if evidence == "anchor" else StmtId(stmt.stmt_id + 1000)
            slot = replace(make_call_target_slot_desc(site), version_tag=(7,))
            if evidence == "anchor":
                expected.add(
                    NormalizedCallEdge(
                        "fixture",
                        entry.qualname,
                        stmt.span.start_line,
                        f"fixture:Stream.{method}",
                        "Exact",
                    )
                )
        else:
            continue
        solver.add_base_fact(
            intern.intern_slot(slot),
            ProductLatticeVal.from_exact_atom(intern.intern_atom(descriptor)),
        )
    solver.solve_to_fixpoint()
    raw = solver.call_edges_by_statement()
    assert not {stmt_id for stmt_id, _ in raw}.intersection((acquire.stmt_id, advance.stmt_id))
    assert (entry.qualname, "fixture.observed") in {
        canonical_call_pair(edge.caller_scope, edge.callee_qualname) for _, edge in raw
    }

    for current in (False, True):
        edges = _CALL_GRAPH.extract_call_graph(output, current=current)
        ranked = _CALL_GRAPH.extract_ranked_call_graph(
            output, NonPruningTriageBypass(), current=current
        )
        assert len(ranked) == len(edges) and {record.edge for record in ranked} == edges
        entry_edges = {edge for edge in edges if edge.caller_scope == entry.qualname}
        assert {
            edge for edge in entry_edges if edge.callee_qualname != "fixture:observed"
        } == expected
        assert any(edge.callee_qualname == "fixture:observed" for edge in entry_edges)
        assert _CALL_GRAPH.caller_open_boundaries(output, current=current)[entry.qualname]
        assert all(
            record.rationale_tag == "open_coexisting"
            for record in ranked
            if record.edge in entry_edges and record.edge.provenance == "Exact"
        )
        assert solver.call_edges_by_statement() == raw


def test_only_subscript_delete_uses_the_solved_receiver(tmp_path: Path) -> None:
    source = (
        "class Resource:\n    def __delitem__(self, key): return None\n"
        "obj = Resource()\ndel obj[0]\ndel obj.attr\ndel obj\ndel unknown[:]\n"
    )
    output = _analyze(tmp_path, source)
    edges = _CALL_GRAPH.extract_call_graph(output)
    (edge,) = [edge for edge in edges if edge.callee_qualname == "fixture:Resource.__delitem__"]
    assert edge.caller_scope == "fixture"
    assert (edge.callsite_line, edge.provenance) == (4, "HeuristicSeed")
    assert _CALL_GRAPH.caller_open_boundaries(output)["fixture"]

    revoked = source.replace("del obj[0]", "del Resource.__delitem__\ndel obj[0]", 1)
    with pytest.raises(TypeError, match="doesn't support item deletion"):
        exec(compile(revoked, "fixture.py", "exec"), {})
    edges = _CALL_GRAPH.extract_call_graph(_analyze(tmp_path, revoked))
    assert all(not edge.callee_qualname.endswith(".__delitem__") for edge in edges)


@pytest.mark.parametrize(
    ("token", "expression", "selected"),
    [
        ("None", "chosen()", {"sample.a"}),
        ("1", "chosen()", {"sample.b"}),
        ("None", "chosen() + b()", {"sample.a", "sample.b"}),
        ("unknown", "chosen()", {"sample.a", "sample.b"}),
    ],
)
def test_exported_precise_calls_preserve_same_line_siblings_and_open_paths(
    tmp_path: Path, token: str, expression: str, selected: set[str]
) -> None:
    source = (
        "def a(): return 11\ndef b(): return 22\n"
        f"def route():\n    token={token}\n"
        "    if token is None:\n        chosen=a\n    else:\n        chosen=b\n"
        f"    return {expression}\nresult=route()\n"
    )
    (tmp_path / "sample.py").write_text(source, encoding="utf-8")

    def exported(local: bool) -> set[str]:
        session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=local)
        edges = _CALL_GRAPH.extract_call_graph(session)
        pairs = (canonical_call_pair(edge.caller_scope, edge.callee_qualname) for edge in edges)
        return {callee for caller, callee in pairs if caller == "sample.route"}

    assert exported(False) == {"sample.a", "sample.b"}
    assert exported(True) == selected


def test_module_scope_exports_observed_global_types(tmp_path: Path) -> None:
    output = _analyze(tmp_path, "volume = 3.5\n")
    records = TypeInferenceClient().extract_project_types(output)
    (volume,) = (record for record in records if record.var_location == "volume")
    assert (volume.module, volume.lexical_scope) == ("fixture", "<module>")
    assert volume.inferred_types == ("builtins.float",)
    assert not volume.has_open_boundary


_FIELD_READ = """
def observe(receiver):
    result = receiver.data
    return result
"""

_FIELD_CASES = (
    pytest.param(
        """
        from types import SimpleNamespace
        class Known:
            def __init__(self): self.data = 12
        """,
        "answer = (observe(Known()), observe(SimpleNamespace(data='other')))",
        ("builtins.int",),
        id="open-imported-receiver",
    ),
    pytest.param(
        """
        class Known:
            def __init__(self): self.data = 12
        class Dynamic:
            def __getattr__(self, name): return 'other'
        """,
        "answer = (observe(Known()), observe(Dynamic()))",
        ("builtins.int",),
        id="known-receiver-missing-field",
    ),
    pytest.param(
        """
        class Known:
            def __init__(self): self.data = 12
            def __getattribute__(self, name): return 'other'
        """,
        "answer = (observe(Known()),)",
        ("builtins.int",),
        id="custom-getattribute",
    ),
    pytest.param(
        """
        class Known:
            def __init__(self): self.data = 12
        def modify(instance, member):
            setattr(instance, member, 'other')
        """,
        "box = Known()\nmodify(box, 'data')\nanswer = (observe(box),)",
        ("builtins.int",),
        id="wildcard-write",
    ),
    pytest.param(
        """
        class Known:
            def __init__(self): self.data = 12
        class Other:
            def __init__(self): self.data = 'other'
        """,
        "answer = (observe(Known()), observe(Other()))",
        ("builtins.int", "builtins.str"),
        id="both-known-fields",
    ),
)


def _run_field_preset(root: Path, preset: AblationPreset) -> SessionOutput:
    config = build_preset_config(preset)
    return DemandDrivenOrchestrator().run_project(
        str(root),
        enable_global_base=config.enable_global_base,
        enable_local_refine=config.enable_local_refine,
        enable_smt=config.enable_smt,
        enable_backfill=config.enable_backfill,
        max_refinement_queries=config.max_refinement_queries,
        pointer_opts=config.pointer,
        ai_opts=config.ai,
    )


@pytest.mark.parametrize(
    "preset", (AblationPreset.TARGET_0_GLOBAL_BASE, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
)
@pytest.mark.parametrize(("declaration", "tail", "expected"), _FIELD_CASES)
def test_field_projection_preserves_receiver_and_lookup_boundaries(
    tmp_path: Path,
    preset: AblationPreset,
    declaration: str,
    tail: str,
    expected: tuple[str, ...],
) -> None:
    code = dedent(declaration) + _FIELD_READ + tail + "\n"
    source = tmp_path / "fixture.py"
    source.write_text(code, encoding="utf-8")
    native: dict[str, object] = {"__name__": "fixture"}
    exec(compile(code, str(source), "exec", dont_inherit=True), native)
    answer = native["answer"]
    assert isinstance(answer, tuple)
    actual = frozenset(f"builtins.{type(value).__name__}" for value in answer)
    assert "builtins.str" in actual
    output = _run_field_preset(tmp_path, preset)
    assert not output.syntax_residuals
    records = TypeInferenceClient().extract_project_types(output)
    site = "fixture", "observe", "receiver.data"
    (field,) = (
        record
        for record in records
        if (record.module, record.lexical_scope, record.var_location) == site
    )
    assert field.inferred_types == expected
    assert field.has_open_boundary
    truth = DynamicTraceBundle("authored", frozenset(), {site: actual}, 1, False)
    audit = SoundnessDiffGuard().audit(records, frozenset(), {}, truth)
    assert audit.passed_soundness and not audit.closed_bugs
    assert {alert.missing_item for alert in audit.open_gaps} == actual.difference(expected)


@pytest.mark.parametrize(
    "preset", (AblationPreset.TARGET_0_GLOBAL_BASE, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
)
@pytest.mark.parametrize("read_during_init", (False, True), ids=("store-only", "open-read"))
def test_field_record_distinguishes_closed_store_from_open_read(
    tmp_path: Path, preset: AblationPreset, read_during_init: bool
) -> None:
    code = """
    def _entry():
        class Box:
            def __init__(self):
                self.data = 3
        box = Box()
        return box.data
    answer = _entry()
    """
    source = dedent(code)
    if read_during_init:
        source = source.replace("self.data = 3", "self.data = 3\n            self.copy = self.data")
    native: dict[str, object] = {"__name__": "fixture"}
    exec(compile(source, "<authored singleton field>", "exec", dont_inherit=True), native)
    assert native["answer"] == 3
    (tmp_path / "fixture.py").write_text(source, encoding="utf-8")
    output = _run_field_preset(tmp_path, preset)
    records = TypeInferenceClient().extract_project_types(output)
    (field,) = (item for item in records if item.var_location == "self.data")
    assert field.lexical_scope == "_entry.<locals>.Box.__init__"
    assert field.inferred_types == ("builtins.int",)
    assert field.has_open_boundary is read_during_init


def test_named_bottom_field_is_exported_as_an_open_empty_record(tmp_path: Path) -> None:
    code = """
    class Box:
        pass
    box = Box()
    try:
        answer = box.data
    except AttributeError:
        answer = 3
    """
    source = dedent(code)
    native: dict[str, object] = {"__name__": "fixture"}
    exec(compile(source, "<authored absent field>", "exec", dont_inherit=True), native)
    assert native["answer"] == 3
    output = _analyze(tmp_path, source)
    records = TypeInferenceClient().extract_project_types(output)
    (field,) = (item for item in records if item.var_location == "box.data")
    assert field.inferred_types == () and field.has_open_boundary


def test_compiler_receiver_name_cannot_be_a_lexical_field_label(tmp_path: Path) -> None:
    code = """
    class Box:
        def __init__(self): self.data = 3
    def make():
        return Box()
    answer = make().data
    """
    source = dedent(code)
    native: dict[str, object] = {"__name__": "fixture"}
    exec(compile(source, "<authored temporary receiver>", "exec", dont_inherit=True), native)
    assert native["answer"] == 3
    output = _analyze(tmp_path, source)
    records = TypeInferenceClient().extract_project_types(output)
    assert {row.var_location for row in records if row.var_location.endswith(".data")} == {
        "self.data",
    }


def test_ranked_export_keeps_edges_and_counts_only_dispatch_sites(tmp_path: Path) -> None:
    output = _analyze(
        tmp_path,
        "def known(): return 1\ndef route():\n    marker = None is None\n"
        "    known()\n    unknown()\nroute()\n",
    )
    closed, mixed = _CALL_GRAPH.extract_ranked_call_graph(output, NonPruningTriageBypass())
    assert {closed.edge, mixed.edge} == _CALL_GRAPH.extract_call_graph(output)
    assert (closed.edge.caller_scope, closed.rationale_tag) == ("fixture", "closed_exact")
    assert (mixed.edge.caller_scope, mixed.rationale_tag) == ("fixture.route", "open_coexisting")
    assert [closed.confidence_score, mixed.confidence_score] == pytest.approx([0.95, 0.65])


@pytest.mark.parametrize("explicit_append", (False, True))
def test_eager_dispatch_uses_statement_identity_and_keeps_legacy_edges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, explicit_append: bool
) -> None:
    sibling = "; result.append(31)" if explicit_append else ""
    source = (
        "def payload(value): return value\n"
        "def lowered(hook):\n"
        "    result = []\n"
        f"    result.append(payload(23)){sibling}\n"
        "    hook(result)\n"
        "    return result\n"
        "def lazy(): yield payload(41)\n"
        "out = lowered(lambda value: None)\n"
    )
    stored: dict[str, StmtId] = {}
    publish = ir_cfg_builder.IRAndCFGBuilder._publish_scope

    def mark(
        builder: ir_cfg_builder.IRAndCFGBuilder,
        scope: ir_nodes.IRScopeUnit,
        frame: ir_cfg_builder._Frame,
        source_matches: bool,
    ) -> None:
        if scope.qualname == "fixture.lowered":
            assert scope.parent_scope_id == ScopeId(0)
            lookups = [
                stmt
                for stmt in scope.stmts
                if isinstance(stmt, ir_nodes.IRLoadAttr) and stmt.attr_name == "append"
            ]
            append_names = {stmt.target for stmt in lookups}
            calls = [
                stmt
                for stmt in scope.stmts
                if isinstance(stmt, ir_nodes.IRCallStmt) and stmt.func_var in append_names
            ]
            assert len(calls) == len(lookups) == 1 + int(explicit_append)
            assert {call.span.start_line for call in calls} == {4}
            (payload,) = [
                stmt
                for stmt in scope.stmts
                if isinstance(stmt, ir_nodes.IRCallStmt) and stmt.func_var == "payload"
            ]
            stored["payload"] = payload.stmt_id
            for index, call in enumerate(calls):
                stored[f"append_{index}"] = call.stmt_id
            scope = replace(
                scope,
                is_comprehension=True,
                eager_call_owner=scope.parent_scope_id,
                compiler_only_dispatch_ids=frozenset({lookups[0].stmt_id, calls[0].stmt_id}),
            )
        return publish(builder, scope, frame, source_matches)

    monkeypatch.setattr(ir_cfg_builder.IRAndCFGBuilder, "_publish_scope", mark)
    output = _analyze(tmp_path, source)
    assert not output.call_target_refinements
    by_site = output.pt_solver.call_edges_by_statement()
    append_origins = {
        site for site, edge in by_site if edge.callee_qualname == "builtins.list.append"
    }
    assert append_origins == {site for key, site in stored.items() if key.startswith("append_")}
    legacy = NormalizedCallEdge("fixture", "fixture.lowered", 9, "legacy:unindexed", "Exact")
    aggregate = output.pt_solver.call_edges()
    monkeypatch.setattr(type(output.pt_solver), "call_edges", lambda _solver: (*aggregate, legacy))
    atom = output.sym_index.resolve_qualname("fixture.payload")
    assert atom is not None
    ready = output.call_target_refinements.put(
        stored["payload"], ProductLatticeVal.from_exact_atom(atom)
    )

    for session in (output, replace(output, call_target_refinements=ready)):
        edges = _CALL_GRAPH.extract_call_graph(session)
        ranked = _CALL_GRAPH.extract_ranked_call_graph(session, NonPruningTriageBypass())
        assert {row.edge for row in ranked} == edges and len(ranked) == len(edges)
        assert legacy in edges
        payloads = {
            (edge.caller_scope, edge.callsite_line)
            for edge in edges
            if edge.callee_qualname == "fixture:payload"
        }
        assert payloads == {("fixture", 4), ("fixture.lazy", 7)}
        appends = {
            (edge.caller_scope, edge.callsite_line)
            for edge in edges
            if edge.callee_qualname == "builtins.list.append"
        }
        assert appends == ({("fixture", 4)} if explicit_append else set())
        assert _CALL_GRAPH.caller_open_boundaries(session)["fixture"]
        assert all(
            row.rationale_tag == "open_coexisting"
            for row in ranked
            if row.edge.caller_scope == "fixture" and row.edge.callee_qualname == "fixture:payload"
        )


def test_eager_dispatch_retains_legacy_solver_aggregate_without_statement_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = _analyze(tmp_path, "def payload(): return 41\nresult = payload()\n")
    expected = _CALL_GRAPH.extract_call_graph(output)
    assert expected
    monkeypatch.delattr(type(output.pt_solver), "call_edges_by_statement")
    assert _CALL_GRAPH.extract_call_graph(output) == expected


def test_eager_openness_preserves_an_unverified_child_caller(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish = ir_cfg_builder.IRAndCFGBuilder._publish_scope

    def mark(
        builder: ir_cfg_builder.IRAndCFGBuilder,
        scope: ir_nodes.IRScopeUnit,
        frame: ir_cfg_builder._Frame,
        source_matches: bool,
    ) -> None:
        if scope.qualname == "fixture.lowered":
            (compiler_call,) = (
                stmt
                for stmt in scope.stmts
                if isinstance(stmt, ir_nodes.IRCallStmt) and stmt.func_var == "internal_unresolved"
            )
            scope = replace(
                scope,
                is_comprehension=True,
                eager_call_owner=ScopeId(0),
                compiler_only_dispatch_ids=frozenset({compiler_call.stmt_id}),
            )
        publish(builder, scope, frame, source_matches)

    monkeypatch.setattr(ir_cfg_builder.IRAndCFGBuilder, "_publish_scope", mark)
    output = _analyze(
        tmp_path,
        "def payload(): return 41\ndef lowered():\n    internal_unresolved()\n"
        "    return payload()\nanswer = lowered()\n",
    )
    (child,) = (
        scope_id
        for scope_id in output.sym_index.scope_ids_in_project()
        if output.sym_index.get_scope_unit(scope_id).qualname == "fixture.lowered"
    )
    intern, symbols = output.intern, output.sym_index
    solver = type(output.pt_solver)(intern, output.norm, symbols, output.tamper_indexer)
    for scope_id in (ScopeId(0), child):
        (call,) = (
            stmt
            for stmt in symbols.get_scope_unit(scope_id).stmts
            if isinstance(stmt, ir_nodes.IRCallStmt) and stmt.func_var != "internal_unresolved"
        )
        atom = symbols.resolve_qualname(f"fixture.{call.func_var}")
        assert atom is not None
        callee = intern.intern_slot(make_var_slot_desc(scope_id, call.func_var))
        anchor = intern.intern_slot(make_call_target_slot_desc(call.stmt_id))
        value = ProductLatticeVal.from_exact_atom(atom)
        solver.add_base_fact(callee, value)
        solver.add_base_fact(anchor, value)
    solver.solve_to_fixpoint()
    output = replace(output, pt_solver=solver)
    uncovered: set[ScopeId] = set()
    monkeypatch.setattr(
        type(solver), "is_all_callers_closed", lambda _, site: site not in uncovered
    )
    assert not _CALL_GRAPH.caller_open_boundaries(output)["fixture"]
    ranked = _CALL_GRAPH.extract_ranked_call_graph(output, NonPruningTriageBypass())
    assert any(
        row.edge.callee_qualname == "fixture:payload" and row.rationale_tag == "closed_exact"
        for row in ranked
    )
    uncovered.add(child)
    assert _CALL_GRAPH.caller_open_boundaries(output)["fixture"]


def _type_rows(output: SessionOutput) -> dict[tuple[str, str], NormalizedTypeRecord]:
    records = TypeInferenceClient().extract_project_types(output)
    assert records == tuple(sorted(records))
    return {(record.lexical_scope, record.var_location): record for record in records}


def test_container_type_parameters_require_materialized_keys_and_elements(tmp_path: Path) -> None:
    output = _analyze(
        tmp_path,
        """\
precise = {'word': 1, 0: 'text'}
mixed = [1, 'text']
packed = (1, False)
unique = {0, 'word'}
empty = {}
unknown_key = {external(): 1}
unknown_value = {'word': external()}
unknown_element = [1, external()]
""",
    )
    records = _type_rows(output)
    expected = {
        "precise": "builtins.dict[builtins.int | builtins.str, builtins.int | builtins.str]",
        "mixed": "builtins.list[builtins.int | builtins.str]",
        "packed": "builtins.tuple[builtins.bool, builtins.int]",
        "unique": "builtins.set[builtins.int | builtins.str]",
        "empty": "builtins.dict",
        "unknown_key": "builtins.dict",
        "unknown_value": "builtins.dict",
        "unknown_element": "builtins.list",
    }
    assert not output.syntax_residuals
    for name, inferred in expected.items():
        assert records["<module>", name] == NormalizedTypeRecord(
            "fixture", "<module>", name, (inferred,), False
        )


def test_type_exports_match_native_coroutine_and_dictionary_views(tmp_path: Path) -> None:
    source = """\
async def work():
    return 7

pending = work()
source = {'key': 1}
keys = source.keys()
values = source.values()
items = source.items()
"""
    output = _analyze(tmp_path, source)
    records = _type_rows(output)
    namespace: dict[str, object] = {}
    exec(compile(source, "<authored coroutine and views>", "exec"), namespace)
    pending = namespace["pending"]
    assert inspect.iscoroutine(pending)
    try:
        assert records["<module>", "pending"].inferred_types == ("typing.Coroutine",)
        assert records["work", "<return>"].inferred_types == ("builtins.int",)
        for name in ("keys", "values", "items"):
            actual = type(namespace[name])
            expected = f"{actual.__module__}.{actual.__qualname__}"
            assert records["<module>", name].inferred_types == (expected,)
            assert not records["<module>", name].has_open_boundary
    finally:
        pending.close()


def test_type_projection_uses_runtime_labels_for_qualified_abstract_atoms() -> None:
    # Solver summaries can retain a container/view category after losing its own subtype.
    summaries = (
        (AtomDescriptor(AtomKind.FLOAT_TOP, "$widened_float"), (), "builtins.float"),
        (
            AtomDescriptor(AtomKind.DICT_VIEW, "$unknown_dict_view"),
            (),
            "collections.abc.MappingView",
        ),
        (
            AtomDescriptor(AtomKind.INSTANCE, "fixture:set", class_qualname="set"),
            ("builtins.str",),
            "builtins.set[builtins.str]",
        ),
    )
    for atom, types, spelling in summaries:
        assert format_atom_runtime_type(atom, types) == spelling


def test_signature_and_returns_keep_missing_calls_open(tmp_path: Path) -> None:
    output = _analyze(
        tmp_path,
        """\
def bind(left, /, tied, *rest, flag, **extras):
    tied = 'reassigned'
    if flag:
        return left
bind(7, 5, 9, flag=True, extra=0)

def incomplete(container):
    if container:
        return container[0]
    return False

def helper():
    return unknown()

def delegates():
    return helper()

def bare():
    return

def _identity(value):
    return value

seen = _identity(1)
""",
    )
    records = _type_rows(output)
    assert records["bind", "left"].inferred_types == ("builtins.int",)
    assert records["bind", "tied"].inferred_types == ("builtins.int", "builtins.str")
    assert records["bind", "flag"].inferred_types == ("builtins.bool",)
    for name in ("rest", "extras"):
        assert records["bind", name].has_open_boundary
    assert records["bind", "<return>"].inferred_types == ("NoneType", "builtins.int")
    assert records["incomplete", "<return>"].inferred_types == ("builtins.bool",)
    assert records["incomplete", "<return>"].has_open_boundary
    assert not records["delegates", "<return>"].inferred_types
    assert records["delegates", "<return>"].has_open_boundary
    assert records["bare", "<return>"].inferred_types == ("NoneType",)
    assert not records["bare", "<return>"].has_open_boundary
    assert records["_identity", "<return>"].inferred_types == ("builtins.int",)
    assert not records["_identity", "<return>"].has_open_boundary


def test_return_fallback_distinguishes_a_syntax_residual_from_implicit_none(tmp_path: Path) -> None:
    output = _analyze(
        tmp_path,
        """\
async def walk(stream):
    async for element in stream(1):
        return element

def adjacent():
    marker = None
""",
    )
    (residual,) = output.syntax_residuals
    assert residual.node_type == "AsyncFor"
    record = _type_rows(output)["walk", "<return>"]
    assert record.inferred_types == ("NoneType",)
    assert record.has_open_boundary

    complete = _analyze(tmp_path, "def adjacent():\n    marker = None\n")
    assert not complete.syntax_residuals
    record = _type_rows(complete)["adjacent", "<return>"]
    assert record.inferred_types == ("NoneType",)
    assert not record.has_open_boundary


def test_instance_field_evidence_stays_separate_from_descriptor_result(tmp_path: Path) -> None:
    source = """\
class Descriptor:
    def __get__(self, instance, owner):
        return 'descriptor output'

class Item:
    label = Descriptor()
    def __init__(self):
        self.stored = 12

    def read(self):
        descriptor_result = self.label
        real_field = self.stored
        return real_field

record = Item().read()
"""
    output = _analyze(tmp_path, source)
    namespace: dict[str, object] = {}
    exec(compile(source, "<authored field and descriptor>", "exec"), namespace)
    assert namespace["record"] == 12
    records = _type_rows(output)
    assert records["<module>", "Item"].inferred_types == ("builtins.type[fixture.Item]",)
    assert records["Item.__init__", "self.stored"].inferred_types == ("builtins.int",)
    assert records["Item.read", "self.stored"].inferred_types == ("builtins.int",)
    assert records["Item.read", "<return>"].inferred_types == ("builtins.int",)
    # The source-backed getter owns its return. The unresolved read is still open.
    assert records["Descriptor.__get__", "<return>"].inferred_types == ("builtins.str",)
    assert records["Item.read", "self.label"].has_open_boundary


def test_type_metrics_compare_native_runtime_aliases_on_lexical_coordinates(tmp_path: Path) -> None:
    source = """\
def callback():
    return None

empty = callback()
items = [True, 1]
"""
    records = TypeInferenceClient().extract_project_types(_analyze(tmp_path, source))
    observed = {
        ("fixture", "<module>", "callback"): frozenset({"builtins.function"}),
        ("fixture", "<module>", "empty"): frozenset({"builtins.NoneType"}),
        ("fixture", "<module>", "items"): frozenset({"list", "set"}),
        ("fixture", "different_scope", "items"): frozenset({"builtins.list"}),
        ("fixture", "<module>", "gone"): frozenset({"object"}),
    }
    trivial = NormalizedTypeRecord("fixture", "<module>", "gone", ("typing.Any",), True)
    assert compute_type_recall_and_coverage((*records, trivial), observed) == (0.5, 0.6)
    assert compute_type_recall_and_coverage(records, {}) == (1.0, 1.0)
    assert compute_type_recall_and_coverage(
        records, {("fixture", "<module>", "items"): frozenset()}
    ) == (1.0, 1.0)


def test_legacy_bound_refinement_uses_only_its_materialized_receiver(tmp_path: Path) -> None:
    source = """\
class Active:
    def run(self): return 11
class Dormant:
    def run(self): return 23
def __getattr__(name): return None
item = Active() if True else Dormant()
seen = item.run()
"""
    output = _analyze(tmp_path, source, mode_a=True)
    ((site, published),) = output.mode_a_overlays.items()
    ((allocation, _, _, _),) = published.allocations
    legacy = replace(output, mode_a_overlays=output.mode_a_overlays.remove(site))
    namespace: dict[str, object] = {}
    exec(compile(source, "<authored bound refinement>", "exec"), namespace)
    assert namespace["seen"] == 11

    def targets(snapshot: SessionOutput) -> set[str]:
        return {
            edge.callee_qualname
            for edge in _CALL_GRAPH.extract_call_graph(snapshot)
            if edge.callsite_line == 7
        }

    assert targets(legacy) == {"fixture:Active.run"}
    without_receiver = replace(legacy, refined_queries=legacy.refined_queries.remove(allocation))
    assert targets(without_receiver) == {"fixture:Active.run", "fixture:Dormant.run"}

    (_, _, _, _), (other_site, _, _, _) = published.constructors
    unrelated = output.refined_queries.get(other_site)
    assert unrelated is not None
    wrong_receiver = replace(
        legacy, refined_queries=legacy.refined_queries.put(allocation, unrelated)
    )
    assert targets(wrong_receiver) == {"fixture:Active.run", "fixture:Dormant.run"}


@pytest.mark.parametrize(
    "declaration",
    (
        "class Resource:\n    __delitem__ = update\n",
        "class Resource:\n    def __delitem__(self, key): results.append('old')\n"
        "Resource.__delitem__ = update\n",
    ),
)
def test_unverified_delete_hook_binding_preserves_open_dispatch(
    tmp_path: Path,
    declaration: str,
) -> None:
    source = (
        "results = []\ndef update(self, key): results.append(key)\n"
        f"{declaration}receiver = Resource()\ndel receiver[7]\n"
    )
    namespace: dict[str, object] = {}
    exec(compile(source, "<authored delete hook rebinding>", "exec"), namespace)
    assert namespace["results"] == [7]
    output = _analyze(tmp_path, source)
    edges = _CALL_GRAPH.extract_call_graph(output)
    assert all(edge.callee_qualname != "fixture:Resource.__delitem__" for edge in edges)
    assert _CALL_GRAPH.caller_open_boundaries(output)["fixture"]


@pytest.mark.parametrize(
    ("prefix", "class_binding", "receiver", "result", "getter"),
    (
        ("", "", "Service()", 17, True),
        ("", "", "Service", property, False),
        ("def substitute(fn): return 23\n", "    property = substitute\n", "Service()", 23, False),
    ),
)
def test_builtin_property_getter_requires_an_instance_and_the_real_decorator(
    tmp_path: Path, prefix: str, class_binding: str, receiver: str, result: object, getter: bool
) -> None:
    source = (
        f"{prefix}class Service:\n{class_binding}    @property\n"
        "    def measured(self): return 17\n"
        f"probe = {receiver}.measured\n"
    )
    native: dict[str, object] = {}
    exec(compile(source, "fixture.py", "exec"), native)
    if result is property:
        assert isinstance(native["probe"], property)
    else:
        assert native["probe"] == result
    output = _analyze(tmp_path, source)
    edges = _CALL_GRAPH.extract_call_graph(output)
    assert any(edge.callee_qualname == "fixture:Service.measured" for edge in edges) is getter


@pytest.mark.parametrize(
    ("preamble", "binding", "result", "getter"),
    (
        ("from builtins import property as aliased\n", "measured = aliased(get_value)", 17, True),
        ("", "alias = get_value\n    measured = property(alias)", 17, True),
        ("", "get_value = 23\n    measured = property(get_value)", 31, False),
        (
            "def substitute(self): return 23\n",
            "get_value = substitute\n    measured = property(get_value)",
            23,
            False,
        ),
    ),
)
def test_builtin_property_projects_only_the_witnessed_getter_argument(
    tmp_path: Path, preamble: str, binding: str, result: int, getter: bool
) -> None:
    source = (
        f"{preamble}class Service:\n    def get_value(self): return 17\n    {binding}\n"
        "try:\n    probe = Service().measured\nexcept TypeError:\n    probe = 31\n"
    )
    native: dict[str, object] = {}
    exec(compile(source, "fixture.py", "exec"), native)
    assert native["probe"] == result
    output = _analyze(tmp_path, source)
    edges = CallGraphClient(allow_lexical_heuristics=True).extract_call_graph(output)
    assert any(edge.callee_qualname == "fixture:Service.get_value" for edge in edges) is getter
    pure_edges = _CALL_GRAPH.extract_call_graph(output)
    assert all(edge.provenance == "Exact" for edge in pure_edges)
    if not getter:
        assert all(edge.callee_qualname != "fixture:Service.get_value" for edge in pure_edges)


def test_imported_builtin_property_alias_applies_to_the_decorated_function(tmp_path: Path) -> None:
    source = """\
from builtins import property as aliased
class Service:
    @aliased
    def measured(self):
        return 17
probe = Service().measured
"""
    native: dict[str, object] = {}
    exec(compile(source, "fixture.py", "exec"), native)
    assert native["probe"] == 17
    output = _analyze(tmp_path, source)
    assert any(
        edge.callee_qualname == "fixture:Service.measured"
        for edge in _CALL_GRAPH.extract_call_graph(output)
    )


@pytest.mark.parametrize(
    ("definition", "replacement", "native_result", "witnessed"),
    (
        ("@property\n    def measured(self): return 17", "", 17, True),
        (
            "def read(self): return 17\n    measured = property(read)",
            "alias = Service\nalias.measured = 23\n",
            23,
            False,
        ),
        (
            "def read(self): return 17\n    measured = property(read)",
            "class Alternate:\n    measured = 37\n"
            "def allocate(cls): return Alternate()\n"
            "alias = Service\nalias.__new__ = staticmethod(allocate)\n",
            37,
            False,
        ),
    ),
)
def test_nominal_constructor_hint_does_not_attest_to_a_getter(
    tmp_path: Path, definition: str, replacement: str, native_result: int, witnessed: bool
) -> None:
    source = (
        f"class Service:\n    {definition}\n{replacement}"
        "holder = Service()\nprobe = holder.measured\n"
    )
    output = _analyze(tmp_path, source)
    native = run_path(str(tmp_path / "fixture.py"))
    assert native["probe"] == native_result
    assert not output.syntax_residuals

    getter_name = "fixture:Service.measured" if witnessed else "fixture:Service.read"
    lexical_client = CallGraphClient(allow_lexical_heuristics=True)
    for current in (False, True):
        edges = lexical_client.extract_call_graph(output, current=current)
        getter = {
            edge.provenance
            for edge in edges
            if (edge.caller_scope, edge.callsite_line, edge.callee_qualname)
            == ("fixture", len(source.splitlines()), getter_name)
        }
        assert getter == ({"Exact", "HeuristicSeed"} if witnessed else {"HeuristicSeed"})
        pure_edges = _CALL_GRAPH.extract_call_graph(output, current=current)
        pure_getter = {
            edge.provenance
            for edge in pure_edges
            if (edge.caller_scope, edge.callsite_line, edge.callee_qualname)
            == ("fixture", len(source.splitlines()), getter_name)
        }
        assert pure_getter == ({"Exact"} if witnessed else set())
        assert all(edge.provenance == "Exact" for edge in pure_edges)
        if not witnessed:
            assert _CALL_GRAPH.caller_open_boundaries(output, current=current)["fixture"]
        ranked = lexical_client.extract_ranked_call_graph(
            output, NonPruningTriageBypass(), current=current
        )
        assert len(ranked) == len(edges) and {record.edge for record in ranked} == edges


def test_custom_descriptor_retains_its_class_access_hook(tmp_path: Path) -> None:
    source = """\
class Descriptor:
    def __get__(self, obj, owner):
        return 37 if obj is None else 41

class Service:
    measured = Descriptor()

probe = Service.measured
"""
    native: dict[str, object] = {}
    exec(compile(source, "fixture.py", "exec"), native)
    assert native["probe"] == 37
    output = _analyze(tmp_path, source)
    assert any(
        edge.callee_qualname == "fixture:Descriptor.__get__"
        for edge in _CALL_GRAPH.extract_call_graph(output)
    )


@pytest.mark.parametrize("join_reads", (False, True))
def test_live_exports_share_one_real_redirect_withdrawal(tmp_path: Path, join_reads: bool) -> None:
    source = "data={0:'other',1:17}\nkey=0\nif True:\n    key=1\nprobe=data[key]\n"
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path))
    inference = TypeInferenceClient()
    (record,) = output.backfill_records
    original = inference.extract_project_types(output)
    assert inference.extract_project_types(output, current=True) == original
    assert next(row for row in original if row.var_location == "probe").inferred_types == (
        "builtins.int",
    )
    assert run_path(str(path))["probe"] == 17

    solver, intern = output.pt_solver, output.intern
    (scope,) = output.sym_index.scope_ids_in_project()
    late = intern.intern_slot(make_var_slot_desc(scope, "$new_producer"))
    string = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "'other'", const_val="other"))
    cert = intern.alloc_cert_id()
    solver.add_base_fact(late, ProductLatticeVal.from_exact_atom(string), cert)
    solver.add_edge(late, record.target_slot, EdgeKind.DEFAULT_COARSE_SUB, cert)
    with pytest.raises(TCBInvariantViolationError, match="Settle the points-to solver"):
        inference.extract_project_types(output, current=True)
    solver.solve_to_fixpoint()
    assert not solver.get_slot_val(record.target_slot).v_exact.contains(string)

    triage = NonPruningTriageBypass()

    def project(
        captured: SessionOutput,
    ) -> tuple[
        frozenset[NormalizedCallEdge],
        tuple[NormalizedTypeRecord, ...],
        tuple[TriageScoreRecord, ...],
        dict[str, bool],
    ]:
        return (
            _CALL_GRAPH.extract_call_graph(captured),
            inference.extract_project_types(captured),
            _CALL_GRAPH.extract_ranked_call_graph(captured, triage),
            _CALL_GRAPH.caller_open_boundaries(captured),
        )

    if join_reads:
        result = project_session_output(output, project, current=True)
        settled = solver.settled_publication()
    else:
        # Exporting edges first retires the obsolete redirect.
        edges_only = _CALL_GRAPH.extract_call_graph(output, current=True)
        settled = solver.settled_publication()
        result = (
            edges_only,
            inference.extract_project_types(output, current=True),
            _CALL_GRAPH.extract_ranked_call_graph(output, triage, current=True),
            _CALL_GRAPH.caller_open_boundaries(output, current=True),
        )
    edges, rows, ranked, boundaries = result
    assert settled is not None and solver.get_slot_val(record.target_slot).v_exact.contains(string)
    assert not solver.active_anchor_redirects()
    (probe,) = (row for row in rows if row.var_location == "probe")
    assert probe.has_open_boundary and set(probe.inferred_types) == {"builtins.int", "builtins.str"}
    assert {result.edge for result in ranked} == edges
    assert boundaries
    assert solver.settled_publication() is settled and output.backfill_records == (record,)


def test_live_call_export_retains_fallback_and_rejects_retired_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = (
        "def a(): return 11\ndef b(): return 23\n"
        "def __getattr__(name): return None\ndef _go():\n"
        "    select = a if True else b\n    return select()\nprobe = _go()\n"
    )
    output = _analyze(tmp_path, source, mode_a=True)
    path = tmp_path / "fixture.py"
    solver, intern = output.pt_solver, output.intern
    assert len(output.mode_a_overlays) == 1 and type(solver) is IncrementalPointsToSolver

    def selected(edges: frozenset[NormalizedCallEdge]) -> set[str]:
        return {edge.callee_qualname for edge in edges if edge.caller_scope == "fixture._go"}

    edges = _CALL_GRAPH.extract_call_graph(output, current=True)
    assert edges == _CALL_GRAPH.extract_call_graph(output)
    assert selected(edges) == {"fixture:a"} and run_path(str(path))["probe"] == 11
    with monkeypatch.context() as no_index:
        no_index.delattr(type(solver), "call_edges_by_statement")
        fallback = _CALL_GRAPH.extract_call_graph(output, current=True)
        assert selected(fallback) == {"fixture:a", "fixture:b"}
        ranked = _CALL_GRAPH.extract_ranked_call_graph(
            output, NonPruningTriageBypass(), current=True
        )
        assert {row.edge for row in ranked} == fallback

    module = next(
        scope
        for scope in output.sym_index.scope_ids_in_project()
        if output.sym_index.get_scope_unit(scope).qualname == "fixture"
    )
    source_slot = intern.intern_slot(make_var_slot_desc(module, "$external_observation"))
    extra = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "23", const_val=23))
    solver.add_base_fact(
        source_slot, ProductLatticeVal.from_exact_atom(extra), intern.alloc_cert_id()
    )
    solver.solve_to_fixpoint()
    refreshed = _CALL_GRAPH.extract_call_graph(output, current=True)
    assert selected(refreshed) == {"fixture:a", "fixture:b"}
    ranked = _CALL_GRAPH.extract_ranked_call_graph(output, NonPruningTriageBypass(), current=True)
    assert {row.edge for row in ranked} == refreshed and len(ranked) == len(refreshed)
    assert _CALL_GRAPH.caller_open_boundaries(output, current=True) == (
        _CALL_GRAPH.caller_open_boundaries(output.read_current(lambda captured: captured))
    )

    path.write_text(source.replace("if True", "if False"), encoding="utf-8")
    assert selected(_CALL_GRAPH.extract_call_graph(output)) == {"fixture:a"}
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED"):
        _CALL_GRAPH.extract_call_graph(output, current=True)
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED"):
        _CALL_GRAPH.extract_ranked_call_graph(output, NonPruningTriageBypass(), current=True)
    fresh = _analyze(tmp_path, path.read_text(encoding="utf-8"), mode_a=True)
    assert selected(_CALL_GRAPH.extract_call_graph(fresh, current=True)) == {"fixture:b"}
    assert run_path(str(path))["probe"] == 23


def test_live_export_keeps_standalone_and_direct_views(tmp_path: Path) -> None:
    (tmp_path / "fixture.py").write_text("def f(): return 17\nvalue = f()\n", encoding="utf-8")
    engine = DemandDrivenOrchestrator()
    standalone = engine.run_project(str(tmp_path), enable_global_base=False)
    settled = engine.run_project(str(tmp_path))
    direct_solver = IncrementalPointsToSolver(
        settled.intern, settled.norm, settled.sym_index, settled.tamper_indexer
    )
    direct = replace(settled, pt_solver=direct_solver)
    inference = TypeInferenceClient()
    triage = NonPruningTriageBypass()
    for session in (standalone, direct):
        assert inference.extract_project_types(session, current=True) == (
            inference.extract_project_types(session)
        )
        assert _CALL_GRAPH.extract_call_graph(session, current=True) == (
            _CALL_GRAPH.extract_call_graph(session)
        )
        assert _CALL_GRAPH.extract_ranked_call_graph(session, triage, current=True) == (
            _CALL_GRAPH.extract_ranked_call_graph(session, triage)
        )
        assert _CALL_GRAPH.caller_open_boundaries(session, current=True) == (
            _CALL_GRAPH.caller_open_boundaries(session)
        )


def test_combined_live_projection_declines_output_after_intervening_mutation(
    tmp_path: Path,
) -> None:
    output = _analyze(tmp_path, "def f(): return 17\nvalue = f()\n")
    inference = TypeInferenceClient()
    solver, intern = output.pt_solver, output.intern
    module = next(
        scope
        for scope in output.sym_index.scope_ids_in_project()
        if output.sym_index.get_scope_unit(scope).qualname == "fixture"
    )
    late = intern.intern_slot(make_var_slot_desc(module, "value"))
    atom = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "'new'", const_val="new"))

    def changes_between_exports(
        captured: SessionOutput,
    ) -> tuple[frozenset[NormalizedCallEdge], tuple[NormalizedTypeRecord, ...]]:
        edges = _CALL_GRAPH.extract_call_graph(captured)
        assert any(edge.callee_qualname == "fixture:f" for edge in edges)
        solver.add_base_fact(late, ProductLatticeVal.from_exact_atom(atom), intern.alloc_cert_id())
        solver.solve_to_fixpoint()
        return edges, inference.extract_project_types(captured)

    with pytest.raises(TCBInvariantViolationError, match="graph changed during the read"):
        project_session_output(output, changes_between_exports, current=True)
    rows = inference.extract_project_types(output, current=True)
    (value,) = (row for row in rows if row.var_location == "value")
    assert set(value.inferred_types) == {"builtins.int", "builtins.str"}


def test_standalone_mode_a_overlay_consumes_when_call_target_refinements_empty(
    tmp_path: Path,
) -> None:
    fn_source = """\
def alpha(): return 11
def beta(): return 29
def __getattr__(name): return None
def _dispatch_fn():
    fn = alpha if True else beta
    return fn()
probe = _dispatch_fn()
"""
    out_fn = _analyze(tmp_path, fn_source, mode_a=True)
    assert run_path(str(tmp_path / "fixture.py"))["probe"] == 11
    assert len(out_fn.mode_a_overlays) == 1
    standalone_fn = replace(out_fn, call_target_refinements=ImmutableMap.empty())
    assert not standalone_fn.call_target_refinements and standalone_fn.mode_a_overlays
    fn_edges = _CALL_GRAPH.extract_call_graph(standalone_fn)
    fn_callees = {e.callee_qualname for e in fn_edges if e.caller_scope == "fixture._dispatch_fn"}
    assert fn_callees == {"fixture:alpha"}
    ranked_fn = _CALL_GRAPH.extract_ranked_call_graph(standalone_fn, NonPruningTriageBypass())
    assert {row.edge for row in ranked_fn} == fn_edges

    bound_source = """\
def __getattr__(name): return None
def _dispatch_bound():
    class FirstWorker:
        def run(self): return 41
    class SecondWorker:
        def run(self): return 53
    worker = FirstWorker() if True else SecondWorker()
    return worker.run()
probe = _dispatch_bound()
"""
    out_bound = _analyze(tmp_path, bound_source, mode_a=True)
    assert run_path(str(tmp_path / "fixture.py"))["probe"] == 41
    assert len(out_bound.mode_a_overlays) == 1
    standalone_bound = replace(out_bound, call_target_refinements=ImmutableMap.empty())
    assert not standalone_bound.call_target_refinements and standalone_bound.mode_a_overlays
    bound_edges = _CALL_GRAPH.extract_call_graph(standalone_bound)
    bound_callees = {
        e.callee_qualname for e in bound_edges if e.caller_scope == "fixture._dispatch_bound"
    }
    assert "fixture:_dispatch_bound.<locals>.FirstWorker.run" in bound_callees
    assert "fixture:_dispatch_bound.<locals>.SecondWorker.run" not in bound_callees

    dyn_edges = frozenset({
        ("fixture", "fixture._dispatch_bound"),
        ("fixture._dispatch_bound", "fixture._dispatch_bound.<locals>.FirstWorker.run"),
    })
    truth = DynamicTraceBundle("authored", dyn_edges, {}, 1, False)
    audit = SoundnessDiffGuard().audit(
        TypeInferenceClient().extract_project_types(standalone_bound),
        bound_edges,
        _CALL_GRAPH.caller_open_boundaries(standalone_bound),
        truth,
    )
    assert audit.passed_soundness and not audit.closed_bugs


def test_stdlib_and_unittest_v_heur_do_not_activate_lexical_constructor_guesses(
    tmp_path: Path,
) -> None:
    source = """\
import os
import unittest

class HelperBox:
    def read(self): return 7
    measured = property(read)

alias = HelperBox
alias.measured = 23
holder = HelperBox()
probe = holder.measured

class SampleCase(unittest.TestCase):
    def helper(self): return os.name
    def test_smoke(self):
        return self.helper()
"""
    (tmp_path / "fixture.py").write_text(source, encoding="utf-8")
    output = _run_field_preset(tmp_path, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    assert output.activation_counters.open_seed_accepted == 0
    any_v_heur = any(
        bool(output.pt_solver.get_slot_val(output.intern.intern_slot(output.intern.get_slot(i))).v_heur)
        for i in range(output.intern.slot_count())
    )
    assert any_v_heur

    pure_edges = _CALL_GRAPH.extract_call_graph(output)
    assert not any(e.callee_qualname == "fixture:HelperBox.read" for e in pure_edges)
    assert any(
        e.caller_scope == "fixture.SampleCase.test_smoke"
        and e.callee_qualname == "fixture:SampleCase.helper"
        and e.provenance == "HeuristicSeed"
        for e in pure_edges
    )
    lex_edges = CallGraphClient(allow_lexical_heuristics=True).extract_call_graph(output)
    assert any(
        e.callee_qualname == "fixture:HelperBox.read" and e.provenance == "HeuristicSeed"
        for e in lex_edges
    )


def test_c3_mro_suppresses_spurious_getattr_and_retains_sound_fallbacks(tmp_path: Path) -> None:
    source = """\
class RootNode:
    KIND = "ok"
    def base_op(self): return 1

class LeftNode(RootNode):
    def compute(self): return 10
    @classmethod
    def make_cls(cls): return 20
    @staticmethod
    def util_fn(): return 30
    @property
    def prop_val(self): return 40

class RightNode(RootNode):
    def compute(self): return 99

class LeafNode(LeftNode, RightNode):
    def __getattr__(self, name): return 500

class CustomHookNode:
    def work(self): return 3
    def __getattribute__(self, name): return object.__getattribute__(self, name)
    def __getattr__(self, name): return 700

def exercise_known():
    leaf = LeafNode()
    return (
        leaf.compute(),
        LeafNode.make_cls(),
        leaf.make_cls(),
        LeafNode.util_fn(),
        leaf.util_fn(),
        leaf.prop_val,
        len(leaf.KIND),
    )

def exercise_missing():
    leaf = LeafNode()
    return leaf.unknown_member

def exercise_custom_hook():
    node = CustomHookNode()
    return node.work()

known_res = exercise_known()
missing_res = exercise_missing()
hook_res = exercise_custom_hook()
"""
    (tmp_path / "fixture.py").write_text(source, encoding="utf-8")
    output = _run_field_preset(tmp_path, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    native = run_path(str(tmp_path / "fixture.py"))
    assert (native["known_res"], native["missing_res"], native["hook_res"]) == (
        (10, 20, 20, 30, 30, 40, 2),
        500,
        3,
    )

    edges = _CALL_GRAPH.extract_call_graph(output)
    by_caller: dict[str, set[str]] = {}
    for edge in edges:
        by_caller.setdefault(edge.caller_scope, set()).add(edge.callee_qualname)

    known_callees = by_caller["fixture.exercise_known"]
    assert "fixture:LeftNode.compute" in known_callees
    assert "fixture:LeftNode.make_cls" in known_callees
    assert "fixture:LeftNode.util_fn" in known_callees
    assert "fixture:LeftNode.prop_val" in known_callees
    assert "fixture:LeafNode.__getattr__" not in known_callees

    assert "fixture:LeafNode.__getattr__" in by_caller["fixture.exercise_missing"]
    assert "fixture:CustomHookNode.__getattr__" in by_caller["fixture.exercise_custom_hook"]

    dyn_edges = frozenset({
        ("fixture.exercise_known", "fixture.LeftNode.compute"),
        ("fixture.exercise_known", "fixture.LeftNode.make_cls"),
        ("fixture.exercise_known", "fixture.LeftNode.util_fn"),
        ("fixture.exercise_known", "fixture.LeftNode.prop_val"),
        ("fixture.exercise_missing", "fixture.LeafNode.__getattr__"),
        ("fixture.exercise_custom_hook", "fixture.CustomHookNode.work"),
    })
    truth = DynamicTraceBundle("authored", dyn_edges, {}, 1, False)
    audit = SoundnessDiffGuard().audit(
        TypeInferenceClient().extract_project_types(output),
        edges,
        _CALL_GRAPH.caller_open_boundaries(output),
        truth,
    )
    assert audit.passed_soundness and not audit.closed_bugs

    # Attribute deletion / dynamic setattr must conservatively retain __getattr__ fallback.
    tampered_src = source + "\ndelattr(LeftNode, 'compute')\n"
    (tmp_path / "fixture.py").write_text(tampered_src, encoding="utf-8")
    tampered_out = _run_field_preset(tmp_path, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    tampered_known = {
        e.callee_qualname
        for e in _CALL_GRAPH.extract_call_graph(tampered_out)
        if e.caller_scope == "fixture.exercise_known"
    }
    assert "fixture:LeafNode.__getattr__" in tampered_known


def test_call_graph_narrows_polymorphic_fanout_from_refined_queries_and_class_calls(
    tmp_path: Path,
) -> None:
    source = """\
def _run_pipeline():
    class FastEngine:
        def step(self): return 10
    class SlowEngine:
        def step(self): return 20
    cls = FastEngine if True else SlowEngine
    built = cls()
    chosen = FastEngine() if True else SlowEngine()
    alias = chosen
    return (built.step(), alias.step())

probe = _run_pipeline()
"""
    (tmp_path / "fixture.py").write_text(source, encoding="utf-8")
    assert run_path(str(tmp_path / "fixture.py"))["probe"] == (10, 10)
    out_t0 = _run_field_preset(tmp_path, AblationPreset.TARGET_0_GLOBAL_BASE)
    out_t1b = _run_field_preset(tmp_path, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)

    t0_by_line = {
        (e.callsite_line, e.callee_qualname)
        for e in _CALL_GRAPH.extract_call_graph(out_t0)
        if e.caller_scope == "fixture._run_pipeline"
    }
    edges_t1b = _CALL_GRAPH.extract_call_graph(out_t1b)
    t1b_by_line = {
        (e.callsite_line, e.callee_qualname)
        for e in edges_t1b
        if e.caller_scope == "fixture._run_pipeline"
    }
    assert (7, "fixture:_run_pipeline.<locals>.SlowEngine") in t0_by_line
    assert (10, "fixture:_run_pipeline.<locals>.SlowEngine.step") in t0_by_line
    assert (7, "fixture:_run_pipeline.<locals>.FastEngine") in t1b_by_line
    assert (7, "fixture:_run_pipeline.<locals>.SlowEngine") not in t1b_by_line
    assert (10, "fixture:_run_pipeline.<locals>.FastEngine.step") in t1b_by_line
    assert (10, "fixture:_run_pipeline.<locals>.SlowEngine.step") not in t1b_by_line
    assert len(t1b_by_line) < len(t0_by_line)

    dyn_edges = frozenset({
        ("fixture", "fixture._run_pipeline"),
        ("fixture._run_pipeline", "fixture._run_pipeline.<locals>.FastEngine.step"),
    })
    truth = DynamicTraceBundle("authored", dyn_edges, {}, 1, False)
    audit = SoundnessDiffGuard().audit(
        TypeInferenceClient().extract_project_types(out_t1b),
        edges_t1b,
        _CALL_GRAPH.caller_open_boundaries(out_t1b),
        truth,
    )
    assert audit.passed_soundness and not audit.closed_bugs


def test_type_inference_consumes_dual_track_refined_queries_and_settled_backfill(
    tmp_path: Path,
) -> None:
    backfill_src = (
        "data = {0: 'other', 1: 17}\nkey = 0\nif True:\n    key = 1\n"
        "val = data[key]\ncopied = val\n"
    )
    (tmp_path / "fixture.py").write_text(backfill_src, encoding="utf-8")
    assert run_path(str(tmp_path / "fixture.py"))["copied"] == 17
    out_bf = _run_field_preset(tmp_path, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    assert len(out_bf.backfill_records) == 1
    client = TypeInferenceClient()
    for current in (False, True):
        bf_rows = {
            (r.lexical_scope, r.var_location): r
            for r in client.extract_project_types(out_bf, current=current)
            if r.module == "fixture"
        }
        assert bf_rows[("<module>", "val")].inferred_types == ("builtins.int",)
        assert bf_rows[("<module>", "copied")].inferred_types == ("builtins.int",)

    fn_source = """\
def _compute_types():
    data = {0: "wrong", 1: 100}
    key = 0
    if True:
        key = 1
    val = data[key]
    copied = val
    return copied

def _read_field():
    class PayloadHolder:
        def __init__(self):
            self.item = "stale"
            self.item = 42
    holder = PayloadHolder()
    loaded = holder.item
    return loaded

probe = (_compute_types(), _read_field())
"""
    (tmp_path / "fixture.py").write_text(fn_source, encoding="utf-8")
    assert run_path(str(tmp_path / "fixture.py"))["probe"] == (100, 42)
    out_t1b = _run_field_preset(tmp_path, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    for current in (False, True):
        rows = client.extract_project_types(out_t1b, current=current)
        by_loc = {
            (r.lexical_scope, r.var_location): r for r in rows if r.module == "fixture"
        }
        assert by_loc[("_compute_types", "val")].inferred_types == ("builtins.int",)
        assert by_loc[("_compute_types", "copied")].inferred_types == ("builtins.int",)
        assert by_loc[("_compute_types", "<return>")].inferred_types == ("builtins.int",)
        assert not by_loc[("_compute_types", "val")].has_open_boundary

    read_scope = next(
        out_t1b.sym_index.get_scope_unit(sid)
        for sid in out_t1b.sym_index.scope_ids_in_project()
        if out_t1b.sym_index.get_scope_unit(sid).qualname == "fixture._read_field"
    )
    alloc_stmt = next(s for s in read_scope.stmts if isinstance(s, ir_nodes.IRCallStmt))
    load_stmt = next(s for s in read_scope.stmts if isinstance(s, ir_nodes.IRLoadAttr))
    inst_atom = next(
        AtomId(i)
        for i in range(out_t1b.intern.atom_count())
        if out_t1b.intern.get_atom(AtomId(i)).kind is AtomKind.INSTANCE
        and "PayloadHolder" in (out_t1b.intern.get_atom(AtomId(i)).class_qualname or "")
    )
    int_atom = next(
        AtomId(i)
        for i in range(out_t1b.intern.atom_count())
        if out_t1b.intern.get_atom(AtomId(i)).const_val == 42
    )
    rq = out_t1b.refined_queries.put(
        alloc_stmt.stmt_id, ProductLatticeVal.from_exact_atom(inst_atom)
    ).put(load_stmt.stmt_id, ProductLatticeVal.from_exact_atom(int_atom))
    field_refined = replace(out_t1b, refined_queries=rq)
    field_rows = {
        (r.lexical_scope, r.var_location): r
        for r in client.extract_project_types(field_refined)
        if r.module == "fixture"
    }
    assert field_rows[("_read_field", "holder.item")].inferred_types == ("builtins.int",)
    assert not field_rows[("_read_field", "holder.item")].has_open_boundary
    assert field_rows[("_read_field", "loaded")].inferred_types == ("builtins.int",)

    # Inject an open-empty refined_queries entry on a statement whose solver slot is Exact;
    # TypeInferenceClient must retain the settled backfilled slot type rather than dropping to empty.
    mod_scope = next(
        out_bf.sym_index.get_scope_unit(sid)
        for sid in out_bf.sym_index.scope_ids_in_project()
        if out_bf.sym_index.get_scope_unit(sid).qualname == "fixture"
    )
    val_stmt = next(s for s in mod_scope.stmts if "val" in ir_nodes.stmt_write_vars(s))
    port_id = out_bf.intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, val_stmt.stmt_id))
    open_empty = ProductLatticeVal(
        AdaptiveBitSet.empty(), AdaptiveBitSet.empty(), AdaptiveBitSet.singleton(int(port_id))
    )
    overlaid = replace(out_bf, refined_queries=out_bf.refined_queries.put(val_stmt.stmt_id, open_empty))
    overlaid_rows = {
        (r.lexical_scope, r.var_location): r
        for r in client.extract_project_types(overlaid)
        if r.module == "fixture"
    }
    assert overlaid_rows[("<module>", "val")].inferred_types == ("builtins.int",)

    dyn_types = {
        ("fixture", "_compute_types", "val"): frozenset({"builtins.int"}),
        ("fixture", "_compute_types", "copied"): frozenset({"builtins.int"}),
        ("fixture", "_compute_types", "<return>"): frozenset({"builtins.int"}),
        ("fixture", "_read_field", "holder.item"): frozenset({"builtins.int"}),
    }
    truth = DynamicTraceBundle("authored", frozenset(), dyn_types, 1, False)
    audit = SoundnessDiffGuard().audit(
        client.extract_project_types(field_refined),
        _CALL_GRAPH.extract_call_graph(field_refined),
        _CALL_GRAPH.caller_open_boundaries(field_refined),
        truth,
    )
    assert audit.passed_soundness and not audit.closed_bugs
