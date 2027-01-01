"""Do not assign one verifier's extra target to a different proof."""
from copy import deepcopy

import pytest

from scripts.s3.study_links import proof_data


def fake(label, joint, closed, mono):
    return dict(label=label, uid=6, mode="full", k=200, label_order="order", receipt=label,
                views=dict(Production=dict(hits=dict(joint=joint), sites=dict(layout="graph", closed=closed, mono=mono))))


def edge(family, n, target, idx):
    return dict(owner=family, stmt=n, caller="f", target=target, pair=idx, closed=True,
                expression=True, mono=True, span=(3, n, 3, n+1))


def test_attribution_requires_same_pair_and_current_owner():
    left, right = fake("-V", [1, 5], [1], [1]), fake("L", [1, 2, 3], [1, 2, 3, 4], [1, 2, 3, 4])
    items = [edge("RequestedPropertyInvocation", 1, "a", 1),
             edge("StructuralFieldInvocation", 2, "b", 2),
             edge("ReturnBridge", 3, "c", 3),
             edge("RequestedPropertyInvocation", 4, "a", 1)]
    report = lambda family: proof_data(family, "Production", items, left, right)
    all_edges, two, model = map(report, ("all", "two_hop", "Requested"))
    assert (all_edges["gained_total"], all_edges["gained_from_family"], all_edges["joint_net"]) == (2, 2, 1)
    assert two["gained_from_family"] == 1 and two["gained_with_expression"] == 1
    assert two["statements"] == 3 and two["pairs"] == 2
    assert model["statements"] == 2 and model["witnessed"] == 1
    assert model["new_mono"] == 1 and model["gained_from_family"] == 0
    assert report("Enumerated")["support_records"] == 0


def test_two_hop_hit_must_exist_in_native_and_exported_pairs():
    one, two = fake("NoV", [], [], []), fake("L", [1], [2], [2])
    site = edge("RequestedCachedInvocation", 2, "a", 1)
    record = proof_data("Requested", "Production", [site], one, two)
    assert record["indices"] == "[1]" and record["new_mono_ids"] == "[2]"
    wrong = deepcopy(site)
    wrong["pair"] = 0
    with pytest.raises(AssertionError):
        proof_data("Requested", "Production", [wrong], one, two)
    with pytest.raises(AssertionError):
        proof_data("Requested", "Production", [site], one, dict(two, label_order="unrelated"))
