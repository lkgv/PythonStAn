"""Conditional callback delivery through aliases, closure cells and object fields."""

from dataclasses import replace

import pytest
from tests.soundness.indirection.test_variadic_use import emit
from tests.soundness.test_ordered_property_v31 import edges, run
from tests.soundness.test_widgets_v31 import make_world

from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.bound_callback import Scanner
from pythonstan.tcb_core.gates.witness_publication_v31 import current
from pythonstan.tcb_core.gates.witness_table_v31 import var

TARGET = """class Job:
    def submit(self, x, *, flag):
        return x

"""
LOCAL = """def relay(box):
    action = box.submit
    return action(1, flag=True)
"""
CLOSURE = """def maker(box):
    action = box.submit
    def relay(y):
        return action(y, flag=True)
    return relay
"""
MODULE = """action = signals.ready.submit
def dispatch():
    action(1, flag=True)
"""
FIELD = """class Host:
    def __init__(self, box):
        self.action = box.submit
    def relay(self, x):
        self.action(x, flag=True)
"""


def check(body, target=TARGET, prefix=False):
    w = make_world(target + body, "app", prefix=prefix)
    rows = [r for r in Scanner(w).scan() if r.target.endswith(".submit")]
    return w, rows


def ask(w, row):
    assert not native.reason(w, row) and native.signed_target(row)
    addr, st = native.identify(w, "bound", row)
    assert st[-1][0] == "bind"
    return addr.query()


@pytest.mark.parametrize(
    "body,k", [(LOCAL, "local"), (CLOSURE, "captured"), (MODULE, "module"), (FIELD, "field")]
)
def test_address(body, k):
    w, (r,) = check(body)
    assert r.family == "bound." + k
    req = ask(w, r)
    (event,) = emit(w, req).events.values()
    assert event.proof.request == 0 and not event.exact
    assert event.receiver.ident is event.proof.anchor is None
    assert not emit(w, req, closed={r.statement}).events
    assert not emit(w, req, exact={(r.statement, r.target)}).events
    u, call = w.layout[r.statement]
    assert not emit(w, req, known={var(u.scope_id, call.func_var)}).events
    source = next(step.site for step in r.path if step.operation == "bound-member")
    h, load = w.layout[source]
    assert not emit(w, req, known={var(h.scope_id, load.base_var)}).events
    assert not emit(w, replace(req, members=(*req.members[:2], "trace=" + "0" * 64))).events
    assert not emit(w, replace(req, subject="8.1.8.1")).events
    assert not emit(w, replace(req, scope="app.elsewhere")).events
    assert not emit(
        check(body.replace("box.submit", "box.other").replace("ready.submit", "ready.other"))[0],
        req,
    ).events
    w2, (r2,) = check(body, prefix=True)
    assert ask(w2, r2) == req
    assert len(emit(w2, req).events) == 1


@pytest.mark.parametrize("body", [LOCAL, CLOSURE, MODULE, FIELD])
@pytest.mark.parametrize(
    "target",
    [
        TARGET.replace("x, *, flag", "x, y, *, flag"),
        TARGET.replace("def submit", "@property\n    def submit"),
        TARGET.replace("def submit", "@unknown\n    def submit"),
        TARGET.replace("x, *, flag", "x, flag, /"),
    ],
)
def test_binder_or_descriptor(body, target):
    assert check(body, target)[1] == []


@pytest.mark.parametrize(
    "body",
    [
        LOCAL.replace("action =", "action = None\n    action ="),
        LOCAL.replace("return action", "return missing"),
        LOCAL.replace("1, flag=True", "*external"),
        CLOSURE.replace("relay(y)", "relay(y, action)"),
        CLOSURE.replace("return action", "action = fake\n        return action"),
        CLOSURE.replace("return relay", "action = None\n    return relay"),
        FIELD.replace("self.action =", "self.other ="),
        FIELD.replace("box.submit", "box.submit\n        self.action = None"),
        FIELD.replace("self.action(x", "self.action = 0\n        self.action(x"),
        "class Other: pass\n" + LOCAL.replace("action =", "box = Other()\n    action ="),
        "class Other: pass\n" + LOCAL.replace("box.submit", "Other().submit"),
        FIELD.replace("self.action =", "other.action ="),
        FIELD.replace("self.action(x", "other.action(x"),
        FIELD.replace("def __init__", "def stage"),
        FIELD.replace("self.action =", "self.action = other.submit\n        self.action ="),
        MODULE.replace("def dispatch():", "def dispatch(action):"),
    ],
)
def test_foreign_or_ambiguous_operand(body):
    assert check(body)[1] == []


def test_native_alias_no_feedback(tmp_path):
    w, (r,) = check(CLOSURE)
    prior = run(tmp_path, TARGET + CLOSURE)
    trial = run(tmp_path, TARGET + CLOSURE, ask(w, r))
    assert all((r.caller, r.target) in graph for graph in edges(trial, "HeuristicSeed"))
    assert edges(prior, "Exact") == edges(trial, "Exact")
    assert repr(prior.pt_solver._vals) == repr(trial.pt_solver._vals)
    assert dict(current(trial.pt_solver).metrics)["producer_accepted"] == 1
