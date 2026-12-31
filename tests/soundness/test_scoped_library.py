"""The scoped library contract must preserve callable escapes and reject private decoys."""
from __future__ import annotations

from textwrap import dedent

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.tcb_core.global_base.library_boundary import addressable
from pythonstan.tcb_core.global_base.library_surface_v31 import restricted
from pythonstan.tcb_core.lattice.intern_table import OpenPortKind
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from scripts.v31.fp_all_functions import all_functions


def solve(tmp_path, text, broad=False, other="", split=True, native=True):
    (tmp_path / "subject.py").write_text(dedent(text))
    if other:
        (tmp_path / "client.py").write_text(dedent(other))
    config = PointerAnalysisOptions(
        external_library_callers=native, include_private_library_callers=broad,
        fixpoint=FixpointPlan(split_provenance=split, independent_stages=True),
    )
    out = DemandDrivenOrchestrator().run_project(
        str(tmp_path), pointer_opts=config, enable_local_refine=False
    )
    s = out.pt_solver
    before = s.settled_publication()
    selected = {s._scopes[uid].qualname for uid in s.open_library_scopes}
    edges = CallGraphClient().extract_call_graph(out, current=True)
    final = all_functions(out, edges)["after"]
    assert before and s.settled_publication() is before
    assert not s._budget_exhausted
    for uid in s.open_library_scopes:
        assert not s.is_all_callers_closed(uid)
        unit = s._scopes[uid]
        for arg in s._parameters(unit.param_sig):
            slot = s._variable(unit, arg)
            assert any(
                s._intern.get_port(p).kind is OpenPortKind.EXTERNAL_CALLER
                for p in s.get_slot_val(slot).omega_open
            )
    return s, selected, final


SURFACE = """\
__all__ = ["_shown"]
__all__.extend(["_listed"])
def _shown(k): return k
def _listed(k): return k
def _helper(k): return k
def _worker(k): return k
def public(k): return _worker(k)
class API:
    def method(self): return 1
    def _debug(self): return 2
    def __html__(self): return "safe"
    def __bool__(self): return True
class _Internal:
    def __iter__(self): return self
"""


@pytest.mark.parametrize("split", [False, True])
def test_scoped_roots_do_not_create_positive_edges(tmp_path, split):
    excluded = {"subject._helper", "subject._worker", "subject.API._debug"}
    s, selected, after = solve(tmp_path, SURFACE, split=split)
    _, broad, old = solve(tmp_path, SURFACE, broad=True, split=split)
    assert selected == broad - excluded
    assert {"subject._listed", "subject._shown", "subject.public", "subject.API.method",
            "subject._Internal.__iter__", "subject.API.__bool__", "subject.API.__html__"} <= selected
    for name in excluded - {"subject._worker"}:
        assert old[name] == "OPEN_GUARDED_UNKNOWN"
        assert after[name] == "CERTIFIED_UNREACHABLE"
    for name in selected | {"subject._worker"}:
        assert after[name] != "CERTIFIED_UNREACHABLE"
    assert s._frames.external <= s.open_library_scopes
    assert {q for q in after if after[q] == "REACHABLE"} == {q for q in old if old[q] == "REACHABLE"}


@pytest.mark.parametrize("snippet", [
    "alias = _helper", "def public(): return _helper", "def _register(x): pass\n_register(_helper)",
    "__all__ = ['_helper']", "__all__ = get_exports()", "api = globals()",
    "from builtins import globals as env\napi = env()", "def __getattr__(name): return 0",
    "def __dir__(): return []", "names = vars()", "api = eval(code)", "exec(code)",
    "api = sys.modules[__name__].__dict__", "api = _helper.__globals__",
    "def wrapper(fn=_helper): return fn", "api = {'callback': _helper}",
])
def test_reflection_and_first_class_escape_preserve_the_port(tmp_path, snippet):
    _, exposed, verdict = solve(tmp_path, "def _helper(k): return k\n" + snippet + "\n")
    assert "subject._helper" in exposed
    assert verdict["subject._helper"] != "CERTIFIED_UNREACHABLE"


@pytest.mark.parametrize("client", [
    "from subject import _helper as exported",
    "import subject as m\nexported = m._helper",
    "import subject as m\nvalue = getattr(m, dynamic_name)",
    "import subject as m\nalias = m\nview = vars(alias)",
    "import sys\nvalue = getattr(sys.modules['subject'], dynamic_name)",
])
def test_cross_module_export_or_reflection(tmp_path, client):
    _, exposed, _ = solve(tmp_path, "def _helper(): pass\n", other=client)
    assert "subject._helper" in exposed


def test_callback_decorators_and_independent_unreflective_module(tmp_path):
    s, selected, _ = solve(tmp_path, """
        def register(value): return value
        @register
        def _hook(arg): return arg
        def _helper(): pass
    """, other="def _private(): pass\nexports = globals()\n")
    assert selected == {"subject.register", "subject._hook", "client._private"}
    # Even in scoped mode, missing module trees must never reduce coverage.
    s.open_library_scopes = addressable(s._scopes, True)
    assert restricted(s, {}) == s.open_library_scopes


def test_disabling_library_mode_dominates_the_inclusive_toggle(tmp_path):
    s, selected, _ = solve(tmp_path, SURFACE, broad=True, native=False)
    assert not selected and not s._frames.external


@pytest.mark.parametrize("value", [0, None, "True", object()])
def test_invalid_inclusive_toggle(value):
    with pytest.raises(ValueError):
        PointerAnalysisOptions(include_private_library_callers=value)
