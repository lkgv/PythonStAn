"""Static selectors and strict structural-repair decoding."""

from __future__ import annotations

import ast
import json

import pytest

from pythonstan.untrusted_llm.fallback_proposals_v31 import decode, direct_widths, options, repair

BODY = """def f(q, b, c=False, a=False):
    'STRIP_DOC'
    stuff = ('OMIT_LITERAL',)
    if c and a:
        return (1, 2, 3)
    if q:
        return b
    return (q, 2)
"""


def test_static_rules_differentiate_sql_arguments_and_results():
    fn = ast.parse(BODY).body[0]
    assert options(fn) == (("b", 1), ("b", 2), ("b", 3))
    assert direct_widths(fn) == (2, 3)


def test_structural_input_does_not_reveal_constants_or_solution():
    fn = ast.parse(BODY).body[0]
    job = repair(fn, "query", (("c", False), ("a", False)), 1)
    body = json.loads(job["messages"][1]["content"])
    assert set(body) == {"formals", "outline", "bindings", "previous_width"}
    assert body["bindings"] == {"a": False, "c": False}
    assert body["previous_width"] == 1
    assert "STRIP_DOC" not in str(job) and "OMIT_LITERAL" not in str(job)
    assert not job["thinking"] and job["max_tokens"] == 1024


def test_no_proposal_for_starred_or_receiver_only():
    fn = ast.parse("def f(self, q):\n    if q: return self\n    return (*q,)").body[0]
    assert options(fn) == () and direct_widths(fn) == ()


@pytest.mark.parametrize(
    "content",
    [
        "",
        '{"formal":null,"width":null}',
        "null",
        "[]",
        '{"formal":"z","width":2}',
        '{"formal":"x","width":2.0}',
        '{"formal":"x","width":true}',
        '{"formal":"x","width":0}',
        '{"formal":"x","width":33}',
        '{"formal":"x","width":2,"reason":""}',
        '{"formal":"x","width":2,"width":3}',
        '{"formal":"x","width":2}' + " " * 2048,
        "[" * 1600,
        None,
    ],
)
def test_no_untrusted_object_can_skip_schema(content):
    assert decode(content, ("x",)) is None


def test_valid_input_still_needs_the_checker():
    assert decode('{"formal":"x","width":2}', ("x", "q")) == ("x", 2)
