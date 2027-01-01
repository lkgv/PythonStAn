"""Public audit invariants for the two follow-up studies."""
from __future__ import annotations

from copy import deepcopy

import pytest

from scripts.s3 import study_hosts as hosts, study_types as widths, study_results as results


def test_signed_sets_survive_a_permutation_of_the_type_dictionary():
    forms = [{"predicted": v, "state": s} for v, s in [
        ([], "absent"), (["cat"], "closed"), (["cat", "dog"], "closed"),
        (["dog"], "open"), (["dog"], "closed")]]
    readings = []
    for order in (forms, forms[::-1]):
        tokens, groups = {}, {(): 0}
        codes = [widths.encode(el, tokens, groups) for el in order]
        table = widths.pool(dict(tokens=[widths.digest(x) for x in tokens], groups=list(map(list, groups))))
        readings.append([(widths.state(n), table[abs(n)]) for n in codes])
    assert readings[0] == readings[1][::-1]


def test_closed_widths_measure_only_the_intersection():
    p = [set(), {"x"}, {"x", "y"}, {"y"}, {"x", "y", "z"}]
    before = dict(enumerate([0, 1, 1, 2, 1, 4, 1, -1]))
    after = dict(enumerate([1, 2, -2, 1, 3, 4, 0, -1]))
    outcome = widths.accounting(before, after, p, p)
    assert (outcome["closed_to_absent"], outcome["closed_to_open"], outcome["absent_to_closed"]) == (1, 1, 1)
    assert outcome["closed_to_closed"] == 4
    assert all(outcome["kept_" + key] == 1 for key in ("widened", "narrowed", "equal", "replaced"))
    assert outcome["before_kept_members"] == outcome["after_kept_members"] == 7
    with pytest.raises(AssertionError):
        widths.accounting(before, {0: 1}, p, p)


def test_join_rejects_changes_to_program_observations_ranking_and_selection():
    plan = dict(ordered="ordering", visits=[1], interpreted=[], plan=[1])
    data = dict(split=True, stage_one=True, scan=False, queries={}, schedule=plan)
    row = dict(label="L", uid=6, mode="full", k=200, inputs="source", dataset="data",
               label_order="q", coordinate_order="t", receipt="old", views={},
               signatures=dict(roles_plan="a", queries_plan="b", selection_plan="c", types="old"),
               execution=data, measures=dict(ir=40))
    other = deepcopy(dict(row, receipt="new"))
    other["signatures"]["types"] = "new"
    assert results.matched(row, other)["same_types"] == 0
    for key in ("inputs", "label_order", "coordinate_order", "uid", "dataset"):
        with pytest.raises(AssertionError):
            results.matched(row, dict(other, **{key: None}))
    for key in ("queries_plan", "selection_plan", "roles_plan"):
        bad = deepcopy(other)
        bad["signatures"][key] = None
        with pytest.raises(AssertionError):
            results.matched(row, bad)
    other["execution"]["schedule"]["plan"] = [0]
    with pytest.raises(AssertionError):
        results.matched(row, other)


@pytest.mark.parametrize("clean,active,supported,result", [
    (True, True, True, "mixed"), (False, True, False, "unsupported_peer"),
    (False, True, True, "supported_peer"), (False, False, False, "dormant"),
    (True, False, False, "clean_only")])
def test_status_is_an_observation_not_an_admission(clean, active, supported, result):
    st = dict(framed=True, clean=clean, speculative=active, supported=supported, sync=True, signed=True,
              scope="name", sites=[["span", 7, False]])
    snapshot, site = {"scopes": [st]}, dict(span="span", sites=[7])
    assert hosts.state(snapshot, "name", site) == result
    assert hosts.state(snapshot, "name", dict(site, sites=[])) == "no_direct_site"
    assert hosts.state(snapshot, "other", site) == "host_or_span_missing"
    st["signed"] = False
    assert hosts.state(snapshot, "name", site) == "unsigned"
    assert hosts.layer({"verified": 0, "refused": 0}) == "unvisited"
    assert hosts.layer({"verified": 1, "refused": 2}) == "verified"
