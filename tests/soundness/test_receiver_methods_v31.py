"""Source-backed dynamic method selection only weakens a negative classification."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from textwrap import dedent

import pytest

from pythonstan.clients_and_eval.call_graph_client import NormalizedCallEdge
from pythonstan.clients_and_eval.three_valued_reachability_client import (
    ReachabilityVerdict as V,
    classify_three_valued_reachability,
)
from pythonstan.frontend.receiver_methods_v31 import _matches
from pythonstan.tcb_core import ir_nodes as ir, telemetry as tm
from pythonstan.tcb_core.orchestrator import (
    DemandDrivenOrchestrator,
    SessionOutput,
    _frontend,
)
from pythonstan.tcb_core.session_refinement import _Telemetry

_TARGET = "client.Group.Member.check_size"
_OTHER = "other.Router.check_size"
_PRIVATE = "client.Group.Member._check_size"
_SOURCES = {
    "routes.py": """
        class Router:
            def collect(self, key, queue):
                callback = getattr(self.__class__, f"check_{key}", None)
                if callback is not None:
                    queue.append(callback)
        class Mixin:
            def check_limit(self): pass
        class Dispatch:
            def run(self, key):
                getattr(self, "on_%s" % key)()
            def on_data(self): pass
            def _on_data(self): pass
        class Factory:
            def make(self, key):
                attr = "read_{}".format(key)
                return getattr(type(self), attr)
            def read_value(self): pass
        class Signals:
            @classmethod
            def emit(cls, key):
                yield getattr(cls, "emit_" + key)
            def emit_change(self): pass
        class Private:
            def route(self, key):
                return getattr(self, "_task_" + key)
            def _task_run(self): pass
            def _other(self): pass
    """,
    "client.py": """
        from routes import Router as Base, Mixin
        class Group:
            class Member(Base, Mixin):
                def check_size(self): pass
                def _check_size(self): pass
                def _private(self): pass
        class Leaf(Group.Member):
            def check_data(self): pass
    """,
    "other.py": """
        class Router:
            def check_size(self): pass
            def __str__(self): return ""
        class Other(Router):
            def check_size(self): pass
        class Handler:
            def use(self, key, target):
                getattr(target, "run_" + key)()
                getattr(self, key)()
                getattr(self, "_" + key)()
                getattr(self, "unused_" + key)
                callback = getattr(self, "gone_" + key)
                callback = target
                return callback
            def run_data(self): pass
            def unused_data(self): pass
            def gone_data(self): pass
            def _internal(self): pass
        class Rebound:
            def route(self, key, target):
                self = target
                return getattr(self, "run_" + key)
            def run_data(self): pass
    """,
    "shadow.py": """
        def getattr(obj, name): return obj
        class Local:
            def selected(self, key): return getattr(self, "check_" + key)
            def check_private(self): pass
    """,
}


def _write(root: Path) -> None:
    for name, text in _SOURCES.items():
        (root / name).write_text(dedent(text))


@pytest.fixture(scope="module")
def output(tmp_path_factory: pytest.TempPathFactory) -> SessionOutput:
    root = tmp_path_factory.mktemp("receiver")
    _write(root)
    return DemandDrivenOrchestrator().run_project(str(root), enable_local_refine=False)


def _assess(
    output: SessionOutput,
    names: Iterable[str],
    *,
    edges: Iterable[NormalizedCallEdge] = (),
    external: Iterable[str] = (),
    roots: Iterable[str] = (),
    verify: bool = True,
) -> tuple[Mapping[str, V], dict[str, str]]:
    reasons: dict[str, str] = {}
    _, verdicts = classify_three_valued_reachability(
        output,
        edges,
        frozenset(roots),
        frozenset(),
        eval_universe=frozenset(names),
        verify_negatives=verify,
        withdrawn=reasons,
        external=frozenset(external),
    )
    return verdicts, reasons


def _edge(caller: str, target: str) -> NormalizedCallEdge:
    return NormalizedCallEdge(caller.split(".")[0], caller, 1, target, "HeuristicSeed")


def test_reference_scope_and_physical_sites(output: SessionOutput) -> None:
    idx = output.sym_index
    references = {idx.get_scope_unit(r.target).qualname: r for r in idx.receiver_references}
    assert set(references) == {
        _TARGET,
        "client.Leaf.check_data",
        "routes.Mixin.check_limit",
        "routes.Dispatch.on_data",
        "routes.Factory.read_value",
        "routes.Signals.emit_change",
        "routes.Private._task_run",
    }
    ref = references[_TARGET]
    assert idx.get_scope_unit(ref.receiver).qualname == "client.Group.Member"
    host = idx.get_scope_unit(ref.host)
    assert host.qualname == "routes.Router.collect"
    by_id = {stmt.stmt_id: stmt for stmt in host.stmts}
    read = by_id[ref.lookup]
    assert isinstance(read, ir.IRCallStmt) and read.func_var == "getattr"
    assert isinstance(by_id[ref.use], ir.IRCallStmt)
    member = idx.get_scope_unit(ref.receiver)
    assert any(
        isinstance(s, ir.IRFuncDef)
        and s.child_scope_id == ref.target
        and s.stmt_id == ref.declaration
        for s in member.stmts
    )


def test_one_withdrawal_no_positive_or_unrelated_changes(output: SessionOutput) -> None:
    names = (_TARGET, _OTHER, _PRIVATE)
    publication = output.pt_solver.settled_publication()
    before, old = _assess(output, names, verify=False)
    after, reasons = _assess(output, names)
    assert not old and all(v is V.CERTIFIED_UNREACHABLE for v in before.values())
    assert reasons == {_TARGET: "alternative receiver has a referenced method"}
    assert after == {**before, _TARGET: V.OPEN_GUARDED_UNKNOWN}
    live, reasons = _assess(output, names, roots=(_TARGET,))
    assert live[_TARGET] is V.REACHABLE and _TARGET not in reasons
    assert publication and output.pt_solver.settled_publication() is publication


def test_specific_private_reference_keeps_unrelated_siblings(output: SessionOutput) -> None:
    task, sibling = "routes.Private._task_run", "routes.Private._other"
    after, reasons = _assess(output, (task, sibling))
    assert reasons == {task: "alternative receiver has a referenced method"}
    assert after[sibling] is V.CERTIFIED_UNREACHABLE


def test_older_direct_transitive_and_library_reasons_keep_priority(output: SessionOutput) -> None:
    protocol = "other.Router.__str__"
    _, reasons = _assess(output, (protocol, _TARGET), edges=[_edge(protocol, _TARGET)])
    assert reasons[protocol] == "implicit Python protocol"
    assert reasons[_TARGET] == "possible predecessor " + protocol
    _, reasons = _assess(output, (_TARGET,), external=(_TARGET,))
    assert reasons == {_TARGET: "external library caller"}


def test_out_of_domain_reference_reaches_pending_consequences(output: SessionOutput) -> None:
    after, reasons = _assess(output, (_PRIVATE, _OTHER), edges=[_edge(_TARGET, _PRIVATE)])
    assert reasons == {_PRIVATE: "possible predecessor " + _TARGET}
    assert after[_PRIVATE] is V.OPEN_GUARDED_UNKNOWN
    assert after[_OTHER] is V.CERTIFIED_UNREACHABLE


def test_source_replacement_cannot_reuse_an_old_lookup(tmp_path: Path) -> None:
    _write(tmp_path)
    metrics = _Telemetry(tm.InMemoryTelemetryRecorder(), tm.InMemoryTelemetryRecorder())
    session, _, _, _ = _frontend(str(tmp_path), metrics)
    idx = session.sym_index
    assert idx.receiver_references
    units = [replace(idx.get_scope_unit(sid)) for sid in idx.scope_ids_in_project()]
    idx.register_module_units(units, (), session.intern, module_trees=session.module_trees)
    assert not idx.receiver_references


def test_literal_fragments_cannot_overlap_or_select_unrelated_private_names() -> None:
    assert not _matches(("xy", None, "yz"), "xyz")
    assert _matches(("xy", None, "yz"), "xyexampleyz")
    assert not _matches(("call_", None), "_call_one")
    assert not _matches((None,), "anything")
