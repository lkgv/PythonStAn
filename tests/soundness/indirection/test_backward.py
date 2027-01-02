"""An indirect invocation must have one common, source-backed binding chain."""

import pytest
from tests.soundness.indirection.fixture import world

from pythonstan.tcb_core.gates.indirection_v31.backward import Search
from pythonstan.tcb_core.gates.witness_routes_v31 import identify, reason, signed_target

HEAD = """def invoke(action, *args, **kw):
    return action(*args, **kw)
def take(x, /, *, z): return x, z
def pair(x,y): return x+y
def single(x): return x
"""


def routes(text, modules=None, **kw):
    w = world(text, modules)
    scan = Search(w, **kw)
    out = scan.scan()
    for row in out:
        assert row.level == "conditional" and "caller-reachability" in row.gaps
        assert signed_target(row) and not reason(w, row)
        assert any(s.operation == "actual" for s in row.path)
    return w, out, scan


def targets(text, *args, **kw):
    return {r.target for r in routes(text, *args, **kw)[1]}


@pytest.mark.parametrize(
    "args,good",
    [
        ("take,1,z=2", True),
        ("take,x=1,z=2", False),
        ("take,1,2", False),
        ("take,1", False),
        ("take,1,z=2,q=0", False),
        ("take,1,**{'z':2}", True),
        ("take,1,z=2,**{'z':2}", False),
        ("take,1,**{9:2}", False),
        ("take,*(1,),z=2", True),
        ("take,*(1,2),z=2", False),
        ("take", False),
        ("take, *unknown, z=1", False),
        ("take, 1, **unknown", False),
    ],
)
def test_packed_binds(args, good):
    assert ("app.take" in targets(HEAD + f"invoke({args})\n")) == good


def test_never_mix_callers():
    a = HEAD + "invoke(pair,0)\ninvoke(single,1,2)\ninvoke(take,4,5)\n"
    assert not targets(a)
    assert targets(a + "invoke(pair,2,1)\n") == {"app.pair"}


def test_carried_closure_shape():
    a = (
        HEAD
        + """def delegate(g,*a,**kw):
    return invoke(g,*a,**kw)
def extra(h,val):
    return delegate(h,val,z=8)
extra(take,1)
extra(pair,1)
"""
    )
    assert targets(a) == {"app.take"}
    assert not targets(a, depth=2)
    w, rows, scan = routes(a)
    assert scan.stats["depth_3"]
    assert tuple(Search(w).scan(focus={rows[0].statement})) == rows
    assert not Search(w).scan(focus=set())


@pytest.mark.parametrize(
    "op", ["kw.clear()", "kw['z']=1", "g(kw)", "tmp=kw", "kw={}", "args=(1,2)", "del kw"]
)
def test_escape_or_mutate(op):
    assert not targets(
        HEAD.replace("return action", op + "\n    return action") + "invoke(take,1,z=1)\n"
    )


def test_actual_as_first_parameter():
    s = (
        HEAD
        + """def intermediary(callback):
    return invoke(callback,2,z=True)
intermediary(take)
intermediary(pair)
"""
    )
    assert targets(s) == {"app.take"}


def test_dynamic_class():
    s = """from external.loader import symbol_by_name
class A:
    def __init__(self, arg): pass
class B:
    def __init__(self, arg, other): pass
def load(name,*args,**kw):
    return symbol_by_name(name)(*args,**kw)
load('app:A',1)
load('app:B',2)
load('app:C',1)
"""
    assert targets(s) == {"app.A.__init__"}


def test_local_loader_name_has_no_special_meaning():
    s = """class A:
    def __init__(self): pass
def symbol_by_name(name): return None
def load(name): return symbol_by_name(name)()
load('app:A')
"""
    assert not targets(s)


def test_method_kind():
    s = (
        HEAD
        + """class Handler:
    def __call__(self, x): return x
    def f(self,x,y): return x
    def other(self,x): return x
invoke(Handler(),1)
invoke(Handler().f,1)
invoke(Handler().other,1)
"""
    )
    assert targets(s) == {"app.Handler.__call__", "app.Handler.other"}


def test_cross_module_grandcaller():
    app = """from pkg.bridge import invoke as emit
def f(x): pass
def g(x,y): pass
emit(f, 1)
emit(g, 2)
"""
    assert targets(app, {"pkg/__init__.py": "", "pkg/bridge.py": HEAD}) == {"app.f"}


def test_dependent_registry():
    s = (
        HEAD
        + """TABLE={'a':single,'b':pair}
def route(key,x):
    return TABLE[key](x)
route('a',1)
route('b',2)
"""
    )
    assert targets(s) == {"app.single"}


def test_no_stale_name():
    assert not targets(
        HEAD.replace("return action", "action=None\n    return action") + "invoke(single,2)\n"
    )


def test_search_is_bounded_and_does_not_synthesize_activations():
    s = HEAD + "invoke(pair,0,1)\ninvoke(single,42)\n"
    assert not targets(s, depth=0)
    assert len(targets(s, width=1)) == 1
    assert not targets(HEAD)
    assert not targets(HEAD + "def reentrant(fn): return reentrant(fn) and fn(3)\n")


def test_addresses_stable():
    s = HEAD + "invoke(take,2,z=4)\n"

    def row(modules):
        w, out, _ = routes(s, modules)
        assert len(out) == 1
        return identify(w, "backward", out[0])

    assert row({}) == row({"aaa.py": "def e(i): return i(8)\nz=e(abs)\n"})
