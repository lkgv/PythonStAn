"""Check recorded exact/conditional distinctions without a provider or project tree."""

from __future__ import annotations

import pytest
from scripts.s3 import report_agile_native as r


def data():
    return r.n.verify(r.read(r.n.named("pilot")))


def test_paired_uplift_and_provenance():
    panels = data()["panels"]
    assert [r.tally(panels, k, "Production")["exported_hits"] for k in r.n.STUDIES] == [
        1165,
        1429,
        1450,
    ]
    assert [r.tally(panels, k, "Production")["joint_hits"] for k in r.n.STUDIES] == [831, 873, 873]
    delta, plus, minus = r.paired(panels, "Production", "exported")
    assert (plus, minus) == (25, 4)
    assert (delta["Guided"]["loss"], delta["Guided"]["missing"]) == (1, 0)
    d, g, lost = r.paired(panels, "Production", "joint")
    assert (g, lost, d["Guided"]["anchored"], d["Guided"]["addition"]) == (0, 0, 42, 9)
    r.main("pilot", False)


def test_spurious_positive_fails_check():
    record = data()
    rows = record["panels"][1]["treatments"]["Guided"]["views"]["Production"]["delta"]
    r0 = next(k for k in rows.values() if k["joint"])
    r0["positive"] = False
    with pytest.raises(AssertionError):
        r.n.verify(record)


def test_unmatched_proposal_budget_fails_check():
    record = data()
    record["panels"][0]["treatments"]["Guided"]["costs"]["pass_counters"]["checks_requested"] += 1
    with pytest.raises(AssertionError):
        r.n.verify(record)


def test_join_requires_single_origin_and_matching_client_line():
    points = {("m", (4, 4, 8, 11)): [(5, 5, 8, 11)]}
    ref = {("m.f", (4, 4, 8, 11), "m.C.x")}
    coords = set(r.a.matching(points, ref))
    assert coords == {("m.f", 5, 8, 5, 11, "m.C.x")}
    positions = {3: ("m.f", 5, 8, 5, 11)}
    names = "m.f", "m.C.x"
    proof = [(3, *names, 5, "Exact", {"site": 3})]
    for e in [(*names, 6, "Exact"), (*names, 5, "HeuristicSeed")]:
        assert r.a.match(positions, coords, [e], proof)[names] == {"span"}
    assert r.a.match(positions, coords, [(*names, 5, "Exact")], proof)[names] == {
        "span",
        "same",
        "exact",
    }
    points["m", (4, 4, 8, 11)].append((6, 6, 8, 11))
    assert not list(r.a.matching(points, ref))


def test_artifact_identity_and_span_coverage():
    sides = r.read(r.a.named("pilot"))
    matched = r.a.audit(data(), sides)
    picked = [k for k in matched if k["arm"] == "Guided" and k["view"] == "Production"]
    assert sum(x["line_and_span"] for x in picked if x["metric"] == "exported") == 284
    assert sum(x["exact_line_span"] for x in picked if x["metric"] == "joint") == 42
    sides["panels"][0]["arms"]["Guided"]["receipt"] = "foreign"
    with pytest.raises(AssertionError):
        r.a.audit(data(), sides)


def test_mismatch_and_renumbered_property():
    assert r.a.coordinates("def f(x):return x.a\n", "def f(x):return x.b\n") is None
    events = r.a.coordinates("def f(x: int):return x.a\n", "def f(x):\n    return x.a\n")
    assert events == [((1, 1, 21, 24), (2, 2, 11, 14))]


def test_joint_origin_is_separate_from_endpoint_filter():
    steps = r.read(r.origins.named("pilot"))
    audit = r.origins.audit(data(), steps)
    current = [
        a for a in audit if a["uid"] == 41 and a["arm"] == "Guided" and a["view"] == "Production"
    ]
    assert len(current) == 1
    row = current[0]
    assert (row["gains"], row["production_root"], row["production_path"]) == (42, 9, 8)
    steps["panels"][1]["arms"]["Guided"]["proof"] = "foreign"
    with pytest.raises(AssertionError):
        r.origins.audit(data(), steps)
