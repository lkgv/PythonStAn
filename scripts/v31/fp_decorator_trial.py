"""An unchanged arm and switch plan over the common decorator-lowering correction."""
from __future__ import annotations

import json
import sys

from scripts.v31 import fp_micro_interventions as baseline
from scripts.v31.fp_domain import digest
from scripts.v31.fp_pairs import check
from scripts.v31.native import dyn, write

TREATMENT = "unified"


def run(arm, selected):
    assert arm in baseline.MAIN
    fixes = json.loads(baseline.FILE.read_text())
    cases = dyn.discover_pydysem_cases()
    assert len(cases) == 160 and selected <= {c.case_id for c in cases}
    for i, case in enumerate(cases):
        uid = case.case_id
        if selected and uid not in selected:
            continue
        entry = [case.entry_module, case.entry_func]
        changes = [("original", {})]
        if arm in baseline.REPAIRED and uid in fixes:
            changes.append(("display", fixes[uid]))
        with dyn.isolated_case_workspace(case) as root:
            for folder, patch in changes:
                row = solve(root, uid, entry, arm, folder, patch)
                print(i, uid, TREATMENT, folder, arm, row["solver_s"], row["domain"]["inserted"], flush=True)


def solve(root, uid, entry, arm, stage, changes):
    path = baseline.ROOT / TREATMENT / stage / arm / (uid + ".json")
    before = baseline.ROOT / "both" / stage / arm / path.name
    old = json.loads(before.read_text())
    present = path.exists()
    if present:
        row = json.loads(path.read_text())
    else:
        row = baseline.receipt(root, uid, entry, arm, "both", changes)
        row["recipe"] = TREATMENT
    check(row)
    assert row["recipe"] == TREATMENT and old["recipe"] == "both"
    assert row["source_sha256"] == digest(baseline.files(root))
    for key in ("uid", "arm", "entry", "source_sha256", "corrected_display",
                "queries_sha256", "roles_sha256", "selection_sha256", "max_queries"):
        assert old[key] == row[key], (uid, arm, key)
    if not present:
        write(path, row)
    return row


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or sys.argv[2] != TREATMENT:
        raise RuntimeError("Run ARM unified with CPython 3.12 and assertions")
    run(sys.argv[1], set(sys.argv[3:]))
