"""A call needs an actual path to the invoked formal, not just an arity match."""

from dataclasses import replace

import pytest
from tests.soundness.indirection.test_variadic_use import emit
from tests.soundness.test_widgets_v31 import make_world

from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.handoff import Scanner
from pythonstan.tcb_core.gates.witness_table_v31 import var

SOURCE = """class Box:
    def consume(self, data, *, hook):
        hook(data, mode=1)
class Plan:
    def dispatch(self):
        destination = self.state.box
        def forward(value, action):
            destination.consume(value, hook=action)
        forward(1, self.save)
    def save(self, value, mode):
        return value
class Other(Plan):
    def save(self, value, mode):
        return value + 1
class Bad(Plan):
    def save(self, value):
        return value
class Stranger:
    def save(self, value, mode):
        return value
"""


def example(source=SOURCE):
    w = make_world(source, "app")
    return w, Scanner(w).scan()


def request(w, r):
    a, steps = native.identify(w, "handoff", r)
    assert native.signed_target(r) and not native.reason(w, r)
    assert steps[-1][0] == "bind"
    return a.query()


def test_handoff():
    w, rows = example()
    assert {r.target for r in rows} == {"app.Plan.save", "app.Other.save"}
    for row in rows:
        assert row.caller == "app.Box.consume"
        q = request(w, row)
        (e,) = emit(w, q).events.values()
        assert not e.exact and e.proof.anchor is None and e.receiver.ident is None
        assert sum(s.operation == "bind" for s in row.path) == 3
        assert sum(s.operation == "field-bridge" for s in row.path) == 2
        assert not emit(w, q, closed={row.statement}).events
        assert not emit(w, q, exact={(row.statement, row.target)}).events
        assert not emit(w, q, polluted={"app"}).events
        for step in row.path:
            if step.operation == "transfer":
                assert not emit(w, q, closed={step.site}).events
            if step.operation in ("capture-member", "receiver", "field-bridge"):
                u, read = w.layout[step.site]
                raw = read.target if step.operation == "field-bridge" else read.base_var
                assert not emit(w, q, known={var(u.scope_id, raw)}).events
        altered = replace(q, members=(*q.members[:2], "trace=" + "a" * 64))
        assert not emit(w, altered).events
        full = make_world(SOURCE, "app", prefix=True)
        assert len(emit(full, q).events) == 1


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("value, mode):", "value, mode, other):"),
        ("hook=action", "other=action"),
        ("forward(1, self.save)", "forward(self.save, 1)"),
        ("forward(1, self.save)", "forward(1, self.save, action=2)"),
        ("forward(1, self.save)", "forward(*args, action=self.save)"),
        ("hook(data, mode=1)", "hook(data, mode=1, other=2)"),
        ("        hook(data", "        hook=foreign\n        hook(data"),
        ("        forward(1,", "        forward=foreign\n        forward(1,"),
        ("        def forward", "        @foreign\n        def forward"),
        ("    def dispatch", "    @foreign\n    def dispatch"),
        ("    def consume", "    @foreign\n    def consume"),
        ("        def forward", "        destination=other\n        def forward"),
        ("self.save)", "other.save)"),
        ("hook=action", "hook=foreign"),
        ("self.save)", "self.unknown)"),
    ],
)
def test_no_alias_shortcut(a, b):
    assert a in SOURCE
    assert not example(SOURCE.replace(a, b))[1]


def test_rebuild():
    w, rows = example()
    chosen = next(r for r in rows if r.target.endswith("Plan.save"))
    req = request(w, chosen)
    changed = make_world(SOURCE.replace("return value", "return other"), "app")
    assert not emit(changed, req).events


def test_direct_no_helper():
    w, rows = example(
        SOURCE.replace("forward(1, self.save)", "destination.consume(1, hook=self.save)")
    )
    assert len(rows) == 2
    assert all(sum(s.operation == "bind" for s in r.path) == 2 for r in rows)
    assert len(emit(w, *(request(w, r) for r in rows)).events) == 2
