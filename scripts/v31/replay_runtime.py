"""Replay cross-version case summaries and caller contexts without calling a target."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

from scripts.v31.native_report import PUB
from scripts.v31.order_report import verify_file
from scripts.v31.runtime_checks import load_experiment, reconcile
from scripts.v31.trial_tables import store

STEM = "cpython_profiles"


def status(rows, key, caller):
    hits = [e for e in rows if e["caller"] == caller]
    if key == "missing":
        assert hits
        observed = hits
    else:
        assert not hits and key == "extra"
        observed = rows
    if not observed:
        return "no observed callee", 0, "", ""
    if key == "extra":
        result = "different caller"
    elif all(e["active_line"] > e["definition_line"] for e in hits):
        result = "later line"
    else:
        result = "definition line"
    names = " | ".join(sorted({r["caller"] for r in observed}))
    counts = " | ".join(map(str, sorted({r["skipped_frames"] for r in observed})))
    return result, len(observed), names, counts


def residuals(previous, frames):
    index = defaultdict(list)
    for r in frames:
        index[r["case"], r["callee"]].append(r)
    for name, item in sorted(previous.items()):
        full = item["arms"]["connected"]
        for kind in ("missing", "extra"):
            residual = full[kind]
            assert len(residual) == full["score"]["whole_" + ("fn" if kind == "missing" else "fp")]
            for caller, callee in residual:
                label, visits, names, counts = status(index[name, callee], kind, caller)
                yield dict(
                    case=name,
                    kind=kind,
                    caller=caller,
                    callee=callee,
                    relation=label,
                    matching_visits=visits,
                    observed_callers=names,
                    external_depths=counts,
                )


def summarize(rows, changes, frames):
    assert len(rows) == 160
    changed = {r["case"] for r in rows if not r["same_type_map"]}
    assert {c["case"] for c in changes} == changed
    touched = {r["case"] for r in rows if r["context"]}
    assert {r["case"] for r in frames} == touched
    assert all(not c["in_sidecar"] for c in changes)
    fields = ["triggers", "pairs", "recorded_sites", "sidecar_sites", "context"]
    totals = {k: sum(r[k] for r in rows) for k in fields}
    outside = {(r["case"], r["caller"], r["callee"]) for r in frames if r["skipped_frames"]}
    return dict(
        cases=len(rows),
        **totals,
        changed_variables=len(changes),
        changed_cases=len(changed),
        frame_visits=len(frames),
        external_pairs=len(outside),
    )


def run(path=None):
    descriptor = json.loads((PUB / "descriptor_entry.json").read_text())
    data = load_experiment(path) if path else json.loads((PUB / (STEM + ".json")).read_text())
    rows, changes, frames = reconcile(data, descriptor["results"])
    totals = summarize(rows, changes, frames)
    errs = list(residuals(descriptor["results"], frames))
    if path:
        store(STEM, data)
    for label, table in [
        ("", rows),
        ("_changes", changes),
        ("_frames", frames),
        ("_residuals", errs),
    ]:
        verify_file(PUB / (STEM + label + ".csv"), table, bool(path))
    print("Cross-runtime CPython replay", totals)


if __name__ == "__main__":
    if len(sys.argv) > 2 or not __debug__:
        raise SystemExit("Use no argument to replay or a directory with repeated observations")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
