"""Evidence integrity and rejection tests for the fallback study."""

from __future__ import annotations

from copy import deepcopy

import pytest
from scripts.v31.replay_micro import read
from scripts.v31.replay_sentinel import totals
from scripts.v31.runtime_checks import VERSIONS
from scripts.v31.sentinel_control import scores
from scripts.v31.sentinel_jobs import check
from scripts.v31.sentinel_metrics import replay_chain, static
from scripts.v31.sentinel_validation import bindings, validate, validate_case


def test_complete_population():
    bodies, good, calls = static(read("sentinel_proofs"))
    [prod, all_files] = list(totals(bodies, good, calls))
    assert prod["bodies"] == 29 and all_files["bodies"] == 31
    assert prod["refusals"] == 294 and prod["attempts"] == 774
    assert prod["exhaustive_proved"] == 2 and not prod["cheap_proved"]
    assert prod["positions"] == prod["unpack"] == 8
    assert prod["origins"] == prod["excluded"] == prod["candidate_sites"] == 4
    assert prod["ablations"] == 12


def test_stronger_static_control():
    rows = list(scores(read("sentinel_schedule"), read("sentinel_rules"), read("sentinel_proofs")))
    assert len(rows) == 4
    assert sum(r["direct"] for r in rows) == 2
    assert all(r["direct"] == r["exhaustive"] for r in rows)


@pytest.mark.parametrize("edit", ["added", "flags", "drop", "model", "plan"])
def test_fixed_schedule(edit):
    data = read("sentinel_schedule")
    k = next(iter(data["requests"]))
    if edit == "added":
        data["requests"]["a" * 64] = data["requests"][k]
    elif edit == "drop":
        del data["requests"][k]
    elif edit == "flags":
        data["requests"][k]["cell"]["when"][1][1] = True
    elif edit == "model":
        data["model"] = "other"
    else:
        data["design"] = "f" * 64
    with pytest.raises(AssertionError):
        check(data)


@pytest.mark.parametrize("edit", ["caller", "premise", "index", "source", "omission", "order"])
def test_detect_changed_static_records(edit):
    data = read("sentinel_proofs")
    call = next(
        u
        for z in data["records"].values()
        for r in z["refusals"]
        for p in r["passed"]
        for u in p["uses"]
    )
    good = call["positions"][1]
    if edit == "caller":
        call["path"] = "bogus.py"
    elif edit == "source":
        call["body"]["source"] = "0" * 64
    elif edit == "premise":
        good["origin"]["omitted"] = [["tag", True]]
    elif edit == "index":
        good["index"] = 0
    elif edit == "omission":
        good["ablate"].pop()
    else:
        good["ablate"][0]["rejected"][1][0] = 1
    with pytest.raises((AssertionError, KeyError)):
        static(data)


def test_cyclic_support_not_accepted():
    with pytest.raises(AssertionError):
        replay_chain(dict(kept=["origin"], rounds=1, rejected=[]), ["origin"])


def test_adversarial_controls_do_not_satisfy_premises():
    rows = list(validate(read("sentinel_observations"), read("sentinel_proofs")))
    for v in VERSIONS:
        trials = [r for r in rows if r["version"] == v]
        orig = [r for r in trials if r["premises"]]
        assert len(orig) == 8 and len(trials) == 64
        assert all(r["outcome"] == ("fetch" if r["hit"] else "guard raised") for r in orig)
        assert sum(r["outcome"] == "prior sentinel" for r in trials) == 4


@pytest.mark.parametrize(
    "field", ["call", "fetch", "from_fetch", "old_sentinel", "width", "normal"]
)
def test_reject_bad_runtime_boundary(field):
    ref = bindings(read("sentinel_proofs"))
    data = read("sentinel_observations")[VERSIONS[0]]["rows"]
    row = deepcopy(
        next(
            r
            for r in data
            if r["hit"] and not (r["tag"] or r["expire_time"] or r["changed_sentinel"])
        )
    )
    row[field] = not row[field] if type(row[field]) is bool else row[field] + 1
    with pytest.raises(AssertionError):
        validate_case(row, ref, (row["method"], True, False, False, False))
