"""Private traces are unnecessary for this reproducibility and integrity audit."""

from __future__ import annotations

import copy

import pytest
from scripts.s3 import agile_panel as p, report_agile_panel as report
from scripts.v31.s3_tables import read


@pytest.fixture(scope="module")
def designs():
    return read(p.v.SPEC)


@pytest.fixture(scope="module")
def full():
    return read(p.named("integrated"))


def test_restore_all(designs):
    forest = p.v.restore(designs)
    assert set(forest) == {"s6p", "s6r", "s6t", "s6v", "s6n"}
    assert sum(map(lambda d: len(d["lock"]["cells"]), designs["runs"].values())) == 59
    assert p.v.source(forest["s6v"]) != p.v.source(forest["s6t"])


@pytest.mark.parametrize(
    "k",
    [
        "../escape.py",
        "/tmp/new.py",
        "pythonstan/tcb_core/../site.py",
        "tests/out.py",
        "pythonstan/tcb_core/binary.so",
        "pythonstan/tcb_core//test.py",
    ],
)
def test_path(k):
    with pytest.raises(AssertionError):
        p.v.safe(k, "s6r")


def test_correct_version_and_launcher(designs):
    mode, ids, arms = p.plan("accessors", designs)
    assert mode == "library" and ids == [41] and len(arms) == 6
    assert arms["s6tln"] == arms["s6tlm"] != arms["s6vln"] == arms["s6vlg"]
    broken = copy.deepcopy(designs)
    broken["runs"]["s6vl"]["lock"]["cells"].append([15, "library", "s6vlg"])
    with pytest.raises(AssertionError):
        p.plan("accessors", broken)


def test_no_double_credit():
    d = {
        "delta": {"x": {"hit": True, "joint": -1}, "y": {"hit": False, "joint": 1}},
        "stats": {"joint_hits": 8},
    }
    a = {"delta": {}, "stats": {"joint_hits": 9}}
    assert p.paired(a, d, "joint") == (set(), {"x"})
    assert p.paired(d, a, "joint") == ({"x"}, set())
    assert p.paired(d, d, "joint") == (set(), set())
    d["stats"]["joint_hits"] = 9
    with pytest.raises(AssertionError):
        p.paired(a, d, "joint")


def test_exact_is_stricter(full):
    data = p.verify(full)
    for a in report.ORDER[:-1]:
        assert not any(report.contrasts(data["panels"], a, "s6t", "joint"))
    assert report.match(data["panels"], "s6ts", "s6t")[2:7] == (4, 2, 2, 4, 2)
    assert report.match(data["panels"], "s6tm", "s6t")[2:7] == (17, 6, 11, 17, 6)


@pytest.mark.parametrize(
    "k", ["source", "roles", "mono", "gain", "offers", "false_proof", "scope", "alignment"]
)
def test_inconsistent_record(k, full):
    data = copy.deepcopy(full)
    r = data["panels"][1]["treatments"]["s6t"]
    view = r["views"]["Production"]
    if k == "source":
        r["source"] = "incorrect"
    if k == "roles":
        r["fixed"]["roles_sha256"] = "incorrect"
    if k == "mono":
        view["stats"]["singleton"] += 1
    if k == "gain":
        view["stats"]["joint_hits"] += 1
    if k == "offers":
        r["offers"][0] += 1
    if k == "false_proof":
        r["certificate"]["events"] += 10**6
    if k == "scope":
        r["views"].pop("Production")
    if k == "alignment":
        next(iter(view["delta"].values()))["expression"] = ["exact"]
    with pytest.raises(AssertionError):
        p.verify(data)


def test_public_balance():
    report.main(False)
