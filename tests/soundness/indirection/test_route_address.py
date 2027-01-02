"""Regression tests for source-anchored addressing and positive dispatch."""

from dataclasses import replace

import pytest
from tests.soundness.indirection.deferred_examples import BASE, USERS
from tests.soundness.indirection.test_native import native, options
from tests.soundness.indirection.test_subscribers import ENTRY

from pythonstan.tcb_core.gates.indirection_v31.route_labels import stable


def names(*args):
    return [
        x[-1]
        for x in stable(
            [(tag, host, "IRCallStmt", (2, 4, 2, 6), label) for tag, host, label in args]
        )
    ]


def test_alpha_renaming_preserves_user_text():
    a, b, c, d, e = names(
        ("table", "m.fn", "m.fn.$ir_1294"),
        ("lookup", "m.use", "m.fn.$ir_1294[$ir_8]"),
        ("write", "m.use", "m.fn.$ir_233[$ir_8]"),
        ("lookup", "m.use", "m.fn.table[$ir_1294]"),
        ("literal", "m.fn", "m.fn.$ir_1294"),
    )
    assert b == a + "[$ir_8]" and c != b and c.endswith("[$ir_8]")
    assert d == "m.fn.table[$ir_1294]" and e == "m.fn.$ir_1294"


def test_generated_operands_never_join_different_owners():
    a, b, c = names(("alias", "h", "$tmp_1"), ("alias", "n", "$tmp_1"), ("alias", "h", "$tmp_1"))
    assert a == c and a != b
    assert names(("copy", "a", "a.$ir_27")) == names(("copy", "a", "a.$ir_654"))
    assert names(("alias", "a", "$decorator_2_3")) == ["$decorator_2_3"]


@pytest.mark.parametrize(
    ("text", "channel"),
    [
        (ENTRY, "subscriber"),
        (BASE + USERS, "delayed"),
        (
            "def call(f,*a,**kw):return f(*a,**kw)\ndef fn(a,*,y):return a\ncall(fn,1,y=None)\n",
            "backward",
        ),
    ],
)
def test_family_native_quarantine(tmp_path, text, channel):
    proposals = options(text, channel)
    assert proposals
    control, _, _ = native(tmp_path, text, [])
    s, count, seen = native(tmp_path, text, proposals)
    assert count["producer_" + channel + "_native_binds"] > 0
    assert not count["producer_reason_unavailable"] and count["producer_attempts"] == len(proposals)
    assert s._frames.stats() == control._frames.stats()
    assert s._call_evidence == control._call_evidence
    assert s._vals == control._vals
    if channel == "subscriber":
        assert ("app.Action.__call__", "app.prepare.<locals>.wrapped") in seen
    if channel == "delayed":
        assert seen
    wrong = [replace(d, proof="0" * 64) for d in proposals]
    _, bad, observed = native(tmp_path, text, wrong)
    assert not observed
    assert bad["producer_refused"] == len(wrong)
