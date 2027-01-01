"""Offline matrix, case accounting, evidence validation, held-out exclusion."""
from __future__ import annotations

from copy import deepcopy
import os

import pytest

from scripts.s3 import scan_extension, sprint_matrix as matrix, sprint_plan as lock
from scripts.s3 import sprint_descriptors as descriptors, study_raw
from scripts.v31.s3_tables import DEV, PANEL, read


def test_limits_and_scan_coverage():
    study = matrix.selected("s6c")
    extension = matrix.selected("s6bx")
    assert len(extension) == 12 and extension.items() <= study.items()
    assert len(study) == 108
    assert set(matrix.IDS) == {*PANEL, *DEV}
    assert set(matrix.ARMS) == set(study_raw.LADDER)
    for u in matrix.IDS:
        for mode in ("full", "library"):
            actual = {a for v, b, a, k in study.values() if v == u and b == mode and k == 200}
            assert actual == set(study_raw.arms("s6c", u, mode))
            scans = [a for v, b, a, k in extension.values() if (v, b, k) == (u, mode, 200)]
            assert scans == (["Scan"] if u in DEV else [])
    with pytest.raises(AssertionError):
        matrix.selected("unregistered")


def test_frozen_b_supplement_is_identical_to_b_outside_the_plan():
    study = read(scan_extension.FILE)
    previous = read(lock.study_plan.paths("s6b")[0])
    assert study["prior"] == lock.digest(previous)
    assert study["sources"] == previous["sources"]
    assert study["adapters"] == matrix.adapters("s6bx")
    assert not study["treatments"].keys() & previous["treatments"].keys()
    assert study["inputs"] == {str(u): previous["inputs"][str(u)] for u in DEV}


def test_replies_and_case_partition():
    records = read(lock.PUB / "scale3_decision_log.json")
    counts = lock.replies(records)
    assert counts.pop("PropertyInvocation") == 1070
    assert counts.pop("roles") + counts.pop("seeds") == 4515 and sum(counts.values()) == 382


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "status", "family", "outside"])
def test_malformed_reply_census(mutation):
    data = read(lock.PUB / "scale3_decision_log.json")
    group = data[0]["operations"]
    if mutation == "outside":
        data[0]["uid"] = -1
    elif mutation == "missing":
        group.pop()
    elif mutation == "duplicate":
        group[0]["request"] = group[1]["request"]
    elif mutation == "status":
        group[0]["final_status"] = "invalid"
    else:
        group[0]["task"] = "arbitrary"
    with pytest.raises(AssertionError):
        lock.replies(data)


def test_drop_all_provider_settings(monkeypatch):
    for name in ("DEPESEEK_TEST", "DEEPSEEK_TEST", "GEMINI_TEST", "OPENAI_TEST", "LLM_API_TEST"):
        monkeypatch.setenv(name, "dummy")
    with monkeypatch.context() as sandbox:
        sandbox.setattr(os, "environ", dict(os.environ))
        matrix.scrub()
        assert not any(name.endswith("_TEST") and value == "dummy" for name, value in os.environ.items())
        assert os.environ["PYXIS_MAX_API_BUDGET_USD"] == "0"


@pytest.mark.parametrize("field,value", [("permits_closure", True), ("python", "3.9"), ("summaries", [])])
def test_external_summaries_apply_only_to_open_dispatch(field, value):
    info = read(descriptors.FILE)
    assert len(descriptors.validate(info)) == 64
    with pytest.raises(AssertionError):
        descriptors.validate(dict(info, **{field: value}))


def test_correction_or_hidden_attempt_cannot_replace_qa():
    logs = dict(regression="SKIPPED [1] a\nSKIPPED [1] b\n5900 passed, 2 skipped, 9 deselected in 300s\n",
                lint="Files PASSED\n")
    reg = dict(test_log=lock.study_qa.signature(logs["regression"]),
               lint_log=lock.study_qa.signature(logs["lint"]), tests="5900 passed, 2 skipped, 9 deselected in 300s",
               boundary="Files PASSED")
    lock.validate_logs(reg, logs)
    changed = deepcopy(logs)
    changed["regression"] = "FAILED old\n" + changed["regression"]
    with pytest.raises(AssertionError):
        lock.validate_logs(reg, changed)
    reg["test_log"] = lock.study_qa.signature(changed["regression"])
    with pytest.raises(AssertionError):
        lock.validate_logs(reg, changed)


def test_unavailable_cases_are_explicit_and_distinct_from_the_two_provider_skips():
    from scripts.s3 import sprint_qa as qa
    assert len(qa.EXTERNAL) == len(set(qa.EXTERNAL)) == 9
    assert all("test_pycg_index.py" in node or "test_failure_taxonomy_and_exit_gates.py" in node
               for node in qa.EXTERNAL)
    assert not any("live_and_recorded" in node for node in qa.EXTERNAL)
