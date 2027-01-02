"""A single subscription must feed every hop to dynamic dispatch."""

import pytest
from tests.soundness.indirection.fixture import world

from pythonstan.tcb_core.gates.indirection_v31.subscriber_routes import Routes
from pythonstan.tcb_core.gates.witness_routes_v31 import Direction, identify, reason, signed_target

CORE = """hooks = set()
def subscribe(f):
    hooks.add(f)
    return f
def trigger(value):
    listeners = set(hooks)
    for hook in listeners:
        hook(value)

class Action:
    def __call__(self, *args, **kwargs):
        return self.invoke(*args, **kwargs)

class Hub:
    def fire(self):
        trigger(self)
    def make(self, callback, attach=False, **extra):
        unit = callback if attach else staticmethod(callback)
        return type('Unit',(Action,),dict({'invoke':unit},**extra))()
    def wrap(self, *args, **opts):
        def factory(**opts):
            def install(f):
                return self.make(f, **opts)
            return install
        return factory(**opts)
"""

ADD = """@subscribe
def prepare(hub):
    @hub.wrap(attach=True)
    def wrapped(self, arg):
        return arg
    return wrapped
"""
ENTRY = CORE + ADD


def probe(src=ENTRY, modules=None):
    w = world(src, modules)
    analyzer = Routes(w)
    items = analyzer.scan()
    for row in items:
        assert row.level == "conditional"
        assert {"host-activation", "subscription-order", "mutable-collection"} <= set(row.gaps)
        assert not reason(w, row) and signed_target(row)
        choice, _ = identify(w, "subscriber", row)
        assert Direction.request(choice.query()) == choice
    return w, items


def present(text, modules=None):
    return {x.family for x in probe(text, modules)[1]}


def test_subscription_round_trip():
    w, items = probe()
    assert present(ENTRY) == {
        "subscriber.delivery",
        "subscriber.actual",
        "subscriber.decoration",
        "subscriber.construction",
        "class.bound",
    }
    (candidate,) = [r for r in items if r.family == "class.bound"]
    assert {"existential-arguments", "external-invocation", "dynamic-receiver"} <= set(
        candidate.gaps
    )
    assert candidate.target.endswith(".prepare.<locals>.wrapped")
    assert candidate.caller == "app.Action.__call__"
    assert {
        "subscription",
        "iterate",
        "bind",
        "actual",
        "decorate",
        "closure-pack",
        "method-source",
        "write",
        "instantiate",
        "dispatch-bound",
    } <= {p.operation for p in candidate.path}
    assert not Routes(w).scan(set())
    assert Routes(w).scan({candidate.statement}) == (candidate,)


def test_independent_placement():
    w, row = probe()
    shifted, other = probe(ENTRY, {"aaa.py": "def other(x):return x\nz=other(1)\n"})
    assert [identify(w, "subscriber", r) for r in row] == [
        identify(shifted, "subscriber", r) for r in other
    ]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("hooks.add(f)", "pass"),
        ("hooks.add(f)", "hooks.add(f)\n    hooks.clear()"),
        ("hooks.add(f)", "f=abs\n    hooks.add(f)"),
        ("hooks.add(f)", "hooks=set()\n    hooks.add(f)"),
        ("hooks.add(f)", "hooks.add(f,f)"),
        ("hooks.add(f)", "hooks.add(0)"),
        ("hook(value)", "hook(1,2)"),
        ("hook(value)", "hook=None\n        hook(value)"),
        ("listeners = set(hooks)", "listeners=set()"),
        ("listeners = set(hooks)", "listeners=set(hooks)\n    listeners.clear()"),
        ("hook(value)", "pass\n    hook(value)"),
        ("trigger(self)", "trigger()"),
        ("trigger(self)", "trigger=None\n        trigger(self)"),
        ("hooks = set()", "set=lambda *x: []\nhooks=set()"),
        ("@subscribe", ""),
    ],
)
def test_reject_bad_registration(old, new):
    assert not present(ENTRY.replace(old, new))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("attach=True", "attach='irrelevant'"),
        ("attach=True", "attach=True, invoke=None"),
        ("attach=True", "attach=True, __call__=None"),
        ("def wrapped(self, arg)", "def wrapped()"),
        ("self.make(f, **opts)", "self.make(1, **opts)"),
        (
            "return self.make(f, **opts)",
            "opts.clear()\n                return self.make(f, **opts)",
        ),
        ("return factory(**opts)", "opts['attach']=False\n        return factory(**opts)"),
        ("hub.wrap(attach=True)", "hub.wrap(*unknown,attach=True)"),
        ("return factory(**opts)", "return factory(**opts, attach=False)"),
        ("return install", "return None"),
        ("return self.invoke(*args, **kwargs)", "return self.invoke()"),
        ("return self.invoke(*args, **kwargs)", "return self.invoke(1,2)"),
        ("return self.invoke(*args, **kwargs)", "return other.invoke(*args,**kwargs)"),
        ("self.invoke(", "self.missing("),
        ("(Action,)", "(Unknown,)"),
        ("(Action,)", "(Action,Unknown)"),
        ("'invoke':unit", "'invoke':abs"),
        ("return type(", "type = lambda *a: abs\n        return type("),
        ("class Action:", "class Action:\n    def __init__(self,required):pass"),
        ("dict({'invoke':unit},**extra)", "dict({'invoke':unit}, invoke=abs)"),
    ],
)
def test_reject_broken_installations(old, new):
    assert old in ENTRY
    assert not any(k.startswith("class.") for k in present(ENTRY.replace(old, new)))


def test_bound_and_static_are_distinct():
    assert "class.static" in present(
        ENTRY.replace("attach=True", "attach=False").replace(
            "def wrapped(self, arg)", "def wrapped(arg)"
        )
    )
    assert "class.bound" not in present(ENTRY.replace("attach=True", "attach=False"))
    assert "class.bound" in present(
        ENTRY.replace("return self.invoke(*args, **kwargs)", "return self.invoke(3)")
    )


def test_accept_direct_iteration_and_list_append():
    assert "class.bound" in present(
        ENTRY.replace("listeners = set(hooks)\n    ", "").replace("in listeners:", "in hooks:")
    )
    assert "class.bound" in present(
        ENTRY.replace("set()", "[]")
        .replace("hooks.add(f)", "hooks.append(f)")
        .replace("set(hooks)", "list(hooks)")
    )


def test_external_import_and_getter():
    code = (
        CORE.replace("attach=False, **extra", "attach=False, parent=None, **extra")
        .replace("        unit =", "        parent = parent or self.default\n        unit =")
        .replace("(Action,)", "(parent,)")
        .replace(
            "    def wrap",
            """    @property
    def default(self):
        return self.choose()
    def choose(self):
        return type('Child',(Action,),{})
    def wrap""",
        )
    )
    main = "from support import subscribe, Hub\n" + ADD
    w, rows = probe(main, {"support.py": code})
    (item,) = [v for v in rows if v.family == "class.bound"]
    assert "property-result" in item.gaps
    assert item.caller == "support.Action.__call__"
    assert {x.operation for x in item.path} >= {"getter", "subclass", "bind"}
    assert not any(
        k.startswith("class.")
        for k in present(main, {"support.py": code.replace("return self.choose()", "return None")})
    )


def test_explicit_class_replacement_is_a_separate_interpretation():
    src = (
        ENTRY
        + """
def change():
    def replacement(self, *a, **kw):
        return self.invoke(*a,**kw)
    Action.__call__=replacement
"""
    )
    w, rows = probe(src)
    direct = [v for v in rows if v.family == "class.bound"]
    assert len(direct) == 2
    assert sum("replacement-order" in r.gaps for r in direct) == 1


def test_subscriptions_do_not_cross():
    src = (
        ENTRY
        + "\n"
        + ADD.replace("prepare", "prepare2")
        .replace("attach=True", "attach=False")
        .replace("def wrapped(self, arg)", "def wrapped()")
    )
    w, rows = probe(src)
    actual = {(x.target, x.family) for x in rows if x.family.startswith("class.")}
    assert actual == {
        ("app.prepare.<locals>.wrapped", "class.bound"),
        ("app.prepare2.<locals>.wrapped", "class.static"),
    }
