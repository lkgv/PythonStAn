"""Verify paired resampling and receiver evidence without observer inputs."""
from __future__ import annotations

import json
from collections import Counter
from itertools import product

import pytest

from scripts.v31.fp_project_contrasts import contrast, empirical, original
from scripts.v31.fp_receiver_effect import PUBLIC, verify
from scripts.v31.fp_receiver_summary import OUTPUT, validate


def test_reference_weight_of_combined_resamples():
    for n in (2, 3, 4):
        oracle = Counter(tuple(s.count(i) for i in range(n)) for s in product(range(n), repeat=n))
        assert dict(empirical(n)) == dict(oracle)
    assert len(list(empirical(6))) == 462
    assert sum(c for _, c in empirical(6)) == 46_656


def test_project_comparison_preserves_ties_and_pairing():
    a = (10, 7, 10, 4, 3)
    b = (10, 9, 11, 4, 3)
    values = contrast({"first": (a, b), "second": (b, a)})
    assert values["recall"]["delta"] == 0
    assert values["recall"]["p"] == 1.0
    assert values["recall"]["percentile"] == [-20, 20]
    assert values["joint"]["ties"] == 2
    assert values["share"]["drop_one"]["first"] < 0


def test_four_selective_withdrawals():
    data = json.loads(PUBLIC.read_text())
    verify(data)
    data[0]["disabled"][0]["native"].clear()
    with pytest.raises(AssertionError):
        verify(data)


def test_change_accounting_on_the_public_panel():
    data = json.loads(OUTPUT.read_text())
    validate(data)
    metrics = original(data, "full", "Production")
    assert metrics["hits"]["delta"] == 30
    assert metrics["exports"]["delta"] == -64
    assert metrics["joint"]["delta"] == 1
    assert metrics["joint"]["ties"] == 5
    assert metrics["joint"]["p"] == 1
    data[0]["measures"]["joint"]["hits"] += 1
    with pytest.raises(AssertionError):
        validate(data)
