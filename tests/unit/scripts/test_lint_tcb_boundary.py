"""Exercise the scaffold boundary linter against temporary source files."""

from __future__ import annotations

import ast
import json
import runpy
import sys
from hashlib import sha256
from pathlib import Path
from textwrap import dedent

import pytest
from scripts import verify_task
from scripts.lint_surgical_redlines import (
    FROZEN_MANIFEST_REL,
    FROZEN_READONLY_PATHS,
    check_benchmark_coupling_ast,
    check_fake_llm_simulator_ast,
    check_frozen_file_hashes,
    check_heur_laundering_ast,
    check_provenance_suite,
)
from scripts.lint_tcb_boundary import (
    TRACER_REL_PATH,
    LintViolation,
    audit_python_file,
    check_import_allowed,
    classify_layer,
    main,
)

LINT_SCRIPT = Path(__file__).resolve().parents[3] / "scripts/lint_tcb_boundary.py"


def _write(repo: Path, name: str, source: str) -> Path:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(source).lstrip("\n"), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("path", "layer"),
    [
        ("pythonstan/utils/ast_helpers.py", 0),
        ("pythonstan/graph/__init__.py", 0),
        ("pythonstan/tcb_core/__init__.py", 1),
        ("pythonstan/tcb_core/errors.py", 1),
        ("pythonstan/tcb_core/lattice/value.py", 1),
        ("pythonstan/frontend/ast_loader.py", 2),
        ("pythonstan/tcb_core/global_base/values.py", 3),
        ("pythonstan/tcb_core/local_refine/local_state.py", 4),
        ("pythonstan/tcb_core/smt_seal/module_sealer.py", 5),
        ("pythonstan/tcb_core/gates/relinv_dsl.py", 6),
        ("pythonstan/tcb_core/orchestrator.py", 6),
        ("pythonstan/untrusted_llm/budget_and_cache.py", 7),
        ("pythonstan/clients_and_eval/config.py", 8),
        ("scripts/verify_task.py", -1),
    ],
)
def test_classifies_repository_paths(path: str, layer: int) -> None:
    assert classify_layer(path) == layer


def test_layer_one_compliant_file(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "pythonstan/tcb_core/errors.py",
        """
        from __future__ import annotations
        from typing import Final
        from pythonstan.utils.ast_helpers import TempVarGenerator

        NO_VALUE: str
        LABELS: Final[tuple[str, ...]] = ("ok",)
        VALUE = tuple(range(2))

        class Worker:
            fields = []

            def work(self, *, sizes: tuple[int, ...] = ()) -> None:
                local: list[int] = list(sizes)
                try:
                    local.pop()
                except IndexError:
                    return
        """,
    )
    assert audit_python_file(path, tmp_path) == []
    assert check_import_allowed(1, "typing") is None
    assert check_import_allowed(8, "pythonstan.untrusted_llm") is None
    assert check_import_allowed(-1, "pythonstan.anything") is None


@pytest.mark.parametrize(
    ("path", "source", "codes"),
    [
        (
            "pythonstan/tcb_core/ir_nodes.py",
            """
            import pythonstan.untrusted_llm
            import openai as sdk
            from typing import TYPE_CHECKING
            if TYPE_CHECKING:
                from pythonstan import clients_and_eval
                from pythonstan.tcb_core import global_base
                from urllib import request as net
            """,
            ["TCB001"] * 5,
        ),
        (
            "pythonstan/frontend/ast_loader.py",
            """
            import pythonstan.tcb_core.local_refine.local_state
            from pythonstan.tcb_core.global_base import values
            from pythonstan import world
            """,
            ["TCB001"] * 3,
        ),
        (
            "pythonstan/utils/ast_helpers.py",
            """
            from .other import *
            from . import child
            from pythonstan.frontend import ast_loader
            """,
            ["STY001", "STY001", "STY001", "TCB001"],
        ),
        (
            "pythonstan/tcb_core/gates/relinv_dsl.py",
            """
            from pythonstan.tcb_core.backfill import producer_backfill
            from pythonstan.tcb_core import orchestrator
            from pythonstan.tcb_core.gates import symbol_index_gate
            """,
            ["TCB001", "TCB001"],
        ),
        (
            "pythonstan/tcb_core/backfill/producer_backfill.py",
            "from pythonstan.tcb_core import orchestrator",
            ["TCB001"],
        ),
        (
            "pythonstan/untrusted_llm/budget_and_cache.py",
            "from pythonstan.clients_and_eval.config import Flag",
            ["TCB001"],
        ),
        (
            "pythonstan/tcb_core/errors.py",
            """
            import copy as copying
            import subprocess as processes
            from collections import deque as queue
            from typing import List
            from builtins import id as memory_address
            from x import Singleton as Base
            from importlib import import_module as dynamic
            from os import system as shell
            from builtins import eval as evaluate

            CONFIG: dict[str, str] = {}
            STATE = (queue(),)
            if True:
                NAMES = {x for x in range(2)}
            EMPTY = (1, 2)

            class Singleton:
                pass

            class Worker(Base):
                pass

            class MetaWorker(metaclass=Base):
                pass

            async def f(values: List[str] = [], *, keys=None) -> None:
                local = []
                copying.deepcopy(local)
                memory_address(local)
                processes.run(())
                shell("false")
                dynamic("random")
                evaluate("0")
                (lambda: None)()
                id(local)
            key = lambda data={}: data
            """,
            [
                "TCB002",
                "GLOB001",
                "GLOB001",
                "GLOB001",
                "GLOB002",
                "GLOB002",
                "GLOB002",
                "GLOB003",
                "PERF01",
                "DET001",
                "TCB002",
                "TCB003",
                "TCB004",
                "TCB003",
                "DET001",
                "GLOB003",
            ],
        ),
        (
            "pythonstan/tcb_core/errors.py",
            """
            from pythonstan.tcb_core.errors import TCBInvariantViolationError as Invariant
            try:
                raise RuntimeError
            except:
                raise
            try:
                raise RuntimeError
            except (ValueError, Invariant):
                raise
            try:
                raise RuntimeError
            except Exception:
                pass
            try:
                raise RuntimeError
            except Exception:
                raise
            """,
            ["ERR001", "ERR002", "ERR003"],
        ),
    ],
)
def test_reports_boundary_rules(tmp_path: Path, path: str, source: str, codes: list[str]) -> None:
    violations = audit_python_file(_write(tmp_path, path, source), tmp_path)
    assert [violation.code for violation in violations] == codes
    assert all(violation.file_path == path and violation.line > 0 for violation in violations)
    assert all(violation.message for violation in violations)


@pytest.mark.parametrize("path", [TRACER_REL_PATH, "scripts/verify_task.py"])
def test_allows_subprocess_only_in_exact_harness_paths(tmp_path: Path, path: str) -> None:
    source = """
        import subprocess
        from subprocess import run as run_process
        subprocess.run(())
        run_process(())
    """
    assert audit_python_file(_write(tmp_path, path, source), tmp_path) == []
    adjacent = _write(tmp_path, path.replace(".py", "_extra.py"), source)
    assert [violation.code for violation in audit_python_file(adjacent, tmp_path)] == ["TCB002"] * 4


def test_reports_file_and_function_limits_through_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(
        tmp_path,
        "pythonstan/tcb_core/errors.py",
        "def f():\n" + "    pass\n" * 60 + "# padding\n" * 390,
    )
    monkeypatch.chdir(tmp_path)
    assert main([str(path)]) == 1
    error = capsys.readouterr().err
    assert ":1: [LOC002]" in error
    assert ":451: [LOC001]" in error


def test_cli_defaults_to_package_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main([]) == 0
    assert "skipping scan" in capsys.readouterr().out

    path = _write(tmp_path, "pythonstan/tcb_core/errors.py", "def f():\n" + "    pass\n" * 59)
    _write(tmp_path, "README.txt", "invalid python syntax")
    assert main(["README.txt", "missing.py"]) == 0
    assert main([]) == 0
    assert "1 file(s)" in capsys.readouterr().out

    path.write_text("def broken(\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [str(LINT_SCRIPT)])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(LINT_SCRIPT), run_name="__main__")
    assert exc.value.code == 1
    assert "[SYN001]" in capsys.readouterr().err


def test_includes_syntax_diagnostic_and_precise_source_position(tmp_path: Path) -> None:
    path = _write(tmp_path, "pythonstan/utils/ast_helpers.py", "A = []\n")
    assert audit_python_file(path, tmp_path) == [
        LintViolation(
            "pythonstan/utils/ast_helpers.py",
            1,
            "GLOB001",
            "Module-level mutable state is forbidden",
        )
    ]


def test_verifier_exit_status(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert verify_task.run_step("success", [sys.executable, "-c", "pass"], tmp_path)
    assert not verify_task.run_step(
        "failure", [sys.executable, "-c", "raise SystemExit(7)"], tmp_path
    )
    assert "exited with code 7" in capsys.readouterr().err


def test_verifier_write_lock(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert not verify_task.verify_write_allowlist(tmp_path, set())
    assert "[Git Status]" in capsys.readouterr().err
    assert verify_task.run_step("initialize fixture", ["git", "init", "-q"], tmp_path)
    source = "original file.py"
    target = "renamed file.py"
    (tmp_path / source).write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "new folder").mkdir()
    unrelated = "new folder/tab\tfile.py"
    (tmp_path / unrelated).touch()
    assert verify_task.verify_write_allowlist(tmp_path, {source, unrelated})
    assert not verify_task.verify_write_allowlist(tmp_path, {source})
    assert repr(unrelated) in capsys.readouterr().err
    (tmp_path / unrelated).unlink()
    assert verify_task.run_step("stage fixture", ["git", "add", source], tmp_path)
    settings = [
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@invalid",
        "-c",
        "commit.gpgsign=false",
    ]
    command = ["git", *settings, "commit", "-qm", "fixture"]
    assert verify_task.run_step("commit fixture", command, tmp_path)
    assert verify_task.run_step("rename fixture", ["git", "mv", source, target], tmp_path)
    assert not verify_task.verify_write_allowlist(tmp_path, {target})
    assert source in capsys.readouterr().err
    assert verify_task.verify_write_allowlist(tmp_path, {source, target})


def _coverage_summary(lines: int, statements: int, branches: int, total: int) -> dict[str, int]:
    return {
        "covered_lines": lines,
        "num_statements": statements,
        "covered_branches": branches,
        "num_branches": total,
    }


def _write_coverage_report(path: Path, files: dict[str, dict[str, int]]) -> None:
    report = {"files": {name: {"summary": summary} for name, summary in files.items()}}
    path.write_text(json.dumps(report), encoding="utf-8")


def test_verifier_coverage_checks_lines_branches_and_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = tmp_path / "coverage.json"
    files = {
        "passing.py": _coverage_summary(90, 100, 17, 20),
        "line.py": _coverage_summary(89, 100, 17, 20),
        "branch.py": _coverage_summary(90, 100, 16, 20),
        "empty.py": _coverage_summary(0, 0, 0, 0),
    }
    _write_coverage_report(report, files)
    assert verify_task._check_coverage(report, ["passing.py", "empty.py"])
    assert not verify_task._check_coverage(report, ["line.py", "branch.py", "missing.py"])
    errors = capsys.readouterr().err
    assert "line.py line coverage" in errors
    assert "branch.py branch coverage" in errors
    assert "missing data for missing.py" in errors


@pytest.mark.parametrize(
    ("failed_step", "exit_code"),
    [
        (None, 0),
        ("TCB-AST-Lint", 1),
        ("Ruff-Lint", 1),
        ("Pytest-Micro-Suite", 1),
        ("Coverage-JSON", 1),
    ],
)
def test_verifier_cli_runs_all_gates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failed_step: str | None,
    exit_code: int,
) -> None:
    source = "scripts/example.py"
    test = "tests/test_example.py"
    for path in (source, test):
        (tmp_path / path).parent.mkdir()
        (tmp_path / path).touch()
    task = {"task_id": "TASK-99", "allowed_write_files": [source, test]}
    manifest = tmp_path / verify_task.MANIFEST_NAME
    manifest.write_text(json.dumps({"tasks": [{"task_id": "TASK-00"}, task]}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["verify_task.py", "--task-id", "TASK-99"])
    monkeypatch.setattr(
        verify_task, "verify_write_allowlist", lambda root, paths: paths == {source, test}
    )
    steps: list[str] = []

    def fake_run_step(label: str, cmd: list[str], cwd: Path) -> bool:
        steps.append(label)
        assert cwd == tmp_path
        assert cmd[0] == sys.executable
        if label == "Coverage-JSON" and failed_step != label:
            _write_coverage_report(Path(cmd[-1]), {source: _coverage_summary(9, 10, 0, 0)})
        return label != failed_step

    monkeypatch.setattr(verify_task, "run_step", fake_run_step)
    assert verify_task.main() == exit_code
    if failed_step is None:
        assert steps == [
            "TCB-AST-Lint",
            "Ruff-Lint",
            "Ruff-Format",
            "Mypy-Strict",
            "Pytest-Micro-Suite",
            "Coverage-JSON",
        ]
    else:
        assert steps[-1] == failed_step


def test_verifier_missing_deliverable_and_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    task: verify_task.TaskSpec = {"task_id": "TASK-99", "allowed_write_files": ["missing.py"]}
    assert not verify_task._verify_task(tmp_path, task)
    assert "Missing Deliverable" in capsys.readouterr().err
    (tmp_path / "missing.py").touch()
    monkeypatch.setattr(verify_task, "verify_write_allowlist", lambda root, paths: True)
    monkeypatch.setattr(verify_task, "find_spec", lambda name: None)
    assert not verify_task._verify_task(tmp_path, task)
    assert "Missing Tools" in capsys.readouterr().err


def test_verifier_handles_invalid_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["verify_task.py", "--task-id", "TASK-99"])
    assert verify_task.main() == 1
    assert "Verification Error" in capsys.readouterr().err
    (tmp_path / verify_task.MANIFEST_NAME).write_text('{"tasks": []}', encoding="utf-8")
    assert verify_task.main() == 1
    assert "Unknown task ID" in capsys.readouterr().err


def test_verifier_init_only_tests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run_step(label: str, cmd: list[str], cwd: Path) -> bool:
        assert label == "Pytest-Micro-Suite"
        assert "coverage" not in cmd
        assert cwd == tmp_path
        return True

    monkeypatch.setattr(verify_task, "run_step", fake_run_step)
    assert verify_task._run_tests(tmp_path, ["pythonstan/__init__.py"], ["tests/test_init.py"])


def test_frozen_file_hashes_and_repo_manifest_contract(tmp_path: Path) -> None:
    repo_root = LINT_SCRIPT.parents[1]
    real_manifest = repo_root / FROZEN_MANIFEST_REL
    assert len(FROZEN_READONLY_PATHS) == 11
    assert {f.relative_to(repo_root).as_posix() for f in
            (repo_root / "tests/golden_probes").glob("test_probe_*.py")} == set(FROZEN_READONLY_PATHS)
    assert check_frozen_file_hashes(repo_root, real_manifest) == []
    payload = json.loads(real_manifest.read_text(encoding="utf-8"))
    assert set(payload["frozen_readonly_sha256"]) == set(FROZEN_READONLY_PATHS)
    allowlist = payload["frozen_monolith_loc_allowlist"]
    for key in ("global_base/incremental_solver", "local_refine/transfer_engine"):
        spec = allowlist["pythonstan/tcb_core/" + key + ".py"]
        assert spec["readonly_frozen"] is False
        assert spec["exempt_codes"] == ["LOC001", "LOC002", "TCB_CC_EXCEEDED"]
    assert set(allowlist) == {
        "pythonstan/tcb_core/local_refine/transfer_engine.py",
        "pythonstan/tcb_core/global_base/incremental_solver.py",
        "pythonstan/tcb_core/orchestrator.py",
    }
    assert allowlist["pythonstan/tcb_core/orchestrator.py"]["max_file_loc"] == 1640
    assert allowlist["pythonstan/tcb_core/orchestrator.py"]["exempt_codes"] == ["LOC001"]

    manifest = tmp_path / FROZEN_MANIFEST_REL
    assert check_frozen_file_hashes(tmp_path, manifest) == []
    _write(tmp_path, FROZEN_MANIFEST_REL, "{not-json")
    assert [v.code for v in check_frozen_file_hashes(tmp_path, manifest)] == ["FROZEN001"]

    hashes: dict[str, str] = {}
    for rel in FROZEN_READONLY_PATHS:
        fp = _write(tmp_path, rel, f"VALUE = {rel!r}\n")
        hashes[rel] = sha256(fp.read_bytes()).hexdigest()
    manifest.write_text(json.dumps({"frozen_readonly_sha256": hashes}), encoding="utf-8")
    assert check_frozen_file_hashes(tmp_path, manifest) == []

    _write(tmp_path, "pythonstan/tcb_core/ir_nodes.py", "SOURCE_CHANGE = 1\n")
    assert not check_frozen_file_hashes(tmp_path, manifest)
    first, second = FROZEN_READONLY_PATHS[:2]
    (tmp_path / first).write_text("TAMPERED = 1\n", encoding="utf-8")
    (tmp_path / "tests/golden_probes/test_probe_four_stage_closed_loop.py").unlink()
    del hashes[second]
    manifest.write_text(json.dumps({"frozen_readonly_sha256": hashes}), encoding="utf-8")
    issues = check_frozen_file_hashes(tmp_path, manifest)
    assert {(v.file_path, v.code) for v in issues} == {
        (first, "FROZEN001"),
        (second, "FROZEN001"),
        ("tests/golden_probes/test_probe_four_stage_closed_loop.py", "FROZEN001"),
    }


def test_frozen_monolith_allowlist_and_pending_targets_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert classify_layer("pythonstan/tcb_core/backfill/new_worker.py") == 6
    assert classify_layer("pythonstan/tcb_core/closed_loop_refiner.py") == 6
    hashes = {
        rel: sha256(_write(tmp_path, rel, "X = 1\n").read_bytes()).hexdigest()
        for rel in FROZEN_READONLY_PATHS
    }
    manifest_data = {
        "frozen_readonly_sha256": hashes,
        "frozen_monolith_loc_allowlist": {
            "pythonstan/tcb_core/local_refine/transfer_engine.py": {
                "exempt_codes": ["LOC001", "LOC002", "TCB_CC_EXCEEDED"],
            },
            "pythonstan/tcb_core/global_base/incremental_solver.py": {
                "exempt_codes": ["LOC001", "LOC002", "TCB_CC_EXCEEDED"],
            },
            "pythonstan/tcb_core/orchestrator.py": {
                "max_file_loc": 1640,
                "exempt_codes": ["LOC001"],
            },
        },
    }
    _write(tmp_path, FROZEN_MANIFEST_REL, json.dumps(manifest_data))

    orch_ok = _write(tmp_path, "pythonstan/tcb_core/orchestrator.py", "X = 1\n" * 1640)
    assert audit_python_file(orch_ok, tmp_path) == []
    orch_over = _write(tmp_path, "pythonstan/tcb_core/orchestrator.py", "X = 1\n" * 1641)
    assert [v.code for v in audit_python_file(orch_over, tmp_path)] == ["LOC001"]
    orch_fn_cc = _write(
        tmp_path,
        "pythonstan/tcb_core/orchestrator.py",
        "def big(x):\n" + "    if x:\n        x -= 1\n" * 13 + "    pass\n" * 40,
    )
    assert {v.code for v in audit_python_file(orch_fn_cc, tmp_path)} == {
        "LOC002",
        "TCB_CC_EXCEEDED",
    }

    pending_rel = "pythonstan/frontend/entry_discovery.py"
    _write(
        tmp_path,
        pending_rel,
        "def big(x):\n" + "    if x:\n        x -= 1\n" * 13 + "    pass\n" * 40 + "# pad\n" * 400,
    )
    _write(tmp_path, "scripts/pending_surgical_targets.json", json.dumps([pending_rel]))
    monkeypatch.chdir(tmp_path)
    assert main(["--only", pending_rel]) == 1
    assert main(["--ignore-pending-targets", "--only", pending_rel]) == 0

    coupled = _write(
        tmp_path,
        pending_rel,
        'BAD = "DjangoCache"\n' + "# pad\n" * 460,
    )
    assert [v.code for v in audit_python_file(coupled, tmp_path, ignore_pending=True)] == [
        "B1_BENCHMARK_COUPLING"
    ]


@pytest.mark.parametrize(
    ("path", "source", "expected"),
    [
        ("pythonstan/tcb_core/gates/g.py", 'X = "EchoingStdin"', ["B1_BENCHMARK_COUPLING"]),
        ("pythonstan/tcb_core/gates/g.py", 'X = "DjangoCache"', ["B1_BENCHMARK_COUPLING"]),
        ("pythonstan/frontend/f.py", 'X = "BoundLoggerLazyProxy"', ["B1_BENCHMARK_COUPLING"]),
        (
            "pythonstan/untrusted_llm/u.py",
            'X = "src.click.core:Context"',
            ["B1_BENCHMARK_COUPLING"],
        ),
        ("pythonstan/tcb_core/local_refine/r.py", 'X = "wtforms"', ["B1_BENCHMARK_COUPLING"]),
        (
            "pythonstan/tcb_core/local_refine/r.py",
            "def f(o):\n    return o.FormMeta",
            ["B1_BENCHMARK_COUPLING"],
        ),
        (
            "pythonstan/tcb_core/global_base/g.py",
            "def f(module_trees):\n    return len(module_trees) <= 10",
            ["B1_BENCHMARK_COUPLING"],
        ),
        (
            "pythonstan/tcb_core/global_base/g.py",
            "def f(scope_ids):\n    return len(scope_ids) >= 1600",
            ["B1_BENCHMARK_COUPLING"],
        ),
        (
            "pythonstan/tcb_core/gates/g.py",
            '"""Docstring mentioning DjangoCache, wtforms, and EchoingStdin is allowed."""\n'
            'POLICY = "worklist_schedule_policy"\n'
            'NARROW = "enable_narrowing"\n'
            "def f(modules):\n    return len(modules) == 1\n",
            [],
        ),
        ("pythonstan/clients_and_eval/c.py", 'BENCH = "diskcache"', []),
        ("pythonstan/utils/u.py", 'BENCH = "structlog"', []),
    ],
)
def test_b1_benchmark_coupling_ast(
    tmp_path: Path, path: str, source: str, expected: list[str]
) -> None:
    tree = ast.parse(dedent(source).lstrip("\n"))
    direct = check_benchmark_coupling_ast(tree, path, classify_layer(path))
    assert [v.code for v in direct] == expected
    assert [v.code for v in audit_python_file(_write(tmp_path, path, source), tmp_path)] == expected


@pytest.mark.parametrize(
    ("path", "source", "expected"),
    [
        (
            "pythonstan/tcb_core/local_refine/r.py",
            "def f(val):\n    known = val.v_exact if val.v_exact else val.v_heur\n    return known",
            ["B2_HEUR_LAUNDERING"],
        ),
        (
            "pythonstan/tcb_core/global_base/g.py",
            "def f(solver, slot, val):\n"
            "    solver.add_base_fact(slot, ProductLatticeVal(val.v_heur))",
            ["B2_HEUR_LAUNDERING"],
        ),
        (
            "pythonstan/tcb_core/gates/g.py",
            "def f(solver, slot, val):\n    solver.add_base_fact(slot, v_exact=val.v_heur)",
            ["B2_HEUR_LAUNDERING"],
        ),
        (
            "pythonstan/tcb_core/backfill/b.py",
            "def f(mode, slot, val):\n"
            "    h = val.v_heur\n"
            "    return BackfillRecord(1, mode.CERTIFIED_ANCHOR_REDIRECT, slot, h)\n",
            ["B2_HEUR_LAUNDERING"],
        ),
        (
            "pythonstan/tcb_core/gates/g.py",
            "def f(solver, slot, val, ports):\n"
            "    if val.v_heur.contains(1) or not val.v_heur.is_empty():\n"
            "        out = ProductLatticeVal(val.v_exact, val.v_heur, ports)\n"
            "        solver.add_base_fact(slot, ProductLatticeVal(v_heur=val.v_heur))\n"
            "        return out\n"
            "    return None\n",
            [],
        ),
        (
            "pythonstan/clients_and_eval/c.py",
            "def f(val):\n    return val.v_exact if val.v_exact else val.v_heur",
            [],
        ),
    ],
)
def test_b2_heur_laundering_ast(
    tmp_path: Path, path: str, source: str, expected: list[str]
) -> None:
    tree = ast.parse(dedent(source).lstrip("\n"))
    direct = check_heur_laundering_ast(tree, path, classify_layer(path))
    assert [v.code for v in direct] == expected
    assert [v.code for v in audit_python_file(_write(tmp_path, path, source), tmp_path)] == expected


@pytest.mark.parametrize(
    ("path", "source", "expected"),
    [
        (
            "eval_closed_loop/fake_sim.py",
            "import ast\n"
            "class Wave4RealisticLLMClient(LLMProviderClient):\n"
            "    def complete(self, req):\n"
            "        return ast.parse(req.user_prompt)\n",
            ["B3_FAKE_LLM_SIM"],
        ),
        (
            "pythonstan/untrusted_llm/sim.py",
            "from ast import parse as parse_src\n"
            "def _helper(code):\n    return parse_src(code)\n"
            "class LocalSimulator:\n"
            "    def run(self, text):\n        return _helper(text)\n",
            ["B3_FAKE_LLM_SIM"],
        ),
        (
            "tests/unit/untrusted_llm/test_sim.py",
            "import ast\n"
            "class FakeRealisticLLMClient(LLMProviderClient):\n"
            "    def complete(self, req):\n"
            "        return ast.parse(req.user_prompt)\n",
            [],
        ),
        (
            "pythonstan/untrusted_llm/adapter.py",
            "class ReplayClient(LLMProviderClient):\n"
            "    def complete(self, req):\n"
            "        return req.user_prompt\n",
            [],
        ),
    ],
)
def test_b3_fake_llm_simulator_ast(
    tmp_path: Path, path: str, source: str, expected: list[str]
) -> None:
    tree = ast.parse(dedent(source).lstrip("\n"))
    assert [v.code for v in check_fake_llm_simulator_ast(tree, path)] == expected
    assert [v.code for v in audit_python_file(_write(tmp_path, path, source), tmp_path)] == expected


def test_repository_laws_require_local_inputs(tmp_path: Path) -> None:
    assert [i.code for i in check_provenance_suite(tmp_path)] == ["MANIFEST001"]
    _write(tmp_path, FROZEN_MANIFEST_REL, "{}")
    assert [i.code for i in check_provenance_suite(tmp_path)] == ["LAW001"]
    suite = "tests/soundness/test_algebraic_provenance_laws.py"
    for source in ("def ?", "pass", "def run_laws(): pass"):
        _write(tmp_path, suite, source)
        issues = check_provenance_suite(tmp_path)
        assert issues and all(i.code == "LAW001" for i in issues)
