"""Stratification cannot erase a real miss or change a solver value."""
from __future__ import annotations

from copy import deepcopy

import pytest

from scripts.s3 import study_provenance as provenance, study_strata as strata, study_raw
from scripts.v31.s3_tables import read

M = "unittest.mock.MagicMock"
C = ("example.cli", "run", "thing")
INFO = dict(category="symbol patch", patch=dict(consumer="example/cli.py", observations=[[9, "return"]], observed=M))
BOOK = {(123, ".".join(C)): INFO}


def item(*, seen=(M,), missed=(M,), production=True):
    return dict(site=C, seen=list(seen), raw=list(missed), missed=list(missed), production=production,
                ordinal=1, dead=False, state="closed", predicted=["builtins.function"], proof=[])


def test_symbol_replacement_with_a_normal_observation():
    got = strata.status(123, item(seen=(M, "builtins.function")), {}, BOOK)
    assert got["real_support"] == 1 and got["trace_error"] == 1 and got["real_error"] == 0


def test_mock_only_removed_from_denominator_including_when_covered():
    for vals in [(M,), ()]:
        got = strata.status(123, item(missed=vals), {}, BOOK)
        assert got["trace_error"] == bool(vals)
        assert got["real_support"] == got["real_error"] == 0


def test_mixed_failure_cannot_be_forgiven():
    got = strata.status(123, item(seen=(M, "builtins.int"), missed=(M, "builtins.int")), {}, BOOK)
    assert got["real_support"] == got["trace_error"] == got["real_error"] == 1


@pytest.mark.parametrize("mode", ["wrong project", "callback", "stub", "wrong module", "no test", "test local"])
def test_no_suffix_based_exemptions(mode):
    uid = 3 if mode == "wrong project" else 123
    book = deepcopy(BOOK)
    record = next(iter(book.values()))
    if mode in ("callback", "stub"):
        record.pop("patch")
    if mode == "wrong module":
        record["patch"]["consumer"] = "wrong.py"
    if mode == "no test":
        record["patch"]["observations"] = []
    got = strata.status(uid, item(production=mode != "test local"), {}, book)
    assert got["real_error"] == got["real_support"] == got["trace_error"] == 1


def test_ancestry_explains_a_literal_miss_but_is_not_a_mock():
    row = item(seen=("Child",), missed=("Child",))
    got = strata.status(123, row, {C: {"Child": {"parent": "Parent"}}}, {})
    assert got["decision"] == "external subclass" and got["injected"] == "[]"
    assert got["trace_error"] == got["real_error"] == 0 and got["real_support"] == 1


def test_identity_only_event_is_visible():
    x = item(seen=("Same",), missed=())
    x["raw"] = ["Same"]
    assert strata.status(123, x, {}, {})["decision"] == "runtime identity"


@pytest.mark.parametrize("assignment", ["A.target = new", "del A.target", "setattr(A, 'target', new)"])
def test_direct_rebinding_prevents_a_negative_search(assignment):
    import ast
    assert list(provenance.interference(ast.parse(assignment), {"target"})) == [1]
    assert not list(provenance.interference(ast.parse(assignment), {"another"}))


def test_frozen_book_requires_positive_evidence():
    book = read(provenance.BOOK)
    assert len(strata.catalog(book)) == 31
    r = next(x for x in book["entries"] if x.get("patch"))
    r["patch"]["observations"] = []
    with pytest.raises(AssertionError):
        provenance.check(book)


def test_raw_score_validates_every_closed_exception():
    r = item()
    view = dict(closed=[1], values=dict(closed=1, closed_violations=1, residual=1, external=0, raw_flags=1),
                flags=[{k: v for k, v in r.items() if k != "ordinal"}], resolved=[])
    assert not study_raw.verify_sample([r], view)
    with pytest.raises(AssertionError):
        study_raw.verify_sample([], view)
    with pytest.raises(AssertionError):
        study_raw.verify_sample([r, r], view)
    with pytest.raises(AssertionError):
        study_raw.verify_sample([dict(r, missed=[])], view)


def test_exclusive_cohort_aggregation_never_mixes_builds():
    rows = [dict(study="s6a", uid=u, mode=m, arm="L", view="Production", sites=4,
                 trace_closed=2, real_closed=1, real_pass=1, trace_pass=1)
            for u in strata.UIDS for m in strata.MODES]
    groups = list(strata.pool(rows))
    assert len(groups) == 6
    assert all(g["trace_accuracy"] == 50 and g["real_accuracy"] == 100 for g in groups)
    assert [r["sites"] for r in groups if r["panel"] == "All9"] == [36, 36]
