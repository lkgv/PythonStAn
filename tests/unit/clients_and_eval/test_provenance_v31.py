"""Type publication is conservative when either provenance or the caller set is incomplete."""

from __future__ import annotations

import pytest

from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient, _TypeLookup
from pythonstan.tcb_core.lattice.intern_table import STR_TOP_ID, TRUE_ATOM_ID, PortId
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


@pytest.fixture
def session(tmp_path):
    # Opaque call in a different scope prevents a project-level caller proof.
    (tmp_path / "example.py").write_text(
        "def _callee(arg):\n    computed = 'known'\n    return (arg, computed)\n"
        "def public(f):\n    return f(1)\n"
        "_callee(True)\n"
    )
    out = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    lookup = _TypeLookup(out)
    return lookup, lookup.scopes_by_name["example._callee"]


def test_heuristic_only_type_without_port_stays_open(session):
    lookup, scope = session
    base = Value.from_exact_atom(STR_TOP_ID)
    value = Value(v_heur=base.v_exact)
    rec = lookup.record(scope, "computed", value)
    assert rec.inferred_types == ("builtins.str",)
    assert rec.has_open_boundary
    assert value.omega_open.is_empty()


def test_exact_first_rendering_cannot_launder_other_atoms(session):
    lookup, scope = session
    good = Value.from_exact_atom(STR_TOP_ID)
    bad = Value.from_exact_atom(TRUE_ATOM_ID)
    mixed = Value(good.v_exact, bad.v_exact)
    rec = lookup.record(scope, "computed", mixed)
    assert rec.inferred_types == ("builtins.str",)
    assert rec.has_open_boundary
    redundant = Value(good.v_exact, good.v_exact)
    assert not lookup.record(scope, "computed", redundant).has_open_boundary
    open_val = Value(good.v_exact, omega_open=Value.from_open_port(PortId(0)).omega_open)
    assert lookup.record(scope, "computed", open_val).has_open_boundary


def test_unproved_caller_set_prevents_param_closure_but_preserves_local(session):
    lookup, scope = session
    assert not lookup.output.pt_solver.is_all_callers_closed(scope.scope_id)
    val = Value.from_exact_atom(TRUE_ATOM_ID)
    assert lookup.record(scope, "arg", val).has_open_boundary
    assert not lookup.record(scope, "computed", val).has_open_boundary
    assert lookup.record(scope, "computed", val, incomplete=True).has_open_boundary
    records = TypeInferenceClient().extract_project_types(lookup.output, current=True)
    by_name = {r.var_location: r for r in records if r.lexical_scope == "_callee"}
    assert by_name["arg"].has_open_boundary
    assert not by_name["computed"].has_open_boundary
