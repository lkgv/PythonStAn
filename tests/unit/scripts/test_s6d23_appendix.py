"""The statistical supplement is generated from the audited public counts."""

import pytest
from scripts.s3.s6d23_review import appendix, derive, exposure, tally
from tests.unit.scripts.test_s6d23_derived import example


def test_equal_arms_are_visible_in_the_supplement(monkeypatch):
    data, t, s = example(monkeypatch)
    out = derive.outputs(t, s)
    for r in t["lexical"].values():
        for key in (
            "files",
            "unparsed",
            "private_functions",
            "receipt_formal",
            "receipt_missing",
            "receipt_ambiguous",
        ):
            r.setdefault(key, 0)
    for r in s[0].values():
        for key in exposure.COUNTS:
            r.setdefault(key, 0)
    paper = appendix.render(data, t, s, out, "a" * 64).decode("utf-8")
    assert sum(line.startswith("| --- ") for line in paper.splitlines()) == 49
    assert "Full 3 / 8 and Library 3 / 8" in paper
    assert "Joint gain over -V | 0 · Miss | 0 · Miss" in paper
    assert "512/512 (1.0000)" in paper
    assert paper.count("## Full production results") == 1
    assert paper.count("## Library production results") == 1
    assert paper.count("## Full including tests") == 1
    assert paper.count("### Sensitivity to stricter proof credit") == 2


def test_empty_ratios_and_bad_columns():
    assert tally.percent(0, 0) == tally.EMPTY
    assert tally.rate(None) == tally.EMPTY
    assert tally.signed(-1) == "-1" and tally.signed(1) == "+1"
    assert tally.fraction(9, 2345) == "9 / 2,345"
    assert tally.tail(None, 512) == tally.EMPTY
    assert tally.tail(2, 512) == "2/512 (0.0039)"
    with pytest.raises(AssertionError):
        tally.table("A|B", [("a",)])
    with pytest.raises(AssertionError):
        tally.table("A|B", [("bad | label", 0)])
