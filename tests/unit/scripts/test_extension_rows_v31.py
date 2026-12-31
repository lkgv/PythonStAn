"""Detect concealed changes in a constant exact count or a closed type inventory."""

import pytest
from scripts.v31.extension_rows import check, preserved
from scripts.v31.indirect import VIEWS


def prepare():
    metrics = dict(closed_typed=3, exact_hits=2)
    summary = {v: dict(before=metrics, after=metrics) for v in VIEWS}
    shifts = {v: dict(exact_rows=dict(gained=0, lost=0)) for v in VIEWS}
    states = {}
    panel = {}
    for name in ("S2.", "O2."):
        tag = dict(types=name, edges="graph")
        states[name] = dict(
            verifiers=tag, changes=[], closed_digest="01" * 32, exact_digest="02" * 32, exact_rows=5
        )
        panel[name] = dict(report=dict(emissions=tag), effect=dict(changes=summary, shifts=shifts))
    return (
        states,
        dict(lock=dict(parts=[]), rows=panel),
        dict(effects={"S2.O2": dict(changes=summary)}),
    )


def test_empty_difference_and_a_real_type_change():
    states, experiment, comparison = prepare()
    check(states, experiment, comparison)
    current = states["O2."]
    current["closed_digest"] = "ab" * 32
    with pytest.raises(AssertionError):
        check(states, experiment, comparison)
    site = ["m", "f", "v"]
    entry = dict(site=site, old=[[*site, ["list"], False]], new=[[*site, ["list[tuple]"], False]])
    current["changes"] = [entry]
    check(states, experiment, comparison)
    current["closed_digest"] = "01" * 32
    with pytest.raises(AssertionError):
        check(states, experiment, comparison)


@pytest.mark.parametrize("field", ["exact_rows", "exact_digest", "verifiers", "closed_digest"])
def test_reject_digest_or_publication_drift(field):
    states, experiment, _ = prepare()
    reference = experiment["rows"]
    preserved(states, reference)
    states["O2."][field] = "05" if field != "verifiers" else {"types": "S2."}
    with pytest.raises(AssertionError):
        preserved(states, reference)


def test_equal_counts_do_not_let_changes_cancel():
    states, experiment, _ = prepare()
    shifts = experiment["rows"]["O2."]["effect"]["shifts"]["Production"]
    shifts["exact_rows"] = dict(gained=1, lost=1)
    with pytest.raises(AssertionError):
        preserved(states, experiment["rows"])
