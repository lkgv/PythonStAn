"""Independent checks on reporting boundaries. No benchmark inputs required."""
from types import MappingProxyType

import pytest

from scripts.v31 import fp_dev_score as score
from scripts.v31.fp_dev_graphs import change, direct, scores
from scripts.v31.fp_dev_inclusion import (
    classify_external, executed, external_bases, negative_safety, residual,
)
from scripts.v31.fp_silence import NEG, UNKNOWN

CHILD = "tests.ext.Derived"
BASE = "pkg.Parent"
MRO = MappingProxyType({CHILD: (CHILD, BASE), BASE: (BASE,)})
CHAIN = (CHILD, BASE, "builtins.object")
SHAPE = MappingProxyType({"mro": MappingProxyType({BASE: (BASE,)})})


def observations(left=CHAIN, right=CHAIN):
    return [dict(kind="profile", hierarchy=[left]), dict(kind="monitor", hierarchy=[right])]


@pytest.mark.parametrize("invalid", ("single", "duplicate", "ambiguous", "repeated",
                                     "differs", "non_test", "foreign", "omitted", "reversed"))
def test_library_identity_is_three_way_and_directional(invalid):
    rows, mro = observations(), dict(MRO)
    if invalid == "single":
        rows.pop()
    elif invalid == "duplicate":
        rows[0]["kind"] = "monitor"
    elif invalid == "ambiguous":
        for r in rows:
            r["hierarchy"].append([CHILD, BASE])
    elif invalid == "repeated":
        rows = observations(*([CHILD, BASE, BASE],) * 2)
    elif invalid == "differs":
        rows = observations(right=[CHILD, BASE])
    elif invalid == "non_test":
        mro["pkg.Child"] = ["pkg.Child", BASE]
        rows = observations(*(["pkg.Child", BASE],) * 2)
    elif invalid == "foreign":
        del mro[BASE]
    elif invalid == "omitted":
        del mro[CHILD]
    elif invalid == "reversed":
        mro = {BASE: [BASE, CHILD], CHILD: [CHILD]}
    assert not external_bases(rows, mro)


def test_identity_cannot_repair_a_dead_exit_or_hide_a_second_miss():
    fact = external_bases(observations(), MRO)
    assert fact == {CHILD: {BASE: tuple(CHAIN)}}
    row = dict(site=("pkg", "f", "x"), state="closed", missed=[CHILD], dead=False, predicted=[BASE])
    snapshot = repr(row)
    evidence, = classify_external([row], fact, SHAPE)
    assert evidence["proof"][CHILD]["chain"] == tuple(CHAIN)
    assert repr(row) == snapshot and residual(row)
    assert not classify_external([row], fact, dict(mro=MRO))
    for edit in (dict(state="open"), dict(dead=True), dict(missed=[CHILD, "other.Derived"]),
                 dict(predicted=["builtins.object"]), dict(missed=[])):
        assert not classify_external([dict(row, **edit)], fact, SHAPE)


def test_label_sets_keep_omissions_and_disagreements_visible():
    seen = {("tests.driver", "pkg.a")}
    obs = dict(types={("pkg", "f", "arg"): set()},
               trace=dict(both=seen, either=seen | {("pkg.c", "pkg.d")}))
    archived = {("pkg.a", "pkg.b")}
    full = executed(obs, archived, "full")
    library = executed(obs, archived, "library")
    assert full["combined"] == library["combined"] | {"tests.driver"}
    assert library["combined"] == {"pkg.a", "pkg.b", "pkg.f"}
    assert library["sensitivity"] - library["combined"] == {"pkg.c", "pkg.d"}
    reach = dict(before={"pkg.a": NEG, "pkg.b": NEG}, after={"pkg.a": UNKNOWN, "pkg.b": NEG},
                 withdrawn=["pkg.a"])
    for enabled, expected in [(False, 2), (True, 1)]:
        result = negative_safety(dict(reach=reach, verify_negatives=enabled), full)["combined"]
        current = result[result["current"]]
        assert current["omitted"] == 2 and current["drivers"] == 1
        assert current["checked"] == 2 and current["false_silences"] == expected


def copies():
    initial = dict(uid=7, arm="L", cpu_ns=5, total_s=1, solver_s=1, elapsed_s=1, edges=[["pkg.f"]],
                   local_budget=dict(cpu_used_ms=200, deferred=0), reach=dict(before={}, after={}))
    secondary = dict(initial, cpu_ns=6, solver_s=3, elapsed_s=5,
                     local_budget=dict(cpu_used_ms=300, deferred=0), invocation_study="original",
                     projection=dict(policies=dict(closed={}), functions=dict(before={}, after={})))
    return initial, secondary


def test_equivalence_ignores_only_resource_fields():
    left, right = copies()
    score.same_publication(left, right)
    for edit in (dict(uid=0), dict(edges=[]), dict(invocation_study="exhaustive"),
                 dict(local_budget=dict(cpu_used_ms=300, deferred=1)), dict(unknown=1)):
        with pytest.raises(AssertionError):
            score.same_publication(left, dict(right, **edit))


def test_overlay_rejects_extra_claims_before_mutating(monkeypatch):
    left, right = copies()
    base, bad = copies()
    data = {"L": left, "P0": base}
    bad["projection"]["policies"]["closed"]["pkg.a"] = NEG
    monkeypatch.setattr(score, "read", lambda *_: {"L": right, "P0": bad})
    with pytest.raises(AssertionError):
        score.overlay(data, None, 7)
    assert all("projection" not in r for r in data.values())
    bad["projection"]["policies"]["closed"].clear()
    score.overlay(data, None, 7)
    assert all("projection" in r and r["cpu_ns"] == 5 for r in data.values())


def test_promotions_are_distinct_from_new_recall():
    retained, added, dropped = ("f", "g"), ("f", "h"), ("f", "j")
    graphs = {"P0": ({retained, dropped}, {dropped}), "L": ({retained, added}, {retained, added})}
    delta = change("L", graphs, {retained, added, dropped})
    assert (delta["new_hits"], delta["exact_new_hits"], delta["promotions"]) == (1, 2, 1)
    assert (delta["lost_hits"], delta["exact_lost_hits"], delta["demotions"]) == (1, 1, 0)
    with pytest.raises(AssertionError):
        scores(set(), {added}, {added})


def test_equal_calls_on_different_lines_cannot_prove_native_export():
    raw = [["pkg.f", "pkg.g", 10, "Exact"]]
    client = [["pkg.f", "pkg.g", 11, "Exact"]]
    base = dict(raw=raw, edges=client, dispatch=dict(supported=[]), accepted=[], receiver=dict(items=[]))
    ref = {("pkg.f", "pkg.g")}
    paired = dict(P0=base, L=dict(base, edges=raw))
    out, changes = direct(paired, "Production", ref, set(), include_paths=False)
    assert out["P0"]["support"]["divergent"]["hits"] == 1
    assert out["P0"]["support"]["joint"]["hits"] == 0
    assert out["L"]["support"]["joint"]["hits"] == 1
    assert out["L"]["cpython"]["hits"] == 0
    assert out["L"]["movement"]["joint"]["gain"] == 1 and not changes
