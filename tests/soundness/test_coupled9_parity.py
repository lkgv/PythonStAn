"""Detect drift between the fixed-roster experiment and its native entry points."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PANEL = ROOT / "scripts/s3/coupled9"


def _section(path, label):
    node = ast.parse(path.read_text(encoding="utf-8"))
    for piece in label.split("."):
        (node,) = [item for item in node.body if getattr(item, "name", "") == piece]
    return ast.unparse(node)


@pytest.mark.parametrize(
    ("label", "changes"),
    [
        (
            "AnalysisSession.__init__",
            (
                ("def __init__(self, ", "def __init__(self, study, "),
                (
                    "self.pt_solver = incremental_solver.IncrementalPointsToSolver(",
                    "self.study = study\n"
                    "    solver_type = _OneLayerStudy if study.arm in ('C0', 'CL') else _SplitStudy\n"
                    "    self.pt_solver = solver_type(",
                ),
            ),
        ),
        (
            "_frontend",
            (
                ("def _frontend(", "def _frontend(study, "),
                ("= AnalysisSession(scopes,", "= AnalysisSession(study, scopes,"),
            ),
        ),
        ("_global", (("and _seed(", "and solver.observe_seed("),)),
        (
            "_current_global_observation",
            (
                (
                    "is incremental_solver.IncrementalPointsToSolver",
                    "is (_OneLayerStudy if session.study.arm in ('C0', 'CL') else _SplitStudy)",
                ),
            ),
        ),
        ("_RefinementPass._prepare_attributes", ()),
        ("_init_refinement_pass", ()),
        (
            "_refine",
            (("backfill.prioritize_sealable_queries(", "session.study.schedule.prepare("),),
        ),
        (
            "run_demand_driven_session",
            (
                ("def run_demand_driven_session(", "def _run_experiment(study, "),
                ("= _frontend(", "= _frontend(study, "),
            ),
        ),
    ],
)
def test_controlled_session_parity(label, changes):
    """Allow only the explicit study context, instrumentation and roster hook."""
    native = _section(ROOT / "pythonstan/tcb_core/orchestrator.py", label)
    for fragment, expected in changes:
        assert native.count(fragment) == 1
        native = native.replace(fragment, expected)
    name = "_run_experiment" if label == "run_demand_driven_session" else label
    assert native == _section(PANEL / "trialdriver/session.py", name)


@pytest.mark.parametrize("name", ["identity", "bind", "prepared", "StudyLookup"])
def test_study_adapters_are_unchanged(name):
    base = "study_measure.py" if name == "StudyLookup" else "launch.py"
    assert _section(PANEL.parent / base, name) == _section(PANEL / "adapters.py", name)


def test_experiment_isolation():
    blocked = (
        "unittest.mock",
        "mock",
        "scripts.s3.launch",
        "scripts.s3.study_measure",
        "x951",
        "scripts.v31.s3_truth",
        "scripts.v31.s3_score",
        "scripts.v31.s3_graph",
    )
    for path in PANEL.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                assert not any(alias.name.startswith(blocked) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith(blocked)
                assert not any(
                    f"{node.module}.{entry.name}".startswith(blocked) for entry in node.names
                )
            elif isinstance(node, ast.Call):
                assert ast.unparse(node.func) not in {
                    "exec",
                    "eval",
                    "compile",
                    "__import__",
                    "setattr",
                }
