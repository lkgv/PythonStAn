"""The ledger commits to the masked request, including abstentions and refusals."""

from __future__ import annotations

import json

import pytest
from scripts.v31.registry_counts import cell
from scripts.v31.registry_source import consume, prove
from scripts.v31.registry_witness import check_path

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.registry_proposals_v31 import panel, parse, request

BODY = """
def cases(flag):
    "omitted documentation"
    d = {}
    if flag:
        d.update({'notify': send(), 'audit': receive()})
    return d

def local():
    d={'a':1}
    mutate(d)
    return d

def unrelated():
    return 0
"""


def build(tmp_path):
    (tmp_path / "subject.py").write_text(BODY)
    return Lens(tmp_path)


def test_order_ignores_documentation(tmp_path):
    lens = build(tmp_path)
    assert panel(lens) == ("subject.cases", "subject.local")
    a = request(lens, 15, "subject.cases")
    assert a["thinking"] is False and a["max_tokens"] == 1024
    obj = json.loads(a["messages"][1]["content"])
    assert "omitted documentation" not in obj["body"]
    assert len(obj["expressions"]) == 2 and len(obj["conditions"]) == 1


def test_header_without_call_results(tmp_path):
    lens = build(tmp_path)
    r = prove(lens, "subject.cases")
    r["control"] = consume(lens, "subject.cases", r["cases"])
    complete = cell(r, r["control"])
    assert complete["case_present"] == complete["case_absent"] == 2
    assert complete["varies"] == complete["call_origins"] == 2
    incomplete = consume(lens, "subject.cases", r["cases"][:1])
    partial = cell(r, incomplete)
    assert partial["open"] == partial["case_open"] == 2
    assert not partial["call_origins"] and partial["case_absent"] == 2
    incomplete["per_path"][1] = r["control"]["per_path"][1]
    with pytest.raises(AssertionError):
        cell(r, incomplete)


def test_rejects_escape_even_with_literal_return_proposal(tmp_path):
    m = build(tmp_path)
    row = prove(m, "subject.local")
    assert row["refused"] and not row["cases"]
    row["control"] = consume(m, "subject.local", [])
    forged = consume(m, "subject.local", [{"fields": [["a", "8.11.8.12"]], "when": []}])
    assert not cell(row, forged)["complete"]


@pytest.mark.parametrize(
    "message",
    [
        '{"cases":[42],"cases":[]}',
        "invalid",
        '{"cases":"invalid"}',
        '["a"]',
        '{"cases":[],"verdict":true}',
        '{"cases":[{"fields":[],"fields":[]}]}',
    ],
)
def test_ambiguous_or_bad_responses(message):
    assert parse({"status": "ok", "content": message}) == []


def test_truncated_reply_does_not_count():
    content = '{"cases":[{"when":[],"fields":[]}]}'
    assert parse({"status": "truncated", "content": content}) == []
    assert parse({"status": "ok", "content": content}) == [dict(when=[], fields=[])]


def test_dynamic_mismatch_cannot_be_counted():
    row = dict(
        python="3.12.14",
        mode="base",
        digest="h",
        entries={"x": dict(conflict=False, matched=True, site=[2, 1, 2, 3], name="C")},
        ordinary_names=["x"],
        untouched=1,
        mutated=0,
        independent=True,
        removed="x",
    )
    assert check_path(row, {"x": "2.1.2.3"}, "base", "h", True) == {"x": "C"}
    with pytest.raises(AssertionError):
        check_path(row, {"x": "2.1.2.4"}, "base", "h", True)
