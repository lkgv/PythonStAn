"""Queue controls must identify changes to closed records despite equal counts."""

from __future__ import annotations

import pytest
from scripts.v31.intervention import diff
from scripts.v31.swap_types import compare, counts, rows


def test_coordinate_delta_and_multisets():
    shared = ["app", "f", "x", ["A"], False]
    source = {"types": [shared, shared, ["app", "g", "a", [], True]]}
    release = {"types": [shared, ["app", "f", "x", ["B"], False], ["tests", "g", "y", [], True]]}
    change = rows(source, release)
    assert len(change["old"]) == len(change["new"]) == 2
    effects = {
        v: dict(before=counts(source["types"], v), after=counts(release["types"], v))
        for v in ("Production", "All")
    }
    record = dict(
        type_rows=change, differences=dict(types=diff(source, release, "types")), effects=effects
    )
    all_counts = compare("All", record)
    assert all_counts["gained_closed_typed"] == all_counts["lost_closed_typed"] == 1
    assert all_counts["gained_open_records"] == 1
    assert compare("Production", record)["gained_open_records"] == 0
    change["new"][0][1] = "wrong"
    with pytest.raises(AssertionError):
        compare("All", record)


def test_equality_ignores_only_order():
    a = {"types": [["x", "f", "a", [], True], ["x", "f", "b", ["a"], False]]}
    assert rows(a, {"types": a["types"][::-1]}) == {"old": [], "new": []}
