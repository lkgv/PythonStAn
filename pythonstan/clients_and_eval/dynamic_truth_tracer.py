"""Collect observed Python calls and types in an offline evaluation subprocess."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypedDict, cast

_COMPREHENSIONS: Final = frozenset(("<listcomp>", "<dictcomp>", "<setcomp>"))
_DEPENDENCY_DIRS: Final = frozenset(("site-packages", "dist-packages"))
_HOOK: Final = r"""
import atexit
import json
import opcode
import os
import sys
import threading
from functools import cache

root = os.environ.pop("PYTHONSTAN_TRACE_ROOT")
destination = os.environ.pop("PYTHONSTAN_TRACE_DESTINATION")
edges = set()
types = set()
tests = []
comprehensions = {"<listcomp>", "<dictcomp>", "<setcomp>"}
function_locals_flag = 0x02  # CO_NEWLOCALS, absent from module and class bodies.


@cache
def project_path(filename):
    if filename.startswith("<"):
        return None
    path = os.path.realpath(filename)
    if os.path.commonpath((root, path)) != root:
        return None
    folders = os.path.relpath(path, root).split(os.sep)[:-1]
    if {"site-packages", "dist-packages"}.intersection(folders):
        return None
    return path


def location(frame):
    path = project_path(frame.f_code.co_filename)
    if path is None:
        return None
    return (path, frame.f_code.co_qualname)


def add_type(site, name, value):
    value_type = type(value)
    if value is None:
        label = "NoneType"
    else:
        module = type.__getattribute__(value_type, "__module__")
        qualname = type.__getattribute__(value_type, "__qualname__")
        label = f"{module}.{qualname}"
    types.add((*site, name, label))


def inspect_locals(frame, site):
    for name, value in tuple(frame.f_locals.items()):
        if name.isidentifier():
            add_type(site, name, value)


def enter(frame):
    if not frame.f_code.co_flags & function_locals_flag:
        return
    site = location(frame)
    if site is None:
        return
    parent = frame.f_back
    if parent is not None:
        caller = location(parent)
        if caller is not None and frame.f_code.co_name not in comprehensions:
            edges.add((*caller, *site))
        if parent.f_code.co_name in ("_callTestMethod", "pytest_pyfunc_call"):
            module = parent.f_globals.get("__name__")
            if module in ("unittest.case", "_pytest.python"):
                tests.append(None)
    inspect_locals(frame, site)


def leave(frame, value, returned):
    site = location(frame)
    if site is not None and frame.f_code.co_flags & function_locals_flag:
        inspect_locals(frame, site)
        if returned and frame.f_code.co_name not in comprehensions:
            add_type(site, "<return>", value)


def profile(frame, event, arg):
    if event == "call":
        enter(frame)
    elif event == "return":
        instruction = frame.f_code.co_code[frame.f_lasti]
        leave(frame, arg, instruction == opcode.opmap["RETURN_VALUE"])


def monitor_start(code, offset):
    enter(sys._getframe(1))


def monitor_return(code, offset, value):
    leave(sys._getframe(1), value, True)


def monitor_suspend(code, offset, value):
    leave(sys._getframe(1), value, False)


def write_observations():
    if monitoring is None:
        sys.setprofile(None)
        threading.setprofile(None)
    else:
        monitoring.set_events(tool, 0)
    with open(destination, "w", encoding="utf-8") as stream:
        json.dump({"edges": sorted(edges), "types": sorted(types), "tests": len(tests)}, stream)


atexit.register(write_observations)
monitoring = getattr(sys, "monitoring", None)
if monitoring is None:
    threading.setprofile(profile)
    sys.setprofile(profile)
else:
    tool = 3
    monitoring.use_tool_id(tool, "pythonstan.dynamic_truth")
    event = monitoring.events
    monitoring.register_callback(tool, event.PY_START, monitor_start)
    monitoring.register_callback(tool, event.PY_RETURN, monitor_return)
    monitoring.register_callback(tool, event.PY_YIELD, monitor_suspend)
    monitoring.register_callback(tool, event.PY_UNWIND, monitor_suspend)
    monitoring.set_events(tool, event.PY_START | event.PY_RETURN | event.PY_YIELD | event.PY_UNWIND)
"""


@dataclass(frozen=True, slots=True)
class DynamicTraceBundle:
    """Report observed in-project edges, runtime type sets, and test execution status."""

    project_name: str
    observed_edges: frozenset[tuple[str, str]]
    observed_types: dict[tuple[str, str, str], frozenset[str]]
    tests_executed: int
    timed_out: bool


def normalize_runtime_frame_scope(
    project_root: str, file_path: str, code_qualname: str
) -> tuple[str, str] | None:
    """Normalize an in-project code object to a module and lexical scope.

    Args:
        project_root: Root corresponding to the static source tree.
        file_path: Filename recorded by the interpreter.
        code_qualname: Qualified name recorded by the code object.

    Returns:
        Its module and lexical scope, or None for frames outside the project.

    Invariants:
        PEP 709 comprehension code objects fold into their enclosing scope.
    """
    if file_path.startswith("<"):
        return None
    root = Path(project_root).resolve()
    path = (root / file_path).resolve()
    if path == root or not path.is_relative_to(root):
        return None
    relative = path.relative_to(root)
    if any(part in _DEPENDENCY_DIRS for part in relative.parts[:-1]):
        return None
    module_parts = relative.with_suffix("").parts
    if module_parts[-1:] == ("__init__",):
        module_parts = module_parts[:-1]
    return (".".join(module_parts) or root.name, _lexical_scope(code_qualname))


def _lexical_scope(qualname: str) -> str:
    parts: list[str] = []
    for part in qualname.split("."):
        if part not in _COMPREHENSIONS:
            parts.append(part)
        elif parts and parts[-1] == "<locals>":
            parts.pop()
    return ".".join(parts) or "<module>"


class _TraceRows(TypedDict):
    edges: list[tuple[str, str, str, str]]
    types: list[tuple[str, str, str, str]]
    tests: int


def _read_bundle(root: Path, trace: Path) -> DynamicTraceBundle:
    if not trace.exists():
        return DynamicTraceBundle(root.name, frozenset(), {}, 0, False)
    data = cast(_TraceRows, json.loads(trace.read_text(encoding="utf-8")))
    scopes: dict[tuple[str, str], tuple[str, str] | None] = {}

    def normalize(path: str, name: str) -> tuple[str, str] | None:
        key = (path, name)
        if key not in scopes:
            scopes[key] = normalize_runtime_frame_scope(str(root), path, name)
        return scopes[key]

    edges: set[tuple[str, str]] = set()
    for caller_path, caller_name, callee_path, callee_name in data["edges"]:
        caller = normalize(caller_path, caller_name)
        callee = normalize(callee_path, callee_name)
        if caller is not None and callee is not None:
            edges.add((".".join(caller), ".".join(callee)))
    types: dict[tuple[str, str, str], set[str]] = {}
    for path, scope, name, value_type in data["types"]:
        site = normalize(path, scope)
        if site is not None:
            types.setdefault((*site, name), set()).add(value_type)
    return DynamicTraceBundle(
        root.name,
        frozenset(edges),
        {key: frozenset(value) for key, value in types.items()},
        data["tests"],
        False,
    )


class DynamicTruthTracer:
    """Run a Python test entry point in a disposable subprocess for observation only."""

    def collect_in_isolated_subprocess(
        self, project_root: str, test_cmd_args: Sequence[str], timeout_sec: int = 600
    ) -> DynamicTraceBundle:
        """Collect runtime observations without importing the test suite in this process.

        Args:
            project_root: Source checkout inside the offline evaluation environment.
            test_cmd_args: Test command arguments for the current Python interpreter.
            timeout_sec: Wall-clock limit for the instrumented command.

        Returns:
            Runtime evidence and whether the subprocess hit its limit.

        Invariants:
            The command uses explicit argv, and the trace and hook live in a
            disposable directory outside the source checkout.
        """
        root = Path(project_root).resolve()
        with tempfile.TemporaryDirectory(prefix="pythonstan-trace-") as workspace:
            working = Path(workspace)
            (working / "sitecustomize.py").write_text(_HOOK, encoding="utf-8")
            trace = working / "observations.json"
            env = os.environ.copy()
            existing = env.get("PYTHONPATH")
            env["PYTHONPATH"] = os.pathsep.join((workspace, existing)) if existing else workspace
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PYTHONSTAN_TRACE_ROOT"] = str(root)
            env["PYTHONSTAN_TRACE_DESTINATION"] = str(trace)
            try:
                subprocess.run(
                    [sys.executable, *test_cmd_args],
                    cwd=root,
                    env=env,
                    timeout=timeout_sec,
                    check=False,
                    shell=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except subprocess.TimeoutExpired:
                return DynamicTraceBundle(root.name, frozenset(), {}, 0, True)
            return _read_bundle(root, trace)
