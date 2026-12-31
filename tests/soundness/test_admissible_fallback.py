"""Fallback scheduling can omit impossible bare methods without changing native authority."""

from __future__ import annotations

import pytest

from pythonstan.untrusted_llm import routed_seed
from pythonstan.untrusted_llm.planned_seed import PlannedSeed, Selection
from tests.soundness.test_open_seed_sets import BASE, GROUP, run, ticket


def fixed_order(index, ports, clues):
    mapping = {("sample.route", "sample:Base.send"), ("sample.make", "sample:A")}
    eligible = routed_seed.anchors(ports, index._intern)
    rows = []
    for stmt, slot in eligible.items():
        scope, call = index._stmt_owner[stmt]
        for name, symbol in mapping:
            if name == scope.qualname:
                rows.append(routed_seed.Route(
                    slot, stmt, name, call.span.start_line, (symbol,), 1,
                ))
    yield from sorted(rows, key=lambda r: r.stmt)


@pytest.mark.parametrize("skip", (False, True))
def test_fallback_skips_only_bare_methods(tmp_path, monkeypatch, skip):
    src = BASE + "\ndef make(factory):\n    return factory()\n"
    inv, _ = ticket(tmp_path, src)
    monkeypatch.setattr(routed_seed, "route_rows", fixed_order)
    seed = PlannedSeed(inv.lens, [], limit=1, skip_unbound=skip)
    out = run(tmp_path, seed)
    assert len(seed.received) == 1
    assert seed.stats["unbound fallback skipped"] == int(skip)
    assert out.activation_counters.open_seed_accepted == int(skip)
    assert seed.decisions[0][0] == ("sample.make" if skip else "sample.route")
    val = out.pt_solver.get_slot_val(seed.received[0][0])
    assert val.omega_open and not val.v_exact
    assert bool(val.v_heur) == skip


@pytest.mark.parametrize("targets", ((), GROUP))
def test_preserves_source_receivers_and_abstentions(tmp_path, targets):
    inv, t = ticket(tmp_path)
    seed = PlannedSeed(
        inv.lens, [Selection(t.site, targets)], limit=3, skip_unbound=True,
    )
    out = run(tmp_path, seed)
    assert seed.stats["reserved"] == 1
    assert len(seed.received) == out.activation_counters.open_seed_accepted == len(targets)
    assert all(r[2] == "MethodProposal" for r in seed.received)
    assert {e.callee_qualname for e in out.pt_solver.call_edges()
            if e.caller_scope == "sample.route"} == set(targets)
