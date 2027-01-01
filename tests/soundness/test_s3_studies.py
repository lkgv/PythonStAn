"""Design and integrity guards for the two exploratory offline studies."""
from pathlib import Path

import pytest

from scripts.s3 import study_workers as workers
from scripts.s3.study_plan import delta, generate, restore
from scripts.s3.study_launch import selected
from scripts.v31.s3_design import manifest


@pytest.mark.parametrize("before, after", [
    ("", "one\ntwo\n"), ("a\nb\nc\n", "a\nd\nc\ne\n"),
    ("one\ntwo\n", "two\n"), ("a\n" * 300, "a\n" * 140 + "b\n" + "a\n" * 159),
])
def test_restore_edits(before, after):
    assert restore(before, delta(before, after)) == after


def test_cannot_reorder_hunks_or_patch_an_unrelated_file():
    with pytest.raises(AssertionError):
        restore("x\ny\n", [[1, 2, ""], [0, 1, "z\n"]])
    for path in ("scripts/v31/s3_freeze.py", "tests/soundness/../other.py", "/tmp/q.py"):
        with pytest.raises(AssertionError):
            generate({path: {}}, {})


def test_fixed_subsets():
    a, b = selected("s6a"), selected("s6b")
    assert b == manifest()
    assert a.items() < b.items()
    assert len(a) == 66 and len(b) == 286
    assert all(cap == 200 and label in ("B", "P0", "L", "-V", "NoV")
               for uid, mode, label, cap in a.values())
    assert {uid for uid, _, label, _ in a.values() if label == "-V"} == {6, 39, 40}
    with pytest.raises(AssertionError):
        selected("s2r")


def test_each_build_requires_its_own_baseline(tmp_path: Path):
    ran = []
    names = ["6:full:P0:200", "6:library:B:200", "6:full:B:200", "6:library:L:200"]

    def launch(home, tag, name, item):
        uid, mode, arm, _ = item
        assert tag == "s6a" and home == tmp_path
        assert arm == "B" or f"{uid}:{mode}:B:200" in ran
        ran.append(name)
        return True

    workers.execute(tmp_path, "s6a", 2, names, launch)
    assert sorted(ran) == sorted(names)
    with pytest.raises(ValueError):
        workers.execute(tmp_path, "s6a", 1, [names[0]], launch)
    with pytest.raises(AssertionError):
        workers.execute(tmp_path, "s6a", 1, names + names, launch)
    with pytest.raises(AssertionError):
        workers.execute(tmp_path, "s6a", 1, ["6:full:L:512"], launch)



def test_additional_open_key_does_not_change_the_projection_or_need_a_port(monkeypatch):
    from collections import Counter
    from types import SimpleNamespace as NS
    from pythonstan.clients_and_eval.type_inference_client import NormalizedTypeRecord
    from scripts.s3.study_measure import StudyLookup, type_audit
    log = object.__new__(StudyLookup)
    log.open_keys = {(1, "local")}
    log.solved = True
    log.output = NS(pt_solver=NS(is_all_callers_closed=lambda key: True))
    log.changes, log.original, log.observations = [], [], Counter()
    scope = NS(scope_id=1)
    val = NS(v_exact=[1], v_heur=[], omega_open=[], relies_on_heuristic=lambda: False)
    row = NormalizedTypeRecord("sample", "fn", "local", ("str",), True)
    monkeypatch.setattr(type_audit, "_param_names", lambda _: ())
    monkeypatch.setattr(type_audit._TypeLookup, "record", lambda *_: row)
    assert log.record(scope, "local", val) is row
    assert log.original[0].inferred_types == row.inferred_types and not log.original[0].has_open_boundary
    assert log.changes[0]["obligation"] and not log.changes[0]["formal"]
    assert log.record(scope, "local", val, True) is row and len(log.changes) == 1
    monkeypatch.setattr(type_audit.MeasuredLookup, "record", lambda *_: "ordinary")
    assert log.record(scope, "ordinary", val) == "ordinary"
    from dataclasses import replace
    monkeypatch.setattr(type_audit._TypeLookup, "record", lambda *_: replace(row, has_open_boundary=False))
    with pytest.raises(AssertionError):
        log.record(scope, "local", val)


def test_partial_study_requires_exactly_its_precommitted_groups():
    from scripts.s3.study_pairs import check, expected
    assert len(expected("s6a", 6, "full")) == 5
    assert len(expected("s6a", 41, "library")) == 3
    with pytest.raises(AssertionError):
        check("s6a", dict(uid=6, mode="full", arms=[]))
    with pytest.raises(AssertionError):
        expected("s6a", 0, "library")
