"""Check the complete function universe on trees that contain excluded module names."""
from __future__ import annotations

import json
import sys

from pythonstan.clients_and_eval.three_valued_reachability_client import (
    _extract_project_facts, _NON_LIB_SEGS, discover_unified_entry_roots,
)
from scripts.v31.fp_directory import WORK
from scripts.v31.fp_matrix import MAIN, calculate, controls, verdicts
from scripts.v31.fp_micro import MICRO, fresh_output
from scripts.v31.fp_micro_plan import micro_config
from scripts.v31.fp_pairs import read
from scripts.v31.native import dyn, write

ADDITIONAL = WORK / "micro_functions"


def all_functions(out, edges, roots=None):
    if roots is None:
        roots = discover_unified_entry_roots(out)
    scope = _extract_project_facts(out, eval_only_lib=False).eval_funcs
    return verdicts(out, edges, roots, scope=scope)


def excluded(root):
    return any(
        part in _NON_LIB_SEGS or part.startswith("test_") or part.endswith("_test")
        for file in root.rglob("*.py") for part in file.relative_to(root).with_suffix("").parts
    )


def equivalent(stored, rerun):
    for field in ("types", "raw", "legacy", "edges", "reach", "selection_sha256", "queries_sha256",
                  "roles_sha256", "domain", "admissions", "attempts", "source_sha256", "frames",
                  "activation", "dispatch"):
        assert stored[field] == rerun[field], field
    all_reach = rerun["projection"]["functions"]
    for step in ("before", "after"):
        original = stored["reach"][step]
        assert original.items() <= all_reach[step].items()


def run():
    for case in dyn.discover_pydysem_cases():
        uid = case.case_id
        with dyn.isolated_case_workspace(case) as root:
            if not excluded(root):
                continue
            originals = read(MICRO, uid)
            roots = frozenset((case.entry_module, case.entry_module + "." + case.entry_func))

            def project(out, edges):
                return dict(**fresh_output(out, edges), functions=all_functions(out, edges, roots))

            for arm in MAIN:
                dst = ADDITIONAL / arm / (uid + ".json")
                if not dst.exists():
                    cfg = controls(arm) if arm in ("B", "U") else micro_config(root, arm, uid)
                    repeat = calculate(root, uid, arm, cfg, roots=roots, project=project)
                    write(dst, repeat)
            results = read(ADDITIONAL, uid)
            for name, raw in results.items():
                equivalent(originals[name], raw)
                print(uid, name, "functions", len(raw["reach"]["before"]),
                      len(raw["projection"]["functions"]["before"]), flush=True)


def reach_table(root, row):
    if not excluded(root):
        return row["reach"]
    path = ADDITIONAL / row["arm"] / (row["uid"] + ".json")
    enlarged = json.loads(path.read_text())
    equivalent(row, enlarged)
    return enlarged["projection"]["functions"]


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:]:
        raise RuntimeError("Run with assertions and no arguments")
    run()
