"""Cross-check expression links, label order, pair deduplication and upper bounds."""
from copy import deepcopy

import pytest

from scripts.s3 import trial_opportunity as op


def fixture():
    sheet, choices, links = {}, {}, {}
    u = 15
    for key, site, seen, picks in (
        ("first",[20],["a","b"],["a","b"]),
        ("second",[21],["c"],["c"]),
        ("third",[],["d"],["d"]),
        ("fourth",[23],["e"],[]),
        ("fifth",[24],[],["unknown"]),
    ):
        sheet[key] = dict(sites=site,seen=seen)
        choices[key] = dict(uid=u,seen=set(seen),picks={"Dialogue":picks})
    links.update(first={"a":411,"b":42},second={"c":411},third={"d":10},fourth={"e":8})
    baseline = dict(sites={"known":[21,23]},hits=dict(exported=[42],joint=[]))
    ctrl = dict(label_order="signed",views=dict(Production=baseline))
    return u,dict(rows=sheet),choices,dict(links=links,labels="signed"),ctrl


def test_pair_counts_include_ordinal_higher_than_production_count():
    counts, groups = op.project(*fixture(),"Dialogue","all")
    assert counts == dict(names=5,matched_expressions=3,matched_targets=4)
    assert groups["distinct"] == {(15,411),(15,42),(15,10)}
    assert groups["missing_joint"] == groups["distinct"]
    assert groups["missing_export"] == {(15,411),(15,10)}
    assert groups["missing_export_known"] == groups["missing_export_with_site"] == {(15,411)}
    assert groups["missing_joint_with_site"] == {(15,411),(15,42)}


def test_ordinal_only_follows_first_real_prediction():
    counts, groups = op.project(*fixture(),"Dialogue","top1")
    assert counts["matched_targets"] == counts["matched_expressions"] == 3
    assert (15,42) not in groups["missing_joint"]
    with pytest.raises(AssertionError):
        op.voted(dict(picks=dict(S3=["a","b"])),"S3","top1")


@pytest.mark.parametrize("bad",["order","project","witness","relation","target"])
def test_bad_reference_cannot_silently_join(bad):
    uid, info, candidates, labels, ctrl = deepcopy(fixture())
    if bad == "order":
        ctrl["label_order"] = "another"
    if bad == "project":
        candidates["third"]["uid"] = 6
    if bad == "witness":
        info["rows"]["first"]["seen"] = ["a"]
    if bad == "relation":
        ctrl["views"]["Production"]["hits"]["joint"] = [411]
    if bad == "target":
        del labels["links"]["first"]["a"]
    with pytest.raises((AssertionError,KeyError)):
        op.project(uid,info,candidates,labels,ctrl,"Dialogue","all")
