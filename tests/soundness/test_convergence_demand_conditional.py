"""A shape without a materialized receiver is at most a conditional event."""

from __future__ import annotations

import pytest
from tests.soundness.test_convergence_demand_v31 import (
    CALL,
    CALLER,
    SEND,
    SOURCE,
    TARGET,
    index,
    records,
    solve,
)
from tests.soundness.test_verified_dispatch import report

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import (
    demand_native_v31 as native,
    witness_evidence_v31 as evidence,
    witness_publication_v31 as publication,
)
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.gates.witness_world_v31 import World
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value

LITERAL = "proxy.relay(*(3,), **{'key':False})"
OPEN = SOURCE.replace(CALL, LITERAL)


def hypotheses(out):
    return [r for r in records(out) if r.operation == "demand_conditional_super"]


def check(out):
    s = out.pt_solver
    (event,) = hypotheses(out)
    assert not event.exact and event.receiver.ident is None
    assert event.proof.anchor is event.proof.allocation is event.proof.request is None
    assert s._scopes[event.host].qualname == CALLER
    assert s._scopes[event.target].qualname == TARGET
    assert [p.operation for p in event.proof.path] == ["open_pack", "super"]
    call = event.proof.path[0].site
    for raw in ("self", "args", "kwargs"):
        key = s._intern._slot_map[ids.SlotDescriptor(ids.SlotKind.PARAM, event.host, raw)]
        value = s.get_slot_val(key)
        assert not value.v_exact and not value.v_heur
        assert ids.OpenBoundaryPort(ids.OpenPortKind.OPEN_STAR_KWARG, call) in map(
            s._intern.get_port, value.omega_open
        )
    assert not s.contracts.owned
    assert (CALLER, TARGET, 6) not in set.union(*report(out)[:2])
    raw = [e for site, e in s.call_edges_by_statement() if site == event.site]
    client = list(CallGraphClient().extract_call_graph(out, current=True))
    for layer in (raw, client):
        assert any(
            canonical_call_pair(e.caller_scope, e.callee_qualname) == (CALLER, TARGET)
            and e.callsite_line == 6
            and e.provenance == "HeuristicSeed"
            for e in layer
        )
    return event


def test_an_unmaterialized_shape_can_never_close_a_call_or_seed_a_body(tmp_path):
    prior = solve(tmp_path, OPEN, conditional_events=False)
    assert not records(prior)
    baseline = solve(tmp_path, OPEN, enabled=False, conditional_events=True)
    assert not records(baseline)
    out = solve(tmp_path, OPEN, conditional_events=True)
    event = check(out)
    s = out.pt_solver
    assert dict(publication.current(s).metrics)["demand_conditional_added"] == 1
    assert event.site not in evidence.read(s, s._scopes, set()).closed
    for other in (prior, baseline):
        t = other.pt_solver
        assert t._vals == s._vals
        assert t._call_evidence == s._call_evidence
        assert t._frames.routes == s._frames.routes
        assert t._intern.slot_count() == s._intern.slot_count()
        assert t._intern.atom_count() == s._intern.atom_count()
        assert report(other)[:2] == report(out)[:2]


@pytest.mark.parametrize(
    "src",
    [
        SOURCE.replace(CALL, "proxy.relay(*(3,), key=False)"),
        SOURCE.replace(CALL, "proxy.relay(3, **{'key':False})"),
        SOURCE.replace(CALL, "proxy.relay(*(), **{})").replace(
            "value, /, *, key", "value=0, *, key=True"
        ),
        OPEN.replace("super()", "super(Proxy, self)"),
    ],
)
def test_closed_caller_pack_with_open_callee_row_is_always_conditional(tmp_path, src):
    check(solve(tmp_path, src, conditional_events=True))


@pytest.mark.parametrize(
    "src",
    [
        OPEN.replace(LITERAL, "proxy.relay(*(3,))\nproxy.relay(**{'key':False})"),
        OPEN.replace(LITERAL, "proxy.relay(*(3,4), **{'key':False})"),
        OPEN.replace(LITERAL, "proxy.relay(*(3,),key=True, **{'key':False})"),
        OPEN.replace("*(3,)", "*unknown"),
        OPEN.replace("*(3,)", "*[3]"),
        OPEN.replace("*(3,)", "*(unknown,)"),
        OPEN.replace("{'key':False}", "mapping"),
        OPEN.replace("{'key':False}", "{1:False}"),
        OPEN.replace("{'key':False}", "{'key':False,'key':True}"),
        OPEN.replace("proxy = Proxy()", "proxy = unknown"),
        OPEN.replace("proxy = Proxy()", "proxy = Proxy()\nproxy.relay = other"),
        OPEN.replace("super()", "super(Proxy, other)"),
        OPEN.replace("super()", "super(Service,self)"),
        "super = custom\n" + OPEN,
        OPEN.replace("return " + SEND, "kwargs['key'] = new\n        return " + SEND),
        OPEN.replace("return " + SEND, "alias = kwargs\n        return " + SEND),
        OPEN.replace("return " + SEND, "return super().apply(*args, **args)"),
        OPEN.replace("class Proxy", "Service.apply = replacement\nclass Proxy"),
    ],
)
def test_no_conditional_event_without_an_intact_actual_route(tmp_path, src):
    assert not records(solve(tmp_path, src, conditional_events=True))


@pytest.mark.parametrize("where", ["self", "kwargs", "callee"])
def test_expired_conditional_route_cannot_be_reused(tmp_path, where):
    out = solve(tmp_path, OPEN, conditional_events=True)
    event = check(out)
    s = out.pt_solver
    desc = (
        ids.make_call_target_slot_desc(event.proof.path[0].site)
        if where == "callee"
        else ids.SlotDescriptor(ids.SlotKind.PARAM, event.host, where)
    )
    key = s._intern._slot_map[desc]
    s.add_base_fact(key, Value(v_heur=Value.from_exact_atom(ids.TRUE_ATOM_ID).v_exact))
    s.solve_to_fixpoint()
    assert publication.current(s) is None
    ctx = index(out, OPEN)
    world = World(ctx.lens, s._scopes, ctx.tampered, ctx=ctx)
    search = Search(world, evidence.read(s, s._scopes, ctx.tampered))
    native.supplement(ctx, search)
    assert not search.table.events
