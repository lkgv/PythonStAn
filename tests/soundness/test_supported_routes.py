"""Positive support is independent of the return frame selected by the open bit."""
import pytest

from tests.soundness.test_provenance_contexts import entry, inject, local, names, solve


def edges(s, name):
    return {e.provenance for e in s.call_edges() if e.callee_qualname == "example." + name}


def test_known_callee_with_an_open_operand_keeps_independent_paths():
    s = solve("""
        def leaf(x): return x
        def relay(x):
            return leaf(73)
        product = relay(unknown)
    """)
    assert s._frames.supported == s._frames.active
    assert len(s._frames.supported) == 2
    assert edges(s, "leaf") == {"Exact"}
    assert names(s, entry(s, "product").v_exact) == {"73"}
    assert s.get_slot_val(local(s, "x", "example.relay")).omega_open


@pytest.mark.parametrize("first", [False, True])
def test_known_and_conditional_calls_share_only_the_open_half(first):
    parts = ["independent = wrap(opaque)", "conditional = missing(callback)"]
    calls = "\n".join(parts if first else parts[::-1])
    s = solve("""
def leaf(x): return x
def callback(value): return value
def wrap(fn):
    certain = leaf(7)
    return fn('speculative')
""" + calls)
    key = inject(s, "wrap")
    assert edges(s, "leaf") == {"Exact"}
    assert edges(s, "callback") == {"HeuristicSeed"}
    assert not entry(s, "independent").v_exact
    assert not entry(s, "conditional").v_exact
    assert names(s, entry(s, "conditional").v_heur) == {"'speculative'"}
    s.invalidate_certificate(key)
    assert edges(s, "leaf") == {"Exact"} and not edges(s, "callback")
    assert not entry(s, "independent").v_heur


def test_last_exact_route_removed_restores_conditional_only():
    s = solve("""
        def leaf(x): return x
        def wrap(x): return leaf('local')
        conditional = missing(1)
        extra = additional(opaque)
    """)
    hinted = inject(s, "wrap")
    assert edges(s, "leaf") == {"HeuristicSeed"}
    key = s._intern.alloc_cert_id()
    s.add_base_fact(local(s, "additional"), entry(s, "wrap"), key)
    s.solve_to_fixpoint()
    assert "Exact" in edges(s, "leaf")
    assert not entry(s, "conditional").v_exact
    s.invalidate_certificate(key)
    assert edges(s, "leaf") == {"HeuristicSeed"}
    assert not s._frames.supported
    s.invalidate_certificate(hinted)
    assert not edges(s, "leaf")
