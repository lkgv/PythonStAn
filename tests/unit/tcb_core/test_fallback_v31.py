"""Counterexamples for typed input-or-tuple normal results."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.tcb_core.gates.fallback_v31 import Proposal, origins, verify
from pythonstan.tcb_core.gates.tuple_results_v31 import definitions

BODY = """def read(key, d, x=False, y=False):
    if x and y:
        d = (d, None, None)
    elif x or y:
        d = (d, None)
    while True:
        with scope():
            if empty():
                return d
        try:
            value = retrieve(key)
        except OSError:
            continue
        break
    if x and y:
        return (key, value, other)
    else:
        return (key, value)
"""


def make(text=BODY):
    return Proposal(next(definitions("p", text))[0], (("x", False), ("y", False)), "d", 2)


def test_all_active_returns_preserve_pass_through_or_exact_display():
    p = make()
    proof = verify(BODY, p)
    assert proof and len(proof.displays) == len(proof.passthrough) == 1
    assert proof.passthrough[0][0] == 9 and proof.displays[0].exit[0] == 18
    [origin] = origins(BODY, p, 1)
    assert origin[0] == 11
    assert origins(BODY, p, 0) is None


def test_formal_must_be_stable_only_inside_assumed_branch():
    q = make()
    for when in [(), (("x", False),), (("x", True), ("y", True)), (("x", False), ("y", True))]:
        assert verify(BODY, replace(q, when=when)) is None


@pytest.mark.parametrize(
    "item",
    [
        "d = other",
        "del d",
        "x = 1",
        "y += 1",
        "d, k = data",
        "if spare: d = value",
        "try: pass\n    except Exception as d: pass",
        "with callback() as d: pass",
        "for d in maybe: pass",
        "import module as d",
        "from pkg import d",
        "if (d := task()): pass",
        "exec(text)",
        "if bad: return (key, value, other)",
        "if bad: return [key, value]",
        "if bad: return (*seq,)",
        "if bad: return value",
        "if bad: return",
        "if bad: yield key",
        "async def f(): pass",
        "class T: pass",
        "match z:\n        case ('v', d): pass",
        "assert locals()",
        "raise err from frame.f_back",
    ],
)
def test_refusal_rebind_exotic_syntax_or_nonuniform_exit(item):
    src = BODY.replace("    while True:", "    " + item + "\n    while True:")
    assert verify(src, make(src)) is None


@pytest.mark.parametrize(
    "changes",
    [
        dict(formal="invalid"),
        dict(formal="x"),
        dict(formal=1),
        dict(formal="key"),
        dict(width=1),
        dict(width=2.0),
        dict(width=True),
        dict(width=3),
        dict(width=33),
        dict(when=(("x", 0),)),
        dict(when=(("x", False), ("x", False))),
        dict(when=((1, False),)),
        dict(when=("x",)),
        dict(when=[("x", False)]),
        dict(when=(("x", False), ("z", False))),
        dict(body=None),
    ],
)
def test_forgeries(changes):
    assert verify(BODY, replace(make(), **changes)) is None


def test_digest_and_body_names_are_required():
    assert verify(BODY + "\n", make()) is None
    assert verify(BODY, replace(make(), body=replace(make().body, line=True))) is None
    assert verify(BODY, replace(make(), body=replace(make().body, name="wrong"))) is None


@pytest.mark.parametrize(
    "change",
    [
        "    if other: value = 9\n",
        "    import other as value\n",
        "    try: pass\n    except Exception as value: pass\n",
        "    value: str\n",
        "    for value in items: pass\n",
    ],
)
def test_width_can_survive_losing_the_value_origin(change):
    src = BODY.replace("    while True:", change + "    while True:")
    p = make(src)
    assert verify(src, p)
    assert origins(src, p, 1) is None


@pytest.mark.parametrize("new", ["key, d, value", "key, d, *value", "key, d, *v"])
def test_argument_local_cannot_unconditionally_imply_a_call(new):
    src = BODY.replace("key, d,", new + ",")
    assert verify(src, make(src))
    assert origins(src, make(src), 1) is None


def test_mangled_variadic_parameter_cannot_forge_provenance():
    src = """class A:
    def read(self,d,*__v,x=False,y=False):
        if miss: return d
        if fresh: _A__v = make()
        return (key,_A__v)
"""
    assert origins(src, make(src), 1) is None


@pytest.mark.parametrize("site", [0, 2, -1, 1.0, True])
def test_only_one_field_is_call_bound(site):
    assert origins(BODY, make(), site) is None


def test_conditional_cleanup_can_bypass_a_raise():
    src = """def read(d,x,y):
    with suppress():
        if cond: return d
        if ok: return (1,2)
        raise ValueError()
"""
    assert verify(src, make(src)) is None


def test_unsupported_name_from_unrelated_scope():
    src = BODY.replace("value = retrieve(key)", "value = key")
    assert verify(src, make(src)) and origins(src, make(src), 1) is None
