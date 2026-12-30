"""A type can change even when a count is identical."""

import pytest
from scripts.v31.method_rows import changes, difference


def row(atom="list", *, open_=False, name="p.module"):
    return [name, "f", "x", [atom], open_]


def test_equal_count_change_and_widening_are_visible():
    change = difference([row("list[tuple]")], [row()])
    assert changes(change, "Production") == (1, 1)
    assert change[0]["site"] == ["p.module", "f", "x"]


def test_repetition_counts_as_a_multiset_difference():
    delta = difference([row(), row()], [row()])
    assert changes(delta, "Production") == (0, 1)


def test_an_open_record_is_kept_as_context_for_a_loss():
    delta = difference([row()], [row(open_=True)])
    assert changes(delta, "All") == (0, 1)
    assert delta[0]["new"][0][-1] is True


def test_unrelated_open_changes_never_count_as_a_gain():
    assert not difference([row(open_=True)], [row("str", open_=True)])


def test_test_module_is_separated():
    delta = difference([row(name="tests.mod")], [])
    assert changes(delta, "All") == (0, 1)
    assert changes(delta, "Production") == (0, 0)


def test_coordinate_change_cannot_be_hidden_in_an_existing_row():
    delta = difference([row()], [])
    delta[0]["site"][1] = "g"
    with pytest.raises(AssertionError):
        changes(delta, "All")
