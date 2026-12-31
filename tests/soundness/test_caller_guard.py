"""The source condition and the solver discharge are separate obligations."""
from __future__ import annotations

import pytest

from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q, FixpointPlan
from tests.soundness.test_verified_dispatch import report, solve

SCALAR = """class Box:
    def act(self): return 3

def choose(flag, default):
    if flag:
        return default
    out = Box()
    return out

def safe(flag, missing):
    value = choose(flag=flag, default=missing)
    if value is missing:
        raise ValueError()
    return value
x = safe(unknown, None).act()
"""
PAIR = """class Box:
    def act(self): return 3

def choose(flag, default):
    if flag:
        return default
    out = Box()
    return (None, out)

def safe(flag, missing):
    pair = (None, missing)
    _, value = choose(flag=flag, default=pair)
    if value is missing:
        raise ValueError()
    return value
x = safe(unknown, None).act()
"""


def ask(index, sentinel="missing", target="choose", caller="safe"):
    q = Q("example." + target, K.SENTINEL, "default", ("example." + caller, str(index), sentinel))
    return FixpointPlan(queries=(q,), stage_one=False)


@pytest.mark.parametrize("source,index", [(SCALAR, -1), (PAIR, 1)])
@pytest.mark.parametrize("local", [False, True])
def test_discharge_and_revoke(tmp_path, source, index, local):
    out = solve(tmp_path, source, ask(index), local)
    s = out.pt_solver
    raw, public, links = report(out)
    assert s.contracts.counters["sentinel_checked"] == s.contracts.counters["sentinel_guard"] == 1
    [(cert, _, e)] = links
    assert s.contracts.owned[cert].write.family == K.SENTINEL.value
    assert e.callee_qualname == "example.Box.act" and raw and public
    s.invalidate_certificate(cert)
    assert s.settled_publication() and not list(s.contracts.supported_edges(s))


@pytest.mark.parametrize("source,plan", [
    (PAIR, ask(-1)), (PAIR, ask(0)), (PAIR, ask(2)), (PAIR, ask("01")),
    (SCALAR, ask(-1, "another")), (SCALAR, ask(-1, caller="other")),
    (SCALAR.replace("return out", "return flag"), ask(-1)),
    (SCALAR.replace("default=missing", "default=None"), ask(-1)),
    (SCALAR.replace("if value is", "if value =="), ask(-1)),
    (SCALAR.replace("if value is", "missing = 1\n    if value is"), ask(-1)),
    (SCALAR.replace(
        "flag, missing):", "flag):").replace("unknown, None", "unknown"), ask(-1)),
    (SCALAR.replace("    return value", "    return missing"), ask(-1)),
    (SCALAR.replace("x = safe", "choose = alternate\nx = safe"), ask(-1)),
    (SCALAR.replace("out = Box()", "out = imported()"), ask(-1)),
    (SCALAR.replace("out = Box()", "out = Box()\n    yield out"), ask(-1)),
    (SCALAR.replace("def choose", "@wrap\ndef choose"), ask(-1)),
    (PAIR.replace("_, value", "value, value"), ask(1)),
    (PAIR.replace("return (None, out)", "return (out, None)"), ask(1)),
    (PAIR.replace("pair = (None, missing)", "pair = (missing, None)"), ask(1)),
    (PAIR.replace("default=pair", "default=other"), ask(1)),
])
def test_conditional_evidence_alone_cannot_publish(tmp_path, source, plan):
    out = solve(tmp_path, source, plan, False)
    assert not report(out)[2]
    assert not out.pt_solver.contracts.owned
