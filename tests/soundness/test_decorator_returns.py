"""Per-application decorator return filtering without deleting effects or provenance."""
from __future__ import annotations

from dataclasses import replace
import runpy

import pytest

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.global_base import decorator_returns_v31 as dr
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from tests.soundness.test_decorator_stages import targets
from tests.soundness.test_verified_dispatch import report

META = """def track(**metadata):
    def apply(fn):
        for key, value in metadata.items():
            setattr(fn, key, value)
        return fn
    return apply
"""
USE = """
@track(a=3)
def red():
    return 100

@track(a=5)
def blue():
    return 200

def entry():
    return red()

def second():
    return blue()
"""
CONTROL = META + USE


def solve(tmp, src=CONTROL, *, enabled=True, local=False, plan=None):
    (tmp / "example.py").write_text(src)
    opts = PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=enabled)
    return DemandDrivenOrchestrator().run_project(
        str(tmp), enable_local_refine=local, enable_backfill=local,
        enable_smt=local, pointer_opts=opts, max_refinement_queries=200,
    )


def check(out):
    for scope, fn in (("entry", "red"), ("second", "blue")):
        assert targets(out, "example." + scope) == ({"example." + fn},) * 2


@pytest.mark.parametrize("local", (True, False))
@pytest.mark.parametrize("plan", (None, FixpointPlan()))
def test_interpreter_and_two_distinct_calls(tmp_path, local, plan):
    before = solve(tmp_path, enabled=False, local=local, plan=plan)
    assert not before.pt_solver._decorator_projections
    assert targets(before) == ({"example.red", "example.blue"},) * 2
    out = solve(tmp_path, local=local, plan=plan)
    expected = runpy.run_path(str(tmp_path / "example.py"))
    assert (expected["entry"](), expected["second"]()) == (100, 200)
    assert (expected["red"].a, expected["blue"].a) == (3, 5)
    check(out)
    s = out.pt_solver
    assert {(v, n) for _, v, n in s._decorator_projections.values()} == {
        ("example.red", 1), ("example.blue", 1),
    }
    assert len(s._decorator_projections) == 2
    # The body still has its joined formal and its joined result.
    uid, = {u for u, _, _ in s._decorator_projections.values()}
    ret = s._intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, uid, "return"))
    assert len(s.get_slot_val(ret).v_exact) == 2


def test_side_effect_call_survives(tmp_path):
    src = "def mark(value):\n    return value\n" + CONTROL.replace(
        "return fn", "mark(fn)\n        return fn"
    )
    out = solve(tmp_path, src)
    check(out)
    raw, graph, _ = report(out)
    assert any(a.endswith(".apply") and b == "example.mark" for a, b, _ in raw & graph)


@pytest.mark.parametrize("body", [
    "if metadata:\n            return fn",
    "del fn\n        return fn",
    "fn = other\n        return fn",
    "fn += 1\n        return fn",
    "if metadata:\n            return other\n        return fn",
    "def nested(): return fn\n        return fn",
    "locals()\n        return fn",
    "yield fn\n        return fn",
    "return other",
    "return None",
    "return",
])
def test_incomplete_and_different_returns(tmp_path, body):
    src = "def other(): return 1\n" + CONTROL.replace("return fn", body)
    out = solve(tmp_path, src)
    assert not out.pt_solver._decorator_projections
    if body == "return other":
        assert targets(out) == ({"example.other"},) * 2


@pytest.mark.parametrize("subst", [
    "def apply(fn=None):", "def apply(fn, *args):", "def apply(fn, **kw):",
    "def apply(fn, *, value=0):", "async def apply(fn):", "def apply(fn, extra):",
    "def apply(*, fn):",
])
def test_narrow_signature(tmp_path, subst):
    src = CONTROL.replace("def apply(fn):", subst)
    assert not solve(tmp_path, src).pt_solver._decorator_projections


@pytest.mark.parametrize("src", [
    CONTROL.replace("def apply(fn)", "@unresolved\n    def apply(fn)"),
    CONTROL.replace("@track", "@unknown\n@track"),
    CONTROL.replace("return apply", "apply.__code__ = other\n    return apply"),
    CONTROL.replace("return apply", "apply.__kwdefaults__ = other\n    return apply"),
    CONTROL.replace("def red():", "async def red():").replace("def blue():", "async def blue():"),
    CONTROL.replace("def apply(fn):", "def apply(fn): return another\n    def apply(fn):"),
])
def test_decline_nonordinary_or_tampered(tmp_path, src):
    assert not solve(tmp_path, src).pt_solver._decorator_projections


def test_non_application_retains_ordinary_join(tmp_path):
    src = CONTROL + "\ndef green(): return 300\nhandle = track(a=7)\nplain = handle(green)\n"
    out = solve(tmp_path, src)
    check(out)
    s = out.pt_solver
    assert len(s._decorator_projections) == 2
    assert all(n == 2 for _, _, n in s._decorator_projections.values())
    unit, = [u for u in s._scopes.values() if u.qualname == "example"]
    slot = s._intern.intern_slot(ids.make_var_slot_desc(unit.scope_id, "plain"))
    assert len(s.get_slot_val(slot).v_exact) == 3


def test_recompute_on_open_argument(tmp_path):
    out = solve(tmp_path)
    s = out.pt_solver
    check(out)
    site, = [st for st, (_, label, _) in s._decorator_projections.items() if label == "example.red"]
    item, = [c for c in s._dynamic if c.stmt_id == site and c.pos_arg_slots]
    arg = item.pos_arg_slots[0][0]
    s.add_base_fact(arg, s._open(StmtId(777)), 777)
    assert s.settled_publication() is None
    s.solve_to_fixpoint()
    assert site not in s._decorator_projections
    assert len(s._decorator_projections) == 1
    assert len(s.get_slot_val(item.dst_slot).v_exact) == 2
    s.invalidate_certificate(777)
    assert not s.get_slot_val(arg).omega_open
    assert len(s._decorator_projections) == 2
    check(out)


def test_no_promotion_or_suppression_of_tainted_ret(tmp_path):
    out = solve(tmp_path)
    s = out.pt_solver
    check(out)
    uid, = {u for u, _, _ in s._decorator_projections.values()}
    ret = s._intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, uid, "return"))
    initial = s.get_slot_val(ret)
    contam = replace(s._open(StmtId(723)), v_heur=initial.v_exact)
    s.add_base_fact(ret, contam, 723)
    s.solve_to_fixpoint()
    for call in s._dynamic:
        if call.stmt_id in s._decorator_projections and call.pos_arg_slots:
            v = s.get_slot_val(call.dst_slot)
            assert len(v.v_exact) == 1 and v.v_heur == contam.v_heur
            assert v.omega_open == contam.omega_open
    assert len(s._decorator_projections) == 2
    s.invalidate_certificate(723)
    assert s.get_slot_val(ret) == initial
    check(out)


def test_no_cfg_is_inconclusive(tmp_path, monkeypatch):
    s = solve(tmp_path).pt_solver
    uid, = {u for u, _, _ in s._decorator_projections.values()}

    def unavailable(index, key):
        raise KeyError(key)

    monkeypatch.setattr(type(s._sym_index), "get_cfg", unavailable)
    assert dr._identity(s, s._scopes[uid]) is None
