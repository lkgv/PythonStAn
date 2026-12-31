"""Compact outlines and typed replies at the model boundary."""

from __future__ import annotations

import ast
import json

import pytest

from pythonstan.untrusted_llm.tuple_proposals_v31 import (
    candidate,
    params,
    parse,
    request,
    scheduled,
    select,
)

EXAMPLE = '''def decide(self, key, /, size=False, *, tagged=False):
    """docstring must stay local"""
    if size and tagged:
        default = (key, None, None)
    elif size or tagged:
        default = (key, None)
    with unknown_resource():
        if not available():
            return default
    if size and tagged:
        return key, expensive_operation(), "unprinted"
    return key
'''


def function(program=EXAMPLE):
    return ast.parse(program).body[0]


def test_untrusted_outline_does_not_send_source_strings_or_docstrings():
    fn = function()
    assert scheduled(fn) and candidate(fn)
    assert params(fn) == ("key", "size", "tagged")
    assert select(fn) == ("size", "tagged")
    output = request(fn, "opaque-label")
    assert output["max_tokens"] == 1024 and output["thinking"] is False
    assert list(x["role"] for x in output["messages"]) == ["system", "user"]
    payload = output["messages"][1]["content"]
    assert "expensive" not in payload and "unprinted" not in payload
    assert "docstring" not in payload and "unknown_resource" not in payload
    outline = json.loads(payload)["outline"]
    assert outline[0][1] == ["and", "size", "tagged"]
    assert outline[0][2] == [["set", "default", ["tuple", 3]]]
    assert any(x[0] == "region" for x in outline)


@pytest.mark.parametrize(
    "program",
    [
        "def x(a,b): return a,b",
        "def x(a,b):\n    if a: return a,b\n    return 0",
        "def x(a,b):\n    if a and b: return a,b\n    return 0,0",
        "def x(a,b):\n    def f(): return a,b\n    return a",
        "def x(a,b): return (a,)",
    ],
)
def test_ineligible_body_excluded(program):
    fn = function(program)
    assert not scheduled(fn)
    with pytest.raises(ValueError):
        request(fn, "excluded")


def test_declaration_order_tie_and_hard_cap():
    assert select(function("def f(c,b,a): pass")) == ("c", "b")
    assert select(function("def f(c,b,a):\n    if a: pass")) == ("c", "a")
    assert select(function("def f(a,b,c,d,e,f,g,h,i,j,k,l,m): pass")) is None


@pytest.mark.parametrize(
    "body",
    [
        "{}",
        "0",
        "[]",
        "bad",
        '{"pair":["a","b"],"widths":[2,null,2]}',
        '{"pair":["a","a"],"widths":[2,2,2,2]}',
        '{"pair":["c","b"],"widths":[2,2,2,2]}',
        '{"pair":["a","b"],"widths":[2,2,2,3],"note":""}',
        '{"pair":["a","b"],"pair":["a","b"],"widths":[2,2,2,3]}',
        '{"pair":["a","b"],"widths":[2,2,2,-1]}',
        '{"pair":["a","b"],"widths":[2,2,2,33]}',
        '{"pair":["a","b"],"widths":[2,true,2,3]}',
        '{"pair":["a","b"],"widths":[2,"2",2,3]}',
        '{"pair":["a","b"],"widths":[2,2.0,2,3]}',
        '{"pair":["a","b"],"widths":{}}',
        '{"pair":[{},[]],"widths":[2,2,2,3]}',
        " " * 4100,
    ],
)
def test_reject_malformed_or_untyped_guesses(body):
    assert parse(body, ("a", "b")) is None


def test_accept_reversed_selection_without_reordering_guessed_widths():
    row = parse('{"pair":["b","a"],"widths":[null,2,1,3]}', ("a", "b"))
    assert row == (("b", "a"), (None, 2, 1, 3))
