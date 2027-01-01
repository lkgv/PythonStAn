"""Singleton carry-over, failure pairs and exact denominators on synthetic data."""
from __future__ import annotations

from copy import deepcopy

import pytest

from scripts.s3 import live_outcomes as outcomes


def question(menu=("a","b","c"), ranking=("b","a"), witness=("a",), choices=("c","a")):
    r = dict(menu=list(menu), rank=list(ranking), seen=set(witness),
             picks={"First":list(choices), "S3":["a"], "Dialogue":["a"]}, trials={}, failed=False)
    return r


def test_rank_uses_candidate_not_position():
    row = question()
    result = outcomes.score([row], "First")
    assert all(type(k) is int for k in result.values())
    assert result["wrong1_in20"] == result["wrong1_any"] == 1
    assert result["wrong1_first"] == result["agreement"] == 0
    assert result["top1_hit"] == result["chose_index0"] == 0
    assert result["any_hit"] == 1 and result["assessed_nominations"] == 2
    second = outcomes.score([row], "Dialogue")
    assert second["top1_hit"] == second["wrong1_first"] == 1
    assert second["agreement"] == 0 and second["chose_index0"] == 1


def test_missing_evidence_and_abstentions_have_different_denominators():
    missing = question(witness=())
    abstain = question(choices=())
    summary = outcomes.score([missing, abstain],"First")
    assert summary["witnessed"] == summary["eligible"] == summary["wrong1_in20"] == 1
    assert summary["chosen"] == summary["unassessed"] == 1
    assert summary["assessed_nominations"] == summary["chosen_seen"] == 0
    assert summary["top1_eligible"] == summary["wrong1_attempted"] == 0
    assert summary["comparable"] == 1


def test_truth_outside_candidate_list_preserves_old_evidence():
    r = question(menu=("b","c"), ranking=("b",), choices=("b",))
    old = outcomes.score([r], "S3")
    assert old["agreement"] == old["top1_hit"] == ""
    assert old["outside"] == old["any_hit"] == 1
    assert old["eligible"] == old["on_menu_hit"] == 0
    assert outcomes.score([r], "First")["wrong1_in20"] == 0


def test_wrong_one_excludes_absent_rank_and_beyond_twenty():
    menu = tuple(str(i) for i in range(20)) + ("a",)
    rows = [question(ranking=()), question(menu=menu, ranking=("2",), choices=("a",)),
            question(ranking=("b",), choices=("b",))]
    r = outcomes.score(rows, "First")
    assert r["wrong1_in20"] == 1 and r["eligible"] == 3
    assert r["comparable"] == 2 and r["agreement"] == 1


def test_gain_loss_by_site_and_multiple_targets():
    row = question(witness=("a","c"))
    r = outcomes.pairs([row, question(choices=())],"First","Dialogue")
    assert r["both"] == r["gain"] == 1 and r["loss"] == 0
    assert all(type(k) is int for k in outcomes.pairs([row],"First","Dialogue").values())
    assert r["gained_targets"] == r["lost_targets"] == 1
    assert r["changed"] == 2 and r["added"] == 1


def test_selector_cannot_duplicate_a_vote():
    with pytest.raises(AssertionError):
        outcomes.score([question(choices=("a","a"))], "First")


def test_new_transport_charged_only_once_and_uses_nearest_rank():
    sample = ["length","stop","stop"]
    rows = []
    for k, finish in enumerate(sample):
        r = question()
        call = dict(finish=finish, output=6144+k, reasoning=6144, chars=60*k, input=450, hit=0,
                    peak=500, estimate=250, latency=100+50*k)
        r["trials"]["First"] = call,"schema" if not k else "request"
        rows.append(r)
    result = outcomes.transport(rows,"First")
    assert result["requests"] == 3 and result["stop"] == result["typed"] == 2
    assert result["above6144"] == result["stop_above6144"] == 2
    assert result["length"] == result["reasoning_only"] == 1
    assert result["ms_p50"] == 150 and result["ms_p95"] == 200
    assert result["cut_peak"] == 500 and result["peak"] == 1500
    assert outcomes.transport(rows, "Dialogue") is None
    copied = deepcopy(rows)
    copied[0]["trials"]["First"][0]["chars"] = 9
    assert outcomes.transport(copied, "First")["reasoning_only"] == 0


@pytest.mark.parametrize("size,bin_name", [(1,"singleton"), (2,"2-4"), (4,"2-4"), (5,"5-9"), (10,"10+")])
def test_size_strata(size, bin_name):
    r = question(menu=range(size))
    assert outcomes.part(r, bin_name)
    assert sum(outcomes.part(r,n) for n in ("singleton","2-4","5-9","10+")) == 1


def test_conditional_pairs_keep_abstentions_and_exclude_unobservable():
    from scripts.s3 import live_limits as limits
    rows = [dict(r,uid=i//2) for i, r in enumerate([
        question(),question(choices=()),question(choices=("a",)),question(witness=()),question(witness=("d",))])]
    stats = limits.paired(rows, "First","Dialogue")
    assert (stats["n"],stats["both"],stats["gained"],stats["lost"]) == (3,1,2,0)
    assert limits.sensitivity(rows,"First","Dialogue") == (2,"+0.0 to +100.0 pp")
    assert limits.sensitivity(rows[:2],"First","Dialogue",True) == (1,"—")
    assert limits.sensitivity(rows[3:],"First","Dialogue") == (0,"—")


def test_hard_pairs_exclude_known_first_choice_and_score_rank():
    from scripts.s3 import live_limits as limits
    rows = [question(ranking=("a",)),question(witness=("c",)),question(choices=())]
    assert limits.paired(rows,"First","Dialogue")["b"] == 2
    stats = limits.paired(rows,"First","Dialogue",True)
    assert (stats["n"],stats["gained"],stats["lost"],stats["both"]) == (2,1,1,0)
