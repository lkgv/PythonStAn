"""Adversarial guards, carriers and normal-exit coverage for tuple claims."""

from __future__ import annotations

from dataclasses import replace
from itertools import product
from textwrap import indent

import pytest

from pythonstan.tcb_core.gates.tuple_results_v31 import Refused, admit, definitions, derive

SOURCE = """def result(value,a,b):
    if a and b:
        other = (value,None,None)
    elif a or b:
        other = (value,None)
    if value:
        return other
    if a and b:
        return 1,2,3
    if a or b:
        return 1,2
    return value
"""
BOTH = (("a", True), ("b", True))


def test_precise_only_with_sufficient_evidence():
    ((key, _),) = definitions("sample", SOURCE)
    for a, b in product((False, True), repeat=2):
        when = (("a", a), ("b", b))
        if not a and not b:
            with pytest.raises(Refused):
                derive(SOURCE, key, when)
            continue
        expected = 1 + a + b
        proof = admit(SOURCE, key, when, expected)
        assert proof and proof.width == expected and proof.when == when
        assert proof == derive(SOURCE, key, tuple(reversed(when)))
        assert len(proof.rows) >= 2 and any(r.exit != r.display for r in proof.rows)
        assert not admit(SOURCE, key, when, expected + 1)
        for unary in ((), when[:1], when[-1:]):
            assert not admit(SOURCE, key, unary, expected)


def check(body, guard=()):
    text = "def select(a,b,default):\n" + indent(body, "    ") + "\n"
    ((entry, _),) = definitions("module", text)
    return derive(text, entry, guard)


@pytest.mark.parametrize(
    "program",
    [
        "if a:\n    return 1,2",
        "return b",
        "return (1,*b)",
        "if b: return 1,2\nreturn None",
        "yield 1\nreturn 1,2",
        "yield from b\nreturn 1,2",
        "def helper(): return b\nreturn 1,2",
        "fn=lambda: 1\nreturn 1,2",
        "class K: pass\nreturn 1,2",
        "exec('b=3')\nreturn 1,2",
        "frame.f_locals['default']=2\nreturn 1,2",
        "global k\nreturn 1,2",
        "if (a := b): pass\nreturn 1,2",
        "match b:\n    case 2: return 1,2\nreturn 1,2",
        "return default\ndefault=(3,4)",
        "if b: default=(1,2)\nreturn default",
        "default=(1,2)\nif b: default=(3,4,5)\nreturn default",
        "default=(1,2)\nfor default in b: pass\nreturn default",
        "default=(1,2)\ntry: pass\nexcept OSError as default: pass\nreturn default",
        "default=(1,2)\nimport x as default\nreturn default",
        "with b: return 1,2",
        "while a:\n    return 3,4",
        "raise ValueError()",
        "try: return 1,2\nfinally: return 1,2,3",
        "try: return 1,2\nexcept Exception: return 1,2,3\nreturn 1,2",
        "for i in b:\n    if a: return 1,2\nreturn 1,2,3",
        "with manager:\n    return 1,2\nreturn 1,2,3",
        "if a: return 1,2\nreturn 1,2,3",
        "return (" + ",".join(["1"] * 33) + ")",
    ],
)
def test_unknowns_are_not_closed(program):
    with pytest.raises(Refused):
        check(program)


@pytest.mark.parametrize(
    "statement",
    [
        "a=not a",
        "del b",
        "if False: a=2",
        "import a",
        "from x import y as b",
        "for b in xs: pass",
        "try: task()\nexcept Exception as b: pass",
        "with factory() as a: pass",
        "a,*b = ys",
        "a += 1",
        "[a for a in b]",
    ],
)
def test_binding_sites_including_exception_cleanup(statement):
    with pytest.raises(Refused, match="rebound"):
        check(statement + "\nreturn 1,2", BOTH)


def test_mangling_cannot_bypass_the_guard():
    text = """class C:
    def f(self,_C__flag):
        __flag = False
        if _C__flag: return 1,2
        return 0
"""
    ((body, _),) = definitions("m", text)
    assert not admit(text, body, (("_C__flag", True),), 2)


def test_regions_are_inspected_even_when_their_control_flow_is_unknown():
    text = """while cond:
    with manager:
        if b:
            return a,b
    try:
        return b,a
    except Exception:
        continue
if b:
    raise ValueError()
else:
    return a,None"""
    claim = check(text)
    assert claim.width == 2 and len(claim.rows) == 3
    assert sum(f.always_none for r in claim.rows for f in r.fields) == 1


@pytest.mark.parametrize(
    "when",
    [
        None,
        "a",
        [],
        ((1, True),),
        (("a", 1),),
        (("a", "false"),),
        (("c", False),),
        (("a", True), ("a", True)),
        (*BOTH, ("b", False)),
        (["a", True],),
        (("a",),),
    ],
)
def test_invalid_guard_cannot_serve_as_evidence(when):
    ((entry, _),) = definitions("m", SOURCE)
    assert admit(SOURCE, entry, when, 3) is None


def test_body_identity_includes_text_and_declaration_line():
    text = "def f(): return 1,2\ndef f(): return 1,2,3"
    (first, _), (second, _) = definitions("m", text)
    assert first != second
    assert derive(text, first).width == 2 and derive(text, second).width == 3
    assert not admit(text, replace(first, line=2), (), 2)
    assert not admit(text + " ", first, (), 2)
    assert not admit(text, replace(first, line=True), (), 2)
    assert not admit(text, replace(first, name="other"), (), 2)
    assert not admit(text, first, (), True)
    assert not admit("bad(", first, (), 2)


def test_conditional_terminal_and_unreachable_path():
    assert check("return 1,2\nreturn None").width == 2
    assert check("if not a: raise ValueError()\nelse: return ()").width == 0
    assert check("if True: return 1,2\nelse: return a").width == 2
    with pytest.raises(Refused):
        check("if not a: raise ValueError()\nelse: return ()", (("a", False),))
    # An unknown first operand cannot certify short circuit behavior.
    with pytest.raises(Refused):
        check("if x and a: return 1,2\nelse: return 0", (("a", False),))
