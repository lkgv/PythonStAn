"""Adversarial and positive current-activation, packet and receiver checks."""

from collections import Counter

import pytest
from tests.soundness.indirection.installed.examples import world

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.callbackgraph import Scanner, replay, scan
from pythonstan.tcb_core.gates.indirection_v31.callbackgraph.callback_index import MAX_PATH, TEMP
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step


def build(src, others=None):
    w = world(src, others)
    scanner = Scanner(w)
    rows = scanner.scan()
    assert rows == scanner.scan()
    for row in rows:
        assert isinstance(row, Candidate) and row.level == "structural"
        assert native.reason(w, row) is None and native.signed_target(row)
        assert row.gaps and len(row.path) <= MAX_PATH
        assert not set(row.gaps) & {
            "open-positional",
            "open-keywords",
            "unknown-unpack",
            "empty-unpack",
        }
        for step in row.path:
            assert isinstance(step, Step) and step.site in w.layout and not TEMP.search(step.symbol)
            assert step.operation not in (
                "open-bind",
                "possible-bind",
                "open-arity",
                "assume-empty",
            )
            if step.operation == "bind":
                assert isinstance(w.layout[step.site][1], (ir.IRCallStmt, ir.IRLoadAttr))
                assert len(w.keys[step.symbol]) == 1
    return w, scanner, rows


def names(rows):
    return {(r.caller, r.target) for r in rows}


def destinations(rows):
    return {r.target for r in rows}


def events(row):
    return {s.operation for s in row.path}


CORE = """from functools import partial
from jobs import valid as notify, strict, wrong, noarg
def invoke(cb,*args,**kwargs):return cb(*args,**kwargs)
def bridge(x):return invoke(x,3)
def default(callback=notify):return callback(4)
def byname(*,cb):return cb(x=1)
def bound(cb):
    now=partial(cb,1)
    return now()
def packed(bundle):return bundle['cb'](*bundle['args'])
def run():
    invoke(notify,3)
    invoke(strict,x=4)
    invoke(wrong,1)
    invoke(noarg,2)
    bridge(notify)
    default()
    byname(cb=strict)
    bound(notify)
    packed({'cb':notify,'args':(1,)})
"""
JOBS = """def valid(x):return x
def strict(*,x):return x
def wrong(x,y):return x
def noarg():pass
"""


def test_physical_role_and_captured_packs():
    _, s, rows = build(CORE, {"jobs.py": JOBS})
    assert names(rows) == {
        ("app.invoke", "jobs.valid"),
        ("app.invoke", "jobs.strict"),
        ("app.byname", "jobs.strict"),
        ("app.default", "jobs.valid"),
        ("app.bound", "jobs.valid"),
        ("app.packed", "jobs.valid"),
    }
    assert "callback.forwarded" in {r.family for r in rows}
    assert "callback.partial" in {r.family for r in rows}
    assert "callback.default" in {r.family for r in rows}
    assert all("existential-arguments" not in r.gaps for r in rows)
    assert s.stats["native_errors"] >= 2


def test_only_one_native_packet_may_prove_a_chain():
    src = """def through(fn,*xs,**kw):return fn(*xs,**kw)
def one(x):pass
def named(*,key):pass
def fixed(*,taken):pass
def blocked(taken,**kw):return through(fixed,**kw)
def higher(*xs,**kw):
    through(one,*xs)
    through(named,**kw)
"""
    _, _, rows = build(src)
    assert destinations(rows) == {"app.one", "app.named"}
    assert all("existential-arguments" in r.gaps and "finite-packet" in events(r) for r in rows)


@pytest.mark.parametrize(
    "expr",
    [
        "via(item,1,x=2)",
        "via(item,**{1:9})",
        "via(item,*False)",
        "via(item,**())",
        'via(item,**{"x":3},**{"x":4})',
        "via(item,*(),**{})",
        "via(*xs,*xs)",
        "via(item,**kw,**kw)",
        "via(item,*missing())",
    ],
)
def test_expansion_conflicts_and_unknown_sources_are_refused(expr):
    src = (
        "def item(x):pass\ndef via(fn,*xs,**kw):return fn(*xs,**kw)\ndef fire(*xs,**kw):\n    "
        + expr
        + "\n"
    )
    _, _, rows = build(src)
    assert not rows


def test_same_lexical_name_does_not_cross_the_activation():
    src = """def done(x):pass
def missed(x,y):pass
def more(fn,*args):return fn(*args)
def start():
    more(done)
    more(missed,2)
"""
    assert not build(src)[2]


def test_extract_named_callback_then_forward_remaining_keys():
    src = """def yes(*,item):pass
def no(*,fn,item):pass
def deliver(**kwargs):
    cb=kwargs.pop('fn')
    cb(**kwargs)
deliver(item=1,fn=yes)
deliver(item=1,fn=no)
"""
    rows = build(src)[2]
    assert destinations(rows) == {"app.yes"}
    assert {"take-key", "packet-pop"} <= events(rows[0])


def test_tuple_head_and_exact_slice():
    src = """def valid(item):pass
def invalid(a,b):pass
def dispatch(*args):
    return args[0](*args[1:])
dispatch(valid,4)
dispatch(invalid,4)
"""
    rows = build(src)[2]
    assert destinations(rows) == {"app.valid"}
    assert "slice-packet" in events(rows[0])


def test_lexical_alias_and_bound_classmethod_receivers():
    src = """class Root:
    def run(self,item):pass
    @classmethod
    def classrun(cls,item):pass
    @staticmethod
    def plain(item):pass
class Leaf(Root):
    def run(self,item):pass
    def open(self):
        callback=self.run
        invoke(callback,3)
        invoke(self.classrun,4)
        invoke(self.plain,5)
def invoke(cb,value):cb(value)
"""
    _, _, rows = build(src)
    assert destinations(rows) == {"app.Leaf.run", "app.Root.classrun", "app.Root.plain"}


def test_partial_overlays_and_duplicates():
    src = """import functools as ft
def good(*,x):pass
def bad(x):pass
def run(cb):
    f=ft.partial(cb,x=1)
    f(x=2)
def broken(cb):
    f=ft.partial(cb,2)
    f(x=3)
run(good)
broken(bad)
"""
    _, _, rows = build(src)
    assert names(rows) == {("app.run", "app.good")}
    assert "partial-merge" in events(rows[0])


def test_reassigned_unsafe_or_contradictory_operand():
    src = """def valid(x):pass
def alternate(x):pass
def changed(cb):
    cb=alternate
    cb(1)
def skipped(cb):
    if cb is None:cb(1)
def contradictory(cb,flag):
    if flag:cb(1)
def missing(cb):
    if False:cb(1)
def negative(cb):
    if not cb:return cb(1)
def custom(cb):
    g=partial(cb,3)
    g()
def partial(x,v):return None
changed(valid)
skipped(valid)
contradictory(valid,False)
missing(valid)
negative(valid)
custom(valid)
"""
    assert not build(src)[2]


DECOR = """from functools import wraps,update_wrapper
from typing import cast
def factory(flag):
    def wrap(fn):
        @wraps(fn)
        def issue(*args,**kw):
            witness=kw['ctx']
            try:kw['item']=flag
            except Exception:return None
            return fn(*args,**kw)
        return cast(object,issue)
    return wrap
@factory(True)
def delivered(item,ctx):pass
@factory(False)
def conflict(item,/,ctx):pass
def forward(fn):
    def invoke(*args,**kw):
        return fn(*args,**kw)
    return update_wrapper(invoke,fn)
@forward
def direct(a,*,b):pass
@forward
def bad(a,*,b):pass
def drive():
    direct(4,b=3)
    bad(5)
"""


def test_decorator_factory_bound_physical_arguments_and_virtual_conditions():
    w, s, rows = build(DECOR)
    assert destinations(rows) == {"app.delivered", "app.direct"}
    delivered = next(r for r in rows if r.target == "app.delivered")
    assert {
        "requires-key",
        "packet-replace",
        "identity",
        "decorator-operand",
        "finite-packet",
        "entry-plan",
    } <= events(delivered)
    assert {"virtual-entry", "existential-arguments"} <= set(delivered.gaps)
    direct = next(r for r in rows if r.target == "app.direct")
    assert not set(direct.gaps) & {"virtual-entry", "existential-arguments"}
    assert sum(x.operation == "bind" for x in direct.path) >= 3
    assert scan(w, {direct.statement}) == tuple(r for r in rows if r.statement == direct.statement)
    assert s.stats["native_errors"]


def test_decorator_argument_pop_is_checked_before_binding():
    src = """def adapt(cb):
    def use(*xs,**kw):
        label=kw.pop('name',None)
        return cb(*xs,**kw)
    return use
@adapt
def good(x):pass
@adapt
def bad(*,name):pass
"""
    rows = build(src)[2]
    assert destinations(rows) == {"app.good"} and "packet-pop" in events(rows[0])


def test_protected_receiver_is_a_positional_operand():
    src = """def dec(fn):
    def wrapped(*args,**kw):return fn(*args,**kw)
    return wrapped
class Example:
    @dec
    def member(self,/,value):pass
    @dec
    def wrong(*,self):pass
"""
    _, _, rows = build(src)
    assert destinations(rows) == {"app.Example.member"}
    assert "wrapper-receiver" in events(rows[0])


def test_release_after_class_deletes_decorator_binding():
    src = """def adapt(cb):
    def invoke(self,x):return cb(self,x)
    return invoke
class Site:
    @adapt
    def use(self,x):pass
del adapt
"""
    _, _, rows = build(src)
    assert destinations(rows) == {"app.Site.use"}
    assert "delete-after-application" in events(rows[0])
    assert not build(src.replace("class Site:", "del adapt\nclass Site:"))[2]


def test_hidden_inner_and_rebound_callback_are_not_exports():
    src = """def adapter(fn):
    def unused():fn()
    def shown():pass
    return shown
@adapter
def target():pass
def swap(fn):
    def wrapper():fn()
    fn=target
    return wrapper
@swap
def original():pass
def mutated(fn):
    def wrapper(**kw):
        change(kw)
        return fn(**kw)
    return wrapper
@mutated
def untouched(**kw):pass
"""
    assert not build(src)[2]


def test_context_closure_released_factory_and_overrides():
    src = """def make(cb):
    def relay(*args,**kw):return cb(*args,**kw)
    return relay
def frozen(cb,**kwargs):
    def run(fn=cb,kw=kwargs):return fn(**kw)
    return run
def yes(x):pass
def no(x,y):pass
def alternate():pass
def drive():
    f=make(yes)
    f(1)
    g=make(no)
    g(1)
    k=frozen(yes,x=1)
    k()
    m=frozen(no,x=2)
    m()
    n=frozen(no,x=2)
    n(fn=alternate)
"""
    _, _, rows = build(src)
    assert {r.target for r in rows if r.family == "callback.factory"} == {"app.yes"}
    assert {r.target for r in rows if r.family == "callback.snapshot"} == {"app.yes"}


def test_bound_field_does_not_leak_between_instances():
    src = """def yes(x):pass
def no(x):pass
class Holder:
    def __init__(self,cb):self.cb=cb
    def fire(self):self.cb(1)
def drive():
    a=Holder(yes)
    b=Holder(no)
    a.fire()
"""
    _, _, rows = build(src)
    assert destinations(rows) == {"app.yes"}
    assert "carrier-call" in events(rows[0])
    assert not build(src.replace("    a.fire()", "    a.cb=no\n    a.fire()"))[2]
    assert not build(src.replace("    a.fire()", "    a.fire(3)"))[2]


def test_replaced_or_fake_operator_cannot_admit_a_stored_function():
    src = """def good(x):pass
class Holder:
    def __init__(self,cb):self.cb=cb
    def play(self):self.cb(1)
    def clear(self):self.cb=None
def exposed():return Holder(good)
"""
    assert not build(src)[2]
    assert not build(
        src.replace("def clear(self):self.cb=None", "def __getattribute__(self,key):pass")
    )[2]


RETURNED = """from functools import cached_property
class Base:
    @property
    def issued(self):
        user=self
        def inner(x):return user
        return inner
    @cached_property
    def saved(self):
        def reuse(x):return self
        return reuse
class Delivery(Base):
    def start(self):
        cb=self.issued
        cb(1)
        alias=cb
        alias(x=2)
        cb()
        self.saved(3)
def make(n):
    def release(x):return n*x
    return release
def invoke():
    return make(2)(3)
"""


def test_property_invocation_only_and_real_lexical_capture():
    w, _, rows = build(RETURNED)
    assert Counter(r.family for r in rows) == {
        "callback.property-return": 3,
        "callback.factory-return": 1,
    }
    for r in rows:
        assert isinstance(w.layout[r.statement][1], ir.IRCallStmt)
        assert "released-code" in events(r)
        if "property" in r.family:
            assert {"getter-read", "getter-install"} <= events(r)


def test_invalid_property_aliases_are_blocked():
    src = """class Host:
    @property
    def action(self):
        def invoke(arg):return self
        return invoke
    def process(self):
        chosen=self.action
        chosen(1)
"""
    assert len(build(src)[2]) == 1
    assert not build("def property(fn):return fn\n" + src)[2]
    assert not build(src.replace("chosen(1)", "chosen=None\n        chosen(1)"))[2]
    assert not build(src.replace("chosen(1)", "chosen.__code__=alternate\n        chosen(1)"))[2]
    assert not build(src.replace("chosen(1)", "chosen()"))[2]


def test_duplicate_ids_and_shadowed_import_cannot_enter():
    src = """from left import fn
from right import fn
def invoke(cb):return cb()
def start():invoke(fn)
"""
    assert not build(src, {"left.py": "def fn():pass\n", "right.py": "def fn():pass\n"})[2]


def test_route_addresses_are_rebuilt_with_full_steps():
    w, _, rows = build(RETURNED)
    row = rows[0]
    assert replay(w, row)
    forged = row._replace(path=(*row.path, Step("extra", row.statement, row.target)))
    assert not replay(w, forged)
    assert not replay(w, row._replace(gaps=()))
    assert not replay(w, row._replace(path=row.path[:-1]))
    skew = world(RETURNED, {"aaa.py": "def shift(z):return z+1\n"})
    clone = next(
        x for x in scan(skew) if (x.caller, x.target, x.span) == (row.caller, row.target, row.span)
    )
    assert native.identify(w, "callbackgraph", row) == native.identify(skew, "callbackgraph", clone)
