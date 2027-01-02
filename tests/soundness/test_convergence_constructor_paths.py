"""Initializer proposals are portable. Any actual proof must be local to a build."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.tcb_core.gates import witness_constructor_paths_v31 as api
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.options import (
    EntryPointDiscoveryMode,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

PACKET = """def restore(cls, args, kw):
    return cls(*args, **kw)
class Item:
    def __init__(self, x): self.x=x
    def __reduce__(self):
        return restore, (self.__class__,(self.x,),{})
class More(Item):
    def __init__(self,x): self.x=x
    def __reduce__(self):
        return super().__reduce__()
class Unobserved(Item):
    def __init__(self,x): self.x=x
"""

FACTORY = """class Thing:
    def __init__(self,n): self.n=n
class Owner:
    def make(self,Base,role="app"):
        return type(Base.__name__,(Base,),{role:self})
    @property
    def builder(self):
        return self.make(Thing)
    def build(self):
        return self.builder(1)
class Consumer:
    def __init__(self,app): self.app=app
    def request(self):
        return self.app.builder(2)
"""


@dataclass
class Result:
    engine: Search
    offers: tuple
    added: tuple
    raw: frozenset
    client: frozenset
    stats: Counter

    @property
    def catalog(self):
        return tuple(sorted({x.direction for x in self.offers}))

    def subset(self, **changes):
        return Search(self.engine.world, replace(self.engine.ev, **changes))


def _snapshot(engine):
    s, t = engine.world.ctx.s, engine.table
    return (
        s.settled_publication(),
        s._intern.atom_count(),
        s._intern.slot_count(),
        dict(s._vals),
        tuple(s._intern._ports),
        tuple(t.pending),
        tuple(
            frozenset(getattr(s._frames, k))
            for k in ("scopes", "active", "supported", "routes", "clean", "external")
        ),
        {k: tuple(v) for k, v in s._calls_by_stmt.items()},
        {
            k: (v.callee_closed, v.opaque_effect, bool(v.binding_errors))
            for k, v in s._call_evidence.items()
        },
        {k: dict(v) for k, v in t.values.items()},
        {k: dict(v) for k, v in t.links.items()},
        {k: tuple(v) for k, v in t.watch.items()},
        set(t.seen),
        t.stop,
    )


def _run(src, chosen=None):
    captured = []
    release = api.release

    def observe(engine):
        before = _snapshot(engine)
        offers = tuple(api.Catalog(engine.world).offers())
        current = dict(engine.table.events)
        assert before == _snapshot(engine)
        stats = release(engine, chosen)
        assert before == _snapshot(engine)
        assert all(engine.table.events[k] is v for k, v in current.items())
        extra = tuple(value for k, value in engine.table.events.items() if k not in current)
        assert all(
            not e.exact and e.receiver.ident is None and e.proof.anchor is None for e in extra
        )
        assert stats["added"] == len(extra)
        captured.append((engine, offers, extra, stats))

    plan = FixpointPlan(
        positive_events=True,
        independent_stages=True,
        conditional_events=True,
        demand_property_calls=True,
        decorated_seeds=True,
    )
    opts = PointerAnalysisOptions(
        fixpoint=plan,
        separate_decorator_returns=True,
        entry_point_discovery=EntryPointDiscoveryMode.MODULE_TOP_ONLY,
    )
    with TemporaryDirectory() as root:
        sources = {"entry": src} if isinstance(src, str) else src
        for key, text in sources.items():
            file = Path(root, key + ".py")
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
        with patch.object(api, "release", observe):
            out = DemandDrivenOrchestrator().run_project(
                root,
                enable_local_refine=False,
                enable_smt=False,
                enable_backfill=False,
                max_refinement_queries=0,
                pointer_opts=opts,
            )

        def edges(rows):
            return frozenset(
                (r.caller_scope, r.callee_qualname.replace(":", "."), r.provenance) for r in rows
            )

        raw = edges(out.pt_solver.call_edges())
        client = edges(CallGraphClient().extract_call_graph(out, current=True))
        ((e, o, h, s),) = captured
        return Result(e, o, h, raw, client, s)


def test_reduction_forwarding_emits_only_new_open_initializer_uses():
    previous = _run(PACKET, ())
    added = _run(PACKET)
    wanted = {
        ("entry.restore", "entry." + c + ".__init__", "HeuristicSeed") for c in ("Item", "More")
    }
    assert added.raw == previous.raw | wanted
    assert added.client == previous.client | wanted
    assert added.raw - previous.raw == added.client - previous.client == wanted
    assert len(added.added) == 2
    assert {d.channel for d in added.catalog} == {"packet", "delegated"}
    assert all(d.shape == "known_pack" for d in added.catalog)
    delegated = next(e for e in added.added if e.receiver.cls == "entry.More")
    steps = [s.operation for s in delegated.proof.path]
    assert "super_reduce" in steps and steps[-2:] == ["initializer_method", "constructor_call"]
    assert all(not d.target.startswith("entry.Unobserved.") for d in added.catalog)


def test_direction_transfers_across_roots_and_id_changes_with_fresh_verification():
    first = _run({"zoo": PACKET}, ())
    d = next(d for d in first.catalog if d.channel == "delegated")
    assert d == api.Direction.parse(json.loads(json.dumps(d.record())))
    assert set(d.record()) == {"scope", "span", "members"}
    assert "member=__init__" in d.members and "binding=method" in d.members
    other = {"abbey": "class Noise:\n    pass\nnoise=Noise()\n", "zoo": PACKET}
    second = _run(other, (d, d))
    assert d in second.catalog and second.stats["matched"] == 1
    (published,) = second.added
    prior = next(o.event for o in first.offers if o.direction == d)
    assert published.host != prior.host and published.site != prior.site
    assert published.target != prior.target
    assert second.engine.world.units[published.target].qualname == d.target
    assert published.proof.path[-1].site == published.site
    for before, after in (("self.x=x", "self.y=x"), ("self.__class__", "self.__other__")):
        changed = _run({"zoo": PACKET.replace(before, after)}, (d,))
        assert d not in changed.catalog and not changed.added


def test_untrusted_selection_never_supplies_a_site_or_target():
    run = _run(PACKET, ())
    d = run.catalog[0]
    assert run.catalog == api.catalog(run.engine.world)
    for bad in (
        dict(d.record(), site=0),
        dict(d.record(), scope="src." + d.scope),
        dict(d.record(), span=[True, 0, 1, 3]),
        dict(d.record(), span=[1, 4, 1, 3]),
        dict(d.record(), members=list(reversed(d.members))),
    ):
        with pytest.raises(ValueError):
            api.Direction.parse(bad)
    for bad in (
        replace(d, scope="entry.unknown"),
        replace(d, span=(2, 8, 2, 10)),
        replace(d, target="entry.Void.__init__"),
        replace(d, runtime_class="entry.Void"),
        replace(d, channel="receiver"),
        replace(d, shape="direct"),
        replace(d, fingerprint="0" * 64),
    ):
        e = run.subset()
        assert api.release(e, (bad,))["added"] == 0 and not e.table.events
    e = run.subset()
    assert api.release(e, (d, d.record()))["malformed"] == 1 and not e.table.events
    assert api.release(e, (d,))["added"] == 1
    prior = next(iter(e.table.events.values()))
    assert not api.release(e, (d,))["added"]
    assert next(iter(e.table.events.values())) is prior


def test_current_authority_and_budget_can_only_withhold_a_proposal():
    run = _run(PACKET, ())
    offer = run.offers[0]
    d, e = offer.direction, offer.event
    engine = run.engine
    w = engine.world
    u, st = w.layout[e.site]
    loc = var(u.scope_id, st.func_var)
    for changes in (
        {"closed": frozenset({e.site})},
        {"blocked": frozenset({loc})},
        {"known": frozenset({loc})},
        {"polluted": frozenset({u.module_qualname})},
        {"exact": frozenset({(e.site, d.target)})},
        {"exact": frozenset({(e.site, "entry.Unobserved")})},
    ):
        x = run.subset(**changes)
        assert not api.release(x, (d,))["added"] and not x.table.events
    active = run.subset()
    active.table.stop = True
    assert not api.release(active, (d,))["added"]
    with patch.object(w.ctx.s, "_budget_exhausted", True):
        assert not api.release(run.subset(), (d,))["added"]
    with patch.dict(w.ctx.by_stmt, {e.site: (u, None)}):
        assert not api.release(run.subset(), (d,))["added"]
    with patch.dict(w.ctx.s._scopes, {e.host: replace(u, file_path="nowhere.py")}):
        assert not api.release(run.subset(), (d,))["added"]
    target = w.units[e.target]
    with patch.dict(w.ctx.s._scopes, {e.target: replace(target, file_path="nowhere.py")}):
        assert not api.release(run.subset(), (d,))["added"]
    changing = run.subset()
    with patch.object(type(w.ctx.s), "settled_publication", side_effect=object):
        assert not api.release(changing, (d,))["added"]
        assert not changing.table.events
    assert api.release(run.subset(), (d,))["added"] == 1


def _pairs(run):
    return {(d.scope, d.runtime_class, d.target, d.channel) for d in run.catalog}


def test_helper_class_inputs_are_bound_by_name_and_ordinary_parameter_position():
    run = _run("""class A:
    def __init__(self, t): self.t=t
class B(A): pass
class C:
    def __init__(self,*,x): self.x=x
def relay(ctor,payload):
    return ctor(payload)
def make(ctor,payload):
    return ctor(payload)
def fire(value):
    relay(A,value)
    relay(payload=value,ctor=B)
    relay(payload=value,ctor=C)
    make(B)
    make(B,value,3)
    make(A,value,ctor=B)
    make(True,value)
    if False: make(B,value)
""")
    assert _pairs(run) == {
        ("entry.relay", "entry.A", "entry.A.__init__", "helper"),
        ("entry.relay", "entry.B", "entry.A.__init__", "helper"),
    }
    assert run.stats["binding_rejected"] >= 1
    assert sum(e.operation == "constructor_helper" for e in run.added) <= 1


def test_lexical_alias_capture_constant_installed_default_partial_and_type():
    run = _run("""from functools import partial as bind
class Item:
    def __init__(self,x=1): self.x=x
    def clone(self,**kw): return self.__class__(**kw)
    def copy(self,*args): return type(self)(*args)
    @classmethod
    def build(cls,n): return cls(n)
class List:
    ItemType=Item
    def __init__(self): self.target=Item
    def make(self): return self.ItemType(1)
    def new(self): return self.target(2)
def select(): return Item
def create(): return select()(3)
def local():
    ctor=Item
    return ctor(1)
def default(ctor=Item): return ctor(x=5)
def queued():
    ctor=bind(Item,x=1)
    return ctor(x=2)
def outer():
    ctor,_=Item,None
    def nested(): return ctor(4)
    return nested()
""")
    assert {(d.scope, d.channel) for d in run.catalog if d.target == "entry.Item.__init__"} == {
        ("entry.Item.clone", "class_of_self"),
        ("entry.Item.copy", "class_of_self"),
        ("entry.Item.build", "classmethod"),
        ("entry.List.make", "constant"),
        ("entry.List.new", "installed"),
        ("entry.create", "factory_return"),
        ("entry.local", "local"),
        ("entry.default", "default"),
        ("entry.queued", "partial"),
        ("entry.outer.<locals>.nested", "nested_capture"),
    }


def test_c3_checks_initializer_owner_and_rejects_unsupported_class_forms():
    run = _run("""class Root:
    def __init__(self,n): self.n=n
class Left(Root): pass
class Right(Root):
    def __init__(self,n): self.val=n
class Both(Left,Right): pass
class Keyword(Root,metaclass=type): pass
class Opaque(Left,Right):
    def __new__(cls,*args): return object()
class Async:
    async def __init__(self,n): pass
class Replaced:
    @staticmethod
    def __init__(n): pass
@hidden
class No:
    def __init__(self,n): pass
def fire():
    a=Both
    b=Keyword
    c=Opaque
    d=Async
    e=Replaced
    f=No
    return a(0),b(0),c(0),d(0),e(0),f(0)
""")
    assert _pairs(run) == {("entry.fire", "entry.Both", "entry.Right.__init__", "local")}


def test_shape_checks_known_positionals_leftover_keywords_and_mapping_updates():
    run = _run("""from functools import partial
class Item:
    def __init__(self,x,/,*,key): pass
def ok(n): return Item(*(n,),**{'key':n})
def duplicate(n): return Item(*(n,),key=n,**{'key':n})
def missing(n): return Item(*(n,),**{})
def wrong(n): return Item(**{'x':n,'key':n})
def extra(n): return Item(*(n,n),**{'key':n})
def invalid_star(): return Item(*1,key=1)
def invalid_kw(): return Item(1,**1)
def impossible(key,**kwargs): return Item(1,**kwargs)
def possible(**kwargs): return Item(1,**kwargs)
def updated(**kwargs):
    kwargs.update(wrong=1)
    return Item(1,**kwargs)
def alias():
    def f(): return Item(*(),key=1)
    return f()
def overbound(): return partial(Item,1,key=2)(3)
def override(): return partial(Item,1,key=2)(key=3)
""")
    assert {(d.scope, d.shape) for d in run.catalog} == {
        ("entry.ok", "known_pack"),
        ("entry.possible", "conditional_keywords"),
        ("entry.override", "known_pack"),
    }


def test_reduction_protocol_requires_matching_payload_and_unmodified_helper():
    run = _run("""def restore(cls,args,kw):
    return cls(*args,**kw)
def shadow(cls,args,kw):
    cls=unknown()
    return cls(*args,**kw)
class Item:
    def __init__(self,x): self.x=x
class Wrong(Item):
    def __reduce__(self): return restore,(self.__class__,())
class Missing(Item):
    def __reduce__(self): return restore,(self.__class__,(),{})
class Duplicate(Item):
    def __reduce__(self): return restore,(self.__class__,(1,),{'x':2})
class Other(Item):
    def __reduce__(self): return restore,(other.__class__,(1,),{})
class Fake(Item):
    def restore(self): return restore,(self.__class__,(self.x,),{})
class Shadowed(Item):
    def __reduce__(self): return shadow,(self.__class__,(self.x,),{})
class PrefersEx(Item):
    def __reduce__(self): return restore,(self.__class__,(self.x,),{})
    def __reduce_ex__(self,protocol): return self
class NeedsFlag(Item):
    def __reduce__(self,flag): return restore,(self.__class__,(self.x,),{})
""")
    assert not run.catalog and not run.added


def test_class_factory_needs_a_reachable_maker_property_and_matching_role():
    run = _run(FACTORY)
    assert _pairs(run) == {
        ("entry.Owner.build", "entry.Thing", "entry.Thing.__init__", "subclass_factory"),
        ("entry.Consumer.request", "entry.Thing", "entry.Thing.__init__", "field_factory"),
    }
    field = next(o for o in run.offers if o.direction.channel == "field_factory")
    steps = [s.operation for s in field.event.proof.path]
    assert "single_base_type" in steps and "conditional_field_role" in steps
    assert len(run.added) == 2
    for negative in (
        FACTORY.replace("type(Base.", "other(Base."),
        FACTORY.replace("return type(", "type=fake\n        return type("),
        FACTORY.replace("(Base,),", "(Base,object),"),
        FACTORY.replace("{role:self}", "{'__new__':evil}"),
        FACTORY.replace("@property", "@arbitrary"),
        FACTORY.replace("self.make(Thing)", "self.make()"),
    ):
        blocked = _run(negative)
        assert not blocked.catalog
    for mismatch in (
        FACTORY.replace("self.app=app", "self.app=None"),
        FACTORY.replace("self.app=app", "self.unrelated=app"),
        FACTORY.replace("self.make(Thing)", 'self.make(Thing,"other")'),
    ):
        assert {d.scope for d in _run(mismatch).catalog} == {"entry.Owner.build"}


def test_explicit_import_reexport_and_signed_class_declaration_are_both_required():
    source = {
        "pkg/__init__": "from .item import Item as Thing\n",
        "pkg/item": "class Item:\n    def __init__(self,x): self.x=x\n",
        "entry": """import pkg as q
from pkg import Thing as Alias
def a(*args): return q.Thing(*args)
def b(**kw): return Alias(**kw)
def c():
    make=Alias
    return make(1)
""",
    }
    run = _run(source, ())
    assert {(d.scope, d.target) for d in run.catalog} == {
        ("entry.a", "pkg.item.Item.__init__"),
        ("entry.b", "pkg.item.Item.__init__"),
        ("entry.c", "pkg.item.Item.__init__"),
    }
    assert all("reexport" in {s.operation for s in x.event.proof.path} for x in run.offers)
    broken = {**source, "pkg/__init__": source["pkg/__init__"] + "Thing=other\n"}
    changed = _run(broken, run.catalog)
    assert not changed.catalog and not changed.added


def test_dead_branches_and_unrelated_rebindings_are_not_producers():
    run = _run("""class A:
    def __init__(self): pass
class B:
    def __init__(self): pass
def uncertain(flag):
    ctor=A
    if flag: ctor=B
    return ctor()
def shadow(A):
    ctor=A
    return ctor()
def too_late():
    result=ctor()
    ctor=A
    return result
def bare(obj): return obj.A()
def wrong():
    ctor=A
    if False: return ctor()
def unknown(ctor): return ctor()
def missing():
    ctor=A
    return partial(ctor)()
def mimic(A,*args,**kw):
    return 0
def fake():
    x=mimic(B)
    return x()
class Empty:
    @staticmethod
    def call(self): return self.__class__()
""")
    assert not run.catalog and not run.added


def test_returned_class_is_bound_to_this_factory_call_only():
    run = _run("""class A:
    def __init__(self,x): pass
class B(A):
    def __init__(self,x): pass
def select(cls=A):
    return cls
def forward(cls):
    saved=cls
    return saved
def one(): return select(A)(1)
def two(): return select(cls=B)(2)
def three(): return select()(3)
def four(): return forward(A)(4)
def five(): return forward(B)(5)
def unknown(value):return select(value)(6)
""")
    assert {(d.scope, d.runtime_class) for d in run.catalog} == {
        ("entry.one", "entry.A"),
        ("entry.two", "entry.B"),
        ("entry.three", "entry.A"),
        ("entry.four", "entry.A"),
        ("entry.five", "entry.B"),
    }


def test_direct_class_mutation_and_conflicting_provider_evidence():
    run = _run("""class A:
    def __init__(self,x): pass
A.__init__=other
class B:
    def __new__(cls,*args): return {}
class C(B):
    def __init__(self,x): pass
class D:
    def __init__(self,x): pass
Alias=D
setattr(Alias,'__new__',evil)
class E:
    def __init__(self,x): pass
def change():
    global E
    E=other
def one():
    a=A
    c=C
    d=D
    e=E
    return a(1),c(1),d(1),e(1)
""")
    assert not run.catalog
    conflict = (
        FACTORY.replace("self.app=app", "self.app=Thing(1)")
        + """
def plain():
    obj=Thing(1)
    obj.make(Thing)
    return obj.builder(2)
"""
    )
    assert {d.scope for d in _run(conflict).catalog} == {"entry.Owner.build"}


def test_lookup_and_instance_bridge_require_a_live_chain_of_signed_imports():
    source = {
        "tools": "from external import load\n",
        "entry": """from tools import load as resolve
def instance(name,*args,**kwargs):
    return resolve(name)(*args,**kwargs)
class Thing:
    def __init__(self,n): self.n=n
class App:
    events_cls='entry.Service'
    @property
    def events(self): return instance(self.events_cls,app=self)
    def make(self,Base,role='app'):
        Base=resolve(Base)
        attrs=dict({role:self},__module__=Base.__module__)
        return type(Base.__name__,(Base,),attrs)
class Service:
    def __init__(self,app): self.app=app
    @property
    def factory(self): return self.app.make('entry.Thing')
class Consumer:
    def __init__(self,app): self.app=app
    def run(self): return self.app.events.factory(2)
""",
    }
    run = _run(source)
    assert _pairs(run) == {
        ("entry.Consumer.run", "entry.Thing", "entry.Thing.__init__", "instance_factory")
    }
    via = {step.operation for step in run.offers[0].event.proof.path}
    assert {"conditional_class_lookup", "back_reference", "forwarding_factory", "reexport"} <= via
    for changed in (
        {**source, "tools": "def load(arg): return other\n"},
        {**source, "tools": source["tools"] + "load=other\n"},
        {**source, "entry": source["entry"].replace("app=self", "owner=self")},
        {**source, "entry": source["entry"].replace("entry.Thing", "unknown.Thing")},
    ):
        assert not _run(changed, run.catalog).catalog


def test_instance_assignment_shadows_the_class_constant_only_on_the_instance():
    run = _run("""class A:
    def __init__(self,x): pass
class B:
    def __init__(self,x): pass
class Holder:
    Factory=A
    def __init__(self): self.Factory=B
    def instance(self): return self.Factory(1)
    @classmethod
    def group(cls): return cls.Factory(1)
""")
    assert _pairs(run) == {
        ("entry.Holder.instance", "entry.B", "entry.B.__init__", "installed"),
        ("entry.Holder.group", "entry.A", "entry.A.__init__", "constant"),
    }


def test_cached_property_lookalike_and_overridden_factory_are_not_providers():
    hostile = "def fake_cached_property(value): return other\n" + FACTORY.replace(
        "@property", "@fake_cached_property"
    )
    assert not _run(hostile).catalog
    assert not _run(FACTORY + "Owner.builder=other\n").catalog


def test_source_prefix_independence_and_current_nested_operand_check():
    first = _run({"src/pkgcase": FACTORY}, ())
    assert len(first.catalog) == 2
    second = _run({"pkgcase": FACTORY}, first.catalog)
    assert first.catalog == second.catalog
    assert len(second.added) == 2
    current = next(o for o in second.offers if o.direction.channel == "field_factory")
    w = second.engine.world
    u, call = w.layout[current.event.site]
    attr = w.single(u, call.func_var)
    owner = w.single(u, attr.base_var)
    assert owner.attr_name == "app"
    with patch.dict(w.ctx.by_stmt, {owner.stmt_id: (u, None)}):
        assert not api.release(second.subset(), (current.direction,))["added"]
