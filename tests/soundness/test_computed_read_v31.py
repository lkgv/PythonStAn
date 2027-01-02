"""Computed names may invalidate a negative without authorizing a call."""

from __future__ import annotations

import pytest

from pythonstan.clients_and_eval import computed_read_v31 as computed
from pythonstan.clients_and_eval.three_valued_reachability_client import _index_hierarchy
from pythonstan.clients_and_eval.withdraw_v31 import withdraw
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


def check(tmp_path, expr, receiver="self"):
    source = f"""
class Base:
    def choose(self, tag):
        key = {expr}
        return getattr({receiver}, key, None)
class Handler:
    def on_red_done(self): return 1
    def on_green(self): return 2
    def blue_done(self): return 3
class Combo(Base, Handler):
    def on_blue_done(self): return 0
class Different:
    def on_ignored_done(self): return 1
"""
    (tmp_path / "example.py").write_text(source)
    out = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    solver = out.pt_solver
    old = solver.settled_publication()
    units = dict(solver._scopes)
    _, subs, _, owners, *_ = _index_hierarchy(units)
    results = computed.hazards(tuple(units.values()), owners, subs)
    assert solver.settled_publication() is old
    return results


TARGET = "example.Combo.on_blue_done"
MIXIN = "example.Handler.on_red_done"


@pytest.mark.parametrize("receiver", ["self", "self.__class__", "type(self)"])
def test_partial_receiver_name_and_mixin(tmp_path, receiver):
    reasons = check(tmp_path, 'f"on_{tag}_done"', receiver)
    assert reasons == {TARGET: computed.REASON, MIXIN: computed.REASON}
    after = withdraw(
        {"reachable_via_method", "other"},
        reasons,
        ((MIXIN, "via"), ("via", "reachable_via_method")),
        (),
        {},
    )
    assert after == {"reachable_via_method": "possible predecessor via"}


@pytest.mark.parametrize(
    ("expr", "targets"),
    [
        ('"on_" + tag', {MIXIN, TARGET, "example.Handler.on_green"}),
        ('tag + "_done"', {MIXIN, TARGET, "example.Handler.blue_done"}),
        ('"on_%s_done" % tag', {MIXIN, TARGET}),
        ('"on_red_done"', {MIXIN}),
        ('f"{tag}"', set()),
        ('"literal_%s_%s" % (tag, tag)', set()),
    ],
)
def test_only_matching_names(tmp_path, expr, targets):
    assert set(check(tmp_path, expr)) == targets


def test_foreign_receiver_does_not_make_self_a_candidate(tmp_path):
    assert check(tmp_path, 'f"on_{tag}_done"', "tag") == {}


def test_name_parts_do_not_overlap():
    assert not computed.NamePattern("abc", "bcd").matches("abcd")
