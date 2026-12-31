"""Exercise repository-wide discovery, group admission and explicit negative decisions."""
from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.frontend.semantic_index_v31 import Lens, token_id
from pythonstan.tcb_core.gates.calls_v31 import admit_set
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.untrusted_llm.investigate_v31 import Investigator
from pythonstan.untrusted_llm.planned_seed import PlannedSeed, Selection

BASE = """class Base:
    def send(self, item): return 1
    def update(self, item): self.field = item

class A(Base):
    def send(self, item): return 2

class B(Base):
    def send(self, item): return 3

class Other:
    def send(self, item): return 4

class Wrong(Base):
    def send(self, item, extra): return 5

def route(obj):
    return obj.send('message')
"""
GROUP = ("sample.Base.send", "sample.A.send", "sample.B.send")


def ticket(tmp_path, src=BASE):
    (tmp_path / "sample.py").write_text(src)
    lens = Lens(tmp_path)
    inv = Investigator(lens, ())
    call = next(c for c in inv.collect() if c.site.host.short == "route")
    return inv, call


def run(tmp_path, injector):
    return DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, seed_injector=injector,
        pointer_opts=PointerAnalysisOptions(fixpoint=FixpointPlan()),
    )


def test_off_menu_ids_and_paginated_queries(tmp_path):
    more = "".join(
        f"\nclass C{i:02}(Base):\n    def send(self, item): return {i}\n"
        for i in range(43)
    )
    inv, t = ticket(tmp_path, BASE + more)
    assert len(t.choices) == 20 and len(t.extras) > 10
    q = t.extras[-1]
    assert q not in inv.allowed(t)
    assert inv.choose_set(t, [token_id(q)]) == ((q,), "compatible only")
    assert inv.choose_set(t, [q]) == ((q,), "compatible only")
    assert len(inv.lookup(["find_subclasses", "sample.Base"])) == 32
    assert len(inv.lookup(["find_subclasses", "sample.Base", "send", 32])) == 14
    assert inv.lookup(["lookup_mro_prefix", "sample.A", "se"]) == ("sample.A.send", "sample.Base.send")
    assert inv.lookup(["find_attr_writers", "field"])[0][0] == "sample.Base.update"
    assert not inv.lookup(["read", "/tmp"])
    assert not inv.lookup(["lookup_mro_prefix", "sample.A", "x", -1])
    assert not inv.lookup(["find_subclasses", "sample.Base", {}])
    assert not inv.choose_set(t, ["unknown"])[0]
    assert not inv.choose_set(t, ["sample.Wrong.send"])[0]


@pytest.mark.parametrize("names", [
    GROUP[:1] * 2, GROUP + ("sample.Other.send",),
    GROUP[:1] + ("sample.Other.send",), GROUP[1:],
    GROUP[:1] + ("sample.Wrong.send",), ("sample.Base.update",),
])
def test_entire_incompatible_set_refused(tmp_path, names):
    inv, t = ticket(tmp_path)
    assert not inv.choose_set(t, list(names))[0]
    assert not admit_set(t.site, names, inv.lens)[0]


@pytest.mark.parametrize("n", [1, 2, 3])
def test_bound_family_admitted_on_native_graph(tmp_path, n):
    inv, t = ticket(tmp_path)
    targets, _ = inv.choose_set(t, [token_id(q) for q in GROUP[:n]])
    assert targets == GROUP[:n]
    assert not inv.choose_set(t, list(targets), closed=True)[0]
    seed = PlannedSeed(inv.lens, [Selection(t.site, targets)], fallback=False)
    out = run(tmp_path, seed)
    assert out.activation_counters.open_seed_accepted == n
    assert len(seed.received) == n
    anchor = out.pt_solver.get_slot_val(seed.received[0][0])
    assert anchor.omega_open and not anchor.v_exact and len(anchor.v_heur) == n
    actual = {
        (edge.callee_qualname, edge.provenance) for edge in out.pt_solver.call_edges()
        if edge.caller_scope == "sample.route"
    }
    assert actual == {(q, "HeuristicSeed") for q in targets}


def test_explicit_abstention_does_not_fall_back_to_rank_one(tmp_path):
    inv, t = ticket(tmp_path)
    selected, reason = inv.choose_set(t, "NO_VALID_TARGET")
    assert not selected and reason == "active abstention"
    seed = PlannedSeed(inv.lens, [Selection(t.site, (), reason=reason)], fallback=True)
    out = run(tmp_path, seed)
    assert seed.stats["active abstention"] == seed.stats["reserved"] == 1
    assert not any(edge.caller_scope == "sample.route" for edge in out.pt_solver.call_edges())
    assert not any(r[0] == "sample.route" for r in seed.decisions)


def test_partial_cap_never_splits_group_or_replaces_it(tmp_path):
    inv, t = ticket(tmp_path)
    seed = PlannedSeed(inv.lens, [Selection(t.site, GROUP)], fallback=True, limit=2)
    out = run(tmp_path, seed)
    assert seed.stats["cap_reached"] and seed.stats["reserved"] == 1
    assert not any(edge.caller_scope == "sample.route" for edge in out.pt_solver.call_edges())


def test_untrusted_extra_proposal_cannot_evade_the_solver_recheck(tmp_path):
    inv, t = ticket(tmp_path)

    class Forge(PlannedSeed):
        def propose_verified_seeds(self, ports, symbols, intern, norm):
            (first,) = super().propose_verified_seeds(ports, symbols, intern, norm)
            extra = replace(first, verified_atom=symbols.resolve_qualname("sample.Other.send"))
            return first, extra

    out = run(tmp_path, Forge(inv.lens, [Selection(t.site, GROUP[:1])], fallback=False))
    assert not out.activation_counters.open_seed_accepted
    assert not any(edge.caller_scope == "sample.route" for edge in out.pt_solver.call_edges())
