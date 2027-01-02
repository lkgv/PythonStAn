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
    field_callback as carrier,
    field_publication as publication,
)
from pythonstan.tcb_core.gates.witness_evidence_v31 import Evidence
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.gates.witness_world_v31 import World
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


def world(src, *, tainted=(), shift=False):
    builder = IRAndCFGBuilder(typed_context_protocol=True)
    units = {}
    trees = []
    hashes = {}
    data = {"tests.unrelated": "def other():return 0\n"} if shift else {}
    data.update(src)
    for m, text in data.items():
        p = f"<{m}>"
        tree = ast.parse(text, p)
        tac = TACLoweringPass(p).lower_module(tree)
        scopes, _ = builder.build_module(p, m, text, tac)
        units.update((u.scope_id, u) for u in scopes)
        hashes[m] = sha256(text.encode()).hexdigest()
        trees.append((m, tree, False))
    return World(Lens.from_trees(trees, hashes), units, frozenset(tainted))


CORE = """class Holder:
    def __init__(self, callback):
        self.fn = callback
    def invoke(self, arg):
        return self.fn(arg)
"""
PRODUCER = """from core import Holder as Cache
class Processor:
    def change(self, x):
        return x + 1
    def setup(self):
        return Cache(self.change)
"""
PAIR = {"core": CORE, "service": PRODUCER}
DESCRIPTOR = """class Descriptor:
    def __init__(self, read=None, write=None):
        if read is not None and not isinstance(read, classmethod):
            read=classmethod(read)
        if write is not None and not isinstance(write, classmethod):
            write=classmethod(write)
        self.read=read
        self.write=write
    def __get__(self, item, cls=None):
        return self.read.__get__(item, cls)()
    def __set__(self, item, value):
        self.write.__get__(item)(value)
    def setter(self, handler):
        return self.__class__(self.read, handler)
"""
SETTER = """class Unit:
    @Descriptor
    def code(cls):
        return 42
    @code.setter
    def code(cls, value):
        return value
"""
WRAPPED = """class Worker:
    @classmethod
    def read(cls):
        return 42
    @classmethod
    def write(cls,value):
        return value
    action=Descriptor(read,write)
"""
DYNAMIC = """def marker(name, base, data):
    def create(cls, callback):
        obj=base.__new__(cls, data)
        obj.callback=callback
        return obj
    def fetch(self, owner, cls=None):
        return self.callback(owner) if owner is not None else self
    return type(name,(base,),{"__new__":create,"__get__":fetch})
class Example:
    @marker("attribute",str,"")
    def label(self):
        return self
"""
NESTED = """class Client:
    def __init__(self, **options):
        self.on_data=options.get('on_data')
    def run(self):
        return self.on_data()
class Observer:
    def __init__(self):
        self.state=0
    def process(self):
        return self.state
class Pool:
    def __init__(self):
        self.watcher=Observer()
    def acquire(self):
        return Client(on_data=self.watcher.process)
"""


def query(w, claim):
    addr = routes.identify(w, "carrier", claim.row)[0]
    assert publication.parse(addr.query()) == addr
    return addr.query()


def deliver(w, requests, *, known=(), closed=(), exact=(), polluted=(), expect=0):
    ev = Evidence(
        {},
        {},
        frozenset(known),
        frozenset(),
        frozenset(closed),
        frozenset(),
        frozenset(exact),
        frozenset(polluted),
    )
    search = Search(w, ev)
    routes.release(search, SimpleNamespace(queries=tuple(requests)))
    assert len(search.table.events) == expect, (expect, dict(search.table.count))
    assert not search.table.pending and not search.table.values and not search.table.links
    assert search.table.count["producer_attempts"] == len(requests)
    for item in search.table.events.values():
        assert not item.exact and item.receiver.ident is None
        assert item.proof.anchor is None and item.proof.allocation is None
        assert requests[item.proof.request].members[1] == "target=" + w.units[item.target].qualname
        assert item.operation.startswith("producer_carrier.")
        assert item.proof.path[-1].operation == "bind"
    return search


def trial(src, roles=(), tainted=()):
    if isinstance(src, str):
        src = {"sources": src}
    w = world(src, tainted=tainted)
    scan = carrier.Scanner(w)
    found = scan.scan()
    assert sorted(x.row.family.split(".")[-1] for x in found) == sorted(roles), (
        src,
        found,
        dict(scan.stats),
    )
    if roles:
        assert scan.stats["native_success"] > 0
        for x in found:
            assert x.row.level == "conditional" and routes.signed_target(x.row)
            assert len(x.row.path) <= 64
            assert x.row.path[-2].operation == "source-sha256"
            assert "storage-current" in x.row.gaps or x.row.family == "carrier.new"
        requests = [query(w, x) for x in found]
        native = deliver(w, requests, expect=len(found))
        shifted = deliver(world(src, shift=True), requests, expect=len(found))
        assert all(
            event.proof.request == idx for idx, event in enumerate(native.table.events.values())
        )
        assert set(shifted.table.events) != set(native.table.events)
        deliver(w, [requests[0], requests[0]])
    return w, found


def mutate(code, needle, replacement):
    assert needle in code
    return code.replace(needle, replacement, 1)


def test_bound_transfer():
    _w, claims = trial(PAIR, ["bound"])
    assert (
        claims[0].row.caller == "core.Holder.invoke"
        and claims[0].row.target == "service.Processor.change"
    )
    trial(PAIR, tainted=("core",))
    trial(PAIR, tainted=("service",))
    for old, new in (
        ("= callback", "= lambda value:value"),
        ("self.fn = callback", "callback=0\n        self.fn = callback"),
        ("self.fn = callback", "if callback:\n            self.fn = callback"),
        ("self.fn = callback", "return\n        self.fn = callback"),
        ("self.fn = callback", "self.fn = callback\n        self.fn = False"),
        ("return self.fn(arg)", "self.fn = other\n        return self.fn(arg)"),
        ("self.fn(arg)", "self.fn()"),
        ("self.fn(arg)", "self.fn(arg, x=arg)"),
        ("self.fn(arg)", "self.fn(x=arg, extra=arg)"),
        ("self.fn(arg)", "other.fn(arg)"),
        ("self.fn(arg)", "self.other(arg)"),
        ("def __init__", "fn=property(str)\n    def __init__"),
    ):
        trial(dict(PAIR, core=mutate(CORE, old, new)))
    for old, new in (
        ("self.change", "self.other"),
        ("Cache(self.change)", "Cache(other=self.change)"),
        ("Cache(self.change)", "Cache(self.change, self.change)"),
        ("self.change", "other.change"),
        ("def change", "@staticmethod\n    def change"),
        ("def change", "async def change"),
        ("return Cache", "self.change=other\n        return Cache"),
        ("return Cache", "self=other\n        return Cache"),
        ("return Cache", "Cache=other\n        return Cache"),
        ("class Processor", "Cache=other\nclass Processor"),
        ("def setup", "change=other\n    def setup"),
    ):
        trial(dict(PAIR, service=mutate(PRODUCER, old, new)))
    obj = CORE.replace("class Holder:", "class Holder:\n    fn=None").replace(
        "self.fn = callback", "object.__setattr__(self,'fn',callback)"
    )
    trial(dict(PAIR, core=obj), ["bound"])
    trial(dict(PAIR, core="object=other\n" + obj))
    trial(dict(PAIR, core=obj.replace("'fn'", "'other'")))


def test_delivery_controls():
    w, claims = trial(PAIR, ["bound"])
    (one,) = claims
    q = query(w, one)
    u, op = w.layout[one.row.statement]
    deliver(w, [q], closed={op.stmt_id})
    deliver(w, [q], exact={(op.stmt_id, one.row.target)})
    deliver(w, [q], known={var(u.scope_id, op.func_var)})
    for module in PAIR:
        deliver(w, [q], polluted={module})
    for action, site, _ in one.row.path:
        if action in {"bound-member", "callback-read"}:
            owner, read = w.layout[site]
            for raw in (read.base_var, read.target):
                deliver(w, [q], known={var(owner.scope_id, raw)})
    for i, value in ((1, "target=service.Processor.setup"), (2, "trace=" + "b" * 64)):
        fields = list(q.members)
        fields[i] = value
        deliver(w, [replace(q, members=tuple(fields))])
    deliver(w, [replace(q, scope="service.Processor.setup")])
    # Same source locations, unchanged shape and method names. Content nonce must still expire.
    changed = dict(PAIR, service=PRODUCER.replace(" + 1", " + 2"))
    w2, c2 = trial(changed, ["bound"])
    assert query(w2, c2[0]) != q
    deliver(w2, [q])
    r = deliver(w, [q], expect=1)
    routes.release(r, SimpleNamespace(queries=(q,)))
    assert len(r.table.events) == 1 and r.table.count["producer_covered"] == 1


def test_open_forwarding_and_nested():
    openuse = CORE.replace("self, arg", "self, *args, **kwargs").replace(
        "self.fn(arg)", "self.fn(*args, **kwargs)"
    )
    _, claims = trial(dict(PAIR, core=openuse), ["bound"])
    assert {"existential-arguments", "open-positional", "open-keywords"} <= set(claims[0].row.gaps)
    trial(
        dict(PAIR, core=openuse.replace("return self.fn", "kwargs.clear()\n        return self.fn"))
    )
    trial(dict(PAIR, core=openuse.replace("self.fn(*args", "self.fn(1,*args")))
    trial(dict(PAIR, core=openuse.replace("self, *args", "self, value, *args")))
    trial(NESTED, ["bound"])
    trial(NESTED.replace("options.get('on_data')", "options['on_data']"), ["bound"])
    for old, new in (
        ("on_data=self.watcher", "other=self.watcher"),
        ("get('on_data')", "get('other')"),
        ("self.on_data=options", "options.clear()\n        self.on_data=options"),
        ("self.on_data=options", "other=options\n        self.on_data=options"),
        ("self.on_data=options", "options['on_data']=None\n        self.on_data=options"),
        ("self.watcher=Observer()", "self.watcher=Observer(1)"),
        ("self.watcher=Observer()", "self.watcher=Other()"),
        ("self.watcher=Observer()", "self.watcher=Observer()\n        self.watcher=None"),
        ("self.watcher.process", "self.another.process"),
    ):
        trial(mutate(NESTED, old, new))


def test_descriptor_roles():
    w, claims = trial(DESCRIPTOR + SETTER, ["descriptor", "setter"])
    assert (
        len({x.row.target for x in claims}) == 1 and len({x.target.scope_id for x in claims}) == 2
    )
    for c in claims:
        call = w.layout[c.row.statement][1]
        assert ("__set__" in c.row.caller) == (c.row.family == "carrier.setter")
        assert len(c.target.param_sig.pos_or_kw_params) == 1 + len(call.pos_args)
    trial(DESCRIPTOR + WRAPPED, ["descriptor", "descriptor"])
    trial(DESCRIPTOR + WRAPPED.replace("read,write)", "read,write)\n    action=0"))
    trial(DESCRIPTOR + SETTER.replace("code.setter", "other.setter"))
    trial(
        DESCRIPTOR + SETTER.replace("def code(cls, value)", "def code(cls, value, more)"),
        ["descriptor"],
    )
    trial(DESCRIPTOR.replace("self.read, handler", "handler, self.read") + SETTER)
    trial(DESCRIPTOR.replace("self.read, handler", "self.write, handler") + SETTER, ["setter"])
    trial(DESCRIPTOR.replace("not isinstance", "isinstance") + SETTER)
    trial(DESCRIPTOR.replace("self.__class__", "other") + SETTER)
    trial("classmethod = custom\n" + DESCRIPTOR + WRAPPED)
    trial(DESCRIPTOR + SETTER + "    code=0\n")


def test_factory_application():
    w, claims = trial(DYNAMIC, ["dynamic", "new"])
    issued = next(x for x in claims if x.row.family == "carrier.new")
    assert w.layout[issued.row.statement][1].target == "label"
    assert issued.row.path[-1].symbol.endswith(".create")
    for old, new in (
        ("base.__new__", "other.__new__"),
        ("base.__new__(cls, data)", "base.__new__(other, data)"),
        ("obj.callback=callback", "other.callback=callback"),
        ("obj.callback=callback", "obj.callback=other"),
        ("return obj", "return other"),
        ("self.callback(owner)", "self.callback()"),
        ("def label(self)", "def label(self,arg)"),
        ("type(name,(base,)", "type(name,(base,base)"),
        ('"__get__":fetch', '"__get__":create'),
        ('"__new__":create', '"__new__":fetch'),
        ('str,""', 'other,""'),
        ("class Example:", "str=unknown\nclass Example:"),
        ("def marker", "type=other\ndef marker"),
        ("def label", "@other\n    def label"),
    ):
        trial(mutate(DYNAMIC, old, new))


def test_custom_holders():
    for definition in (
        "def __new__(cls, callback):return other",
        "def __setattr__(self,name,value):pass",
        "def __getattribute__(self,name):return other",
    ):
        trial(dict(PAIR, core=CORE.replace("class Holder:", "class Holder:\n    " + definition)))
    for marker in ("classmethod", "staticmethod"):
        trial(dict(PAIR, core=CORE.replace("def invoke", "@" + marker + "\n    def invoke")))
    trial(dict(PAIR, core=CORE.replace("class Holder:", "class Holder(metaclass=Meta):")))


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


def _carriers(s):
    return [e for e in pub.current(s).proof if e.operation.startswith("producer_carrier.")]


def test_real_publication(tmp_path):
    src = {
        **PAIR,
        "accessor": DESCRIPTOR + SETTER,
        "special": DYNAMIC,
        "intermediate": NESTED,
        "declaration": DESCRIPTOR + WRAPPED,
    }
    w = world(src)
    claims = carrier.Scanner(w).scan()
    queries = tuple(query(w, c) for c in claims)

    baseline = _solve(tmp_path / "baseline", src)
    assert not _carriers(baseline)
    signed = _solve(tmp_path / "asked", src, queries)
    proof = _carriers(signed)

    assert len(queries) == 8 and len(proof) == 7
    assert dict(pub.current(signed).metrics)["producer_carrier_covered"] == 1
    _same_state(signed, baseline)
    _tags(signed, proof, queries)
    _expiry(tmp_path, src, queries, signed)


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


def _expiry(tmp_path, src, queries, signed):
    changed = {m: "version=1\n" + body for m, body in src.items()}
    stale = _solve(tmp_path / "changed", changed, queries)
    assert not _carriers(stale)
    owner = next(
        u
        for u in signed._scopes.values()
        if u.kind is ir.ScopeKind.MODULE and u.qualname == "service"
    )
    ident = signed._intern._slot_map[ids.make_var_slot_desc(owner.scope_id, "Processor")]
    signed.add_base_fact(ident, Value(v_heur=Value.from_exact_atom(ids.TRUE_ATOM_ID).v_exact))
    assert not signed.settled_publication() and pub.current(signed) is None
    signed.solve_to_fixpoint()
    assert signed.settled_publication() and pub.current(signed) is None
