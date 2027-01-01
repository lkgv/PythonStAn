"""Check how panel-wide veto locations and visible stores are counted."""
from __future__ import annotations

from scripts.s3 import locations as loc


def test_disambiguates_order_from_another_function_at_the_same_line():
    hooks, symbol = loc.order_hooks()
    assert "object" in hooks and "__class__" in hooks
    assert loc.gate_index()[symbol] == [loc.ORDER]


def test_reads_do_not_enter_the_index_and_local_names_are_preserved():
    src = """class Example:
    def change(s, x):
        s.object = x
        x = s.object
        del s.object
        val.attr.object += 1
        s.nothing = 1
"""
    rows = list(loc.scan(src, {"object"}))
    assert len(rows) == 3
    assert sorted((r["line"], r["context"], r["simple_base"]) for r in rows) == [
        (3, "Store", "s"), (5, "Del", "s"), (6, "Store", "")]
    assert {r["scope"] for r in rows} == {"Example.change"}


def test_refusal_diagnostics_preserve_ambiguous_origins():
    rows = [[4, "refused", "f@2", 3], [7, "refused", "f@2", 1], [8, "verified", "ok", 4]]
    fail, ok = list(loc.identify(rows, {"f@2": ["B", "A"]}))
    assert fail["matches"] == fail["statements"] == 2
    assert fail["checks"] == 4 and fail["sources"] == "A B"
    assert ok["matches"] == 0 and ok["statements"] == 1 and ok["checks"] == 4
    fake = dict(uid=6, mode="full", execution=dict(directions=rows), inputs="signature")
    summary = loc.impact(fake, [], "f@2")
    assert (summary["visits"], summary["affected_checks"], summary["affected_sites"]) == (8, 4, 2)
