"""The published site table distinguishes a missing control from a successful control."""

import json

import pytest
from scripts.v31.witness_rows import failures


def event(arm, pred=("str",), obs="int", phase="passed"):
    return dict(
        uid=17,
        kind="inclusion",
        phase=phase,
        source="both",
        family="f",
        arm=arm,
        site=["a", "b", "c"],
        production=True,
        truth=[obs],
        missed=[obs],
        controls={
            "f.S": dict(pred=pred, status="closed"),
            "f.D": dict(pred=["bytes"], status="closed"),
            "f.B": dict(pred=[], status="missing"),
        },
    )


def test_shared_failure_preserves_site_conditions_and_measured_truth():
    a, b = list(failures(17, [event("S"), event("D"), event("S", phase="all")]))
    assert (a["phase"], b["phase"]) == ("all", "passed")
    assert (a["flagged"], b["flagged"]) == (1, 2)
    assert json.loads(b["f.B"]) == dict(state="missing", predicted=[], missed=[])
    assert json.loads(b["f.S"]) == dict(state="closed", predicted=["str"], missed=["int"])
    assert (b["module"], b["scope"], b["binding"]) == ("a", "b", "c")
    assert json.loads(b["observed"]) == ["int"]


@pytest.mark.parametrize(
    "second", [event("S"), event("D", obs="bool"), event("D", pred=("any",)), event("ghost")]
)
def test_disagreement_on_shared_denominator_fails(second):
    with pytest.raises(AssertionError):
        list(failures(17, [event("S"), second]))
