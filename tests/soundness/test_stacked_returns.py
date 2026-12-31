"""Only a raw function can justify an identity filter on a stacked application."""
from __future__ import annotations

import runpy

import pytest

from pythonstan.tcb_core.options import FixpointPlan
from tests.soundness.test_decorator_returns import solve
from tests.soundness.test_decorator_stages import targets

SOURCE = """def annotate(tag):
    def label(f):
        return f
    return label

def relay(f):
    def wrap():
        return f()
    return wrap

@relay
@annotate('left')
def first():
    return 1

@annotate('right')
def second():
    return 2

def entry():
    return first()
"""


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("plan", [None, FixpointPlan()])
def test_private_stage_does_not_mix_unrelated_closures(tmp_path, enabled, local, plan):
    out = solve(tmp_path, SOURCE, enabled=enabled, local=local, plan=plan)
    funcs = runpy.run_path(str(tmp_path / "example.py"))
    assert funcs["entry"]() == 1 and funcs["second"]() == 2
    assert targets(out, "example.relay.<locals>.wrap") == ({"example.first"},) * 2
    stages = out.pt_solver._decorator_projections.values()
    expected = {"example.first"} | ({"example.second"} if enabled else set())
    assert {target for _, target, _ in stages} == expected
    assert all(dropped == 1 for _, _, dropped in stages)


@pytest.mark.parametrize("enabled", [False, True])
def test_first_call_can_return_a_replacement(tmp_path, enabled):
    src = SOURCE.replace("return f\n", "return replacement\n")
    src = "def replacement(): return 5\n" + src
    out = solve(tmp_path, src, enabled=enabled)
    funcs = runpy.run_path(str(tmp_path / "example.py"))
    assert funcs["entry"]() == 5
    assert not out.pt_solver._decorator_projections
    assert targets(out, "example.relay.<locals>.wrap") == ({"example.replacement"},) * 2


@pytest.mark.parametrize("enabled", [False, True])
def test_later_identity_cannot_recover_original_after_replacement(tmp_path, enabled):
    src = SOURCE.replace("@relay\n@annotate('left')", "@annotate('left')\n@relay")
    out = solve(tmp_path, src, enabled=enabled)
    assert runpy.run_path(str(tmp_path / "example.py"))["entry"]() == 1
    assert "example.relay.<locals>.wrap" in targets(out)[0]
    assert all(tag != "example.first" for _, tag, _ in out.pt_solver._decorator_projections.values())
