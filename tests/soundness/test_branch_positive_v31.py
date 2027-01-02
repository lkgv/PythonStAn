"""Check H-only imported branch proofs on inert source, with real native publications."""

from __future__ import annotations

import ast
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_sites_v31 as sites,
    witness_evidence_v31 as evidence,
    witness_publication_v31 as publication,
    witness_routes_v31 as routes,
)
from pythonstan.tcb_core.gates.indirection_v31 import branch_alias, branch_positive
from pythonstan.tcb_core.gates.proof_index_v31 import ProofIndex
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.gates.witness_world_v31 import World
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

SRC = {
    "lib": """import os
def impl():
    return 1
if os.environ.get("a"):
    def entry():return 2
elif os.environ.get("b"):
    def entry():return 3
else:
    entry=impl
""",
    "app": """import lib as provider
from lib import entry as direct
def invoke():
    return provider.entry()
def _plain(unused):
    return direct()
def outer():
    def middle():
        def inner():
            return provider.entry()
        return inner
    return middle
invoke()
outer()()()
""",
}

TARGET = "lib.impl"
DIRECT = "app._plain"
LOAD = "app.invoke"
NESTED = "app.outer.<locals>.middle.<locals>.inner"


def _solve(path, src=SRC, queries=()):
    path.mkdir()
    for m, txt in src.items():
        f = path / (m.replace(".", "/") + ".py")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(txt)
    plan = FixpointPlan(
        positive_events=True,
        independent_stages=True,
        demand_property_calls=True,
        conditional_events=True,
        split_provenance=True,
        queries=queries,
    )
    cfg = PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=True)
    out = DemandDrivenOrchestrator().run_project(
        str(path), pointer_opts=cfg, enable_local_refine=False
    )
    s = out.pt_solver
    assert s.settled_publication() and publication.current(s)
    return s


def _view(s, src=SRC):
    modules = {
        u.scope_id: ast.parse(src[u.module_qualname])
        for u in s._scopes.values()
        if u.kind is ir.ScopeKind.MODULE
    }
    ctx = ProofIndex(s, modules, {m: sha256(txt.encode()).hexdigest() for m, txt in src.items()})
    w = World(ctx.lens, s._scopes, ctx.tampered, ctx=ctx)
    rows = tuple(row for row in branch_alias.Scanner(w).scan() if row.target == TARGET)
    queries = tuple(routes.identify(w, "branchalias", row)[0].query() for row in rows)
    return w, rows, queries


def _release(w, queries, **changes):
    s = w.ctx.s
    facts = evidence.read(s, s._scopes, w.tainted)
    engine = Search(w, replace(facts, **changes))
    routes.release(engine, SimpleNamespace(queries=queries))
    t = engine.table
    assert not t.pending and not t.values and not t.links
    return {w.units[entry.host].qualname for entry in t.events.values()}


def _published(s):
    return [
        e for e in publication.current(s).proof if e.operation.startswith("producer_branchalias.")
    ]


def test_receipt_only_and_expiry(tmp_path):
    base = _solve(tmp_path / "baseline")
    w, rows, queries = _view(base)
    wanted = {r.caller for r in rows}
    assert wanted == {LOAD, DIRECT, NESTED} and len(rows) == 3 and not _published(base)
    s = _solve(tmp_path / "asked", queries=queries)
    proof = _published(s)
    assert {s._scopes[e.host].qualname for e in proof} == wanted and len(proof) == 3
    assert s._vals == base._vals and s._call_evidence == base._call_evidence
    assert s._frames.routes == base._frames.routes and s._calls_by_stmt == base._calls_by_stmt
    assert s._intern.slot_count() == base._intern.slot_count()
    assert s._intern.atom_count() == base._intern.atom_count()
    for ev in proof:
        assert not ev.exact and ev.receiver.ident is None
        assert (
            ev.proof.allocation is None and ev.proof.anchor is None and ev.proof.request is not None
        )
        assert s._scopes[ev.target].qualname == TARGET
        if s._scopes[ev.host].qualname == DIRECT:
            assert ev.host in s._frames.scopes and ev.host not in s._frames.clean | s._frames.active
            assert (ev.host, ev.site) not in s._call_evidence
        else:
            assert s._call_evidence[ev.host, ev.site].opaque_effect
        tags = {
            edge.provenance
            for site, edge in s.call_edges_by_statement()
            if site == ev.site and edge.callee_qualname == TARGET
        }
        assert tags == {"HeuristicSeed"}
    assert _release(w, queries) == wanted
    assert _release(w, queries, polluted=frozenset({"lib"})) == set()
    assert _release(w, queries, known=frozenset()) == set()
    assert _release(w, queries, closed=frozenset(r.statement for r in rows)) == set()
    assert _release(w, queries, exact=frozenset((r.statement, TARGET) for r in rows)) == set()
    stale = {**SRC, "lib": SRC["lib"].replace("return 1", "return 9")}
    assert not _published(_solve(tmp_path / "changed", stale, queries))
    w, rows, queries = _view(s)
    slot = sites.variable(w.ctx, w.ctx.module["lib"], "entry")
    s.add_base_fact(slot, Value(v_heur=Value.from_exact_atom(ids.TRUE_ATOM_ID).v_exact))
    assert not s.settled_publication() and publication.current(s) is None
    assert not _release(w, queries)
    s.solve_to_fixpoint()
    assert s.settled_publication() and publication.current(s) is None
    assert not _release(_view(s)[0], queries)


def test_every_carrier_must_be_clean(tmp_path):
    effects = {
        "source": set(),
        "selector": set(),
        "predicate": set(),
        "truth": set(),
        "module": {DIRECT},
        "producer": {DIRECT, NESTED},
        "operand": {DIRECT, NESTED},
        "marker": {DIRECT, NESTED},
        "global": {LOAD, NESTED},
        "direct": {LOAD, NESTED},
        "port": {DIRECT, NESTED},
        "field": set(),
        "wildcard": set(),
    }
    for name, expected in effects.items():
        s = _solve(tmp_path / name)
        w, rows, queries = _view(s)
        ctx = w.ctx
        by_host = {r.caller: r for r in rows}
        host, op = w.layout[by_host[LOAD].statement]
        _, load = w.layout[by_host[LOAD].path[-4].site]
        lib, app = ctx.module["lib"], ctx.module["app"]
        pred = next(st for st in lib.stmts if isinstance(st, ir.IRCallStmt))
        module = sites.atom(ctx, sites.variable(ctx, app, "provider"), {})
        slots = {
            "source": sites.variable(ctx, lib, "impl"),
            "selector": sites.variable(ctx, lib, "entry"),
            "predicate": ctx.anchor(pred),
            "truth": sites.variable(ctx, lib, pred.target),
            "module": sites.variable(ctx, app, "provider"),
            "producer": ctx.anchor(load),
            "operand": sites.variable(ctx, host, op.func_var),
            "marker": sites.slot(ctx, ids.make_call_target_slot_desc(op.stmt_id)),
            "global": sites.variable(ctx, app, "direct"),
            "direct": sites.slot(ctx, ids.make_call_target_slot_desc(by_host[DIRECT].statement)),
            "port": ctx.anchor(load),
        }
        if name in ("field", "wildcard"):
            slots[name] = ctx.slots.intern_slot(
                ids.make_field_slot_desc(module, "entry" if name == "field" else None)
            )
        if name == "port":
            v = Value.from_open_port(
                ctx.slots.intern_port(
                    ids.OpenBoundaryPort(ids.OpenPortKind.EXTERNAL_MUT, load.stmt_id)
                )
            )
        else:
            v = Value(v_heur=Value.from_exact_atom(ids.TRUE_ATOM_ID).v_exact)
        s.add_base_fact(slots[name], v)
        s.solve_to_fixpoint()
        obs = _release(_view(s)[0], queries)
        assert obs == expected, (name, obs, expected)


def test_rejects_wrong_shape_and_ownership(tmp_path):
    for i, (old, new) in enumerate(
        [
            ('os.environ.get("a")', "predicate()"),
            ('os.environ.get("a")', "3<4"),
            ("def entry():return 2", "class entry:pass"),
            ("def entry():return 2", "entry=other"),
            ("return 1", "return 1\ndef other(): return 9\nimpl=other"),
        ]
    ):
        src = {
            **SRC,
            "lib": ("def predicate():return True\n" if i == 0 else "")
            + SRC["lib"].replace(old, new),
        }
        s = _solve(tmp_path / str(i), src)
        w, _, queries = _view(s, src)
        assert not _release(w, queries), i
    # A normal live direct import is already covered at that target.
    src = {**SRC, "app": SRC["app"].replace("_plain(unused)", "plain()")}
    s = _solve(tmp_path / "covered", src)
    w, rows, queries = _view(s, src)
    assert "app.plain" in {r.caller for r in rows}
    assert _release(w, queries) == {LOAD, NESTED}
    direct = next(r for r in rows if r.caller == "app.plain")
    assert any(
        site == direct.statement and edge.provenance == "Exact" and edge.callee_qualname == TARGET
        for site, edge in s.call_edges_by_statement()
    )
    _, copy = w.layout[direct.path[1].site]
    other = direct.path[-3]._replace(symbol="wrong")
    bad = direct._replace(path=(*direct.path[:-3], other, *direct.path[-2:]))
    assert not branch_positive.confirm(SimpleNamespace(world=w), bad, {(copy.stmt_id, copy.target)})
