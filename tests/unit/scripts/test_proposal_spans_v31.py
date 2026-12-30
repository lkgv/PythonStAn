"""A nearby or nested IR call cannot satisfy an exact source coordinate."""

import pytest
from scripts.v31.proposal_spans import diagnostic
from scripts.v31.replay_coordinates import check_site, reason


def test_nested_scope_is_distinct_even_for_identical_offsets():
    at = ("pkg.f", 12, 15, 12, 30)
    exact = ("pkg.f.<locals>.<listcomp>", *at[1:])
    unrelated = ("pkg.g.<locals>.<listcomp>", *at[1:])
    calls = {exact: [22, 9], unrelated: [34], ("pkg.f", 12, 14, 12, 56): [80]}
    outside = diagnostic(at, calls, {})
    assert outside == dict(nested=[dict(scope=exact[0], statements=[9, 22])], opaque_generator=[])
    assert reason(dict(scope=at[0], statements=[], outside=outside)) == "nested_scope"


def test_complete_span_must_be_inside_a_generator_in_the_same_scope():
    at = ("pkg.f", 6, 15, 8, 22)
    generators = {
        ("pkg.f", 6, 14, 8, 23): 11,
        ("pkg.g", 6, 14, 8, 23): 12,
        ("pkg.f", 6, 16, 8, 24): 13,
        ("pkg.f", 6, 14, 8, 21): 14,
    }
    outside = diagnostic(at, {}, generators)
    assert outside == dict(nested=[], opaque_generator=[11])
    assert reason(dict(scope=at[0], statements=[], outside=outside)) == "opaque_generator"


def test_no_promotion_of_partial_or_ambiguous_location():
    assert reason(dict(statements=[45])) == "unique"
    assert reason(dict(statements=[45, 46])) == "multiple"
    assert (
        reason(dict(statements=[], outside=dict(nested=[], opaque_generator=[])))
        == "no_instruction"
    )


@pytest.mark.parametrize(
    "change", ["scope", "line", "column", "negative", "duplicate", "empty_span", "choice"]
)
def test_inconsistent_coordinate_rejected(change):
    ticket = dict(
        key="abc", static="p.x", model=None, protected=False, scope="p.f", line=4, column=8
    )
    row = dict(scope="p.f", line=4, column=8, end_line=4, end_column=29, statements=[3])
    proposal = dict(ticket)
    check_site(row, ticket, proposal)
    if change in ("scope", "line", "column"):
        row[change] = 0
    elif change == "duplicate":
        row["statements"] = [3, 3]
    elif change == "negative":
        row["statements"] = [-1]
    elif change == "empty_span":
        row["end_column"] = 8
    elif change == "choice":
        proposal["static"] = "p.y"
    with pytest.raises(AssertionError):
        check_site(row, ticket, proposal)
