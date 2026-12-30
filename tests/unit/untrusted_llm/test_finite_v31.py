"""Synthetic programs for the deterministic, single-entry static proof checker."""

import pytest
from scripts.v31.finite_trials import project

from pythonstan.tcb_core.gates.finite_v31 import prove


def analyze(tmp_path, source, budget=4096):
    (tmp_path / "app.py").write_text(source)
    return prove(tmp_path, "app", "start", fuel=budget)


def test_checked_alias_and_partial_replay(tmp_path):
    program = """
from functools import partial
class Source:
    def apply(self, k, val):
        return k + val
class Other:
    def apply(self, k, val):
        return k - val
def build():
    items = (("EaSt", Source()), ("west", Other()))
    data = {}
    alias = data
    for k, impl in items:
        slot = alias.setdefault(k.lower(), [])
        slot.append(partial(impl.apply, 4))
    return data
def select(d, k):
    return d[k][0](7)
def start():
    return select(build(), "east")
"""
    a, why = analyze(tmp_path, program)
    assert not why and a.loop_steps == 2
    assert a == analyze(tmp_path, program)[0]
    assert ("app.select", "app.Source.apply") in {(u, v) for u, v, _ in a.calls}
    wrong = ("app.select", "app.Other.apply")
    ext = ("outside.app", "app.Other.apply")
    assert project({wrong, ext}, a) == {ext, *((u, v) for u, v, l in a.calls)}
    b, _ = analyze(tmp_path, program.replace('"east"', '"west"'))
    assert b.digest != a.digest and wrong in project(set(), b)
    assert analyze(tmp_path, program, a.steps - 1) == (None, "fuel exhausted")
    assert analyze(tmp_path, program, a.steps) == (a, None)


def test_virtual_dispatch_and_methodcaller(tmp_path):
    source = """
from operator import methodcaller
class Parent:
    @classmethod
    def finish(cls,v):
        return methodcaller("f",v)(cls())
    def f(self,val):
        return 0
class Child(Parent):
    def f(self,val):
        return val
def start():
    return Child.finish(2)
"""
    proof, _ = analyze(tmp_path, source)
    assert ("app.Parent.finish", "app.Child.f") in project(set(), proof)
    assert "app.Parent.f" not in proof.scopes


def test_two_instances_and_overwrite(tmp_path):
    source = """
class Box: pass
def on():
    return 1
def off():
    return 0
def start():
    a, b = Box(), Box()
    setattr(b, "fn", off)
    alias = a
    i = 0
    while i < 2:
        if i == 0:
            alias.fn = off
        else:
            object.__setattr__(a, "fn", on)
        i += 1
    return object.__getattribute__(alias, "fn")()
"""
    proof, reason = analyze(tmp_path, source)
    assert not reason and len(proof.writes) == 3
    assert project(set(), proof) == {("app.start", "app.on")}


def test_dictionary_comprehension_and_bound_methods(tmp_path):
    source = """
class A:
    tag = "red"
    def read(self): return 1
class B:
    tag = "blue"
    def read(self): return 2
def start():
    values = (A(), B())
    t = {f"p{v.tag}": v.read for v in values if isinstance(v, B)}
    return t["pblue"]()
"""
    cert, _ = analyze(tmp_path, source)
    assert project(set(), cert) == {("app.start", "app.B.read")}


def test_membership_calls_the_user_protocol(tmp_path):
    src = """
class Token:
    def __init__(self,n): self.n = n
    def __eq__(self,x): return x.n == self.n
class Bag:
    def __iter__(self): return iter((Token(9),))
def found(): return True
def start():
    if Token(9) in Bag():
        return found()
    return False
"""
    proof, _ = analyze(tmp_path, src)
    assert {"app.Bag.__iter__", "app.Token.__eq__", "app.found"} <= set(proof.scopes)


@pytest.mark.parametrize(
    "source",
    [
        "import os\ndef start(): return os.getenv('anything')",
        "class T:\n    def __getattr__(self,k): return 3\ndef start(): return T().x",
        "class T:\n    def __setattr__(self,k,v): pass\ndef start(): return T()",
        "class T:\n    @property\n    def x(self): return 1\ndef start(): return T().x",
        "def start(x: int): return 1",
        "def start():\n    while True: pass",
        "def f(): return 1\ndef start():\n    f()\n    return missing()",
        "def start(): return start()",
        "def start():\n    if False: yield 3\n    return 1",
        "def value(): return 2\ndef start():\n    x=value()\n    value=5\n    return x",
        "class T:\n    def __new__(cls): return 3\ndef start(): return T()",
        "class T(metaclass=type): pass\ndef start(): return T()",
        "def start():\n    global s\n    s=3",
        "def start(): return 'a' * 1000000",
        "def start(): return (lambda x: x)(7)",
        "def start(): return {}['nonexistent']",
    ],
)
def test_any_unknown_abandons_entire_proof(tmp_path, source):
    proof, reason = analyze(tmp_path, source)
    assert proof is None and reason
    assert project({("old", "call")}, proof) == {("old", "call")}


def test_project_cannot_shadow_intrinsics(tmp_path):
    (tmp_path / "operator.py").write_text("methodcaller=1")
    proof, reason = analyze(tmp_path, "from operator import methodcaller\ndef start(): return 1")
    assert not proof and reason == "shadowed intrinsic"


def test_never_import_or_run_user_code(tmp_path):
    path = tmp_path / "forbidden"
    program = f"def start():\n    return open({str(path)!r},'w')"
    assert analyze(tmp_path, program)[0] is None and not path.exists()
