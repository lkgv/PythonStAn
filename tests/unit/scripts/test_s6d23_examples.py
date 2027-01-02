"""Check that opposed changes cannot slip through paired-example aggregation."""

from __future__ import annotations

import pytest
from scripts.s3.s6d23_review import examples


def test_constructor_diagnostic():
    results = examples.verify(examples.load_data())
    assert results["registered"] == (112, 63, 130, 110)
    assert results["refined"] == (150, 0, 150, 69)


@pytest.mark.parametrize(
    ("table", "field", "value"),
    [
        ("cases", "refined_native", "0"),
        ("client", "no_lexical", "0"),
        ("stores", "read", "1"),
        ("stress", "result", "TypeError"),
        ("revocation", "refined", "1"),
        ("helpers", "reachable", "0"),
        ("expressions", "valid_refused", "0"),
        ("pyjwt_full", "roster", "f" * 64),
        ("pilot_states", "observed", "1"),
    ],
)
def test_diagnostic_rejects_broken_link(table, field, value):
    data = examples.load_data()
    assert data[table][0][field] != value
    data[table][0][field] = value
    with pytest.raises(AssertionError):
        examples.verify(data)


def test_paired_credit_cancellation():
    data = examples.load_data()
    cases = data["cases"]

    def example(registered, lexical):
        return next(
            r
            for r in cases
            if r["registered_joint"] == registered
            and r["lexical_joint"] == lexical
            and r["reachable"] == "1"
        )

    a, b = example("1", "1"), example("0", "0")
    for field in ("lexical_client", "lexical_native", "lexical_joint"):
        a[field], b[field] = b[field], a[field]
    assert examples.credits(cases, "lexical") == (145, 50, 147, 103)
    with pytest.raises(AssertionError):
        examples.examples(data)
