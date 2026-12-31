"""Offline, single-arm source-only repeats. This process never opens observer results."""
from __future__ import annotations

import json
import sys
from dataclasses import replace

from scripts.v31.fp_all_functions import all_functions
from scripts.v31.fp_directory import WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_matrix import MAIN, calculate, controls
from scripts.v31.fp_micro import MICRO, source_only
from scripts.v31.fp_micro_plan import directory, index, load, micro_config
from scripts.v31.fp_pairs import check
from scripts.v31.fp_policy import build
from scripts.v31.fp_signature_replay import FILE
from scripts.v31.input_audit import files
from scripts.v31.native import dyn, write

POLICIES = ("corrected", "star", "operator", "both")
REPAIRED = ("L", "CL", "-A", "-V")
ROOT = WORK / "generator76"


def projection(roots, outcome, edges):
    s = outcome.pt_solver
    assert s.settled_publication()
    all_names = all_functions(outcome, edges, roots)
    # Only raw statement records and the IR that created them. No case tags in the solver.
    sites = dict()
    for sid, edge in s.call_edges_by_statement():
        if sid in s._operator_sites:
            sites.setdefault(str(sid), []).append(
                (edge.caller_scope, edge.callee_qualname, edge.callsite_line, edge.provenance))
    names = {k: sorted(v) for k, v in sites.items()}
    return dict(
        functions=all_names, operators=len(s._operator_sites), invocations=names,
        generators=sorted(s._scopes[i].qualname for i in s._deferred_generator_expressions),
        consumed=sorted(s._scopes[i].qualname for i in s._resumed_generator_expressions),
    )


def configuration(root, arm, uid, recipe, changes):
    if arm in ("B", "U"):
        cfg, seed, advisor, meta = controls(arm)
    elif changes:
        assert arm in REPAIRED
        spec, votes = index()["projects"][uid], load()
        assert all(votes[k]["reason"] == "invalid symbol" for k in changes)
        policy = directory(root, uid, MICRO)
        cfg, seed, advisor, meta = build(policy, arm, spec["rows"], {**votes, **changes})
    else:
        cfg, seed, advisor, meta = micro_config(root, arm, uid, MICRO)
    opts = replace(cfg.pointer, expand_starred_generators=recipe in ("star", "both"),
                   literal_methodcaller=recipe in ("operator", "both"))
    return replace(cfg, pointer=opts), seed, advisor, meta


def receipt(root, uid, entry, arm, recipe, changes):
    source_only(root)
    roots = frozenset((entry[0], ".".join(entry)))
    config = configuration(root, arm, uid, recipe, changes)
    row = calculate(root, uid, arm, config, roots=roots,
                    project=lambda out, edges: projection(roots, out, edges))
    row.update(entry=entry, recipe=recipe, corrected_display=bool(changes))
    check(row)
    assert row["source_sha256"] == digest(files(root))
    for k in ("before", "after"):
        assert row["reach"][k].items() <= row["projection"]["functions"][k].items()
    return row


def _resume(path, root, uid, entry, arm, recipe, changes):
    if path.exists():
        row = json.loads(path.read_text())
        check(row)
        assert row["uid"] == uid and row["arm"] == arm and row["entry"] == entry
        assert row["recipe"] == recipe and row["corrected_display"] == bool(changes)
        assert digest(files(root)) == row["source_sha256"]
    else:
        row = receipt(root, uid, entry, arm, recipe, changes)
        write(path, row)
    return row


def run(arm, recipe, selected):
    if arm not in MAIN or recipe not in POLICIES:
        raise ValueError((arm, recipe))
    fixes = json.loads(FILE.read_text())
    cases = dyn.discover_pydysem_cases()
    assert len(cases) == len({x.case_id for x in cases}) == 160
    if selected:
        assert selected <= {x.case_id for x in cases}
    for i, case in enumerate(cases):
        uid = case.case_id
        if selected and uid not in selected:
            continue
        entry = [case.entry_module, case.entry_func]
        choices = [("original", {})]
        if arm in REPAIRED and uid in fixes:
            choices.append(("display", fixes[uid]))
        with dyn.isolated_case_workspace(case) as root:
            for stage, changes in choices:
                path = ROOT / recipe / stage / arm / f"{uid}.json"
                row = _resume(path, root, uid, entry, arm, recipe, changes)
                print(i, uid, recipe, stage, arm, row["solver_s"], row["domain"]["inserted"], flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Run in CPython 3.12 with assertions enabled")
    run(sys.argv[1], sys.argv[2], set(sys.argv[3:]))
