"""An optional lookup is distinct from a closed operand or guaranteed missing key."""

from dataclasses import replace

import pytest
from tests.soundness.indirection.test_variadic_use import emit
from tests.soundness.test_ordered_property_v31 import edges, run
from tests.soundness.test_widgets_v31 import make_world

from pythonstan.tcb_core.gates.indirection_v31 import lookup
from pythonstan.tcb_core.gates.witness_table_v31 import var

SRC = """class Box:
    def __getattr__(self, name): return 1

def read(x, name):
    return getattr(x, "key", None)
"""

DICT = """class Routes(dict):
    def __missing__(self,key):return 1

def read(x,name):
    return x[name]
"""
PROP = """class Box:
    @property
    def key(self):
        return 2

def read(x,name):
    return hasattr(x,"key")
"""


def scan(src):
    w = make_world(src, "app")
    s = lookup.Scanner(w)
    rows = [(r, lookup.identify(w, r)[0].query()) for r in s.scan()]
    return w, rows


@pytest.mark.parametrize(
    "source",
    [
        SRC,
        PROP,
        DICT,
        SRC.replace('getattr(x, "key", None)', "x.key"),
        SRC.replace('getattr(x, "key", None)', "hasattr(x, name)"),
    ],
)
def test_weak_only_and_exact_address(source):
    w, [(r, q)] = scan(source)
    assert len(r.steps()) >= 4 and q.members[0] == "path=lookup"
    assert not emit(w, q, q).events
    assert not emit(w, replace(q, scope="app.read2")).events
    bad = replace(q, members=q.members[:2] + ("trace=" + "a" * 64,))
    assert not emit(w, bad).events
    assert not emit(w, q, known=frozenset({var(r.need.owner.scope_id, "x")})).events
    assert not emit(w, q, closed=frozenset({r.need.op.stmt.stmt_id})).events
    tab = emit(w, q)
    assert len(tab.events) == 1 and not tab.values and not tab.links
    item = next(iter(tab.events.values()))
    assert item.site == r.need.op.stmt.stmt_id and item.target == r.member.scope.scope_id
    assert item.receiver.ident is None and not item.exact and item.proof.anchor is None


@pytest.mark.parametrize(
    "source",
    [
        SRC.replace("read(x, name)", "read(x, name, getattr)"),
        SRC.replace("self, name", "self, name, extra"),
        SRC.replace('"key"', "0"),
        SRC.replace('"key", None', '"key", None, False'),
        SRC.replace("class Box:", "class Box:\n    key = 8"),
        SRC.replace('getattr(x, "key", None)', 'getattr(x, "key", opt=None)'),
        "from elsewhere import *\n" + SRC,
        DICT.replace("Routes(dict)", "Routes"),
        DICT.replace("def __missing__", "def __getitem__(self, key):return 0\n    def __missing__"),
        DICT.replace("dict", "list"),
        "dict=object\n" + DICT,
        PROP.replace('"key"', '"other"'),
        PROP.replace("def key(self)", "def key(self, k)"),
    ],
)
def test_decline_when_a_required_link_is_missing(source):
    assert not scan(source)[1]


def test_native_fallback_preserves_direct_edge(tmp_path):
    _, [(_, q)] = scan(SRC)
    cold = run(tmp_path, SRC)
    out = run(tmp_path, SRC, q)
    assert edges(cold, "Exact") == edges(out, "Exact")
    assert ("app.read", "app.Box.__getattr__") in edges(out, "HeuristicSeed")[1]
    assert ("app.read", "app.Box.__getattr__") not in edges(cold, "HeuristicSeed")[1]
