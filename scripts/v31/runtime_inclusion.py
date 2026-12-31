"""Check saved states against a separate corpus. Never reselect candidates or call the solver."""

from __future__ import annotations

import sys
from dataclasses import asdict
from pathlib import Path

from scripts.v3.arms import configuration
from scripts.v31.input_audit import require_tree
from scripts.v31.matched import LIMIT
from scripts.v31.native import DEV, ROOT, _inclusion_failures, is_test, truth_for, write
from scripts.v31.native_report import STANDARD, fingerprint, load
from scripts.v31.runtime_witness import captures_for, conditions, summary

from pythonstan.clients_and_eval import state_inclusion_auditor as sia
from pythonstan.clients_and_eval.type_inference_client import NormalizedTypeRecord
from pythonstan.tcb_core import orchestrator as core

GROUPS = (("native", STANDARD), ("method_coarse_0", ("S2", "O2")))
LATER = (("matched", (*STANDARD, "AS2")),)


def frontend(uid):
    path = ROOT / f"runs/v31/masked/{uid}"
    require_tree(uid, path)
    cfg = configuration("H", LIMIT)
    rec = core.tm.InMemoryTelemetryRecorder
    project, *_ = core._frontend(
        str(path.resolve()), core._Telemetry(rec(), rec()), cfg.pointer, cfg.ai
    )
    return project


def records_for(raw):
    rows = [NormalizedTypeRecord(m, q, v, tuple(t), op) for m, q, v, t, op in raw["types"]]
    assert rows and all(isinstance(r.has_open_boundary, bool) for r in rows)
    return rows


def exit_sites(project):
    sites = {}
    for sid in project.sym_index.scope_ids_in_project():
        unit = project.sym_index.get_scope_unit(sid)
        if unit.kind is sia.ir.ScopeKind.FUNCTION:
            mod = unit.module_qualname
            key = (mod, unit.qualname.removeprefix(f"{mod}."), "<return>")
            sites[key] = sid
    return sites


def dead_sites(project, index, exits, truth):
    result = []
    for key in sorted(exits.keys() & truth.keys()):
        if not truth[key]:
            continue
        graph = project.sym_index.get_cfg(exits[key])
        predicted, is_open = index.get(key, ((), True))
        cfg = sia._cfg_reaches_normal_exit(graph)
        if not cfg or (not predicted and not is_open):
            result.append(
                dict(
                    site=key,
                    cfg_reachable=cfg,
                    open=is_open,
                    pred=predicted,
                    truth=sorted(truth[key]),
                )
            )
    return result


def historical(project, records, truth, raw):
    inc = sia.audit_state_inclusion(
        records, truth, source_label=raw["inclusion"]["source_label"], output=project
    )
    missed = _inclusion_failures(records, project, truth)
    assert fingerprint(asdict(inc)) == fingerprint(raw["inclusion"])
    assert fingerprint(missed) == fingerprint(raw["closed_failures"])
    return dict(inclusion=asdict(inc), closed_failures=missed)


def one(project, records, index, exits, truth):
    inc = sia.audit_state_inclusion(records, truth, source_label="separate", output=project)
    sites = inc.total_sites
    cov = inc.covered_sites
    closed = inc.certified_closed_sites
    bad = inc.certified_closed_violations
    miss = _inclusion_failures(records, project, truth) if bad else []
    dead = dead_sites(project, index, exits, truth) if inc.normal_exit_dead_violations else []
    assert len(miss) == bad and len(dead) == inc.normal_exit_dead_violations
    return (
        dict(
            sites=sites,
            covered=cov,
            closed=closed,
            violations=bad,
            hits=inc.covered_inclusion_hits,
            open_misses=cov - inc.covered_inclusion_hits - bad,
            checked_exits=inc.normal_exit_checked_funcs,
            dead_exits=len(dead),
        ),
        miss,
        dead,
    )


def status(index, site):
    pred, flag = index.get(site, ((), True))
    return ("open" if flag else "closed") if pred else ("missing" if flag else "empty_closed")


def check_arm(project, exits, raw, tables, trial, old_truth):
    records = records_for(raw)
    index = sia._index_records(records)
    original = historical(project, records, old_truth, raw)
    cache, stats, errors = {}, [], []
    for row, truth in tables:
        key = row["label_sha"]
        if key not in cache:
            cache[key] = one(project, records, index, exits, truth)
        metrics, closed, dead = cache[key]
        scope = {k: row[k] for k in ("phase", "source", "view")}
        stats.append(dict(**trial, **scope, **metrics))
        if scope["view"] == "All":
            for kind, events in (("inclusion", closed), ("exit", dead)):
                errors.extend(dict(**trial, **scope, kind=kind, **event) for event in events)
    receipt = dict(**trial, types=fingerprint(raw["types"]), **original)
    return index, stats, errors, receipt


def compare(errors, indices):
    for item in errors:
        site = tuple(item["site"])
        item["production"] = not is_test(site[0])
        item["controls"] = {
            k: dict(status=status(ix, site), pred=ix.get(site, ((), True))[0])
            for k, ix in indices.items()
        }
    return errors


def run(uid, path, matched=False):
    captures = captures_for(path, uid)
    calls, truth = truth_for(uid)
    tables = list(conditions(uid, captures, calls, truth))
    project = frontend(uid)
    exits = exit_sites(project)
    indices, results, errors, receipts = {}, [], [], []
    for family, arms in LATER if matched else GROUPS:
        for arm in arms:
            raw = load(family, arm, uid)
            trial = dict(uid=uid, family=family, arm=arm)
            idx, rows, failed, receipt = check_arm(project, exits, raw, tables, trial, truth)
            results.extend(rows)
            receipts.append(receipt)
            errors.extend(failed)
            indices[family + "." + arm] = idx
            counts = [
                (r["covered"], r["closed"], r["violations"], r["dead_exits"])
                for r in rows
                if r["phase"] == "passed" and r["view"] == "All" and r["source"] == "either"
            ]
            print(
                uid, family, arm, "passed union (covered,closed,failed,exit)", *counts, flush=True
            )
    return dict(
        uid=uid,
        matched=matched,
        captures=list(map(summary, captures)),
        prior=receipts,
        counts=[row for row, _ in tables],
        audit=results,
        errors=compare(errors, indices),
    )


def main():
    path = Path(sys.argv[1])
    mode = sys.argv[2]
    assert __debug__ and mode in ("baseline", "matched")
    for uid in map(int, sys.argv[3:] or DEV):
        assert uid in DEV
        data = run(uid, path, mode == "matched")
        write(path / mode / f"{uid}.json", data)


if __name__ == "__main__":
    main()
