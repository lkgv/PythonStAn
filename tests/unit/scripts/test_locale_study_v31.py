"""Alias, class, default and exception populations are deliberately distinct."""

from __future__ import annotations

import pytest
from scripts.v31.locale_probe import grid, owner
from scripts.v31.locale_study import (
    answers,
    receivers,
    reconcile,
    signatures,
    site,
    targets,
    validate,
)
from scripts.v31.native_report import fingerprint


def row(alias, cls="a.A", failed=False):
    methods = {k: cls + "." + k for k in ("describe", "describe_multi")}
    cases = []
    for k in range(len(grid())):
        name = methods["describe_multi" if k == 16 else "describe"]
        for side in (-1, 1):
            state = "ValueError" if failed and k == 0 else "returned"
            cases.append([k, side, state, [[k + 2, k + 2, 1, 20, name, 1]]])
    return dict(cls=cls, alias=alias, methods=methods, answers=cases)


def fixture():
    rows = [row(None), row("a"), row("aa"), row("b", "b.B", True)]
    raw = dict(default="a", version="3.12", rows=rows)
    data = reconcile(raw)
    data["digests"] = {
        kind: fingerprint(dict(backend=kind, **raw)) for kind in ("profile", "monitor")
    }
    return data


def specs(data):
    return {
        tuple(k): {"requested": "describe_multi" if n == 16 else "describe"}
        for n, k in enumerate(data["bounds"])
    }


def test_class_view_deduplicates_aliases_and_separates_default():
    data = fixture()
    validate(data, specs(data))
    assert receivers(data, "class") == ["a.A", "b.B"]
    assert receivers(data, "alias") == ["a.A", "a.A", "b.B"]
    assert receivers(data, "default") == ["a.A"]
    assert answers(data, "b.B") == row("b", "b.B", True)["answers"]
    assert len(grid()) == 17


def test_raised_entry_is_not_a_completed_witness():
    data = fixture()
    item = dict(
        arms={"model": "b.B.describe"},
        candidates=["b.B.describe", "a.A.describe"],
        verified_menu=["b.B.describe"],
        previous=[],
        line=2,
        key="q",
        requested="describe",
    )
    stats = site(data, item, 0, "class", "model")
    assert (stats["trials"], stats["normal"], stats["errors"]) == (4, 2, 2)
    assert (stats["selected_started"], stats["selected_normal"]) == (2, 0)
    assert (stats["reached"], stats["completed"], stats["new_site"]) == (1, 0, 0)
    assert site(data, item, 1, "class", "model")["new_site"] == 1
    assert site(data, item, 0, "default", "model")["selected_started"] == 0
    assert targets(data, "alias", 0, item)[0]["a.A.describe"] == 4


@pytest.mark.parametrize("idx", range(5))
def test_reject_missing_duplicate_wrong_or_misplaced_event(idx):
    data = row("a")
    cases = data["answers"]
    if idx == 0:
        cases.pop()
    elif idx == 1:
        cases.append(cases[0])
    elif idx == 2:
        cases[0][-1][0][-1] = 2
    elif idx == 3:
        cases[0][-1][0][-2] = "other"
    else:
        cases[0][-1][0][0] = 99
    with pytest.raises(AssertionError):
        signatures(data, {})


@pytest.mark.parametrize("idx", range(4))
def test_projection_and_hashes_checked(idx):
    data = fixture()
    items = specs(data)
    if idx == 0:
        data["digests"]["monitor"] = "0" * 64
    elif idx == 1:
        data["classes"]["b.B"]["exceptions"] = []
    elif idx == 2:
        items[next(iter(items))]["requested"] = "describe_multi"
    else:
        data["aliases"]["aa"] = "b.B"
    with pytest.raises(AssertionError):
        validate(data, items)


def test_class_alias_disagreement_and_duplicates():
    for extra in (row("a"), row("b", failed=True), row(None)):
        with pytest.raises(AssertionError):
            reconcile(dict(rows=[row(None), row("a"), extra], default="a", version="3.12"))


def test_owner_uses_first_definition():
    class A:
        def describe(self):
            pass

    class B(A):
        pass

    class C(B):
        def describe(self):
            pass

    assert owner(B, "describe").endswith(".A.describe")
    assert owner(C, "describe").endswith(".C.describe")
    with pytest.raises(ValueError):
        owner(A, "missing")
