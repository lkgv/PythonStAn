"""Scale-3 registration fixes made before the replacement round of inference."""
from __future__ import annotations

from collections import Counter

import pytest

from pythonstan.tcb_core.options import ContractKind as K
from scripts.v31.fp_directory import Directory
from scripts.v31.fp_domain import digest
from scripts.v31.fp_obligations import ScopeBook
from scripts.v31.fp_questions import LIMITS, PANEL_LIMITS
from scripts.v31.s3_claims import candidates
from scripts.v31.s3_design import manifest, matrix
from scripts.v31.s3_schedule import CAPS, select
from scripts.v31.s3_solve import SCHEDULERS
from scripts.v31.s3_sources import PANEL
from tests.soundness.test_initialized_member import CACHED
from tests.soundness.test_prefix_dispatch import BODY, labels, prove, query
from tests.soundness.test_s2r_property import decorated


def test_serialized_sweep_and_no_scan_bypass():
    plan = manifest()
    assert len(plan) == len(set(matrix())) == 286
    assert CAPS == (16, 32, 64, 128, 200, 512)
    for uid in PANEL:
        for mode in ("full", "library"):
            assert (uid, mode, "Scan", 200) in plan.values()
            for label in SCHEDULERS:
                assert {k for u, m, arm, k in matrix() if (u, m, arm) == (uid, mode, label)} == set(CAPS)
    assert all((u in PANEL and k == 200) for u, _, a, k in matrix() if a == "Scan")
    assert all(k == 200 for u, _, a, k in matrix() if u not in PANEL or a not in SCHEDULERS)


def test_k512_does_real_work_beyond_the_reference():
    rows = [[i, 2, f"host.fn{i}"] for i in range(700)]
    roster = dict(items=rows, ordered=digest(rows))
    for roles in ({}, {"host.fn675": "router"}):
        prior = []
        for cap in CAPS:
            selected = select(roster, cap, roles)
            assert len(selected) == cap and selected[:len(prior)] == prior
            prior = selected
        assert (675 in prior) is bool(roles)


@pytest.mark.parametrize("expr", ["'run_' + k", "'run_%s' % k", "f'run_{k}'"])
def test_one_hop_calls_receive_a_prefix_task(tmp_path, expr):
    text = BODY.replace("return getattr(self, f'run_{k}')()", "key = " + expr + "\n        return getattr(self, key)()")
    (tmp_path / "sample.py").write_text(text)
    tasks = list(ScopeBook(Directory(tmp_path, []).prod).tasks(panel=True))
    prefixes = [t for t in tasks if t.kind == K.PREFIX.value]
    assert [t.subject for t in prefixes] == ["run_"]
    assert prefixes[0].scope == "sample.C.send"
    assert {"sample.C.run_one", "sample.C.run_two"} <= set(prefixes[0].related)


@pytest.mark.parametrize("body", [
    "key='run_' + k\n        key = value",
    "key=other\n        def nested(k): key='run_'+k",
    "first='run_' + k\n        key=first",
])
def test_do_not_cross_unrelated_assignments(tmp_path, body):
    src = BODY.replace("return getattr(self, f'run_{k}')()", body + "\n        return getattr(self, key)()")
    (tmp_path / "sample.py").write_text(src)
    assert not list(ScopeBook(Directory(tmp_path, []).prod).reflective())


@pytest.mark.parametrize("expr", ["'run_%s' % k", "f'run_{k}'"])
def test_checked_local_dispatch_keeps_open_alternatives(tmp_path, expr):
    src = BODY.replace("return getattr(self, f'run_{k}')()", "key = " + expr + "\n        return getattr(self, key)()")
    src += "z = C().send(unknown)\n"
    s = prove(tmp_path, src, query("C.run_one", "C.run_two", scope="example.C.send"))
    assert labels(s) == {("example.C.run_one", "Exact"), ("example.C.run_two", "Exact")}
    assert all(not owner.write.narrow for owner in s.contracts.owned.values())


def test_panel_only_limits(tmp_path):
    assert set(LIMITS) == set(PANEL_LIMITS) == {K.FIELD, K.ENVELOPE, K.NORMAL, K.MAP, K.PREFIX}
    assert set(PANEL_LIMITS.values()) == {48} and set(LIMITS.values()) == {10, 12}
    src = "".join(BODY.replace("class C:", f"class C{i}:") for i in range(60))
    (tmp_path / "sample.py").write_text(src)
    book = ScopeBook(Directory(tmp_path, []).prod)
    assert Counter(t.kind for t in book.tasks())[K.PREFIX.value] == 10
    assert Counter(t.kind for t in book.tasks(panel=True))[K.PREFIX.value] == 48


def test_only_simple_decorated_hosts_are_proposed(tmp_path):
    path = tmp_path / "lib.py"
    path.write_text(decorated(CACHED))
    d = Directory(tmp_path, [])
    assert [p[0].scope for p in candidates(d)] == ["lib.Cabinet.listen"]
    assert not list(candidates(d, panel=False))
    path.write_text(decorated(CACHED).replace("return fn", "return replacement"))
    assert not list(candidates(Directory(tmp_path, [])))
