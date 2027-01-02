"""Conditional external inputs never authorize a value, dispatch closure or silence."""

from __future__ import annotations
from collections import Counter
from dataclasses import replace
import pytest
from tests.soundness.test_widgets_v31 import make_world
from tests.soundness.test_ordered_property_v31 import run, edges
from pythonstan.tcb_core.gates.indirection_v31 import receiver_use as gate
from pythonstan.tcb_core.gates.witness_publication_v31 import current
from pythonstan.tcb_core.gates.witness_evidence_v31 import roots
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.options import FixpointPlan

RECORD = """class TagMixin:
    def __getattr__(self, field):
        return self[field]

class Payload(dict, TagMixin):
    pass

def subscribe(x):
    port(receive=receive, payload=Payload(count=x, full=True))

def receive(payload):
    return payload.count
"""
LAZY = """class Lazy:
    def __init__(self, fn, args, kw):
        self.fn = fn
        self.args = args
        self.kw = kw
    def read(self):
        return self.fn(*self.args, **self.kw)
    def __getattr__(self, key):
        return getattr(self.read(), key)

class Factory:
    def create(self, x, **kw):
        target = make(x, **kw)
        return target
    def assemble(self, flag, **kw):
        def use(x):
            if flag:
                out = self.create(x, **kw)
            else:
                out = Lazy(self.create, (x,), kw)
            return out
        return use

def show(target):
    return target.color
"""


def menus(src, extra=False):
    w = make_world(src, "app", prefix=extra)
    return w, list(gate.candidates(w))


def exercise(w, qs, **changes):
    ev = roots(w.units, (), (), None, (), (), w.tainted)
    engine = Search(w, replace(ev, **changes))
    cfg = FixpointPlan(
        queries=tuple(qs), positive_events=True, conditional_events=True, independent_stages=True
    )
    gate.release(engine, cfg)
    return engine


@pytest.mark.parametrize(
    "src,channel",
    [
        (RECORD, "mapping"),
        (LAZY, "proxy"),
        (RECORD.replace("payload.count", "getattr(payload, 'count', None)"), "mapping"),
        (LAZY.replace("target.color", "getattr(target, 'color')"), "proxy"),
    ],
)
def test_signed_receipt_renumbering(src, channel):
    w, [r] = menus(src)
    w2, [r2] = menus(src, True)
    assert r.supply.channel == channel and r.site != r2.site and r.query() == r2.query()
    for world in (w, w2):
        item = exercise(world, [r.query()])
        [e] = item.table.events.values()
        assert e.operation == "open_" + channel and len(e.proof.path) == 6
        assert (
            not e.exact
            and e.proof.request == 0
            and e.proof.anchor is None
            and e.proof.allocation is None
        )
        assert e.receiver.ident is None and not item.table.stop
        assert not exercise(world, []).table.events


@pytest.mark.parametrize("src", [RECORD, LAZY])
def test_no_authority_or_site_substitution(src):
    w, [r] = menus(src)
    q = r.query()
    forged = [
        replace(q, members=(q.members[0], "0" * 64)),
        replace(q, members=("app.Random", q.members[1])),
        replace(q, subject="8.1.8.9"),
        replace(q, subject="not-a-span"),
        replace(q, scope="app.unknown"),
        replace(q, members=()),
    ]
    n = exercise(w, forged)
    assert not n.table.events and n.table.count["forwarding_refused"] == len(forged)
    assert not exercise(w, [q], closed=frozenset({r.site})).table.events
    assert not exercise(w, [q], known=frozenset({var(r.origin, r.who)})).table.events
    assert len(exercise(w, [q, q]).table.events) == 1
    shifted, _ = menus("\n" + src)
    assert not exercise(shifted, [q]).table.events


@pytest.mark.parametrize(
    "a,b",
    [
        ("payload.count", "payload.unknown"),
        ("payload.count", "payload.items"),
        ("payload.count", "getattr(payload, user_name)"),
        ("payload.count", "getattr(payload, 'count', 1, 2)"),
        ("return self[field]", "return other[field]"),
        ("return self[field]", "return self['constant']"),
        ("def __getattr__(self, field):", "def __getattr__(self, field, required):"),
        (
            "def __getattr__(self, field):",
            "def __getattr__(self, field):\n        field = 'present'",
        ),
        ("dict, TagMixin", "object, TagMixin"),
        ("    pass", "    count = 42"),
        ("    pass", "    def __getattribute__(self,k): return k"),
        ("    pass", "    def __new__(cls): return object()"),
        ("    pass", "    def __init__(self): pass"),
        ("    pass", "    def __getitem__(self, k): return 0"),
        ("payload=Payload", "record=Payload"),
        ("payload=Payload(count=x, full=True)", "payload=Payload(extra=x)"),
        ("def receive(payload):", "def receive(payload):\n    payload = None"),
        ("def subscribe(x):", "def subscribe(x, Payload):"),
        ("payload.count", "payload.__class__"),
    ],
)
def test_record_contradiction(a, b):
    assert a in RECORD
    assert not menus(RECORD.replace(a, b))[1]


@pytest.mark.parametrize(
    "a,b",
    [
        ("self.read(), key", "self.read(), 'text'"),
        ("self.read(), key", "other.read(), key"),
        ("self.read(), key", "self.read(1), key"),
        ("return getattr(self.read(), key)", "return other(self.read(), key)"),
        ("def read(self):", "def read(self, missing):"),
        ("def __init__(self, fn, args, kw):", "def __init__(self, fn, args, kw, missing):"),
        ("self.create, (x,)", "self.other, (x,)"),
        ("self.create, (x,)", "self.create, (flag,)"),
        ("self.create, (x,), kw", "self.create, (x,), extras"),
        ("self.create(x, **kw)", "self.create(flag, **kw)"),
        ("self.create(x, **kw)", "self.create(x, **other)"),
        ("def create(self, x, **kw):", "def create(self, x, y, **kw):"),
        ("def show(target):", "def show(target):\n    target = other"),
        ("return target.color", "return item.color"),
        ("return target.color", "return target.read"),
        ("return target.color", "return target.__class__"),
        ("return target\n", "return unrelated\n"),
        ("return out", "return x"),
        ("def __getattr__(self, key):", "def __getattr__(self, key, required):"),
    ],
)
def test_proxy_contradiction(a, b):
    assert a in LAZY
    assert not menus(LAZY.replace(a, b))[1]


@pytest.mark.parametrize(
    "src,host,to", [(LAZY, "show", "Lazy.__getattr__"), (RECORD, "receive", "TagMixin.__getattr__")]
)
def test_native_heap_and_exact_unchanged(tmp_path, src, host, to):
    _, [rec] = menus(src)
    initial = run(tmp_path, src)
    after = run(tmp_path, src, rec.query())
    assert edges(initial, "Exact") == edges(after, "Exact")
    assert repr(initial.pt_solver._vals) == repr(after.pt_solver._vals)
    assert all(("app." + host, "app." + to) in g for g in edges(after, "HeuristicSeed"))
    meters = Counter(dict(current(after.pt_solver).metrics))
    assert meters["forwarding_attempts"] == 1
    assert meters["forwarding_covered"] + meters["forwarding_accepted"] == 1
