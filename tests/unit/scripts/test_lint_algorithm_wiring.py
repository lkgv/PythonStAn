"""Executable contracts for wiring, TCB boundaries, and the task verifier."""

import ast
import json
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest
from scripts import lint_algorithm_wiring as wiring, lint_tcb_boundary as boundary, verify_task

ENGINE = "pythonstan/tcb_core/transfer_engine.py"
OPTIONS = "pythonstan/tcb_core/options.py"
ORCHESTRATOR = "pythonstan/tcb_core/orchestrator.py"
ADAPTER = "pythonstan/untrusted_llm/live_api_adapter.py"
PROBE = "tests/golden_probes/test_probe_flow.py"
MICRO = "tests/test_flow.py"


def source(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(text).lstrip("\n"), encoding="utf-8")
    return path


def registry(root: Path, *, option: bool = False) -> Path:
    requirements = {"widening_delay": {"expected_consumers": [ENGINE]}} if option else {}
    manifest = {"options_registry": {"ai_options": requirements}}
    return source(root, wiring.MANIFEST, json.dumps(manifest))


@pytest.mark.parametrize(
    "access",
    (
        "if opts.widening_delay: return chooser.select_strategy(value)",
        "return chooser.select_strategy(opts.widening_delay)",
        "match value:\n                case _ if opts.widening_delay: return value",
        "delay = opts.widening_delay\n            if delay > 0: return value",
        "delay = opts.widening_delay\n            return delay > 0 or value == 0",
    ),
)
def test_six_live_rules_accept_the_same_repository(tmp_path: Path, access: str) -> None:
    source(tmp_path, OPTIONS, "class AbstractInterpOptions:\n    widening_delay: int\n")
    producer = """
        class Chooser:
            def select_strategy(self, value: int) -> int: return value
        def compute_value(value: int) -> int: return value
    """
    source(tmp_path, "pythonstan/tcb_core/strategy.py", producer)
    dispatch = """
        import pythonstan.tcb_core.strategy as strategy
        from pythonstan.tcb_core.options import AbstractInterpOptions
        from typing import assert_never as reject
        def _transfer(value: int, opts: AbstractInterpOptions) -> int:
            chooser = strategy.Chooser()
            candidates = tuple(map(strategy.compute_value, (value,)))
            # option access
            match candidates[0]:
                case 0: return chooser.select_strategy(value)
                case _: reject(value)
    """
    source(tmp_path, ENGINE, dispatch.replace("# option access", access))
    fallback = """
        def _lower_all(stmts):
            for stmt in stmts:
                try: collect(lower(stmt))
                except UnsupportedSyntaxFallbackError: collect(residual(stmt))
    """
    source(tmp_path, "pythonstan/frontend/ir_cfg_builder.py", fallback)
    source(tmp_path, "tests/ignored.py", "raise NotImplementedError()")
    assert wiring.run_all_wiring_checks(tmp_path, registry(tmp_path, option=True)) == []


@pytest.mark.parametrize(
    ("expected", "text"),
    [
        ("001", "def _transfer(self, x):\n    match x:\n        case _: self.opened()"),
        (
            "001",
            "def assert_never(x): return x\ndef _dispatch(x):\n    match x:\n"
            "        case _: assert_never(x)",
        ),
        ("002", "class Engine:\n    def visit_calculate(self): return self.visit_calculate()"),
        ("003", "def select_strategy(x: int) -> int: return x\nselect_strategy(0)"),
        ("004", "def _reject(): return lambda *args: (False, None, (), 'UNAVAILABLE')"),
        ("004 005", "def _advance(opts):\n    _ = opts.widening_delay"),
        ("005", "def _advance(opts): print(opts.widening_delay)"),
        ("005", "def _advance(opts):\n    delay = opts.widening_delay\n    return False and delay"),
        (
            "005",
            "def _advance(opts):\n    delay = opts.widening_delay\n"
            "    delay = 0\n    return delay > 0",
        ),
        ("005", "def _advance(opts):\n    delay = opts.widening_delay\n    return delay"),
        (
            "005",
            "def _advance(opts):\n    return False\n    delay = opts.widening_delay\n"
            "    return delay > 0",
        ),
        (
            "005",
            "def _advance(opts):\n    return 0\n    if opts.widening_delay: return 1",
        ),
        (
            "005",
            "def _advance(opts):\n    raise ValueError()\n    return int(opts.widening_delay)",
        ),
        (
            "006",
            dedent("""
            from somewhere import UnsupportedSyntaxFallbackError as Fallback
            def _modules(paths):
                for path in paths:
                    try:
                        load_module(path)
                    except Fallback:
                        continue
        """),
        ),
    ],
)
def test_wiring_diagnostics(tmp_path: Path, expected: str, text: str) -> None:
    path = ORCHESTRATOR if expected == "006" else ENGINE
    source(tmp_path, path, text)
    if "005" in expected:
        source(tmp_path, OPTIONS, "class AbstractInterpOptions:\n    widening_delay: int\n")
    issues = wiring.run_all_wiring_checks(tmp_path, registry(tmp_path, option="005" in expected))
    assert {issue.rule_id for issue in issues} == {f"WIRING{code}" for code in expected.split()}
    assert all(issue.line > 0 and issue.rel_path in (path, OPTIONS) for issue in issues)
    if "005" in expected:
        no_consumption = [issue.symbol for issue in issues if issue.rule_id == "WIRING005"]
        assert no_consumption == ["widening_delay"]


def test_typed_receivers_keep_active_defaults_and_dormant_siblings_distinct(tmp_path: Path) -> None:
    module = "pythonstan.tcb_core.reporter"
    receiver_program = """
        from dataclasses import dataclass
        from typing import Protocol
        class Sink(Protocol):
            def record(self, value: int) -> None: ...
        class Active(Sink):
            def record(self, value: int) -> None: return None
        class Concrete:
            def record(self, value: int) -> None: return None
        class Dormant:
            def record(self, value: int) -> None: return None
        @dataclass(frozen=True, slots=True)
        class Report:
            output: Concrete
            def emit(self) -> None: self.output.record(1)
        def _run(sink: Sink = Active()) -> None: sink.record(0)
        _run()
        Report(Concrete()).emit()
    """
    source(tmp_path, module.replace(".", "/") + ".py", receiver_program)
    found = wiring.check_w002_zero_dead_organs(wiring.index_production_package(tmp_path))
    expected = ("WIRING002", f"{module}.Dormant.record")
    assert [(issue.rule_id, issue.symbol) for issue in found] == [expected]

    explicit = receiver_program.replace("    _run()\n", "    _run(Concrete())\n")
    source(tmp_path, module.replace(".", "/") + ".py", explicit)
    found = wiring.check_w002_zero_dead_organs(wiring.index_production_package(tmp_path))
    assert [(issue.rule_id, issue.symbol) for issue in found] == [
        ("WIRING002", f"{module}.Active.record"),
        expected,
    ]


def test_w002_resolves_nominal_fields_in_calls_without_crediting_union_siblings(
    tmp_path: Path,
) -> None:
    module = "pythonstan.tcb_core.receivers"
    source(
        tmp_path,
        module.replace(".", "/") + ".py",
        """
        from dataclasses import dataclass
        class Solver:
            def record(self, value: int) -> None: return None
        class Unrelated:
            def record(self, value: int) -> None: return None
        class Alternative:
            def record(self, value: int) -> None: return None
        @dataclass
        class Payload:
            solver: Solver
            uncertain: Unrelated | Alternative
        @dataclass
        class Session:
            payload: Payload
    """,
    )
    source(
        tmp_path,
        "pythonstan/clients_and_eval/dispatch.py",
        """
        from pythonstan.tcb_core.receivers import Session as Output
        def _run(result: Output) -> None:
            result.payload.solver.record(0)
            list(map(result.payload.solver.record, (1,)))
            result.payload.uncertain.record(2)
    """,
    )
    index = wiring.index_production_package(tmp_path)
    found = wiring.check_w002_zero_dead_organs(index)
    assert [(issue.rule_id, issue.symbol) for issue in found] == [
        ("WIRING002", f"{module}.Unrelated.record"),
        ("WIRING002", f"{module}.Alternative.record"),
    ]


def test_scoped_wiring_uses_a_cross_module_type_and_reports_bad_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    protocol = """
        from typing import Protocol
        class Advisor(Protocol):
            def select_strategy(self, value: int) -> int: ...
    """
    source(tmp_path, "pythonstan/tcb_core/contract.py", protocol)
    consumer = """
        from pythonstan.tcb_core import contract as api
        def _evaluate(advisor: api.Advisor | None):
            if advisor is not None:
                advisor.select_strategy(0)
    """
    source(tmp_path, ENGINE, consumer)
    monkeypatch.chdir(tmp_path)
    assert wiring.main(["--scoped-files", ENGINE]) == 1
    assert f"{ENGINE}:4: [WIRING003]" in capsys.readouterr().err
    assert wiring.main(["--scoped-files", "missing.py"]) == 1
    assert "could not run" in capsys.readouterr().err


CORE = "pythonstan.tcb_core"
SUBPROCESS = "import subprocess\nsubprocess.run(())"
UPWARD = "import pythonstan.untrusted_llm"


@pytest.mark.parametrize(
    ("location", "imports", "codes"),
    [
        ("ir_nodes.py", f"from {CORE}.ir_ops import IROpStmt", ""),
        ("global_base/solver.py", f"from {CORE}.options import PointerAnalysisOptions", ""),
        (
            "options.py",
            "import pythonstan.frontend\nfrom . import helper\nfrom .peer import *",
            "TCB001 STY001 STY001 STY001",
        ),
        ("slice_telemetry_collector.py", f"import {CORE}.local_refine\n{UPWARD}", "TCB001"),
        ("gates/check.py", f"from {CORE}.backfill import update", "TCB001"),
        ("backfill/check.py", f"from {CORE} import orchestrator", "TCB001"),
        ("options.py", "import openai\nfrom pythonstan import missing", "TCB001 TCB001"),
        (ADAPTER, "from urllib import error\nimport urllib.request", ""),
        ("scripts/other.py", "import urllib.request\nimport socket", "TCB001 TCB001"),
        ("scripts/verify_task.py", SUBPROCESS, ""),
        (boundary.TRACER_REL_PATH, SUBPROCESS, ""),
        ("scripts/other.py", SUBPROCESS, "TCB002 TCB002"),
    ],
)
def test_import_policy(tmp_path: Path, location: str, imports: str, codes: str) -> None:
    path = (
        location
        if location.startswith(("scripts/", "pythonstan/"))
        else f"pythonstan/tcb_core/{location}"
    )
    actual = boundary.audit_python_file(source(tmp_path, path, imports), tmp_path)
    assert [issue.code for issue in actual] == codes.split()
    assert all(issue.file_path == path and issue.line > 0 for issue in actual)


def test_boundary_audits_state_execution_and_exception_constructs(tmp_path: Path) -> None:
    program = """
        from builtins import eval as evaluate, id as address
        from collections import deque as storage
        from copy import deepcopy as duplicate
        from importlib import import_module as load
        from external import Singleton as Base, get_factory
        from external import TCBInvariantViolationError as Invariant
        ANNOTATION_ONLY: str
        ALLOWED = (1, 2)
        GLOBALS: dict[str, str] = {}
        if True:
            STATE = (storage(),)
        class Engine(metaclass=Base):
            values = []
        def dispatch(clean=(), *, bad=[]):
            value = []
            evaluate("0")
            address(value)
            duplicate(value)
            load("external")
            get_factory()()
            try: run()
            except: raise
            try: run()
            except (ValueError, Invariant): raise
            try: run()
            except Exception: pass
        mapper = lambda state={}: state
    """
    path = source(tmp_path, "pythonstan/tcb_core/errors.py", program)
    issues = boundary.audit_python_file(path, tmp_path)
    assert " ".join(issue.code for issue in issues) == (
        "GLOB001 GLOB001 GLOB002 GLOB003 TCB003 DET001 PERF01 TCB004 ERR001 ERR002 ERR003 GLOB003"
    )


def test_mccabe_exact_limits_and_nested_function_allowance(tmp_path: Path) -> None:
    grammar = """
        async def branches(items, streams):
            values = [item if item else 0 for item in items if item and items]
            try:
                async for value in streams:
                    while value:
                        match value:
                            case True: return values
                            case _: return 0
            except TypeError: raise
    """
    fn = ast.parse(dedent(grammar)).body[0]
    assert isinstance(fn, ast.AsyncFunctionDef)
    assert boundary.compute_function_mccabe(fn) == 10
    body = "def outer(value):\n" + "    if value: value -= 1\n" * 11
    inner = "    async def nested(value):\n" + "        if value: value -= 1\n" * 12
    path = source(tmp_path, "pythonstan/tcb_core/ir_ops.py", body + inner)
    outer = ast.parse(path.read_bytes()).body[0]
    assert isinstance(outer, ast.FunctionDef)
    nested = outer.body[-1]
    assert isinstance(nested, ast.AsyncFunctionDef)
    assert boundary.compute_function_mccabe(outer) == 12
    assert boundary.compute_function_mccabe(nested) == 13
    assert [(issue.code, issue.line) for issue in boundary.audit_python_file(path, tmp_path)] == [
        ("TCB_CC_EXCEEDED", 13)
    ]
    debt = body.replace("outer", "stmt_read_vars")
    legacy = source(tmp_path, "pythonstan/tcb_core/ir_nodes.py", debt)
    assert not boundary.audit_python_file(legacy, tmp_path)
    legacy.write_text(debt + "    if value: value -= 1\n", encoding="utf-8")
    assert [d.code for d in boundary.audit_python_file(legacy, tmp_path)] == ["TCB_CC_EXCEEDED"]


def test_tcb_cli_checks_root_files_and_size_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert boundary.main([]) == 0
    assert "skipping scan" in capsys.readouterr().out
    assert boundary.main(["miss.txt"]) == 0
    (tmp_path / "legacy").mkdir()
    (tmp_path / "CODE_STANDARD.txt").symlink_to(tmp_path / "absent")
    path = source(
        tmp_path, "scripts/check.py", "def check():\n" + "    pass\n" * 60 + "# padding\n" * 390
    )
    assert boundary.main([]) == 1
    stderr = capsys.readouterr().err
    assert stderr.count("DIRTY_REPO_ROOT") == 2
    assert ":1: [LOC002]" in stderr and ":451: [LOC001]" in stderr
    path.write_text("def broken(", encoding="utf-8")
    assert boundary.main(["--only", "scripts/check.py", "missing.py"]) == 1
    stderr = capsys.readouterr().err
    assert "[SYN001]" in stderr and "[PATH001]" in stderr


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True)


def commit_fixture(root: Path) -> None:
    identity = ("-c", "user.name=Fixture", "-c", "user.email=test@invalid")
    git(root, *identity, "commit", "--no-gpg-sign", "-qm", "fixture")


def test_git_write_lock(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert not verify_task.verify_write_allowlist(tmp_path, set())
    assert "[Git Status]" in capsys.readouterr().err
    git(tmp_path, "init", "-q")
    old, new, untracked = "old name.py", "new name.py", "folder/has\ttab.py"
    source(tmp_path, old, "VALUE = 3")
    git(tmp_path, "add", old)
    commit_fixture(tmp_path)
    git(tmp_path, "mv", old, new)
    assert not verify_task.verify_write_allowlist(tmp_path, {new})
    assert repr(old) in capsys.readouterr().err
    git(tmp_path, "reset", "-q", "HEAD", "--")
    git(tmp_path, "add", "-N", new)
    assert verify_task._diff_paths(git(tmp_path, "diff", "--name-status", "-z")) == {old, new}
    source(tmp_path, untracked, "VALUE = 4")
    assert not verify_task.verify_write_allowlist(tmp_path, {old, new})
    assert repr(untracked) in capsys.readouterr().err
    assert verify_task.verify_write_allowlist(tmp_path, {old, new, untracked})


def coverage_report(path: Path, reports: dict[str, tuple[int, int, int, int]]) -> None:
    keys = ("covered_lines", "num_statements", "covered_branches", "num_branches")
    files = {
        name: {"summary": dict(zip(keys, values, strict=True))} for name, values in reports.items()
    }
    path.write_text(json.dumps({"files": files}), encoding="utf-8")


def test_coverage_thresholds(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    result = tmp_path / "coverage.json"
    coverage_report(
        result,
        {
            "boundary.py": (90, 100, 17, 20),
            "empty.py": (0, 0, 0, 0),
            "line.py": (89, 100, 20, 20),
            "branch.py": (100, 100, 16, 20),
        },
    )
    assert verify_task._check_coverage(result, ["boundary.py", "empty.py"])
    assert not verify_task._check_coverage(result, ["line.py", "branch.py", "missing.py"])
    stderr = capsys.readouterr().err
    assert "line.py line coverage is below 90%" in stderr
    assert "branch.py branch coverage is below 85%" in stderr
    assert "missing data for missing.py" in stderr


@pytest.mark.parametrize("location", ("", "docs/specs", verify_task._SUPPLIED_ARTIFACTS))
@pytest.mark.parametrize(
    "stop", ("", "Algorithm-Wiring", "Coverage-JSON", "Golden-Probes", "legacy")
)
def test_verifier_command_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: str, location: str
) -> None:
    task_id = "TASK-99" if stop == "legacy" else "TASK-V21-99"
    module = "scripts/example.py"
    writes = [module, MICRO, PROBE]
    task = {"task_id": task_id, "allowed_write_files": writes}
    path = str(Path(location) / verify_task.MANIFEST_NAME)
    manifest = source(tmp_path, path, json.dumps({"tasks": [{"task_id": "other"}, task]}))
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", path)
    commit_fixture(tmp_path)
    linked = location == verify_task._SUPPLIED_ARTIFACTS
    worktree = tmp_path / ("linked worktree" if linked else ".")
    if linked:
        git(tmp_path, "worktree", "add", "--detach", str(worktree))
    for write in writes:
        source(worktree, write, "# fixture")
    monkeypatch.chdir(worktree)
    monkeypatch.setattr(sys, "argv", ["verify_task.py", "--task-id", task_id])
    called: list[str] = []

    def run(label: str, cmd: list[str], cwd: Path) -> bool:
        assert cwd == worktree and cmd[0] == sys.executable
        called.append(label)
        if label == "Algorithm-Wiring":
            assert cmd[1:-1] == ["scripts/lint_algorithm_wiring.py", "--full-repo", "--manifest"]
            assert Path(cmd[-1]) == manifest
        if label == "Pytest-Micro-Suite":
            assert cmd[-1] == MICRO and PROBE not in cmd
        if label == "Golden-Probes":
            assert cmd[1:] == ["-m", "pytest", "-q", PROBE]
        if label == "Coverage-JSON" and stop != label:
            coverage_report(Path(cmd[-1]), {module: (90, 100, 17, 20)})
        return label != stop

    monkeypatch.setattr(verify_task, "run_step", run)
    success = stop in ("", "legacy")
    assert verify_task.main() == int(not success)
    expected = [
        "TCB-AST-Lint",
        "Algorithm-Wiring",
        "Ruff-Lint",
        "Ruff-Format",
        "Mypy-Strict",
        "Pytest-Micro-Suite",
        "Coverage-JSON",
        "Golden-Probes",
    ]
    if stop == "legacy":
        expected.remove("Algorithm-Wiring")
    assert called == (expected if success else expected[: expected.index(stop) + 1])


def test_verifier_rejects_invalid_manifest_missing_file_and_missing_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    task_id = "TASK-V21-99"
    task: verify_task.TaskSpec = {"task_id": task_id, "allowed_write_files": ["missing.py"]}
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["verify_task.py", "--task-id", task_id])
    assert verify_task.main() == 1
    manifest = source(tmp_path, verify_task.MANIFEST_NAME, '{"tasks": []}')
    assert verify_task.main() == 1
    assert "Unknown task ID" in capsys.readouterr().err
    monkeypatch.setattr(verify_task, "verify_write_allowlist", lambda *_args: True)
    assert not verify_task._verify_task(tmp_path, task, manifest)
    assert "Missing Deliverable" in capsys.readouterr().err
    source(tmp_path, "missing.py", "VALUE = 1")
    monkeypatch.setattr(verify_task, "find_spec", lambda _name: None)
    assert not verify_task._verify_task(tmp_path, task, manifest)
    assert "Missing Tools" in capsys.readouterr().err


@pytest.mark.parametrize("case", ("pass", "partial", "failed", "init-only"))
def test_real_coverage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    source(tmp_path, "pyproject.toml", '[tool.coverage.report]\nexclude_lines = [".*"]\n')
    init = "pythonstan/__init__.py"
    module = "pythonstan/example.py"
    source(tmp_path, init, "")
    source(tmp_path, module, "def choose(flag):\n    if flag:\n        return 1\n    return 0\n")
    assertion = {
        "pass": "choose(False) == 0",
        "partial": "choose(True) == 1",
        "failed": "choose(True) == 0",
        "init-only": "True",
    }[case]
    source(
        tmp_path,
        MICRO,
        f"from pythonstan.example import choose\n"
        f"def test_choose():\n    assert choose(True) == 1\n    assert {assertion}\n",
    )
    targets = [init] if case == "init-only" else [init, module]
    assert verify_task._run_tests(tmp_path, targets, [MICRO]) is (case in ("pass", "init-only"))


def test_w002_requires_protocol_instance_to_reach_a_called_member(tmp_path: Path) -> None:
    source(
        tmp_path,
        ENGINE,
        """
        from typing import Protocol
        class Sink(Protocol):
            def record(self, value: int) -> None: ...
        class Live(Sink):
            def record(self, value: int) -> None: return None
            def unrelated(self) -> int: return 0
        class Dormant(Sink):
            def record(self, value: int) -> None: return None
        def _publish(sink: Sink) -> None:
            sink.record(1)
        _publish(Live())
        sample = Dormant()
        """,
    )
    found = wiring.check_w002_zero_dead_organs(wiring.index_production_package(tmp_path))
    assert [issue.symbol.rsplit(".", 2)[-2:] for issue in found] == [
        ["Live", "unrelated"],
        ["Dormant", "record"],
    ]


def test_w002_requires_inherited_configparser_dispatch(tmp_path: Path) -> None:
    source(
        tmp_path,
        ENGINE,
        """
        from configparser import ConfigParser as Parser
        class Live(Parser):
            def optionxform(self, option: str) -> str: return option
        class Unused(Parser):
            def optionxform(self, option: str) -> str: return option
        class Lookalike:
            def optionxform(self, option: str) -> str: return option
            def read_string(self, text: str) -> None: return None
        Live().read_string("[one]")
        unused = Unused()
        Lookalike().read_string("[one]")
        """,
    )
    found = wiring.check_w002_zero_dead_organs(wiring.index_production_package(tmp_path))
    assert [issue.symbol.rsplit(".", 2)[-2:] for issue in found] == [
        ["Unused", "optionxform"],
        ["Lookalike", "optionxform"],
    ]


def test_w002_resolves_exception_property_reads(tmp_path: Path) -> None:
    source(
        tmp_path,
        ENGINE,
        """
        class Base(ValueError): ...
        class Rejection(Base):
            @property
            def reason(self) -> str: return "reason"
        class Other:
            @property
            def reason(self) -> str: return "other"
        def _report() -> str:
            try: _operation()
            except Rejection as error: return error.reason
        """,
    )
    found = wiring.check_w002_zero_dead_organs(wiring.index_production_package(tmp_path))
    assert [issue.symbol.rsplit(".", 2)[-2:] for issue in found] == [["Other", "reason"]]


@pytest.mark.parametrize(
    ("initializer", "consumer", "live"),
    [
        (
            "self.norm = ConstantQuotientNormalizer(intern, pointer_opts.max_const_quotient_k)",
            "k_const_max",
            True,
        ),
        (
            "self.norm = ConstantQuotientNormalizer("
            "intern, k_const_max=pointer_opts.max_const_quotient_k)",
            "k_const_max",
            True,
        ),
        (
            "self.norm = ConstantQuotientNormalizer(pointer_opts.max_const_quotient_k, 16)",
            "k_const_max",
            False,
        ),
        (
            "self.discarded = ConstantQuotientNormalizer("
            "intern, pointer_opts.max_const_quotient_k)",
            "k_const_max",
            False,
        ),

        (
            "self.norm = ConstantQuotientNormalizer(intern, 16)\n"
            "        _ = pointer_opts.max_const_quotient_k",
            "k_const_max",
            False,
        ),
        (
            "self.norm = ConstantQuotientNormalizer(intern, pointer_opts.max_const_quotient_k)",
            "16",
            False,
        ),
    ],
)
def test_w005_proves_quotient_constructor_binding(
    tmp_path: Path, initializer: str, consumer: str, live: bool
) -> None:
    product = "pythonstan/tcb_core/lattice/product_lattice.py"
    source(tmp_path, OPTIONS, "class PointerAnalysisOptions:\n    max_const_quotient_k: int\n")
    source(
        tmp_path,
        product,
        "class ConstantQuotientNormalizer:\n"
        "    def __init__(self, intern, k_const_max=16):\n"
        f"        self._k_const_max = {consumer}\n"
        "    def _collapse(self, values):\n"
        "        if len(values) > self._k_const_max: return ()\n"
        "        return values\n",
    )
    template = """
        from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer
        from pythonstan.tcb_core.options import PointerAnalysisOptions
        class AnalysisSession:
            def __init__(self, intern, pointer_opts: PointerAnalysisOptions):
                # initializer
    """
    source(tmp_path, ORCHESTRATOR, template.replace("# initializer", initializer))
    consumer = {"expected_consumers": [product]}
    registry = {"pointer_options": {"max_const_quotient_k": consumer}}
    manifest = source(tmp_path, wiring.MANIFEST, json.dumps({"options_registry": registry}))
    issues = wiring.check_w005_config_liveness(wiring.index_production_package(tmp_path), manifest)
    assert bool(issues) is not live


def test_w005_r3_uses_the_bound_operational_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hashlib import sha256

    v21 = registry(tmp_path, option=True)
    monkeypatch.setattr(verify_task, "_manifest_path", lambda *_args: v21)
    monkeypatch.setattr(wiring, "_LEGACY_SHA256", sha256(v21.read_bytes()).hexdigest())
    r3 = source(tmp_path, "r3.json", '{"schema_version":"2.2.3-conflict-resolved"}')
    source(tmp_path, OPTIONS, "class AbstractInterpOptions:\n    widening_delay: int\n")
    source(tmp_path, ENGINE, "def _run(options):\n    _ = options.widening_delay\n")
    mods = wiring.index_production_package(tmp_path)
    (finding,) = wiring.check_w005_config_liveness(mods, r3)
    assert (finding.rule_id, finding.symbol) == ("WIRING005", "widening_delay")
    v21.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Unexpected operational option registry bytes"):
        wiring.check_w005_config_liveness(mods, r3)


def test_w002_follows_concrete_structural_narrowing_across_calls(tmp_path: Path) -> None:
    source(
        tmp_path,
        ENGINE,
        """
        from typing import Protocol, runtime_checkable
        class View(Protocol):
            def identify(self) -> int: ...
        @runtime_checkable
        class Lookup(Protocol):
            def lookup(self) -> int: ...
        class Live(View):
            def identify(self) -> int: return 1
            def lookup(self) -> int: return 2
        class Dormant(View):
            def identify(self) -> int: return 3
            def lookup(self) -> int: return 4
        class Worker:
            def __init__(self, view: View) -> None:
                self._lookup = view if isinstance(view, Lookup) else None
            def _read(self) -> int:
                return self._lookup.lookup() if self._lookup is not None else 0
        def _read(view: View) -> int:
            return Worker(view)._read()
        unused = Dormant()
        _read(Live())
        """,
    )
    findings = wiring.check_w002_zero_dead_organs(wiring.index_production_package(tmp_path))
    names = {".".join(issue.symbol.rsplit(".", 2)[-2:]) for issue in findings}
    assert "Live.lookup" not in names
    assert "Dormant.lookup" in names


def test_w002_follows_a_used_factory_return_and_the_actual_tuple_position(tmp_path: Path) -> None:
    source(
        tmp_path,
        ENGINE,
        """
        from dataclasses import dataclass
        from typing import Protocol, TypeAlias
        class Sink(Protocol):
            def record(self) -> int: ...
        class Active(Sink):
            def record(self) -> int: return 1
        class Unused(Sink):
            def record(self) -> int: return 2
        class Spare(Sink):
            def record(self) -> int: return 3
        class Replay(Sink):
            def record(self) -> int: return 4
        class Recorder(Sink):
            def __init__(self, wrapped: Sink) -> None: self._wrapped = wrapped
            def record(self) -> int: return self._wrapped.record()
            def _snapshot(self) -> Replay: return Replay()
        def _create(original: Sink | None = None) -> Sink:
            if original is not None:
                if type(original) is not Recorder: raise ValueError()
                return original._snapshot()
            return Recorder(Active())
        def _unconnected_factory() -> Sink: return Unused()
        _Pair: TypeAlias = tuple[Sink, Sink]
        @dataclass
        class Config:
            sink: Sink
            spare: Sink
        def _publish(pair: _Pair) -> int:
            live, spare = pair
            config = Config(live, spare)
            return config.sink.record()
        original = _create()
        _publish((original, Spare()))
        _publish((_create(original), Spare()))
        """,
    )
    findings = wiring.check_w002_zero_dead_organs(wiring.index_production_package(tmp_path))
    assert [issue.symbol.rsplit(".", 2)[-2:] for issue in findings] == [
        ["Unused", "record"],
        ["Spare", "record"],
    ]


def test_w005_r4_retains_the_bound_operational_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hashlib import sha256

    v21 = registry(tmp_path, option=True)
    monkeypatch.setattr(verify_task, "_manifest_path", lambda *_args: v21)
    monkeypatch.setattr(wiring, "_LEGACY_SHA256", sha256(v21.read_bytes()).hexdigest())
    r4 = source(tmp_path, "r4.json", '{"schema_version":"2.2.4-wave-a-unblocked"}')
    assert wiring._registry(r4) == wiring._registry(v21)


def test_w002_checks_callback_consumption_and_property_reads(tmp_path: Path) -> None:
    source(
        tmp_path,
        ENGINE,
        """
        class Receiver:
            def active(self) -> int: return 1
            def dormant(self) -> int: return 2
            @property
            def observation(self) -> int: return 3
        def _pass_callback(callback): return callback()
        def _ignore(callback): return 0
        item = Receiver()
        _pass_callback(item.active)
        _ignore(item.dormant)
        item.observation = 4
        """,
    )
    findings = wiring.check_w002_zero_dead_organs(wiring.index_production_package(tmp_path))
    assert [issue.symbol.rsplit(".", 1)[-1] for issue in findings] == ["dormant", "observation"]
