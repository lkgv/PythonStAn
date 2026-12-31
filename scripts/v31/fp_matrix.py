"""Blind coupled runs. One Python process per treatment. No truth files or network access."""

from __future__ import annotations

import sys
from collections import Counter
from time import process_time_ns, perf_counter

from pythonstan.clients_and_eval.three_valued_reachability_client import (
    classify_three_valued_reachability, discover_unified_entry_roots,
)
from scripts.v3.arms import configuration
from scripts.v31.deadlines import counters
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_dispatch_audit import receipts
from scripts.v31.fp_domain import digest, domain
from scripts.v31.fp_native import parameters
from scripts.v31.input_audit import files, require_tree
from scripts.v31.native import DEV, solve, write
from scripts.v31.receiver_trials import evidence
from scripts.v31.type_audit import matched

MAIN = ("B", "U", "P0", "L", "C0", "CL", "-A", "-V", "-O")
SENSITIVITY = ("first", "shared", "refill")
COLLAPSED = ("C0", "CL")
BUDGET = 3_600_000
LIMIT = 200


def verdicts(out, edges, roots, *, scope=None):
    """Classify every project definition, with an empty observation set."""
    if roots is None:
        roots = discover_unified_entry_roots(out)
    reasons = {}
    _, old = classify_three_valued_reachability(
        out, edges, roots, frozenset(), eval_universe=scope, verify_negatives=False
    )
    _, new = classify_three_valued_reachability(
        out, edges, roots, frozenset(), eval_universe=scope, verify_negatives=True, withdrawn=reasons
    )
    assert old.keys() == new.keys()
    assert {k for k in old if old[k] != new[k]} == reasons.keys()
    assert all(old[k].name == "CERTIFIED_UNREACHABLE" and
               new[k].name == "OPEN_GUARDED_UNKNOWN" for k in reasons)
    return dict(roots=sorted(roots), before={q: v.name for q, v in old.items()},
                after={q: v.name for q, v in new.items()}, withdrawn=reasons)


def _treatment_metrics(seed, advisor):
    return dict(
        accepted=seed.decisions if seed else [], received=seed.received if seed else [],
        stats=seed.stats if seed else {}, rejected=seed.rejections if seed else [],
        advisor=advisor.calls if advisor else {}, changed=sorted(advisor.changed) if advisor else [],
        advice=advisor.counts if advisor else {},
    )


def measure(raw, out, edges, records, roots, seed, advisor, experiment):
    log = matched(out, records)
    s = out.pt_solver
    raw.update(
        reach=verdicts(out, edges, roots), domain=experiment.receipt(out),
        local_budget=counters(out), frames=s._frames.stats(),
        dispatch=receipts(s, edges), formals=log.formals.details, withdrawal=log.changes,
        legacy=sorted(
            (r.module, r.lexical_scope, r.var_location, r.inferred_types, r.has_open_boundary)
            for r in log.original
        ),
        parameters=sorted(parameters(out)),
        methods=[(a, b) for ev in out.telemetry_events if ev.event_name == "method_binding"
                 for a, b in ev.counters],
        events=Counter(ev.event_name for ev in out.telemetry_events),
        **_treatment_metrics(seed, advisor),
        receiver=evidence(out, seed, "coarse"),
        attempts=experiment.attempts, admissions=experiment.admitted,
        routing=[(s._scopes[sid].qualname, stmt, ver)
                 for sid, stmt, ver in sorted(s._frames.routes)],
        role_scopes=sorted((unit.qualname, role.value, uid in s._frames.scopes)
                           for uid, unit in s._scopes.items()
                           if (role := s._context_selector.role(unit)) is not None),
        phase_counts=[(e.event_name, list(e.counters)) for e in out.telemetry_events
                      if e.event_name in ("solve", "seed_replay", "verified_writeback",
                                          "activation", "seed_proposals")],
    )
    if raw["local_budget"]:
        assert raw["local_budget"]["cpu_limit_ms"] == BUDGET
    return raw


def controls(arm):
    assert arm in ("B", "U")
    return configuration(arm, LIMIT), None, None, {
        k + "_sha256": digest([]) for k in ("roles", "selection", "queries")
    }


def calculate(root, uid, arm, config, *, roots=None, project=None):
    assert arm in MAIN + SENSITIVITY
    cfg, seed, advisor, meta = config
    assert cfg.enable_local_refine == cfg.enable_smt == cfg.enable_backfill == (arm != "B")
    assert cfg.max_refinement_queries == (0 if arm == "B" else meta.get("refinement_cap", LIMIT))
    start = process_time_ns()
    clock = perf_counter()
    with domain(merged=arm in COLLAPSED) as treatment:
        raw, out, edges, records = solve(
            root, arm, (seed, None, advisor), cfg,
            refinement_cpu_ms=BUDGET if arm != "B" else None,
        )
    raw.update(
        uid=uid, arm=arm, source_sha256=digest(files(root)), cpu_ns=process_time_ns() - start,
        max_queries=cfg.max_refinement_queries, verify_negatives=arm not in COLLAPSED, **meta
    )
    measure(raw, out, edges, records, roots, seed, advisor, treatment)
    if project:
        raw["projection"] = project(out, edges)
    raw["total_s"] = round(perf_counter() - clock, 6)
    return raw


def run(arm, uid, mode, folder="matrix"):
    if uid not in DEV or mode not in ("full", "library"):
        raise ValueError((uid, mode))
    dest = WORK / folder / mode / arm / f"{uid}.json"
    if dest.exists():
        raise FileExistsError(dest)
    root = MASK / str(uid)
    require_tree(uid, root)
    if mode == "library":
        from scripts.v31.fp_library import library
        root = library(uid, root)
    if arm in ("B", "U"):
        config = controls(arm)
    else:
        from scripts.v31.fp_policy import dev_config
        config = dev_config(uid, arm, root, mode)
    raw = calculate(root, uid, arm, config)
    write(dest, raw)
    print(uid, mode, arm, raw["settled"], raw["exhausted"], raw["solver_s"],
          (raw["local_budget"] or {}).get("visited"), raw["domain"]["inserted"],
          raw["dispatch"]["owned"], flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Run with CPython 3.12 and assertions")
    run(sys.argv[1], int(sys.argv[2]), *sys.argv[3:])
