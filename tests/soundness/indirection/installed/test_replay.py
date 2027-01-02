"""Packet shapes, installation modes, conditional diagnostics and address replay."""

from dataclasses import replace

import pytest
from tests.soundness.indirection.installed.examples import BODY, HIDDEN, REG
from tests.soundness.indirection.installed.test_installed import collect, mocked, names, one, roles

from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.installation_plan import (
    audit,
    identify,
    prepare,
    request,
)
from pythonstan.tcb_core.gates.indirection_v31.installation_routes import CALL, access_reason
from pythonstan.tcb_core.gates.witness_table_v31 import var

CACHED = """from functools import cached_property as cache
class Service:
    @cache
    def item(self):return 1
    def read(self):return self.item
"""


def test_standard_cached_property():
    s = collect(CACHED)
    row = one(s)
    assert row.target == "app.Service.item" and row.family == "Installed.access.lazy.read"
    assert "cache-miss" in row.gaps and roles(row, "install-decorator") == [
        "functools.cached_property"
    ]
    assert not s.pending


def test_reexport_standard_cached_property():
    s = collect(
        CACHED.replace("from functools", "from wrap"),
        {"wrap.py": "from functools import cached_property\n"},
    )
    assert one(s).family == "Installed.access.lazy.read"


def test_external_cached_diagnostic():
    s = collect(CACHED.replace("from functools", "from unknown.deco"))
    assert not s.scan() and len(s.pending) == 1
    row = next(iter(s.pending))
    assert row.level == "diagnostic" and not native.signed_target(row)
    assert "unverified-lazy-wrapper" in row.gaps
    assert not audit(s.w, s.pending).addresses


@pytest.mark.parametrize(
    "code",
    [
        CACHED.replace(
            "from functools import cached_property as cache", "cache=lambda value: value"
        ),
        CACHED.replace(
            "from functools import cached_property as cache",
            "from unknown import ordinary as cache",
        ),
        CACHED.replace(
            "from functools import cached_property as cache",
            "from unknown import ordinary as cached_property",
        ).replace("@cache", "@cached_property"),
        CACHED.replace("@cache", "@cache()"),
        CACHED.replace("item(self)", "item(self,other)"),
        CACHED.replace("return self.item", "self.item=0;return self.item"),
        CACHED.replace("def read(self):return self.item", "def read(self):return Service.item"),
        CACHED.replace(
            "def read(self):return self.item", "@staticmethod\n    def read(self):return self.item"
        ),
        CACHED.replace("class Service:", "cache=unknown\nclass Service:"),
        CACHED.replace("def item(self):return 1", "def item(self):return 1\n    item=123"),
    ],
)
def test_lazy_without_evidence(code):
    s = collect(code)
    assert not s.scan() and not s.pending


def test_already_cached():
    row = one(collect(CACHED.replace("return self.item", "return self.item,self.item")))
    assert row.span[1] == 26


def test_signed_custom_cached():
    code = """class Lazy:
    def __init__(self,fn):self.fn=fn
    def __get__(self,obj,owner):return self.fn(obj)
alias=Lazy
""" + CACHED.replace("from functools import cached_property as cache", "cache=alias")
    row = one(collect(code))
    assert row.target == "app.Lazy.__get__" and row.family == "Installed.access.decorated.read"


def test_property_methods():
    code = """class Container:
    def get(self):return 1
    def put(self,v):pass
    x=property(get,put)
    def host(self):
        self.x=3
        return self.x
def cls():return Container.x
"""
    s = collect(code)
    assert names(s) == {
        ("app.Container.host", "app.Container.get"),
        ("app.Container.host", "app.Container.put"),
    }


@pytest.mark.parametrize(
    "expr",
    [
        "property(get,put,fget=get)",
        "property(get,unknown=put)",
        "property(get,put,None,None,False)",
    ],
)
def test_property_bad_shape(expr):
    code = f"""class Container:
    def get(self):return 1
    def put(self,v):pass
    x={expr}
    def host(self):return self.x
"""
    assert not collect(code).scan()


@pytest.mark.parametrize(
    "definition,assignment,receiver,args",
    [
        ("self,x", "f", "Record()", "3"),
        ("self,x", "f", "Record", "Record(),3"),
        ("cls,x", "classmethod(f)", "Record()", "3"),
        ("cls,x", "classmethod(f)", "Record", "3"),
        ("x", "staticmethod(f)", "Record()", "3"),
        ("x", "staticmethod(f)", "Record", "3"),
    ],
)
def test_installed_method(definition, assignment, receiver, args):
    code = f"""class Record:pass
def f({definition}):pass
Record.run={assignment}
def host():return {receiver}.run({args})
"""
    row = one(collect(code))
    assert row.family == "Installed.call.assign" and row.target == "app.f"


@pytest.mark.parametrize(
    "expr", ["1", "1,2,3", "Record()", "Record(),3,x=5", "*(),**{}", "**{3:5}"]
)
def test_unbound_method_wrong_shape(expr):
    code = f"""class Record:pass
def f(self,x):pass
setattr(Record,'run',f)
def host():return Record.run({expr})
"""
    assert not collect(code).scan()


def test_conditional_open_binding():
    code = """class X:pass
def f(self,*,name):pass
X.action=f
def host(**kwargs):return X().action(**kwargs)
"""
    row = one(collect(code))
    assert {"open-keywords", "existential-arguments"} <= set(row.gaps)
    assert roles(row, "argument-completion") == ['[0,["name"]]']


def test_conditional_conflict():
    code = """class X:pass
def f(self,*,name):pass
X.action=f
def host(**kwargs):return X().action(1,**kwargs)
"""
    assert not collect(code).scan()


@pytest.mark.parametrize(
    "edit",
    [
        ("def find(self,key)", "def find(self,key,a)"),
        ("find(3)", "find(3,key=2)"),
        ("return self.manager", "return self.other"),
        ("self.manager=manager", "self.manager=manager\n        self.manager=3"),
        ("self.manager=manager", "self.manager=other"),
        ("return self.manager", "return self.manager.other"),
        ("return self.manager", "return owner.table[self.manager.name]"),
        ("return self.manager", "return wrapper(self.manager)"),
    ],
)
def test_projection_requires_link(edit):
    s = collect(REG.replace(*edit))
    assert names(s) == {("app.lookup", "app.Field.__get__")}


@pytest.mark.parametrize(
    "edit",
    [
        ("def __init__(self,manager):", "def __init__(self,manager,other):"),
        ("def __get__(self,obj,owner=None):", "def __get__(self,obj):"),
        ("def contribute_to_class(self,owner,key):", "def contribute_to_class(self,owner):"),
        ("Record,'objects'", "Record,'different'"),
        ("Record,'objects'", "Record,key"),
        ("setattr(owner,key,Field(self))", "setattr(owner,key,Field(self,self))"),
        ("manager=Provider()", "manager=Provider()\nmanager=unknown"),
        ("def lookup():return", "Record.objects=None\ndef lookup():return"),
    ],
)
def test_invalid_registration(edit):
    assert not collect(REG.replace(*edit)).scan()


def test_request_round_trip_and_no_effect():
    s = collect(BODY + REG)
    rows = s.scan()
    addresses, counts = audit(s.w, rows)
    assert len(addresses) == len(rows) == counts["addressable"]
    engine = mocked(s.w)
    queries = tuple(a.query() for a in addresses)
    assert all(request(q) == a for q, a in zip(queries, addresses, strict=True))
    assert not prepare(engine, queries).events
    plan = prepare(engine, queries, enabled=True)
    assert len(plan.events) == len(queries)
    for ev in plan.events:
        assert ev.exact is False and ev.receiver.ident is None
        assert ev.proof.anchor is None and ev.proof.allocation is None
        assert s.w.units[ev.target].qualname == rows[ev.proof.request].target
    assert (
        not engine.table.events
        and not engine.ev.exact
        and not engine.ev.closed
        and not engine.ev.known
    )


@pytest.mark.parametrize(
    "style",
    [
        "closed",
        "known",
        "result",
        "exact",
        "other",
        "event",
        "preexisting",
        "duplicate",
        "stop",
        "wrong-world",
        "tamper",
        "foreign",
    ],
)
def test_plan_rejects(style):
    s = collect(HIDDEN)
    row = one(s)
    address = identify(s.w, row)
    engine = mocked(s.w)
    host, op = s.w.layout[row.statement]
    target = s.known[row.target]
    initial = address.query()
    qs = [initial]
    if style == "closed":
        engine.ev.closed.add(row.statement)
    elif style == "known":
        engine.ev.known.add(var(host.scope_id, op.base_var))
    elif style == "result":
        engine.ev.known.add(var(host.scope_id, op.target))
    elif style == "exact":
        engine.ev.exact.add((row.statement, row.target))
    elif style == "other":
        engine.ev.exact.add((row.statement, "app.other"))
    elif style == "event":
        engine.table.events[row.statement, target.scope_id] = object()
    elif style == "preexisting":
        engine.table.events[row.statement, host.scope_id] = object()
    elif style == "duplicate":
        qs.append(initial)
    elif style == "stop":
        engine.table.stop = True
    elif style == "wrong-world":
        engine.world = collect(HIDDEN.replace("objects=wrap(Extra)", "objects=None")).w
    elif style == "tamper":
        qs = [replace(address, proof="0" * 64).query()]
    elif style == "foreign":
        qs = [replace(address, channel=CALL).query()]
    assert not prepare(engine, qs, enabled=True).events


@pytest.mark.parametrize(
    "style",
    [
        "target",
        "site",
        "scope",
        "direction",
        "receiver",
        "gap",
        "binding",
        "foreign",
        "path",
        "header",
        "constructor",
    ],
)
def test_access_reason(style):
    s = collect(HIDDEN)
    row = one(s)
    if style == "target":
        row = row._replace(target="app.fake")
    elif style == "site":
        row = row._replace(statement=-100)
    elif style == "scope":
        row = row._replace(caller="app.Custom")
    elif style == "direction":
        row = row._replace(family=row.family[:-4] + "write")
    elif style == "receiver":
        row = row._replace(path=tuple(x for x in row.path if x.operation != "access-receiver"))
    elif style == "gap":
        row = row._replace(gaps=tuple(x for x in row.gaps if x != "external-bootstrap"))
    elif style == "binding":
        row = row._replace(path=tuple(x for x in row.path if x.operation != "bind"))
    elif style == "foreign":
        row = row._replace(path=(*row.path, row.path[0]._replace(site=-1)))
    elif style == "path":
        row = row._replace(path=row.path * 120)
    elif style == "header":
        row = row._replace(level="exact")
    elif style == "constructor":
        row = row._replace(path=tuple(x for x in row.path if x.operation != "registration-shape"))
    assert access_reason(s.w, row) is not None


def test_stability_with_foreign_numbering():
    a = collect(REG)
    b = collect(REG, {"a.py": "class A:\n    def x(self):return 42\n"})
    assert [(r.family, identify(a.w, r)) for r in a.scan()] == [
        (r.family, identify(b.w, r)) for r in b.scan()
    ]
