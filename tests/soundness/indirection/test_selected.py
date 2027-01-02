"""Synthetic source worlds, no execution of the text being analyzed."""

from tests.soundness.indirection.test_components_v31 import make_world

from pythonstan.tcb_core.gates import witness_routes_v31 as paths
from pythonstan.tcb_core.gates.indirection_v31.selected import Scanner

CASE = """from kombu.utils.imports import symbol_by_name as import_name
def construct(slot,*args,**opts):
    return import_name(slot)(*args,**opts)
class Root:
    def __init__(self,capacity,*,notify):pass
class Child(Root):pass
class Bad:
    def __init__(self,capacity,other):pass
TABLE={'ok':'demokit:Child','wrong':'demokit.Bad'}
def resolve(option):
    return import_name(option,TABLE)
class Step:
    def __init__(self,master,**opts):pass
    def mount(self,master):self.create(master)
    def instantiate(self,symbol,*args,**kw):
        return construct(symbol,*args,**kw)
class Component(Step):
    def create(self,out):
        return self.instantiate(out.slot,3,notify=out)
class Base:
    def __init__(self):
        self.names=set(self.default)
    def apply(self,master,**opts):
        items=[]
        for name in self.names:
            kind=import_name(name)
            instance=kind(master,**opts)
            items.append(instance)
        for instance in items:
            instance.mount(master)
class Preferences:
    def __init__(self):pass
    def pick(self,key,*inputs):
        return inputs[0]
class Owner:
    class Group(Base):
        default={'demokit:Component'}
    def __init__(self,app=None,**options):
        self.app=Preferences()
        self.setup(**options)
        self.start(**self.forward(**options))
    def setup(self,provider=None):
        select=self.app.pick
        self.slot=select('kit_provider',provider)
    def forward(self,**keys):
        return keys
    def start(self,**keys):
        self.slot=resolve(self.slot)
        self.group=self.Group()
        self.group.apply(self,**keys)
"""


def scan(text=CASE, prefix=False):
    w = make_world(text, prefix=prefix)
    s = Scanner(w)
    rows = s.scan()
    return w, s, rows


def test_positive():
    w, s, rows = scan()
    assert len(rows) == 1, s.stats
    r = rows[0]
    assert (r.caller, r.target) == ("demokit.construct", "demokit.Root.__init__")
    assert paths.reason(w, r) is None and paths.signed_target(r)
    assert "existential-arguments" in r.gaps
    assert "external-packet" not in r.gaps
    assert any(
        step.operation == "keyword-witness" and step.symbol == "{provider}" for step in s.full[r]
    )
    w2, _, r2 = scan(prefix=True)
    assert paths.identify(w, "selected", r)[0] == paths.identify(w2, "selected", r2[0])[0]


def test_controls():
    for before, after in (
        ("return keys", "return {}"),
        ("return construct(symbol,*args,**kw)", "return construct(symbol,**kw)"),
        ("notify=out", "unused=out"),
        ("out.slot,3", "object().slot,3"),
        ("'demokit:Component'", "'other:Component'"),
        ("resolve(self.slot)", "resolve(self.unknown)"),
        ("return import_name(option,TABLE)", "return import_name(option)"),
        ("self.group.apply(self,**keys)", "self.group.apply(None,**keys)"),
        ("def start(self,**keys)", "def start(self,provider=None,**keys)"),
        ("from kombu.utils.imports", "from imaginary.module"),
    ):
        _, _, r = scan(CASE.replace(before, after))
        assert not r, (before, r[0].target)


def test_keyword_redirect():
    _, _, rows = scan(CASE.replace("notify=out", "other=out"))
    assert [row.target for row in rows] == ["demokit.Bad.__init__"]


# The declarations below are parsed and lowered by make_world without importing them.
DYNAMIC = CASE.replace("self.app=Preferences()", "self.app=app or self.app").replace(
    """class Preferences:
    def __init__(self):pass
    def pick(self,key,*inputs):
        return inputs[0]
""",
    """def first(predicate,items):
    return next((item for item in items if item is not None),None)
class Preferences:
    def pick(self,key,*inputs):
        return first(None,[first(None,inputs),None])
    def on(self,parent,attribute='app',**kw):
        parent=import_name(parent)
        members=dict({attribute:self},**kw)
        return type('Bound',(parent,),members)
    @property
    def host(self):
        return self.on('demokit:Owner')
""",
)
FIELD = (
    CASE.replace("        self.slot=resolve(self.slot)\n", "")
    + """
class Setting:
    def __init__(self,value):self.default=value
def group(**opts):
    return opts
GROUPS=group(kit=group(provider=Setting('demokit:Child')))
"""
)
NESTED = CASE.replace(
    "class Child(Root):pass",
    """class Timer(Root):pass
class Child:
    Timer=Timer""",
).replace(
    "return self.instantiate(out.slot,3,notify=out)",
    """if not out.task:
            out.task=out.slot.Timer
        return self.instantiate(out.task,3,notify=out)""",
)
GUARDED = (
    CASE.replace("def setup(self,provider=None):", "def setup(self,provider=None,**extra):")
    .replace(
        "def mount(self,master):self.create(master)",
        """def enabled_for(self,master):return self.on
    def mount(self,master):
        if self.enabled_for(master):self.create(master)""",
    )
    .replace(
        "class Component(Step):",
        """class Signal(Step):
    def __init__(self,master,permit=None,**opts):
        master.permission=permit
    def create(self,master):pass
class Component(Step):
    ordering=(Signal,)
    def __init__(self,master,**opts):
        self.on=master.permission""",
    )
    .replace("default={'demokit:Component'}", "default={'demokit:Signal','demokit:Component'}")
)


def test_generated_provider_and_declared_fields():
    for case, kind, step in (
        (DYNAMIC, "alias", "dynamic-subclass"),
        (FIELD, "field", "registered-class"),
        (NESTED, "nested", "nested-class"),
        (GUARDED, "alias", "enable-input"),
    ):
        w, s, rows = scan(case)
        assert len(rows) == 1, (kind, step, s.stats)
        r = rows[0]
        assert r.family == "selected." + kind and r.target == "demokit.Root.__init__"
        assert any(x.operation == step for x in s.full[r])
        assert paths.reason(w, r) is None and paths.signed_target(r)
        if case is GUARDED:
            assert any(
                x.operation == "keyword-witness" and x.symbol == "{provider,permit}"
                for x in s.full[r]
            )


def test_negative_controls():
    for case, before, after in (
        (DYNAMIC, "return type", "return object"),
        (DYNAMIC, "attribute='app'", "attribute='elsewhere'"),
        (DYNAMIC, "@property", "@outside"),
        (DYNAMIC, "return next", "return list"),
        (DYNAMIC, "item is not None", "item is None"),
        (FIELD, "return opts", "return {}"),
        (FIELD, "provider=Setting", "typo=Setting"),
        (FIELD, "self.default=value", "self.default=None"),
        (NESTED, "Timer=Timer", "Timer=None"),
        (NESTED, "out.slot.Timer", "out.unknown.Timer"),
        (GUARDED, "ordering=(Signal,)", "ordering=()"),
        (GUARDED, "provider=None,**extra", "provider=None"),
        (GUARDED, "master.permission=permit", "master.permission=None"),
        (CASE, "def resolve(option):", "TABLE.clear()\ndef resolve(option):"),
        (CASE, "def resolve(option):", "TABLE['ok']='demokit.Bad'\ndef resolve(option):"),
        (CASE, "def resolve(option):", "leak=TABLE\ndef resolve(option):"),
        (CASE, "return inputs[0]", "return inputs[-1]"),
        (CASE, "return inputs[0]", "return None"),
        (CASE, "return self.instantiate", "if False:return self.instantiate"),
        (
            CASE,
            "def construct(slot,*args,**opts):",
            "def construct(slot,*args,**opts):\n    opts.clear()",
        ),
        (
            CASE,
            "self.group.apply(self,**keys)",
            "self.group.apply(self,**keys)\nChild.__init__=Bad.__init__",
        ),
        (
            CASE,
            "self.group.apply(self,**keys)",
            "self.group.apply(self,**keys)\nOwner.slot=object()",
        ),
    ):
        assert before in case
        _, _, r = scan(case.replace(before, after))
        assert not r, (before, r[0].target)


def test_plan_replays_in_new_world_and_denies_stale_inputs():
    from collections import Counter
    from dataclasses import replace

    from pythonstan.tcb_core.gates.witness_evidence_v31 import Evidence
    from pythonstan.tcb_core.gates.witness_publication_v31 import materialize
    from pythonstan.tcb_core.gates.witness_search_v31 import Search
    from pythonstan.tcb_core.gates.witness_table_v31 import var
    from pythonstan.tcb_core.options import FixpointPlan

    w, _, entries = scan()
    record = entries[0]
    d = paths.identify(w, "selected", record)[0]
    assert paths.Direction.request(d.query()) == d
    w2 = make_world(CASE, prefix=True)
    row = paths._resolve(w2, "selected", [d], Counter())[d]
    assert row.statement != record.statement
    assert not paths._resolve(w2, "selected", [replace(d, proof="0" * 64)], Counter())
    for edit in (
        CASE.replace("provider=None", "other=None"),
        CASE.replace("'ok'", "'ex'"),
        CASE.replace("notify=out", "other=out"),
    ):
        assert not paths._resolve(make_world(edit), "selected", [d], Counter())
    empty = frozenset()
    data = Evidence({}, {}, empty, empty, empty, empty, empty, empty)
    plan = FixpointPlan(positive_events=True, conditional_events=True, queries=(d.query(),))
    e = Search(w2, data)
    paths.release(e, plan)
    assert len(e.table.events) == 1
    event = next(iter(e.table.events.values()))
    assert (
        not event.exact
        and not event.receiver.ident
        and event.proof.anchor is None
        and event.proof.allocation is None
    )
    assert materialize(w2, event).provenance == "HeuristicSeed"
    assert not e.table.values and not e.table.watch and not e.table.links and not e.table.pending
    u, op = w2.layout[row.statement]
    role = next(z for z in row.path if z.operation == "typed-host")
    host, load = w2.layout[role.site]
    bridge = next(z for z in row.path if z.operation == "helper-bind")
    for conflict in (
        replace(data, polluted={"demokit"}),
        replace(data, known={var(u.scope_id, op.func_var)}),
        replace(data, known={var(host.scope_id, load.base_var)}),
        replace(data, known={var(host.scope_id, load.target)}),
        replace(data, closed={row.statement}),
        replace(data, closed={bridge.site}, exact={(bridge.site, "wrong.F")}),
    ):
        e = Search(w2, conflict)
        paths.release(e, plan)
        assert not e.table.events


def test_native_selected(tmp_path):
    from tests.soundness.indirection.test_native import native, options

    source = CASE.replace("demokit", "app")
    ds = options(source, "selected")
    assert len(ds) == 1
    _, metrics, seen = native(tmp_path, source, ds)
    assert metrics["producer_accepted"] == 1 and seen == {("app.construct", "app.Root.__init__")}


def test_only_explicit_empty_packets_survive():
    source = CASE.replace("capacity,*,notify", "*,notify").replace(
        "out.slot,3,notify", "out.slot,notify"
    )
    w, s, rows = scan(source)
    assert len(rows) == 1 and paths.reason(w, rows[0]) is None
    assert any(z.operation == "forward-positional" and z.symbol == "0" for z in s.full[rows[0]])
    for invalid in (
        source.replace("out.slot,notify", "out.slot,*received,notify"),
        source.replace("notify=out", "**received"),
        source.replace("self.start(**self.forward(**options))", "self.start(**unknown)"),
        source.replace("self.group.apply(self,**keys)", "self.group.apply(self,**unknown)"),
    ):
        assert not scan(invalid)[2]


def test_rebinding_and_proof_specificity():
    from collections import Counter

    for invalid in (
        CASE + "Owner.setup=external\n",
        CASE + "Step.instantiate=external\n",
        CASE + "TABLE[unknown]=bad\n",
        CASE + 'setattr(Child,"__new__",outside)\n',
        CASE + "import_name=external\n",
        CASE.replace(
            "self.slot=resolve(self.slot)", "self.slot=resolve(self.slot)\n        self.slot=Bad"
        ),
        CASE.replace("class Child(Root):pass", "@external\nclass Child(Root):pass"),
    ):
        assert not scan(invalid)[2]
    original = CASE + "class Other(Root):pass\n"
    modified = original.replace("demokit:Child", "demokit:Other")
    w, _, rows = scan(original)
    alternate, _, other = scan(modified)
    assert len(rows) == len(other) == 1
    target = paths.identify(w, "selected", rows[0])[0]
    assert rows[0].target == other[0].target
    assert not paths._resolve(alternate, "selected", [target], Counter())


GRAPH = (
    CASE[: CASE.index("class Base:")]
    + """
class Ordering:
    def __init__(self, pairs):
        self.edges={}
        for item,linked in list(pairs):
            self.edges.setdefault(item,[])
    def __iter__(self):
        return iter(self.edges)
    def sorted(self):
        return [item for item in self]
class Base:
    def __init__(self):
        self.names=set(self.default)
    def items(self):
        return dict((self.item(name) for name in self.names))
    def item(self,name):
        cls=import_name(name)
        return cls.tag,cls
    def order(self,items):
        pairs=((cls,cls.needs) for cls in items.values())
        graph=Ordering(pairs)
        return graph.sorted()
    def apply(self,master,**opts):
        running=self.running=[]
        items=self.items()
        for cls in self.order(items):
            instance=cls(master,**opts)
            running.append(instance)
        for instance in running:
            instance.mount(master)
"""
    + CASE[CASE.index("class Preferences:") :]
)
GRAPH = GRAPH.replace(
    "class Component(Step):", 'class Component(Step):\n    tag="unit"\n    needs=()'
)


def test_comprehension_and_iterator_have_separate_receivers():
    from dataclasses import replace

    import pytest

    from pythonstan.tcb_core.gates.indirection_v31.selected import comprehension, guard
    from pythonstan.tcb_core.gates.sketch_site_v31 import Refused
    from pythonstan.tcb_core.gates.witness_evidence_v31 import Evidence
    from pythonstan.tcb_core.gates.witness_search_v31 import Search

    w, s, rows = scan(GRAPH)
    assert len(rows) == 1, s.stats
    row = rows[0]
    generated = next(z for z in row.path if z.operation == "comprehension-call")
    parent, site = w.layout[generated.site]
    child, init = comprehension(w, parent, site)
    iterator = next(z for z in row.path if z.operation == "bind" and z.symbol.endswith(".__iter__"))
    assert site.stmt_id != iterator.site == init.stmt_id
    empty = frozenset()
    ev = Evidence(
        {},
        {},
        empty,
        empty,
        {site.stmt_id, init.stmt_id},
        empty,
        {(site.stmt_id, child.qualname), (init.stmt_id, iterator.symbol)},
        empty,
    )
    guard(Search(w, ev), row)
    for missing in ev.exact:
        with pytest.raises(Refused):
            guard(Search(w, replace(ev, exact=ev.exact - {missing})), row)


def test_relative_reexport_requires_unique_declaration():
    from tests.soundness.indirection.test_importstring_v31 import make_world as multi

    mods = {
        "demokit": CASE.replace("demokit:Child", "providers:Exposed"),
        "providers": "from .local import Exposed\n",
        "providers.local": "class Exposed:\n    def __init__(self,capacity,*,notify):pass\n",
    }
    rows = Scanner(multi(mods)).scan()
    assert [x.target for x in rows] == ["providers.local.Exposed.__init__"]
    assert not Scanner(multi(mods, tainted={"providers.local"})).scan()
    assert not Scanner(multi({**mods, "providers": mods["providers"] + "Exposed=someone\n"})).scan()
