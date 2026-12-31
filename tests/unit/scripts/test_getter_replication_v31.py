"""Retain proof and both policies on replay, including controls that added no edges."""

from __future__ import annotations

import json

import pytest
from scripts.v31.getter_replication import STEM, trials, verify_result
from scripts.v31.native_report import PUB
from scripts.v31.property_measure import root_name


def rows():
    current = json.loads((PUB / (STEM + ".json")).read_text())["41.O2"]
    previous = json.loads((PUB / "getter_view.json").read_text())["41"]["cells"][
        root_name(41, "O2")
    ]
    return current, previous


@pytest.mark.parametrize("name", ["arm", "uid", "proof", "treatment", "emissions"])
def test_no_swapped_trial(name):
    row, prior = rows()
    row[name] = None
    with pytest.raises(AssertionError):
        verify_result(41, row, prior)


@pytest.mark.parametrize("policy", ["public", "named"])
@pytest.mark.parametrize("name", ["projections", "edge_hash", "additions", "extra"])
def test_both_policies_bound_to_measured_projection(policy, name):
    row, prior = rows()
    row["results"][policy][name] = None
    with pytest.raises(AssertionError):
        verify_result(41, row, prior)


def test_omitted_policy_fails():
    row, prior = rows()
    del row["results"]["named"]
    with pytest.raises(AssertionError):
        verify_result(41, row, prior)


def test_missing_or_existing_experiment_path(tmp_path):
    with pytest.raises(FileNotFoundError):
        trials(tmp_path, 3, "H", None, True)
    path = tmp_path / "getter-release" / "H" / "3.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"n":1}')
    with pytest.raises(FileExistsError):
        trials(tmp_path, 3, "H", None, False)
    assert trials(tmp_path, 3, "H", None, True) == {"n": 1}
