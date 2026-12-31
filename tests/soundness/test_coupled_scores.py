"""Coupled scoring must preserve pair integrity and the reachability denominator."""
import json

import pytest

from scripts.v31.fp_micro_scores import RESULT, choose, verify
from scripts.v31.fp_micro_tables import delta, metrics
from scripts.v31.fp_paired_intervals import f1, sign_test
from scripts.v31.fp_silence import NEG, UNKNOWN, summarise


@pytest.fixture(scope="module")
def cases():
    return json.loads(RESULT.read_text())


def test_public_pairs_and_coverage(cases):
    verify(cases)
    for row in cases:
        for state in row["arms"].values():
            reach = state["reach"]
            assert reach["outside_functions"] == []
            assert reach["after"]["checked_decoys"] == reach["after"]["decoys"]


@pytest.mark.parametrize("mutation", ("support", "heuristic", "missing", "timing", "arm"))
def test_detect_modification(cases, mutation):
    # The fixture is large. Only the modified case needs to be copied.
    rows = [json.loads(json.dumps(cases[0])), *cases[1:]]
    arms = rows[0]["arms"]
    s = arms["CL"]
    if mutation == "support":
        s["work"]["pair"]["support"] += "d"
    elif mutation == "heuristic":
        s["work"]["heuristic"] += 1
    elif mutation == "missing":
        s["views"]["native"]["missing"].append(["x", "y"])
    elif mutation == "timing":
        s["work"]["timing"]["deferred"] += 1
    else:
        del arms["-V"]
    with pytest.raises(AssertionError):
        verify(rows)


def test_fallback_is_diagnostic_only():
    row = {"arms": {"L": {}}}
    assert choose(row, "signature") is row["arms"]["L"]
    with pytest.raises(KeyError):
        choose(row, "-O")


def test_churn_visible_on_a_tie():
    def run(a, b):
        return {"views": {"native": {"missing": [("x", a)], "extra": [("x", b)]}}}

    row = dict(uid="instance", arms={"P0": run("y", "s"), "L": run("z", "r")})
    result = list(delta([row], "P0", "L", "native"))
    assert {r["change"]: r["callee"] for r in result} == dict(
        recovered="y", lost="z", pruned="s", added="r"
    )


@pytest.mark.parametrize("enabled", (True, False))
def test_negative_and_scope(enabled):
    raw = {"before": {"x": NEG, "y": NEG}, "after": {"x": UNKNOWN, "y": NEG},
           "withdrawn": ["x"]}
    result = summarise(dict(reach=raw, verify_negatives=enabled), ("x", "m"), ("x", "y"))
    current = result[result["current"]]
    assert current["failures"] == ([] if enabled else ["x"])
    assert current["unclassified"] == ["m"]
    assert current["retained_decoys"] == current["decoys"] == 1


def test_paired_uncertainty_and_undefined_rates():
    assert sign_test(5, 0) == sign_test(0, 5) == 1 / 16
    assert sign_test(0, 0) == 1
    rates = metrics(dict(tp=0, fp=0, fn=1, whole_tp=9, whole_fp=1, whole_fn=1))
    assert rates["precision"] is None and rates["recall"] == 0
    assert rates["whole_f1"] == f1(9, 2) == 90
