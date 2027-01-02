"""Physical forwarding and cooperative dispatch on real signed synthetic projects."""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import replace
from hashlib import sha256

import pytest
from tests.soundness.test_verified_dispatch import report

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_entry_v31 as entry,
    demand_packing_v31 as packing,
    demand_sites_v31 as sites,
    witness_publication_v31 as publication,
)
from pythonstan.tcb_core.gates.proof_index_v31 import ProofIndex
from pythonstan.tcb_core.gates.recent_object_v31 import Refused
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

BASE = """class Service:
    def apply(self, value, /, *, key):
        return value
"""
HOST = """class Proxy(Service):
    def relay(self, *args, **kwargs):
        return super().apply(*args, **kwargs)

proxy = Proxy()
proxy.relay(3, key=False)
"""
SOURCE = BASE + HOST
TARGET = "app.Service.apply"
CALLER = "app.Proxy.relay"
CALL = "proxy.relay(3, key=False)"
SEND = "super().apply(*args, **kwargs)"


def solve(path, src=SOURCE, files=None, *, enabled=True, roots=None, **flags):
    for name, code in {"app.py": src, **(files or {})}.items():
        dest = path / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(code)
    plan = FixpointPlan(
        positive_events=True, independent_stages=True, demand_property_calls=enabled, **flags
    )
    cfg = PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=True)
    if roots is not None:
        cfg = replace(cfg, entry_point_discovery=roots)
    out = DemandDrivenOrchestrator().run_project(
        str(path), pointer_opts=cfg, enable_local_refine=False
    )
    assert out.pt_solver.settled_publication() and publication.current(out.pt_solver)
    return out


def records(out):
    table = publication.current(out.pt_solver)
    return [r for r in table.proof if r.operation.startswith("demand_")] if table else []


def assert_event(out, src, *, target=TARGET, caller=CALLER, kind="super", marker=".apply("):
    solver = out.pt_solver
    result = records(out)
    assert len(result) == 1, (result, dict(publication.current(solver).metrics))
    event = result[0]
    assert event.operation == "demand_" + kind and event.exact
    assert event.proof.anchor is not None and event.proof.request is None
    assert solver.get_slot_val(event.proof.anchor).v_exact.contains(event.receiver.ident)
    assert solver._intern.get_atom(event.receiver.ident).alloc_stmt_id == event.proof.allocation
    line = next(i for i, text in enumerate(src.splitlines(), 1) if marker in text)
    raw, client, _ = report(out)
    assert (caller, target, line) in raw & client
    assert solver._scopes[event.host].qualname == caller
    assert solver._scopes[event.target].qualname == target
    assert any(
        site == event.site and edge.callee_qualname == target and edge.provenance == "Exact"
        for site, edge in solver.call_edges_by_statement()
    )
    return event


def index(out, src):
    s = out.pt_solver
    (mod,) = [u for u in s._scopes.values() if u.kind is ir.ScopeKind.MODULE]
    return ProofIndex(s, {mod.scope_id: ast.parse(src)}, {"app": sha256(src.encode()).hexdigest()})


def test_positive_is_additive_and_revision_scoped(tmp_path):
    baseline = solve(tmp_path, enabled=False)
    out = solve(tmp_path)
    event = assert_event(out, SOURCE)
    s, prior = out.pt_solver, baseline.pt_solver
    assert not records(baseline) and s._vals == prior._vals
    assert s._intern.slot_count() == prior._intern.slot_count()
    assert s._intern.atom_count() == prior._intern.atom_count()
    assert s._call_evidence == prior._call_evidence
    assert s._frames.routes == prior._frames.routes
    raw, client, _ = report(baseline)
    assert (CALLER, TARGET, 6) not in raw | client
    assert all(k != "demand_cpu_ns" for k, _ in publication.current(prior).metrics)
    key = s._intern._slot_map[ids.make_call_target_slot_desc(event.site)]
    assert s.get_slot_val(key).omega_open and not s.get_slot_val(key).v_exact
    assert not s.contracts.owned
    # Genuine incremental mutation retires the entire prior witness revision.
    change = Value(v_heur=Value.from_exact_atom(ids.TRUE_ATOM_ID).v_exact)
    s.add_base_fact(event.proof.anchor, change)
    assert publication.current(s) is None
    s.solve_to_fixpoint()
    assert s.settled_publication() and publication.current(s) is None
    raw, client, _ = report(out)
    assert (CALLER, TARGET, 6) not in raw | client
    ctx = index(out, SOURCE)
    assert not list(entry.Entries(ctx, Counter()).paths(ctx.signed(CALLER)))


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("first", [False, True])
def test_failed_binding_cannot_suppress_a_different_activation(tmp_path, split, first):
    invalid = "proxy.relay(1)"
    text = SOURCE.replace(CALL, "\n".join((invalid, CALL) if first else (CALL, invalid)))
    out = solve(tmp_path, text, split_provenance=split)
    event = assert_event(out, text)
    ingress = [step.site for step in event.proof.path if step.operation == "activation"]
    incoming = next(
        st for st in out.pt_solver._scopes[0].stmts if isinstance(st, ir.IRCallStmt) and st.kw_args
    )
    assert ingress == [incoming.stmt_id]
    metrics = dict(publication.current(out.pt_solver).metrics)
    assert metrics["demand_attempts"] == 2 and metrics["demand_refused"] == 1


def test_preserve_original_producer_scope_and_empty_tails(tmp_path):
    out = solve(tmp_path)
    ctx = index(out, SOURCE)
    fn = ctx.signed(CALLER)
    (support,) = entry.Entries(ctx, Counter()).paths(fn)
    active = support.activation
    actual = active.ingress
    unit = ctx.module["app"]
    value, key = (
        sites.variable(ctx, unit, actual.pos_args[0][0]),
        sites.variable(ctx, unit, actual.kw_args[0][1]),
    )
    assert active.plan.varargs[1][0].producers == (value,)
    assert active.plan.kwargs[1][0][1].producers == (key,)
    operation = next(st for st in fn.stmts if isinstance(st, ir.IRCallStmt) and st.kw_args)
    recv = packing.current(ctx, fn, "self", active, support.watch)
    terminal = packing.bind(ctx, fn, operation, ctx.signed(TARGET), recv, support.watch, active)
    routed = dict(terminal.plan.named)
    assert routed["value"].producers == (value,) and routed["key"].producers == (key,)
    with pytest.raises(Refused):
        packing.bind(ctx, fn, replace(operation), ctx.signed(TARGET), recv, support.watch, active)
    with pytest.raises(Refused):
        packing.bind(ctx, fn, operation, ctx.signed(TARGET), recv, support.watch)


@pytest.mark.parametrize(
    "src",
    [
        SOURCE.replace("value, /, *, key", "value, /, **extra").replace("key=False", "value=False"),
        SOURCE.replace("value, /, *, key", "value=0, *, key=True").replace(CALL, "proxy.relay()"),
        SOURCE.replace("value, /, *, key", "value=0, *, key=True").replace(
            SEND, "super().apply(*(), **{})"
        ),
        SOURCE.replace(SEND, 'super().apply(*(2,), **{"key": False})'),
        SOURCE.replace(
            "return " + SEND,
            'a = (3,)\n        keys = {"key": True}\n        return super().apply(*a, **keys)',
        ),
        SOURCE.replace("super()", "super(Proxy, self)"),
        SOURCE.replace("self, *args", "self, value, *args").replace(
            ".apply(*args", ".apply(value, *args"
        ),
        SOURCE.replace("**kwargs):", "key=True, **kwargs):").replace(
            ".apply(*args, **", ".apply(*args, key=key, **"
        ),
    ],
)
def test_ordered_normal_branches(tmp_path, src):
    assert_event(solve(tmp_path, src), src)


@pytest.mark.parametrize(
    "src",
    [
        SOURCE.replace(CALL, "proxy.relay(1)\nproxy.relay(key=False)"),
        SOURCE.replace(CALL, "proxy.relay(key=False)"),
        SOURCE.replace(CALL, "proxy.relay(1, 2, key=False)"),
        SOURCE.replace(CALL, "proxy.relay(value=3, key=False)"),
        SOURCE.replace(CALL, "proxy.relay(3, wrong=True)"),
        SOURCE.replace(CALL, "proxy.relay(3, key=unknown)"),
        SOURCE.replace(CALL, "proxy.relay(*unknown, key=False)"),
        SOURCE.replace(CALL, "proxy.relay(3, **unknown)"),
        SOURCE.replace(CALL, ""),
        SOURCE.replace(CALL, "if False: " + CALL),
        SOURCE.replace(".apply(*args, **", ".apply(*args, key=True, **"),
        SOURCE.replace("value, /", "value").replace("key=False", "key=False, value=4"),
        SOURCE.replace("return super()", "kwargs.clear()\n        return super()"),
        SOURCE.replace("return super()", "kwargs['key'] = 4\n        return super()"),
        SOURCE.replace("return super()", "other = kwargs\n        return super()"),
        SOURCE.replace("return super()", "args = (None,)\n        return super()"),
        SOURCE.replace("return super()", "del kwargs\n        return super()"),
        SOURCE.replace("return super()", "self = Proxy()\n        return super()"),
        SOURCE.replace("return super()", "escape(kwargs)\n        return super()"),
        SOURCE.replace("return super()", "if False: return super()"),
        SOURCE.replace(SEND, "super().apply(*[3], **kwargs)"),
        SOURCE.replace(SEND, "super().apply(*args, **{False:1})"),
        SOURCE.replace(SEND, 'super().apply(*args, **{"key":1,"key":2})'),
        SOURCE.replace(SEND, 'super().apply(*args, **{"key":1}, **{"key":2})'),
        SOURCE.replace(SEND, "super().apply(*args, **dict(key=1))"),
        SOURCE.replace(SEND, "super().apply(*args, **{**kwargs})"),
        SOURCE.replace(SEND, "super().apply(*(1, *args), **kwargs)"),
        SOURCE.replace(
            "return " + SEND,
            'd = {"key": True}\n        d.clear()\n        return super().apply(*args, **d)',
        ),
    ],
)
def test_refuse_unproven_or_spliced_shapes(tmp_path, src):
    assert not records(solve(tmp_path, src))
