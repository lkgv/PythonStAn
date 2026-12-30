"""Exercise runtime evidence capture in disposable Python test projects."""

from __future__ import annotations

from pathlib import Path

from pythonstan.clients_and_eval.dynamic_truth_tracer import (
    DynamicTruthTracer,
    normalize_runtime_frame_scope,
)


def test_normalize_project_frames(tmp_path: Path) -> None:
    """Package names and comprehension scopes are stable across Python versions."""
    root = str(tmp_path)
    nested = "outer.<locals>.inner.<locals>.<listcomp>.<dictcomp>.<setcomp>"
    assert normalize_runtime_frame_scope(root, "pkg/sample.py", nested) == (
        "pkg.sample",
        "outer.<locals>.inner",
    )
    assert normalize_runtime_frame_scope(root, "pkg/__init__.py", "<listcomp>") == (
        "pkg",
        "<module>",
    )
    assert normalize_runtime_frame_scope(root, "__init__.py", "f") == (tmp_path.name, "f")
    assert normalize_runtime_frame_scope(root, "pkg/a.py", "f.<genexpr>") == (
        "pkg.a",
        "f.<genexpr>",
    )
    assert normalize_runtime_frame_scope(root, "<stdin>", "f") is None
    assert normalize_runtime_frame_scope(root, "../outside.py", "f") is None
    assert normalize_runtime_frame_scope(root, root, "f") is None
    assert normalize_runtime_frame_scope(root, ".vm/lib/site-packages/dependency.py", "f") is None
    link = tmp_path / "symlink.py"
    link.symlink_to(tmp_path.parent / "outside.py")
    assert normalize_runtime_frame_scope(root, str(link), "f") is None


def test_collect_unittest_fixture(tmp_path: Path) -> None:
    """A real test run observes decoration, inheritance, and comprehension calls."""
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "subject.py").write_text(
        """
def decorate(operation):
    def wrapper(value):
        return operation(value)
    return wrapper

class Parent:
    def get(self):
        return 7

class Child(Parent):
    pass

@decorate
def scalar(item):
    local = item.get()
    return local

def collect(values):
    result = [scalar(value) for value in values]
    return result

def fails():
    raise ValueError("expected")
""",
        encoding="utf-8",
    )
    (tmp_path / "test_project.py").write_text(
        """
from unittest import TestCase
from pkg.subject import Child, collect, fails

class Example(TestCase):
    def test_collect(self):
        self.assertEqual(collect([Child()]), [7])

    def test_fails(self):
        with self.assertRaises(ValueError):
            fails()
""",
        encoding="utf-8",
    )
    observed = DynamicTruthTracer().collect_in_isolated_subprocess(
        str(tmp_path), ("-m", "unittest", "test_project")
    )
    assert not observed.timed_out
    assert observed.project_name == tmp_path.name
    assert observed.tests_executed == 2
    assert {
        ("test_project.Example.test_collect", "pkg.subject.collect"),
        ("pkg.subject.collect", "pkg.subject.decorate.<locals>.wrapper"),
        ("pkg.subject.decorate.<locals>.wrapper", "pkg.subject.scalar"),
        ("pkg.subject.scalar", "pkg.subject.Parent.get"),
        ("test_project.Example.test_fails", "pkg.subject.fails"),
    } <= observed.observed_edges
    assert observed.observed_types["pkg.subject", "scalar", "item"] == frozenset(
        {"pkg.subject.Child"}
    )
    assert observed.observed_types["pkg.subject", "scalar", "local"] == frozenset({"builtins.int"})
    assert observed.observed_types["pkg.subject", "scalar", "<return>"] == frozenset(
        {"builtins.int"}
    )
    assert observed.observed_types["pkg.subject", "collect", "result"] == frozenset(
        {"builtins.list"}
    )
    assert ("pkg.subject", "fails", "<return>") not in observed.observed_types
    assert ("pkg.subject", "Parent", "<return>") not in observed.observed_types
    assert ("pkg.subject.<module>", "pkg.subject.Parent") not in observed.observed_edges
    assert ("test_project.<module>", "test_project.Example") not in observed.observed_edges
    assert not tuple(tmp_path.rglob("__pycache__"))


def test_timeout_discards_partial_result(tmp_path: Path) -> None:
    """A real looping Python child stops at its deadline."""
    (tmp_path / "loop.py").write_text("while True:\n    pass\n", encoding="utf-8")
    observed = DynamicTruthTracer().collect_in_isolated_subprocess(
        str(tmp_path), ("loop.py",), timeout_sec=1
    )
    assert observed.timed_out
    assert observed.tests_executed == 0
    assert not observed.observed_types
    assert not observed.observed_edges


def test_disabled_site_hook_produces_empty_evidence(tmp_path: Path) -> None:
    """A child without startup hook observations reports an empty trace."""
    observed = DynamicTruthTracer().collect_in_isolated_subprocess(
        str(tmp_path), ("-S", "-c", "raise SystemExit(3)")
    )
    assert not observed.timed_out
    assert observed.tests_executed == 0
    assert not observed.observed_types
    assert not observed.observed_edges
