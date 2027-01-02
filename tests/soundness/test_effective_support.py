"""Effective call support is local, revocable and independent of the propagation journal."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from pythonstan.tcb_core.gates import seed_admission_v31 as admission
from pythonstan.tcb_core.gates.symbol_index_gate import SymbolIndexGate, gate_inject_heuristic_seed
from pythonstan.tcb_core.global_base import call_support_v31 as support
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver as Solver
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal as Val,
)
from pythonstan.tcb_core.protocols import RawCallEdgeDTO, SeedCandidateDTO, VerifiedSeedReceipt

EXACT = RawCallEdgeDTO("m", "m.f", 42, "builtins.len", "Exact")
WEAK = replace(EXACT, provenance="HeuristicSeed")
EFFECT = replace(WEAK, callee_qualname="m.Container.__len__")


def make():
    table = ids.SessionInternTable()
    atom = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, "builtins.len"))
    extra = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, "m.g"))
    slot = table.intern_slot(ids.make_call_target_slot_desc(1))
    anchor = Val.from_exact_atom(atom)
    owner = 7
    solver = SimpleNamespace(
        _settled=True,
        _budget_exhausted=False,
        _tamper_indexer=SimpleNamespace(current_epoch=lambda: 9),
        _publication=(9, object()),
        _calls_by_stmt={1: {EXACT, WEAK}},
        _property_calls={},
        _statement_scopes={1: owner},
        _call_evidence={(owner, 1): SimpleNamespace(callee_closed=True, binding_errors=())},
        _intern=table,
        anchor=anchor,
        extra=extra,
        slot=slot,
        atom=atom,
        witness=None,
    )
    solver.settled_publication = lambda: Solver.settled_publication(solver)
    solver.get_slot_val = lambda i: solver.anchor if i == slot else Val.bottom()
    solver.contracts = SimpleNamespace(current_calls=lambda s: solver.witness)
    solver._settled_property_calls = lambda: Solver._settled_property_calls(solver)
    solver.call_edges_by_statement = lambda: Solver.call_edges_by_statement(solver)
    return solver


@pytest.mark.parametrize("overlap", [True, False])
@pytest.mark.parametrize("competing", [True, False])
def test_nonempty_closed_target_rejects_any_proposal(overlap, competing):
    s = make()
    if overlap:
        s.anchor = replace(s.anchor, v_heur=s.anchor.v_exact)
    assert s.anchor.is_closed_exact()
    candidate = s.extra if competing else s.atom
    name = s._intern.get_atom(candidate).qualname
    lookup = SimpleNamespace(resolve_qualname=lambda n: candidate if n == name else None)
    norm = ConstantQuotientNormalizer(s._intern)
    request = SeedCandidateDTO(s.slot, 1, name, "OpenSeed")
    receipt = SymbolIndexGate().verify_and_prepare_seed(request, s.anchor, lookup, s._intern, norm)
    assert receipt == VerifiedSeedReceipt(False, s.slot, None, None)
    assert not s._intern._ports
    assert gate_inject_heuristic_seed(s.anchor, candidate, 0, norm) is s.anchor
    # A stale, cold-start receipt cannot bypass the current target check.
    cold = SymbolIndexGate().verify_and_prepare_seed(request, Val.bottom(), lookup, s._intern, norm)
    assert cold.accepted
    session = SimpleNamespace(intern=s._intern, pt_solver=s, sym_index=lookup)
    assert admission._valid_seed_atom(session, cold, {s.slot}) is None


def test_duplicate_resurfaces_after_retraction_and_does_not_mask_other_sites():
    s = make()
    s._calls_by_stmt[2] = {WEAK}
    s.anchor = replace(s.anchor, v_heur=s.anchor.v_exact)
    assert Solver.raw_call_edges_by_statement(s) == ((1, EXACT), (1, WEAK), (2, WEAK))
    assert Solver.call_edges_by_statement(s) == ((1, EXACT), (2, WEAK))
    assert set(Solver.call_edges(s)) == {EXACT, WEAK}
    del s._calls_by_stmt[2]
    assert Solver.call_edges(s) == (EXACT,)
    assert s._calls_by_stmt == {1: {WEAK, EXACT}}
    s._calls_by_stmt[1].remove(EXACT)
    assert Solver.call_edges(s) == (WEAK,)


@pytest.mark.parametrize(
    "field", ["caller_module", "caller_scope", "callsite_line", "callee_qualname"]
)
def test_no_cross_invocation_dominance(field):
    s = make()
    other = replace(WEAK, **{field: 10 if field == "callsite_line" else "different"})
    s._calls_by_stmt[1].add(other)
    assert set(Solver.call_edges(s)) == {EXACT, other}


@pytest.mark.parametrize(
    "lack",
    [
        "omega",
        "mixed",
        "bottom",
        "slot",
        "owner",
        "unsolved",
        "exhausted",
        "epoch",
        "unpublished",
        "evidence",
        "closed",
        "binding",
    ],
)
def test_no_stale_or_open_dominance(lack):
    s = make()
    if lack == "omega":
        s.anchor = replace(s.anchor, omega_open=Val.from_open_port(1).omega_open)
    if lack == "mixed":
        s.anchor = replace(s.anchor, v_heur=s.anchor.v_exact.add(s.extra))
    if lack == "bottom":
        s.anchor = Val.bottom()
    if lack == "slot":
        s._intern._slot_map.clear()
    if lack == "owner":
        s._statement_scopes.clear()
    s._settled = lack != "unsolved"
    s._budget_exhausted = lack == "exhausted"
    if lack == "epoch":
        s._publication = (10, object())
    if lack == "unpublished":
        s._publication = None
    if lack == "evidence":
        s._call_evidence.clear()
    if lack == "closed":
        s._call_evidence[7, 1].callee_closed = False
    if lack == "binding":
        s._call_evidence[7, 1].binding_errors = ("error",)
    assert not support.duplicate_support(s)
    assert set(Solver.call_edges(s)) == {EXACT, WEAK}


def attach(s, operation):
    s.witness = SimpleNamespace(
        revision=s.settled_publication(),
        proof=(SimpleNamespace(operation=operation),),
        edges=((1, EFFECT),),
    )


@pytest.mark.parametrize(
    "operation,outer",
    [
        ("producer_implicit_builtin_len", "len"),
        ("producer_implicit_builtin_len", "bool"),
        ("producer_implicit_getattr_fallback", "getattr"),
        ("producer_implicit_hasattr_property", "hasattr"),
    ],
)
def test_effects_are_observable_without_displacing_the_builtin(operation, outer):
    s = make()
    exact = replace(EXACT, callee_qualname="builtins." + outer)
    s._calls_by_stmt[1] = {exact, replace(exact, provenance="HeuristicSeed")}
    attach(s, operation)
    assert Solver.call_effects_by_statement(s) == ((1, EFFECT),)
    assert set(Solver.call_edges(s)) == {exact, EFFECT}
    assert Solver.call_targets_by_statement(s) == ((1, exact),)
    assert Solver.call_edges_by_statement(s) != Solver.call_targets_by_statement(s)
    # A separate primary derivation at this statement survives a collision.
    s._property_calls[1] = {EFFECT}
    assert set(Solver.call_targets_by_statement(s)) == {(1, exact), (1, EFFECT)}
    s._property_calls.clear()
    s._calls_by_stmt[1].add(EFFECT)
    assert not Solver.call_effects_by_statement(s)
    assert set(Solver.call_targets_by_statement(s)) == {(1, exact), (1, EFFECT)}


@pytest.mark.parametrize(
    "case", ["label", "shadow", "wrong", "open", "alternative", "caller", "dual"]
)
def test_ambiguous_nested_dispatch_stays_visible(case):
    s = make()
    attach(s, "producer_implicit_builtin_len" if case != "label" else "direct_method")
    if case == "wrong":
        s._calls_by_stmt[1] = {replace(EXACT, callee_qualname="builtins.iter")}
    if case == "shadow":
        s._calls_by_stmt[1] = {replace(EXACT, callee_qualname="m.len")}
    if case == "open":
        s.anchor = Val.from_open_port(1)
    if case == "alternative":
        s._calls_by_stmt[1].add(replace(WEAK, callee_qualname="m.len"))
    if case == "caller":
        s.witness.edges = ((1, replace(EFFECT, caller_scope="other")),)
    if case == "dual":
        s.witness.proof += (SimpleNamespace(operation="direct_method"),)
        s.witness.edges *= 2
    assert not Solver.call_effects_by_statement(s)
    assert Solver.call_targets_by_statement(s) == Solver.call_edges_by_statement(s)
