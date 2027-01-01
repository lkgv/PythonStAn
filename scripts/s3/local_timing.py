"""Distinguish the native local budget from time inside descriptor evaluations."""
from __future__ import annotations

from scripts.s3.report_inference import read, table
from scripts.v31.fp_domain import digest
from scripts.v31.s3_schedule import CAPS
from scripts.v31.s3_solve import SCHEDULERS
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import emit


def original(telemetry):
    [event] = [fields for name, fields in telemetry if name == "refinement_budget"]
    counts = {k: v for k, v in event if k != "deferred_stmt"}
    counts["deferred_stmt"] = [v for k, v in event if k == "deferred_stmt"]
    assert counts["deferred"] == len(counts["deferred_stmt"])
    assert counts["scheduled"] == counts["visited"] + counts["deferred"]
    return counts, digest(event)


def load_fields(events, name):
    entries = [dict(fields) for tag, fields in events if tag == name]
    assert len(entries) <= 1
    return entries[0] if entries else {}


def measure(row, telemetry):
    m, plan = row["measures"], row["execution"]["schedule"]
    issued, fingerprint = original(telemetry)
    split = plan.get("cluster_accounting")
    if split:
        assert issued == split["native"] and fingerprint == split["event"]
    else:
        assert issued["scheduled"] == m["scheduled"] and issued["deferred"] == m["deadline"]
    assert issued["cpu_used_ms"] == m["local_ms"] and issued["visited"] == m["visited"]
    turns = load_fields(telemetry, "additive_rounds")
    calls = load_fields(telemetry, "refine_queries")
    footprint = load_fields(telemetry, "slice_footprint")
    eval_ns = m["local_cpu_ns"]
    return dict(uid=row["uid"], mode=row["mode"], arm=row["label"], k=row["k"],
                local_ms=m["local_ms"], evaluations=m["interpreted"], evaluation_ns=eval_ns,
                difference_ns=m["local_ms"] * 1_000_000 - eval_ns,
                issued=issued["scheduled"], visits=m["visited"], cpu_deferred=issued["deferred"],
                withheld=m["scheduled"]-issued["scheduled"], limit_ms=issued["cpu_limit_ms"],
                additive_rounds=turns.get("rounds"), additive_facts=turns.get("facts"),
                cold_slices=calls.get("local_slices_executed"), footprint=footprint.get("slice_stmts_total"),
                watchdog_merges=footprint.get("watchdog_state_merges"), issued_hash=fingerprint,
                signature=digest(telemetry), receipt=row["receipt"])


def release(rows, evidence, build):
    assert len(rows) == len(evidence) == 268
    emit("local_timing", (measure(r, evidence[r["receipt"]]) for r in rows), build)


def total(group, field):
    return sum(int(r[field]) for r in group) if all(r[field] for r in group) else "–"


def summary():
    # The K=200 anchor also has Dev-6 rows. Only the three panel projects
    # contribute to the scheduler sweep at any cap.
    data = [r for r in read("scale3_local_timing") if int(r["uid"]) in PANEL]
    output = []
    for mode in ("full", "library"):
        for k in CAPS:
            for arm in SCHEDULERS:
                group = [r for r in data if (r["mode"], r["k"], r["arm"]) == (mode, str(k), arm)]
                assert {int(r["uid"]) for r in group} == set(PANEL) and len(group) == len(PANEL)
                fields = ("local_ms", "evaluation_ns", "difference_ns", "evaluations",
                          "cold_slices", "additive_rounds", "additive_facts")
                totals = {field: total(group, field) for field in fields}
                output.append([mode, k, arm, f'{totals["local_ms"]/1e3:.3f}',
                               f'{totals["evaluation_ns"]/1e9:.3f}', f'{totals["difference_ns"]/1e9:.3f}',
                               *(totals[f] for f in fields[3:])])
    header = ("Build", "K", "Arm", "Local s", "Evaluation s", "Difference s", "Evals", "Cold", "Rounds", "Facts")
    return """### Local CPU accounting

The native local CPU timer starts after group construction, ordering and attribute preparation. It covers worklist processing, slicing, evaluation and release of pending backfills. It ends before closed-entry processing. The narrower evaluation timer covers calls to the selected descriptors' `_eval_slice`, including any repeated evaluations.

The difference is a residual across multiple operations. The local timer has millisecond resolution. Cold counts actual interpretations under the native evaluation policy. Rounds and facts are additive backfill counters. A dash indicates a missing event. None of these counters assigns the entire residual to a single operation.

[Per-run timers and native issuance](scale3_local_timing.csv) · [Native events](scale3_budget_events.json)

""" + table(header, output)
