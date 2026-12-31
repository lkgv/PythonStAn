"""External callers are an input assumption, never a source of arbitrary exact edges."""
from __future__ import annotations

from textwrap import dedent

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.library_reachability_v31 import library_views
from pythonstan.clients_and_eval.library_types_v31 import assess_library_types
from pythonstan.clients_and_eval.three_valued_reachability_client import (
    ReachabilityVerdict as V, classify_three_valued_reachability,
)
from pythonstan.tcb_core.global_base.library_boundary import supply
from pythonstan.tcb_core.lattice.intern_table import OpenPortKind, SlotKind
from pythonstan.tcb_core.options import EntryPointDiscoveryMode, FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from scripts.v31.replay_exposure import EXAMPLE
from tests.soundness.test_provenance_contexts import CHAIN, entry, inject, local, names


SOURCE = """class X:
    class Y:
        def _read(self,x):
            return x
def relay(z): return z
def f(): pass
def public(captured, /, b=2, *args, s=1, **kw):
    def inner(x): return x+captured
    class Inside:
        def foo(self): return 1
    return inner(1)
a = relay(f)
b = X.Y()._read(f)
"""


def example(root, body=SOURCE, plan=FixpointPlan(), enabled=True,
            discovery=EntryPointDiscoveryMode.FRAMEWORK_AWARE_ROOTS):
    (root / "example.py").write_text(dedent(body))
    opts = PointerAnalysisOptions(fixpoint=plan, entry_point_discovery=discovery,
                                  external_library_callers=enabled, include_private_library_callers=True)
    out = DemandDrivenOrchestrator().run_project(
        str(root), pointer_opts=opts, enable_local_refine=False
    )
    assert out.pt_solver.settled_publication()
    assert out.pt_solver._options.entry_point_discovery is discovery
    return out


@pytest.mark.parametrize("plan", [None, FixpointPlan(), FixpointPlan(split_provenance=False)])
@pytest.mark.parametrize("discovery", list(EntryPointDiscoveryMode))
def test_exposure_named_private_nested_captured_and_variadic(tmp_path, plan, discovery):
    out = example(tmp_path, plan=plan, discovery=discovery)
    s = out.pt_solver
    units = [s._scopes[q] for q in sorted(s.open_library_scopes)]
    assert {u.qualname for u in units} == {
        "example.X.Y._read", "example.relay", "example.public", "example.f"
    }
    coordinates = set()
    for unit in units:
        assert unit.scope_id in s._caller_closure._escaped
        assert not s.is_all_callers_closed(unit.scope_id)
        for name in s._parameters(unit.param_sig):
            slot = s._variable(unit, name)
            if name == "captured":
                assert s._intern.get_slot(slot).kind is SlotKind.CELL
            coordinates.add((unit.qualname, name))
            value = s.get_slot_val(slot)
            ports = [s._intern.get_port(p) for p in value.omega_open]
            outside = [p for p in ports if p.site_stmt_id == -2 - unit.scope_id and
                       p.kind is OpenPortKind.EXTERNAL_CALLER]
            assert len(outside) == 1 and outside[0].target_atom is None
    from pythonstan.tcb_core.local_refine.transfer_frame_seed import _only_unresolved_param_ports
    known = s.get_slot_val(local(s, "z", "example.relay"))
    assert known.v_exact and not _only_unresolved_param_ports(known, s._intern)
    assert len(coordinates) == 8
    result = assess_library_types(out)
    assert not result.withdrawn and len(result.external) == 8
    before = s.settled_publication()
    supply(s)
    assert s.settled_publication() is before


def test_open_external_frame_never_taints_clean_return_and_survives_deletion(tmp_path):
    s = example(tmp_path, CHAIN).pt_solver
    expected = {s._by_name["example." + q].scope_id for q in ("leaf", "mid", "relay")}
    assert s._frames.external == expected
    clean = entry(s, "clean")
    assert clean.is_closed_exact() and names(s, clean.v_exact) == {"17"}
    assert expected <= s._frames.clean & s._frames.active
    slot = local(s, "x", "example.relay")
    before = s.get_slot_val(slot)
    assert before.omega_open and not s._slot(slot).omega_open
    cert = inject(s)
    speculative = entry(s, "tentative")
    assert speculative.v_heur and not speculative.v_exact
    assert entry(s, "clean") == clean
    s.invalidate_certificate(cert)
    assert s.settled_publication() and entry(s, "clean") == clean
    assert s.get_slot_val(slot) == before
    assert expected <= s._frames.active
    assert not entry(s, "tentative").v_heur
    assert all(uid in s._caller_closure._escaped for uid in expected)


@pytest.mark.parametrize("enabled", [False, True])
def test_only_negative_release_changes_for_private_methods(tmp_path, enabled):
    out = example(tmp_path, EXAMPLE, enabled=enabled)
    before = out.pt_solver.settled_publication()
    edges = CallGraphClient().extract_call_graph(out, current=True)
    table, sources = library_views(out, edges)
    reasons = {}
    _, assessed = classify_three_valued_reachability(
        out, edges, sources["roots"], frozenset(), withdrawn=reasons
    )
    assert before is out.pt_solver.settled_publication()
    assert table["closed"] == assessed
    assert assessed["example.Menu.option"] is V.REACHABLE
    for member in ("example.Menu._debug", "example.Menu.__html__"):
        assert member not in sources["roots"]
        assert assessed[member] is (V.OPEN_GUARDED_UNKNOWN if enabled else V.CERTIFIED_UNREACHABLE)
        assert table["inclusive"][member] is V.OPEN_GUARDED_UNKNOWN
        if enabled:
            assert reasons[member] == "external library caller"
    assert enabled == bool(out.pt_solver.open_library_scopes)


def test_no_fabricated_target_for_callback_parameter(tmp_path):
    s = example(tmp_path, "def _use(fun): return fun()\n").pt_solver
    uid = s._by_name["example._use"].scope_id
    value = s.get_slot_val(local(s, "fun", "example._use"))
    assert value.omega_open and not value.v_exact and not value.v_heur
    assert not s.callers_of_scope(uid) and not s.call_edges()
    assert uid in s._frames.active and uid not in s._frames.clean
    assert uid not in s._frames.supported


@pytest.mark.parametrize("invalid", [None, 0, 1, "yes"])
def test_policy_is_explicit_boolean(invalid):
    with pytest.raises((TypeError, ValueError)):
        PointerAnalysisOptions(external_library_callers=invalid)


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("propose", [False, True])
def test_collapsed_external_activation_retained_once(tmp_path, local, propose):
    from pythonstan.untrusted_llm.planned_seed import PlannedSeed, Selection
    from scripts.v31.fp_domain import compare, digest, domain
    from tests.soundness.test_open_seed_sets import GROUP, ticket

    def experiment(merged):
        inventory, item = ticket(tmp_path)
        chosen = GROUP if propose else ()
        seed = PlannedSeed(inventory.lens, [Selection(item.site, chosen)], fallback=False)
        policy = PointerAnalysisOptions(fixpoint=FixpointPlan(), external_library_callers=True)
        with domain(merged) as receipt:
            out = DemandDrivenOrchestrator().run_project(
                str(tmp_path), pointer_opts=policy, seed_injector=seed, enable_local_refine=local,
                enable_backfill=local, enable_smt=False, max_refinement_queries=8
            )
        d = receipt.receipt(out)
        s = out.pt_solver
        named = s.open_library_scopes & s._frames.scopes
        assert named
        if merged:
            assert named <= s._frames.clean
            assert not s._frames.active and not s._frames.external
            assert d["final"]["heuristic"] == d["final"]["unresolved"] == 0
            s._frames.reset()
            assert named == s._frames.clean and not s._frames.active
        else:
            assert named == s._frames.external and named <= s._frames.active
            assert d["final"]["unresolved"]
        return dict(selection_sha256=digest(chosen), roles_sha256=digest([]),
                    queries_sha256=digest([]), domain=d)

    ctrl = experiment(False)
    compare(ctrl, experiment(True))
    assert experiment(False) == ctrl
