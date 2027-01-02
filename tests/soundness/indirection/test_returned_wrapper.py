"""Non-closing descriptor calls through a returned local wrapper."""

from dataclasses import replace

import pytest
from tests.soundness.indirection.test_variadic_use import emit
from tests.soundness.test_widgets_v31 import make_world

from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.returned_wrapper import Scanner
from pythonstan.tcb_core.gates.witness_table_v31 import var

SOURCE = """from functools import wraps as meta

def envelope(f):
    @meta(f)
    def step(*a, **kw):
        return f(*a, **kw)
    return step

class Task:
    def run(self, x, **options):
        self.invoke(x, **options)
    def invoke(self, x):
        pass

class Batch(Task):
    @envelope
    def invoke(self, x):
        return x

class Different:
    @envelope
    def invoke(self, x):
        return x
"""


def make(source=SOURCE, *, prefix=False):
    world = make_world(source, "jobs", prefix=prefix)
    return world, Scanner(world).scan()


def test_physical_assignment():
    w, rows = make()
    (r,) = rows
    assert (r.caller, r.target) == ("jobs.Task.run", "jobs.envelope.<locals>.step")
    assert not native.reason(w, r) and native.signed_target(r)
    assert r.level == "conditional"
    a, steps = native.identify(w, "wrapped", r)
    assert {st[0] for st in steps} >= {"metadata", "capture", "return-wrapper", "bind", "shape"}
    req = a.query()
    (e,) = emit(w, req).events.values()
    assert not e.exact and e.receiver.ident is None and e.proof.anchor is None
    assert len(emit(make(prefix=True)[0], req).events) == 1
    assert not emit(w, req, closed={r.statement}).events
    assert not emit(w, req, exact={(r.statement, r.target)}).events
    assert not emit(w, req, polluted={"jobs"}).events
    for op, sid, _ in r.path:
        if op == "apply":
            assert not emit(w, req, closed={sid}).events
        if op == "virtual-member":
            host, read = w.layout[sid]
            assert not emit(w, req, known={var(host.scope_id, read.base_var)}).events
    assert not emit(w, replace(req, subject="1.1.1.1")).events
    assert not emit(make(SOURCE.replace("return x", "return 1"))[0], req).events


@pytest.mark.parametrize(
    "change",
    [
        SOURCE.replace("from functools", "from vine.utils"),
        SOURCE.replace("    @meta(f)\n", ""),
        SOURCE.replace("self.invoke(x, **options)", "self.invoke(x)"),
        SOURCE.replace("def step(*a, **kw):", "def step(*a, **kw):\n        if not a: return None"),
    ],
)
def test_supported_changes(change):
    w, (row,) = make(change)
    address, _ = native.identify(w, "wrapped", row)
    assert len(emit(w, address.query()).events) == 1


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("functools", "untrusted"),
        ("wraps as meta", "something as meta"),
        ("@meta(f)", "@meta(other)"),
        ("@meta(f)", "@meta(f)\n    @meta(f)"),
        ("return step", "return f"),
        ("return step", "return decorate(step)"),
        ("return step", "step = other\n    return step"),
        ("return f(*a, **kw)", "return other(*a, **kw)"),
        ("envelope(f):", "envelope(f,g):"),
        ("@envelope", "@envelope(other)"),
        ("@envelope", "@envelope\n    @envelope"),
        ("class Batch(Task):", "class Batch:"),
        ("    @envelope", "    envelope = unrelated\n    @envelope"),
        ("    @meta(f)", "    f = foreign\n    @meta(f)"),
        ("self.invoke(x, **options)", "other.invoke(x, **options)"),
        ("self.invoke(x, **options)", "self.invoke(x, **unknown)"),
        ("def step(*a, **kw):", "def step():"),
        ("def step(*a, **kw):", "async def step(*a, **kw):"),
        ("def step(*a, **kw):", "def step(*a, **kw):\n        yield f"),
        ("        self.invoke", "        self=other\n        self.invoke"),
    ],
)
def test_no_shortcut(old, new):
    assert old in SOURCE
    assert not make(SOURCE.replace(old, new))[1]
