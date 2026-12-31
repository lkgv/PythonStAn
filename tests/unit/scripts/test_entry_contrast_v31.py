"""Keep the paired test entries optional without refilling or changing the source."""

from types import SimpleNamespace as NS

import pytest
from scripts.v31.entry_contrast import MODES, OLD, OTHER, indices_to_skip, withhold
from scripts.v31.entry_measure import PRODUCTION, inputs, inspect
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_entry_contrast import check_targets, tally


def fixture():
    labels = [["tests.test_case.method", 3, k, k, "lib.Factory", True] for k in range(200)]
    receipts = [NS(accepted=True, target_slot=k) for k in range(200)]
    return labels, receipts


@pytest.mark.parametrize("mode,ns", zip(MODES, (199, 198, 199, 199, 200), strict=True))
def test_charged_vacancies_are_left_blank(mode, ns):
    x, r = fixture()
    active = withhold(r[42:], x[42:], mode)
    assert len(active) + 42 == ns
    assert [a.target_slot for a in active] == [
        k for k in range(42, 200) if k not in indices_to_skip(mode)
    ]
    assert (r[OLD] in active) == (mode in ("11", "10"))


@pytest.mark.parametrize("mode", [None, "100", "chose", "0", "prior", "02"])
def test_invalid_control(mode):
    with pytest.raises(ValueError):
        indices_to_skip(mode)


def test_retained_production_site_cannot_be_suppressed():
    x, r = fixture()
    x[OTHER][0] = "lib.module"
    with pytest.raises(AssertionError):
        withhold(r, x, "00")
    r[OLD].accepted = False
    with pytest.raises(AssertionError):
        withhold(r, x, "11")


def test_constructors_are_changed_in_the_correct_positions():
    x, _ = fixture()
    incoming = ["tests.test_case.alternate", 7, 201, 201, "lib.Factory", True]
    swap = [dict(position=OTHER), {}, {}, dict(position=OLD, removed=x[OLD], added=incoming)]
    prior = inputs(x, swap, "prior")
    q = inputs(x, swap, "changed")
    both = inputs(x, swap, "11")
    assert both[OTHER] == q[OLD] == incoming
    assert both[OLD] == prior[OLD]
    assert q[OTHER] == prior[OTHER]


def test_export_read_includes_only_calls_to_previously_restored_targets():
    row = dict(
        raw=[["tests.t", PRODUCTION, 32, "HeuristicSeed"]],
        edges=[
            [PRODUCTION, "lib.data", 33, "HeuristicSeed"],
            [PRODUCTION, "lib.ignore", 36, "HeuristicSeed"],
        ],
        accepted=[],
        published="x",
    )
    observed = inspect(row, "tests.t", ["lib.data"])
    totals = tally("prior", observed, ["lib.data"])
    assert totals["exported_without_raw"] == totals["test_lines"] == 1
    assert totals["exact_tuples"] == totals["raw_pairs"] == 0


def test_cannot_relabel_the_restored_four_from_another_publication():
    labels = list("abcd")
    before = dict(
        restored={"Production": sorted(fingerprint((PRODUCTION, t)) for t in labels)},
        plan=[{}, {}, {}, dict(added=["tests.a"])],
    )
    from scripts.v31.entry_measure import CASES

    case = dict(schedule="f" * 64, calls=dict.fromkeys(CASES), targets=labels, caller="tests.a")
    check_targets(case, before)
    with pytest.raises(AssertionError):
        check_targets(dict(case, targets=list("abce")), before)
