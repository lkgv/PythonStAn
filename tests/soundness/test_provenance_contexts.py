"""Exercise the actual indexed global solver with and without provenance contexts."""
from __future__ import annotations

import ast
from textwrap import dedent

import pytest
from tests.fixtures.contract_mocks import StubTamperIndexView

from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.tcb_core.global_base.constraint_builder import ConservativeConstraintBuilder
from pythonstan.tcb_core.global_base.context_selector import ContextSelector
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer, ProductLatticeVal as Value,
)
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions, SemanticRole


def solve(src, policy=FixpointPlan(), *, settle=True):
    source = dedent(src)
    tree = ast.parse(source)
    units, graphs = IRAndCFGBuilder().build_module("example.py", "example", source, tree)
    index, intern = ProjectSymbolIndex(), ids.SessionInternTable()
    trees = {units[0].scope_id: tree}
    index.register_module_units(units, graphs, intern, module_trees=trees)
    index.finalize_reexports()
    norm = ConstantQuotientNormalizer(intern)
    opts = PointerAnalysisOptions(fixpoint=policy)
    solver = IncrementalPointsToSolver(intern, norm, index, StubTamperIndexView(), options=opts)
    solver.load_constraints(ConservativeConstraintBuilder().build_project_constraints(
        units, index, intern, norm, module_trees=trees
    ))
    if settle:
        solver.solve_to_fixpoint()
        assert solver.settled_publication() is not None
    return solver


def local(s, name, unit="example"):
    return s._variable(s._by_name[unit], name)


def names(s, atoms):
    return {s._intern.get_atom(i).qualname for i in atoms}


def entry(s, target):
    return s.get_slot_val(local(s, target))


def inject(s, symbol="relay", into="missing"):
    value = entry(s, symbol)
    assert value.v_exact and value.is_closed_exact()
    key = s._intern.alloc_cert_id()
    s.add_base_fact(local(s, into), Value(v_heur=value.v_exact), key)
    s.solve_to_fixpoint()
    assert s.settled_publication()
    return key


CHAIN = """
    def leaf(x): return x
    def mid(x): return leaf(x)
    def relay(x): return mid(x)
    clean = relay(17)
    tentative = missing('conditional')
"""


@pytest.mark.parametrize("split", [True, False])
def test_three_hop_return_and_retraction(split):
    s = solve(CHAIN, FixpointPlan(split_provenance=split))
    before = entry(s, "clean")
    assert names(s, before.v_exact) == {"17"} and before.is_closed_exact()
    key = inject(s)
    assert names(s, entry(s, "tentative").v_heur) >= {"'conditional'"}
    assert not entry(s, "tentative").is_closed_exact()
    assert not entry(s, "tentative").v_exact
    formal = s.get_slot_val(local(s, "x", "example.leaf"))
    assert names(s, formal.v_heur) == {"'conditional'"}
    if split:
        assert s._frames.stats()["mixed_frames"] == 3
        assert entry(s, "clean") == before
        assert names(s, entry(s, "tentative").v_heur) == {"'conditional'"}
        assert not s._slot(local(s, "x", "example.leaf")).v_heur
    else:
        assert names(s, entry(s, "clean").v_heur) == {"'conditional'"}
    s.invalidate_certificate(key)
    assert s.settled_publication()
    assert entry(s, "clean") == before
    assert not entry(s, "tentative").v_heur
    assert not s.get_slot_val(local(s, "x", "example.leaf")).v_heur
    assert not any(e.provenance == "HeuristicSeed" for e in s.call_edges())


def test_open_operand_stays_open_in_public_view():
    s = solve(CHAIN.replace("missing('conditional')", "relay(unknown)"))
    assert entry(s, "clean").is_closed_exact()
    assert names(s, entry(s, "clean").v_exact) == {"17"}
    assert entry(s, "tentative").omega_open
    assert s.get_slot_val(local(s, "x", "example.mid")).omega_open
    assert s._frames.stats()["mixed_frames"] == 3


def test_immutable_context_bit():
    for bit in (0, 1):
        for exact in (False, True):
            for full in (False, True):
                for args in (False, True):
                    assert bool(ContextSelector.provenance(bit, exact, full, args)) == (
                        bool(bit) or not (exact and full and args)
                    )


def test_shared_heap_stores_and_captured_parameters_do_not_get_private_copies():
    s = solve("""
        def writer(owner, value):
            owner.member = value
            return owner
        def enclosing(x):
            def reader(): return x
            return reader
    """)
    assert not s._frames.scopes


def test_cut_shortcut_only_on_proved_identity_at_nested_sites():
    s = solve("""
        def passthrough(x):
            y = x
            return y
        def swap(x): return False
        def route(x):
            a = passthrough(x)
            b = passthrough('unrelated')
            return a
        result = route(16)
        flag = swap(9)
    """, FixpointPlan(roles=(("example.passthrough", SemanticRole.WRAPPER), ("example.swap", SemanticRole.WRAPPER))))
    assert names(s, entry(s, "result").v_exact) == {"16"}
    assert names(s, entry(s, "flag").v_exact) == {"False"}
    assert len(s._frames.shortcuts) == 2


@pytest.mark.parametrize("call", ["len(x)", "isinstance(x, str)", "bool(x)", "str(x)"])
def test_canonical_scalar_normal_return(call):
    s = solve(f"def outer(x): return {call}\nvalue=outer(9)")
    assert entry(s, "value").is_closed_exact() and entry(s, "value").v_exact


def test_scalar_guard_checks_shadowing():
    s = solve("def len(value): return 'local'\nresult = len(1)")
    assert names(s, entry(s, "result").v_exact) == {"'local'"}
    assert not s._scalar_sites


@pytest.mark.parametrize("role", [SemanticRole.ROUTER, SemanticRole.BUILDER, SemanticRole.SINK])
def test_role_schedules_distinct_context_projections(role):
    from pythonstan.tcb_core.options import ContextPolicyKind

    plan = FixpointPlan(roles=(("example.pick", role),))
    s = solve("""
        def pick(x): return x
        a = pick(1)
        b = pick('two')
    """, plan)
    if role is SemanticRole.SINK:
        assert not s._context_returns
        assert names(s, entry(s, "a").v_exact) == {"1", "'two'"}
    else:
        assert len(s._context_returns) == 2
        assert names(s, entry(s, "a").v_exact) == {"1"}
        assert names(s, entry(s, "b").v_exact) == {"'two'"}
    selected = s._context_selector._rule(s._by_name["example.pick"])
    assert selected is {
        SemanticRole.BUILDER: ContextPolicyKind.OBJ_1,
        SemanticRole.ROUTER: ContextPolicyKind.CALL_1,
        SemanticRole.SINK: ContextPolicyKind.INSENSITIVE,
    }[role]


def test_builder_call_context_is_per_object_not_per_call():
    s = solve("""
        class Builder:
            def select(self, x): return x
    """, FixpointPlan(roles=(("example.Builder.select", SemanticRole.BUILDER),)))
    selector = s._context_selector
    unit = s._by_name["example.Builder.select"]

    def context(site, receiver):
        return selector.select_call_context(selector.root_context(), site, unit, receiver, None, ())

    first, second = (
        s._intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "example.Builder", site))
        for site in (1, 2)
    )
    assert context(5, first) == context(7, first) != context(5, second)


def test_dynamic_claim_cannot_change_static_proof_obligation():
    from pythonstan.tcb_core.options import ContractKind, ContractQuery

    with pytest.raises(ValueError):
        ContractQuery("example.f", ContractKind.MAP, "missing", ("x", "x"))
    with pytest.raises(ValueError):
        FixpointPlan(roles=(("example.f", SemanticRole.HUB), ("example.f", SemanticRole.SINK)))
    with pytest.raises(ValueError):
        FixpointPlan(split_provenance=1)


def test_large_hub_role_authorizes_a_larger_frame_without_changing_scope_eligibility():
    lines = ["def hub(x):", *[f"    v{i} = x" for i in range(100)], "    return x"]
    lines.extend(["a = hub(18)", "b = hub(opaque)"])
    ordinary = solve("\n".join(lines))
    assert not ordinary._frames.scopes
    assert entry(ordinary, "a").omega_open
    policy = FixpointPlan(roles=(("example.hub", SemanticRole.HUB),))
    s = solve("\n".join(lines), policy)
    assert entry(s, "a").is_closed_exact()
    assert names(s, entry(s, "a").v_exact) == {"18"}
    assert entry(s, "b").omega_open
    lines.insert(1, "    x.attr = 9")
    unsafe = solve("\n".join(lines), policy)
    assert not unsafe._frames.scopes


def test_conditional_callable_cannot_upgrade_a_following_dispatch():
    s = solve("""
        def known(x): return x
        def relay(x): return x
        def wrap(fn): return fn('literal')
        result = missing(known)
    """)
    key = inject(s, "wrap")
    possible = [e for e in s.call_edges() if e.callee_qualname == "example.known"]
    assert len(possible) == 1 and possible[0].provenance == "HeuristicSeed"
    assert names(s, entry(s, "result").v_heur) == {"'literal'"}
    assert not entry(s, "result").v_exact
    s.invalidate_certificate(key)
    assert not any(e.callee_qualname == "example.known" for e in s.call_edges())
    assert not entry(s, "result").v_heur


def test_split_is_independent_of_caller_source_order():
    parts = CHAIN.strip("\n").splitlines()
    for order in (parts[-2:], list(reversed(parts[-2:]))):
        s = solve("\n".join(parts[:-2] + order), settle=False)
        inject(s)
        assert entry(s, "clean").is_closed_exact()
        assert names(s, entry(s, "clean").v_exact) == {"17"}
        assert names(s, entry(s, "tentative").v_heur) == {"'conditional'"}
