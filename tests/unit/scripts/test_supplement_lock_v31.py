"""Reproduce identities of planned requests without reading any responses."""

import json

import pytest
from scripts.v31 import supplement_lock as lock
from scripts.v31.isolated_source import include
from scripts.v31.native_report import PUB


def schedule():
    return json.loads((PUB / "complete_schedule.json").read_text())


def test_later_cost_entries_cannot_change_the_predeclared_partition(tmp_path, monkeypatch):
    before = lock.prior()
    f = tmp_path / "budget.csv"
    f.write_bytes(lock.LEDGER.read_bytes() + b"ignored,after,original,prefix\r\n")
    monkeypatch.setattr(lock, "LEDGER", f)
    assert lock.prior() == before
    all_rows, fresh = lock.check(schedule(), before)
    assert len(fresh) == 65 and len(all_rows) == 363 and not (fresh.keys() & before)


def test_ledger_prefix_tamper_stops_lock(tmp_path, monkeypatch):
    f = tmp_path / "budget.csv"
    f.write_bytes(b"wrong" + lock.LEDGER.read_bytes())
    monkeypatch.setattr(lock, "LEDGER", f)
    with pytest.raises(AssertionError):
        lock.prior()


@pytest.mark.parametrize(
    "field,value",
    [("model", "other"), ("thinking", True), ("max_tokens", 161), ("reserved_nano", 0)],
)
def test_inference_envelope_changes_rejected(field, value):
    x = schedule()
    x[field] = value
    with pytest.raises(AssertionError):
        lock.check(x, lock.prior())


def test_request_cannot_be_billed_twice():
    x = schedule()
    row = x["projects"]["15"]["items"][0]
    assert not row["fresh"]
    row["fresh"] = True
    with pytest.raises(AssertionError):
        lock.check(x, lock.prior())


def test_duplicate_hash_across_projects():
    x = schedule()
    x["projects"]["17"]["items"][0]["request"] = x["projects"]["15"]["items"][0]["request"]
    with pytest.raises(AssertionError):
        lock.check(x, lock.prior())


@pytest.mark.parametrize("name", ["../lib/foo.py", "/library/f.py", "src/example.yml"])
def test_input_names_are_relative_python_files(name):
    with pytest.raises(ValueError):
        include(name)


def test_non_test_module_eligibility():
    assert include("src/package/__init__.py") and include("src/package/contest.py")
    assert not include("tests/test_package.py")
    assert not include("src/package/tests/__init__.py")
