"""Independent evidence checks for the protected subset of the registered matrix."""
from __future__ import annotations

import json

import pytest

from scripts.s3 import anchors


@pytest.fixture
def groups():
    return json.loads(anchors.FILE.read_bytes())


def test_anchors_preserve_failures_and_recover_exact_pair_ids(groups):
    anchors.verify(groups)
    counts = {(r["panel"], r["mode"], r["view"]): r for r in anchors.pooled(groups)}
    assert len(counts) == 36
    prod = counts["Dev9", "full", "Production"]
    assert (prod["P0_exported_hits"], prod["L_exported_hits"], prod["L_labels"]) == (3842, 4029, 6716)
    assert (prod["exported_gained"], prod["exported_lost"], prod["new_joint_linked"]) == (242, 55, 9)
    panel = counts["Scale3", "full", "Production"]
    assert panel["joint_gained"] == panel["joint_lost"] == 0
    assert panel["P0_joint_hits"] == 2380
    for m, view, expected in [("full", "Production", 15), ("full", "All", 30), ("library", "Production", 13)]:
        r = counts["Dev9", m, view]
        assert r["P0_residual"] == r["L_residual"] == expected
        assert r["P0_dead"] == r["L_dead"] == r["L_false_silences"] == r["P0_false_silences"] == 0


def test_anchors_require_exact_coverage(groups):
    with pytest.raises(AssertionError):
        anchors.verify(groups[:-1])
    groups[0]["arms"].reverse()
    with pytest.raises(AssertionError):
        anchors.verify(groups)


@pytest.mark.parametrize("field", ["receipt", "label_order", "coordinate_order", "inputs"])
def test_reject_reused_or_misaligned_receipts(groups, field):
    a, b = groups[0]["arms"]
    a[field] = b[field] if field == "receipt" else "0"*64
    with pytest.raises(AssertionError):
        anchors.verify(groups)


def test_held_subset_must_survive_full_release(groups):
    anchors.compare_complete(groups)
    groups[-1]["arms"][0]["measures"]["scheduled"] += 1
    with pytest.raises(AssertionError):
        anchors.compare_complete(groups)
