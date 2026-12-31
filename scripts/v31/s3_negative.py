"""Positive entry and unreferenced nested-function controls for library reachability."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.library_reachability_v31 import library_views
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from scripts.v31.fp_all_functions import all_functions
from scripts.v31.fp_domain import digest
from scripts.v31.native import write
from scripts.v31.native_report import PUB

METHODS = ("get", "__html__", "__bool__", "__nonzero__", "__str__", "__repr__", "_private")
PATH = PUB / "scale3_negative_controls.json"


def example(kind):
    # No execution, escapes or use of the local function object. The parent is callable.
    plain = """def outer():
    def helper():
        return 17
    return 3
"""
    if kind == "function":
        return plain
    if kind == "method":
        return "class C:\n    " + plain.replace("outer()", "outer(self)").strip().replace("\n", "\n    ") + "\n"
    if kind == "nested":
        return plain.replace("return 17", "def inner(): return 5\n        return 17")
    if kind == "read":
        return plain.replace("return 3", "return helper()") + "result = outer()\n"
    if kind == "escape":
        return plain.replace("return 3", "return helper")
    if kind == "surface":
        return "class C:\n" + "".join(f"    def {m}(self): return 1\n" for m in METHODS)
    raise ValueError(kind)


def single(source, enabled):
    with TemporaryDirectory() as folder:
        (Path(folder) / "subject.py").write_text(source)
        options = PointerAnalysisOptions(external_library_callers=enabled,
                                         include_private_library_callers=True,
                                         fixpoint=FixpointPlan(independent_stages=True))
        out = DemandDrivenOrchestrator().run_project(str(folder), pointer_opts=options, enable_local_refine=False)
        s = out.pt_solver
        publication = s.settled_publication()
        assert publication and not s._budget_exhausted
        edges = CallGraphClient().extract_call_graph(out, current=True)
        verdicts = all_functions(out, edges)
        assert s.settled_publication() is publication
        if enabled:
            tables, _ = library_views(out, edges)
            for name in ("convention", "inclusive"):
                verdicts[name] = {q: v.name for q, v in tables[name].items()}
            assert s.settled_publication() is publication
        return verdicts


def run():
    rows = []
    for kind in ("function", "method", "nested", "read", "escape", "surface"):
        text = example(kind)
        results = {label: single(text, flag) for label, flag in (("ordinary", False), ("library", True))}
        rows.append(dict(kind=kind, source=digest(text), **results))
    return rows


def _check_surface(right, active, negative):
    assert all(tab["subject.C." + k] != negative for tab in [right, active[1]] for k in METHODS)
    assert active[0]["subject.C._private"] == negative
    assert all(active[0]["subject.C." + k] != negative for k in METHODS if k != "_private")


def _check(r, negative, dead):
    left, right = r["ordinary"]["after"], r["library"]["after"]
    assert left.keys() == right.keys()
    functions = [q for q in right if "<locals>" in q]
    active = [r["library"][k] for k in ("convention", "inclusive")]
    assert functions or r["kind"] == "surface"
    if r["kind"] in ("read", "escape"):
        assert all(table[q] != negative for table in [left, right, *active] for q in functions)
    elif r["kind"] == "surface":
        _check_surface(right, active, negative)
    else:
        assert all(t[q] == negative for q in functions for t in active)
        for q in functions:
            dead.update(constructed=1, ordinary=left[q] == negative,
                        library=right[q] == negative, retained=left[q] == right[q] == negative)


def validate(data):
    negative = "CERTIFIED_UNREACHABLE"
    dead = Counter()
    assert len(data) == 6
    for r in data:
        assert r["source"] == digest(example(r["kind"]))
        _check(r, negative, dead)
    assert dead == dict(constructed=4, ordinary=4, library=4, retained=4)
    print("Synthetic nested decoys", dict(dead), flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise RuntimeError("Use --build to re-evaluate native decoys.")
    if sys.argv[1:]:
        data = run()
        validate(data)
        write(PATH, data)
    validate(json.loads(PATH.read_bytes()))
