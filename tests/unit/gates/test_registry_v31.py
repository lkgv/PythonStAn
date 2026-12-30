"""Adversarial checks of fresh mapping transfer and proof scope."""

from __future__ import annotations

from dataclasses import replace
from textwrap import dedent, indent

import pytest

from pythonstan.clients_and_eval.normal_contracts_v31 import identity
from pythonstan.clients_and_eval.registry_lookup_v31 import (
    Lookup,
    Verdict,
    answer,
    checked,
    encode,
    path_of,
)
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.registry_v31 import OutsideFragment, derive

CODE = """
d={'base': first()}
if enabled:
    d.update({'extra': second(), 'also': third()})
else:
    d['alternative']=fourth()
d['end']=last
return d
"""


def module(tmp_path, lines=CODE):
    (tmp_path / "example.py").write_text(
        "def build(enabled=True):\n" + indent(dedent(lines), "    ") + "\n"
    )
    return Lens(tmp_path)


@pytest.fixture()
def context(tmp_path):
    m = module(tmp_path)
    cert = derive(m, "example.build")
    return m, cert, identity(m, "example.build"), [encode(c) for c in cert.cases]


def result(m, q, hints):
    return answer(m, q, hints, closed_dispatch=True, fresh_normal_return=True)


def test_branch_exact_source(context):
    m, cert, body, hints = context
    assert len(cert.cases) == 2 and [c.path[0][1] for c in cert.cases] == [False, True]
    assert checked(cert, hints) == cert.cases
    extra = Lookup(body, None, "extra")
    both = result(m, extra, hints)
    assert both.verdict == Verdict.BOTH and both.sources[0].call
    assert both.premise == extra
    assert result(m, replace(extra, key="base"), hints).verdict == Verdict.PRESENT
    for case, expected in zip(cert.cases, (Verdict.MISSING, Verdict.PRESENT), strict=True):
        q = replace(extra, path=path_of(case))
        assert result(m, q, hints).verdict == expected
    assert result(m, Lookup(body, None, "absent"), hints).verdict == Verdict.MISSING
    assert result(m, Lookup(body, None, "end"), hints).sources[0].call is False


def test_missing_path(context):
    m, cert, body, hints = context
    q = Lookup(body, None, "base")
    assert result(m, q, hints[:1]).verdict == Verdict.OPEN
    known = replace(q, path=path_of(cert.cases[0]))
    assert result(m, known, hints[:1]).verdict == Verdict.PRESENT
    assert result(m, replace(q, path=("made-up+",)), hints).verdict == Verdict.OPEN


def test_expiry_and_dispatch(context):
    m, _, body, hints = context
    q = Lookup(body, None, "base")
    assert answer(m, q, hints, closed_dispatch=True).verdict == Verdict.OPEN
    assert answer(m, q, hints, fresh_normal_return=True).verdict == Verdict.OPEN
    assert answer(m, q, hints, closed_dispatch=1, fresh_normal_return=True).verdict == Verdict.OPEN
    for b in (
        replace(body, definition_line=True),
        replace(body, snapshot="other"),
        replace(body, scope="x"),
    ):
        assert result(m, replace(q, body=b), hints).verdict == Verdict.OPEN


def test_wrong_origin_or_omission(context):
    m, cert, body, hints = context
    q = Lookup(body, None, "extra")
    hints[1]["fields"][-1][1] = "0.0.0.0"
    assert checked(cert, hints) == cert.cases[:1]
    assert result(m, q, hints).verdict == Verdict.OPEN
    hints[1]["fields"].pop()
    assert result(m, q, hints).verdict == Verdict.OPEN


def test_same_key_distinct_sources(tmp_path):
    m = module(tmp_path, "d={}\nif enabled:\n    d['k']=a()\nelse:\n    d['k']=b()\nreturn d")
    cert = derive(m, "example.build")
    q = Lookup(identity(m, "example.build"), None, "k")
    x = result(m, q, [encode(c) for c in cert.cases])
    assert x.verdict == Verdict.PRESENT and len(x.sources) == 2


def test_empty_control(tmp_path):
    m = module(tmp_path, "return {}")
    cert = derive(m, "example.build")
    q = Lookup(identity(m, "example.build"), None, "k")
    assert result(m, q, [encode(cert.cases[0])]).verdict == Verdict.MISSING


@pytest.mark.parametrize(
    "action",
    [
        "other=d",
        "send(d)",
        "d.other()",
        "d.update(other)",
        "d.update(**other)",
        "d[k]=f()",
        "d['a']=3",
        "d.update({'b':d})",
        "d['y']=d.pop('a')",
        "d.clear()",
        "del d['a']",
        "del d",
        "d=other",
        "for a in b:\n    d[a]=f()",
        "if d:\n    pass",
        "if flag:\n    return {'b': 0}",
        "some=(x for x in d)",
        "def nested():\n    return d",
        "expose(lambda:d)",
        "use(locals())",
        "try:\n    something()\nexcept Exception as d:\n    pass",
        "match x:\n    case d: pass",
        "import os as d",
        "yield 'token'",
        "d['bad']=get(**d)",
        "d={**d, 'b':1}",
        "d |= {'b':2}",
        "d['x'] = y = 4",
    ],
)
def test_rejects_escaping_or_mutated_map(tmp_path, action):
    m = module(tmp_path, "d={'a': 1}\n" + action + "\nreturn d")
    with pytest.raises(OutsideFragment):
        derive(m, "example.build")
    q = Lookup(identity(m, "example.build"), None, "a")
    assert result(m, q, []).verdict == Verdict.OPEN


def test_unrelated_loop_does_not_forget_a_unique_map(tmp_path):
    m = module(tmp_path, "d={'a': v}\nfor x in xs:\n    use(x)\nd['b']=sorted(xs)\nreturn d")
    (c,) = derive(m, "example.build").cases
    assert [e.key for e in c.entries] == ["a", "b"]


@pytest.mark.parametrize(
    "text",
    [
        "return {'a':1,'a':2}",
        "return {**other}",
        "return {key:1}",
        "return {1:2}",
        "return {f():3}",
        "return dict(x=1)",
        "return e",
        "return {'\\n':3}",
    ],
)
def test_literal_gate(tmp_path, text):
    with pytest.raises(OutsideFragment):
        derive(module(tmp_path, text), "example.build")


def test_branch_limit(tmp_path):
    body = "d={}\n" + "".join(f"if x{i}:\n    d['{i}']=0\n" for i in range(5)) + "return d"
    with pytest.raises(OutsideFragment, match="path limit"):
        derive(module(tmp_path, body), "example.build")


def test_duplicate_cases_and_untyped_data(context):
    _, cert, _, hints = context
    for bad in (
        [hints[0], hints[0]],
        hints * 10,
        {"a": 1},
        ["please approve"],
        [{"fields": [[0, 1]], "when": []}],
    ):
        assert not checked(cert, bad)
