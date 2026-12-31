"""Input inventories, receipt identity, and changed-world safety checks."""

from __future__ import annotations

import pytest
from scripts.v31 import anchor_measure, isolate_measure as measure
from scripts.v31.isolate_decisions import answer, identity, key, options
from scripts.v31.isolate_receipts import receipt, scheduling
from scripts.v31.isolated_source import copy_kept, hashroot, include
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_isolate import fractions, negative_report


@pytest.mark.parametrize(
    "module,keep",
    [
        ("src/pkg/prod.py", True),
        ("src/tests/__init__.py", False),
        ("testing/case.py", False),
        ("pkg/sub/test_core.py", False),
        ("pkg/core_test.py", False),
        ("pkg/prog_tests.py", False),
        ("pkg/conftest.py", False),
        ("pkg/protest.py", True),
    ],
)
def test_kept(module, keep):
    assert include(module) == keep


@pytest.mark.parametrize(
    "bad", ["/escape.py", "../file.py", "src//file.py", "x.pyc", "folder/./child.py"]
)
def test_bad_paths(bad):
    with pytest.raises(ValueError):
        include(bad)


def test_physical_copy_and_digest(tmp_path):
    root = tmp_path / "base"
    root.mkdir()
    (root / "test_a.py").write_text("assert False")
    (root / "module.py").write_text("def f(): pass")
    files = hashroot(root)
    expected = {"module.py": files["module.py"]}
    assert copy_kept(root, tmp_path / "new", files) == expected
    assert hashroot(tmp_path / "new") == expected
    with pytest.raises(ValueError):
        copy_kept(root, tmp_path / "new", files)
    (root / "module.py").write_text("def g(): pass")
    with pytest.raises(AssertionError):
        copy_kept(root, tmp_path / "changed", files)


def sample():
    old = dict(
        scope="m.f",
        key="a",
        line=4,
        column=2,
        static="m.a",
        model="m.a",
        protected=True,
        allowed=["m.a", "m.b"],
        candidates=["m.a", "m.b"],
    )
    old["decisions"] = {"model": {"request": "0" * 64, "target": "m.a", "reason": "ok"}}
    new = dict(
        scope="m.f",
        key="a",
        line=4,
        column=2,
        static="m.b",
        model="m.a",
        protected=False,
        allowed=["m.b", "m.a"],
        candidates=["m.b", "m.a"],
        available=True,
        request="0" * 64,
        reason="ok",
    )
    return old, new


def test_rerank_survives_canonical_prompt_identity():
    old, r = sample()
    stats = scheduling([r], {"a": old})
    assert stats["reranked"] == stats["rank1_changed"] == stats["shield_changed"] == 1
    assert stats["allowed_changed"] == stats["paired_equal"] == 0
    assert fractions(stats)["coverage_pct"] == 100


@pytest.mark.parametrize(
    "changes",
    [
        {"request": "f" * 64},
        {"model": "m.b"},
        {"reason": "other"},
        {"available": False},
        {"key": "x"},
        {"line": 14},
        {"candidates": ["m.b", "m.c"]},
    ],
)
def test_wrong_cache_identity(changes):
    before, after = sample()
    with pytest.raises(AssertionError):
        receipt(dict(after, **changes), before)


def test_missing_pair_and_full_static():
    old, r = sample()
    missing = dict(r, key="b", available=False, request="f" * 64, reason="not covered", model=None)
    ignored = dict(missing, key="a")
    assert scheduling([ignored, missing], {"a": old})["changed_request"] == 1
    table = dict(source="abc", offers=[r, missing])
    assert options(table, "S2") == options(table, "O2")
    assert [x["key"] for x in options(table, "S2")["offers"]] == ["a"]
    assert [x["key"] for x in options(table, "full")["offers"]] == ["a", "b"]
    assert options(table, "H")["offers"] == []
    assert key(table, "full") != key(table, "S2")
    assert key(table, "S2") != key(table, "O2")
    assert key(dict(table, offers=[r]), "full") == key(dict(table, offers=[r]), "S2")
    with pytest.raises(ValueError):
        identity("unknown")


def test_truncation_not_absence():
    assert not answer(None, None, None)["available"]
    assert answer(None, None, {"status": "length"}) == dict(
        available=True, reason="length", model=None
    )


def test_seal_includes_nonreceipt_fields(monkeypatch):
    monkeypatch.setattr(anchor_measure, "signature", lambda item: "pub")
    u = dict(field=1, published="pub")
    u["unscored_hash"] = fingerprint(u)
    raw = dict(u, closed_failures=[], r10={}, inclusion={})
    measure.verify_seal(raw, u)
    with pytest.raises(AssertionError):
        measure.verify_seal(dict(raw, field=2), dict(u, field=2))
    with pytest.raises(AssertionError):
        measure.verify_seal(raw, dict(u, r10={}))


def test_discrepancy_classes_include_changed_exposure():
    raw = {"r10": {"after": {"false_silences": ["pkg.a", "pkg.b", "pkg.c"]}}}
    obs = {
        ("test_foo.case", "pkg.a"),
        ("test_foo.case", "pkg.b"),
        ("pkg.x", "pkg.b"),
        ("pkg.c", "pkg.x"),
        ("pkg.a", "pkg.x"),
    }
    rows = measure.negative_cases(raw, obs)
    assert negative_report(rows) == dict(
        retained_in=1, test_in_only=1, caller_only=1, production_out=2
    )
    with pytest.raises(AssertionError):
        negative_report(rows + rows)
