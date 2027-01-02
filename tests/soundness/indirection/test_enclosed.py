"""Captured cells preserve the statement, solver scope and public caller."""

from dataclasses import replace

import pytest
from tests.soundness.indirection.test_variadic_use import emit
from tests.soundness.test_ordered_property_v31 import edges, run
from tests.soundness.test_widgets_v31 import make_world

from pythonstan.tcb_core.gates.indirection_v31.enclosed import Scanner
from pythonstan.tcb_core.gates.witness_table_v31 import var

TEXT = """class Base:
    def hook(self, x): return x
    def visit(self, rows):
        out = [self.hook(x) for x in rows]
        return out

class Sub(Base):
    def hook(self, x): return x + 1
"""


def choices(src=TEXT):
    w = make_world(src, "app")
    return w, {
        x.option.member.scope.qualname: (x, x.identify(w)[0].query()) for x in Scanner(w).scan()
    }


def test_ir_host_and_outer_identity():
    w, rows = choices()
    assert set(rows) == {"app.Base.hook", "app.Sub.hook"}
    x, q = rows["app.Sub.hook"]
    assert q.scope == "app.Base.visit" and x.unit.is_comprehension
    assert x.unit.eager_call_owner == x.host.scope_id
    table = emit(w, q)
    assert len(table.events) == 1 and not table.values
    e = next(iter(table.events.values()))
    assert not e.exact and e.host == x.unit.scope_id and e.site == x.site.call.stmt_id
    assert e.proof.anchor is None and e.receiver.ident is None
    assert not emit(w, q, q).events
    assert not emit(w, q, closed=frozenset({e.site})).events
    for u in (x.root, x.unit):
        assert not emit(w, q, known=frozenset({var(u.scope_id, "self")})).events


@pytest.mark.parametrize(
    "bad",
    [
        TEXT.replace("for x in rows", "for self in rows"),
        TEXT.replace("self.hook(x)", "self.hook(x, x)"),
        TEXT.replace("self.hook(x)", "self.hook(*x)"),
        TEXT.replace("self.hook(x)", "other.hook(x)"),
        TEXT.replace("out = [", "self = rows[0]\n        out = ["),
        TEXT.replace("def visit", "@staticmethod\n    def visit"),
    ],
)
def test_reject_shadowing_bad_arity_and_unproved_input(bad):
    assert not choices(bad)[1]


def test_addresses_and_replay():
    w, rows = choices()
    x, q = rows["app.Sub.hook"]
    assert not emit(w, replace(q, scope="app.Base.hook")).events
    assert not emit(w, replace(q, subject="1.0.1.1")).events
    assert not emit(w, replace(q, members=q.members[:2] + ("trace=" + "0" * 64,))).events
    assert not emit(make_world(TEXT.replace("self.hook(x)", "self.hook(x,x)"), "app"), q).events
    assert not emit(make_world(TEXT, "app", tainted={"app"}), q).events
    assert emit(make_world(TEXT, "app", prefix=True), q).events


def test_deferred_ownership():
    src = TEXT.replace(
        "out = [self.hook(x) for x in rows]\n        return out",
        "def inner(x):\n            return self.hook(x)\n        return inner",
    )
    w, rows = choices(src)
    x, q = rows["app.Sub.hook"]
    assert x.unit.eager_call_owner is None
    assert q.scope == "app.Base.visit.<locals>.inner"
    assert emit(w, q).events


def test_native_eager_call_is_conditional(tmp_path):
    _, rows = choices()
    _, q = rows["app.Sub.hook"]
    cold = run(tmp_path, TEXT)
    warm = run(tmp_path, TEXT, q)
    assert edges(warm, "Exact") == edges(cold, "Exact")
    pair = ("app.Base.visit", "app.Sub.hook")
    assert pair not in edges(cold, "HeuristicSeed")[1]
    assert pair in edges(warm, "HeuristicSeed")[1]
