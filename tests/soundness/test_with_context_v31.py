"""Inert declarations lowered to native AST, IR, signatures, evidence and H table."""

from __future__ import annotations

import ast
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_publication_v31 as pub, witness_routes_v31 as routes
from pythonstan.tcb_core.gates.indirection_v31 import (
    with_context as carrier,
    with_context_release as publication,
)
from pythonstan.tcb_core.gates.witness_evidence_v31 import Evidence
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.gates.witness_world_v31 import World
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import (
    ContractKind,
    ContractQuery,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


def world(src, *, tainted=(), shift=False):
    builder = IRAndCFGBuilder(typed_context_protocol=True)
    units = {}
    trees = []
    hashes = {}
    data = {"tests.unrelated": "def other():return 0\n"} if shift else {}
    data.update(src)
    for m, text in data.items():
        p = f"/inert/{m.replace('.', '/')}.py"
        tree = ast.parse(text, p)
        tac = TACLoweringPass(p).lower_module(tree)
        scopes, _ = builder.build_module(p, m, text, tac)
        units.update((u.scope_id, u) for u in scopes)
        hashes[m] = sha256(text.encode()).hexdigest()
        trees.append((m, tree, False))
    return World(Lens.from_trees(trees, hashes), units, frozenset(tainted))


RESOURCE = """class Resource:
    def __init__(self,value):
        self.value=value
    def __enter__(self):
        return self.value
    def __exit__(self,kind,value,tb):
        return False
"""
METHOD = """from resourceunit import Resource as Lease
class Owner:
    def acquire(self,value):
        return Lease(value)
class Client:
    def use(self):
        bundle=self.bundle
        provider=bundle.owner
        with provider.acquire(3) as res:
            return res
    def fallback(self,provider):
        provider=provider or self.owner
        with provider.acquire(4) as res:
            answer=res
        return answer
"""
DYNAMIC = """from pkgutil import resolve_name as lookup
class Factory:
    def derive(self,base,attribute='source',**options):
        base=lookup(base)
        namespace=dict({attribute:self},**options)
        namespace['description']='generated'
        return type('Derived',(base,),namespace)
class Adapter:
    symbol='resourceunit.Resource'
    def __init__(self,provider):
        self.provider=provider
    @property
    def Wrapped(self):
        return self.provider.derive(self.symbol,kind='live')
    def work(self):
        with self.Wrapped(2) as item:
            yield item
"""
DATA = {"resourceunit": RESOURCE, "service": METHOD, "dynamic": DYNAMIC}


def scan(data=DATA, *, tainted=(), expect=6, shift=False):
    w = world(data, tainted=tainted, shift=shift)
    scan = carrier.Scanner(w)
    cs = scan.scan()
    assert len(cs) == expect, dict(scan.stats)
    for c in cs:
        assert c.row.level == "conditional" and routes.signed_target(c.row)
        assert c.use.enter.stmt_id < c.use.exit.stmt_id and c.use.exit.exc_var is None
        assert c.row.path[-2].operation == "context-source"
        assert bool(c.method) == ("conditional-method" in c.row.gaps)
    return w, cs


def query(w, c):
    addr = routes.identify(w, "context", c.row)[0]
    assert publication.parse(addr.query()) == addr
    return addr.query()


def require_method(c):
    a = c.use.call.span
    return ContractQuery(
        c.row.caller,
        ContractKind.METHOD_EVENT,
        f"{a.start_line}.{a.start_col}.{a.end_line}.{a.end_col}",
        (c.method,),
    )


def queries(w, cs):
    hypotheses = tuple(dict.fromkeys(require_method(c) for c in cs if c.method))
    return hypotheses + tuple(query(w, c) for c in cs)


def construction(cs):
    sites = set()
    supported = set()
    for c in cs:
        if c.method:
            op = next(e for e in c.row.path if e.operation == "constructor_call")
            sites.add(op.site)
            supported.update(((op.site, c.cls), (op.site, op.symbol)))
    return frozenset(sites), frozenset(supported)


def make(cs, **kw):
    sites, supported = construction(cs)
    ev = Evidence({}, {}, frozenset(), frozenset(), sites, frozenset(), supported, frozenset())
    return replace(ev, **kw)


def run(w, qs, ev, *, expect=0):
    plan = SimpleNamespace(queries=qs)
    engine = Search(w, ev)
    engine.index()
    for i, q in enumerate(pub.questions(plan)):
        engine.ask(q, i, branches=True)
    t = engine.table
    before = (tuple(t.pending), repr(t.links), repr(t.watch), repr(t.values))
    routes.release(engine, plan)
    assert before == (tuple(t.pending), repr(t.links), repr(t.watch), repr(t.values))
    events = t.events
    assert len(events) == expect, (qs, dict(t.count))
    for e in events.values():
        assert not e.exact and e.receiver.ident is None
        assert e.proof.anchor is None and e.proof.allocation is None
        assert e.operation.startswith("producer_with.") and e.proof.path[-1].operation == "bind"
        assert qs[e.proof.request].members[1] == "target=" + w.units[e.target].qualname
    return engine


def test_signed_and_portable():
    w, cs = scan()
    assert len([c for c in cs if c.method]) == 4
    qs = queries(w, cs)
    assert len(qs) == 8
    ev = make(cs)
    first = run(w, qs, ev, expect=6)
    shifted, claims = scan(shift=True)
    assert set(queries(shifted, claims)) == set(qs)
    second = run(shifted, qs, make(claims), expect=6)
    assert set(first.table.events) != set(second.table.events)
    exits = [c for c in cs if c.row.target.endswith(".__exit__") and c.row.caller.endswith(".use")]
    assert len(exits) == 1
    cleanup = exits[0].use.exit
    ret = next(st for st in exits[0].use.unit.stmts if isinstance(st, ir.IRReturnStmt))
    assert cleanup.stmt_id < ret.stmt_id and cleanup.span == ret.span


def test_input_question_is_required():
    w, cs = scan()
    qs = queries(w, cs)
    ev = make(cs)
    no_request = run(w, qs[2:], ev, expect=2)
    assert no_request.table.count["producer_context_reject_premise"] == 4
    run(w, qs[1:], ev, expect=4)
    run(w, (replace(qs[0], members=("service.Missing.acquire",)), *qs[1:]), ev, expect=4)
    run(w, qs, replace(ev, exact=frozenset()), expect=2)
    run(w, qs, replace(ev, closed=frozenset()), expect=2)
    run(
        w,
        qs,
        replace(ev, exact=ev.exact | {(next(iter(ev.closed)), "service.Unrelated")}),
        expect=2,
    )
    run(w, qs, replace(ev, polluted={"resourceunit"}))
    run(w, (), ev)


def test_boundaries():
    w, cs = scan()
    ev = make(cs)
    for c in cs:
        qs = queries(w, [c])
        use = c.use
        run(w, qs, ev, expect=1)
        for site in {use.call.stmt_id, use.enter.stmt_id, c.row.statement}:
            run(w, qs, replace(ev, closed=ev.closed | {site}))
        for raw in (use.call.func_var, use.enter.ctx_var):
            run(w, qs, replace(ev, known={var(use.unit.scope_id, raw)}))
            run(w, qs, replace(ev, blocked={var(use.unit.scope_id, raw)}))
        run(w, qs, replace(ev, exact=ev.exact | {(c.row.statement, c.row.target)}))
        run(w, (*qs, qs[-1]), ev)
        bad = replace(qs[-1], members=(*qs[-1].members[:2], "trace=" + "0" * 64))
        run(w, (*qs[:-1], bad), ev)
        bad = replace(qs[-1], members=(*qs[-1].members[:2], "trace=!!!"))
        run(w, (*qs[:-1], bad), ev)


def edit(src, before, after):
    assert before in src
    return src.replace(before, after, 1)


def test_manager_refusals():
    for pattern, replacement in [
        ("Lease(value)", "Lease()"),
        ("Lease(value)", "Lease(*value)"),
        ("def acquire(self,value)", "def acquire(self,value,missing)"),
        ("def acquire(self,value)", "async def acquire(self,value)"),
        ("return Lease(value)", "return other(value)"),
        ("return Lease(value)", "return Lease(value) if value else None"),
        ("return Lease(value)", "lease=Lease(value)\\n        return lease"),
    ]:
        scan(
            {
                "resourceunit": RESOURCE,
                "service": edit(METHOD, pattern, replacement.replace("\\n", "\n")),
            },
            expect=0,
        )
    for pattern, replacement in [
        ("bundle=self.bundle", "bundle=unknown"),
        ("bundle=self.bundle", "self.bundle=None\n        bundle=self.bundle"),
        ("provider=bundle.owner", "provider=bundle.owner\n        provider=object()"),
        ("provider=bundle.owner", "if choose:\n            provider=bundle.owner"),
        ("provider or self.owner", "provider and self.owner"),
        ("provider or self.owner", "provider or unknown"),
        ("return res", "if res:\n                return res"),
        ("provider.acquire(3)", "provider.acquire(**data)"),
    ]:
        scan({"resourceunit": RESOURCE, "service": edit(METHOD, pattern, replacement)}, expect=2)
    scan(DATA, tainted={"resourceunit"}, expect=0)


def test_loader_syntax():
    data = {
        "pkg.managers": RESOURCE,
        "dynamic": edit(DYNAMIC, "resourceunit.Resource", "pkg.managers:Resource"),
    }
    scan(data, expect=2)
    data["dynamic"] = edit(
        data["dynamic"], "from pkgutil import resolve_name", "from pydoc import locate"
    )
    scan(data, expect=0)


def test_protocol_refusals():
    for before, after in [
        ("__enter__(self)", "__enter__(self,x)"),
        ("__exit__(self,kind,value,tb)", "__exit__(self,kind,value,*,tb)"),
        ("def __enter__", "async def __enter__"),
        ("return self.value", "yield self.value"),
        ("def __exit__", "@staticmethod\n    def __exit__"),
        ("class Resource:", "class Resource:\n    def __new__(cls,*a): return None"),
    ]:
        scan({**DATA, "resourceunit": edit(RESOURCE, before, after)}, expect=0)
    scan({**DATA, "resourceunit": RESOURCE + "Resource.__exit__=unknown\n"}, expect=0)


def test_construction_refusals():
    for key, change in [
        ("'source'", "'__exit__'"),
        ("kind='live'", "__enter__=f"),
        ("namespace['description']", "namespace['__exit__']"),
        ("self.provider=provider", "self.provider=None"),
        ("namespace['description']='generated'", "touch(namespace)"),
        ("from pkgutil import resolve_name", "from unknown import resolve_name"),
        (
            "**options)\n        namespace",
            "**options)\n        options.update(other)\n        namespace",
        ),
        ("self.Wrapped(2)", "self.Wrapped()"),
        ("namespace['description']='generated'", "base.__enter__=unknown"),
        ("namespace['description']='generated'", "setattr(base, name, value)"),
    ]:
        scan({"resourceunit": RESOURCE, "dynamic": edit(DYNAMIC, key, change)}, expect=0)


def _solve(path, src, queries=()):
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
    assert s.settled_publication() and pub.current(s)
    return s


def _same_state(signed, baseline):
    assert signed._vals == baseline._vals and signed._frames.routes == baseline._frames.routes
    assert signed._call_evidence == baseline._call_evidence
    assert signed._calls_by_stmt == baseline._calls_by_stmt
    assert signed._intern.slot_count() == baseline._intern.slot_count()
    assert signed._intern.atom_count() == baseline._intern.atom_count()


def _tags(signed, proof, queries):
    for e in proof:
        assert (
            not e.exact
            and e.receiver.ident is None
            and e.proof.anchor is None
            and e.proof.allocation is None
        )
        q = queries[e.proof.request]
        target = signed._scopes[e.target].qualname
        assert q.members[1] == "target=" + target and q.scope == signed._scopes[e.host].qualname
        tags = {
            edge.provenance
            for site, edge in signed.call_edges_by_statement()
            if site == e.site and edge.callee_qualname == target
        }
        assert tags == {"HeuristicSeed"}, tags


def test_live_solver(tmp_path):
    w, cs = scan()
    qs = queries(w, cs)
    baseline = _solve(tmp_path / "original", DATA, qs[:2])
    signed = _solve(tmp_path / "signed", DATA, qs)
    proof = [p for p in pub.current(signed).proof if p.operation.startswith("producer_with.")]
    assert len(proof) == 6, dict(pub.current(signed).metrics)
    _same_state(signed, baseline)
    _tags(signed, proof, qs)
    changed = {**DATA, "resourceunit": RESOURCE.replace("return False", "return True ")}
    stale = _solve(tmp_path / "stale", changed, qs)
    assert not [e for e in pub.current(stale).proof if e.operation.startswith("producer_with.")]
    mod = next(
        u
        for u in signed._scopes.values()
        if u.kind is ir.ScopeKind.MODULE and u.qualname == "service"
    )
    ident = signed._intern._slot_map[ids.make_var_slot_desc(mod.scope_id, "Owner")]
    signed.add_base_fact(ident, Value(v_heur=Value.from_exact_atom(ids.TRUE_ATOM_ID).v_exact))
    assert not signed.settled_publication() and pub.current(signed) is None
    signed.solve_to_fixpoint()
    assert signed.settled_publication() and pub.current(signed) is None
