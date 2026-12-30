"""Compare old and guarded type projections on the very same native solver publication."""

from __future__ import annotations

import sys
from collections import Counter
from dataclasses import replace

from scripts.v31.native import ART, DEV, NAMES, ROOT, audit, is_test, solve, truth_for, write
from scripts.v31.native_arms import setup

from pythonstan.clients_and_eval.type_inference_client import (
    TypeInferenceClient,
    _param_names,
    _TypeLookup,
)


class MeasuredLookup(_TypeLookup):
    """Recreate the pre-guard flag for evaluation only. No data flows back to the graph."""

    def __init__(self, output):
        super().__init__(output)
        self.original = []
        self.changes = []
        self.observations = Counter()

    def record(self, scope, name, value, incomplete=False):
        row = super().record(scope, name, value, incomplete)
        closed = self.solved and self.output.pt_solver.is_all_callers_closed(scope.scope_id)
        prior = bool(incomplete or value.omega_open or (not row.inferred_types and not closed))
        old = replace(row, has_open_boundary=prior)
        self.original.append(old)
        formal = name in _param_names(scope)
        self._count(row, prior)
        if old != row:
            assert not prior and row.has_open_boundary and row.inferred_types
            assert value.relies_on_heuristic() or (formal and not closed)
            self.changes.append(
                dict(
                    site=(row.module, row.lexical_scope, row.var_location),
                    heuristic=value.relies_on_heuristic(),
                    formal=formal and not closed,
                    exact_atoms=len(value.v_exact),
                    heuristic_atoms=len(value.v_heur),
                    ports=len(value.omega_open),
                )
            )
        return row

    def _count(self, row, prior):
        if row.inferred_types:
            pop = "test" if is_test(row.module) else "production"
            self.observations[pop, "typed"] += 1
            self.observations[pop, "old_closed"] += int(not prior)
            self.observations[pop, "guarded_closed"] += int(not row.has_open_boundary)


def matched(out, expected):
    def project(locked):
        log = MeasuredLookup(locked)
        current = TypeInferenceClient._project(log)
        assert current == expected
        return log

    return out.read_current(project)


def compare(uid, out, edges, records):
    log = matched(out, records)
    _, truth = truth_for(uid)
    check = {}
    for label, rows in [("before", log.original), ("after", records)]:
        rec = {}
        audit(rec, out, edges, rows, truth, NAMES[uid], None, None, None)
        check[label] = rec
    keys = ("typed", "old_closed", "guarded_closed")
    check["counts"] = {
        group: {k: log.observations[group, k] for k in keys} for group in ("test", "production")
    }
    check["changes"] = log.changes
    return check


def run(uid, arm, seconds):
    dest = ART / f"stage3/typecheck{seconds}/{arm}/{uid}.json"
    root = ROOT / f"runs/v31/masked/{uid}"
    cfg, advisor, injector, _ = setup(uid, arm, root, 200)
    if seconds == 0:
        cfg = replace(
            cfg,
            enable_local_refine=False,
            enable_smt=False,
            enable_backfill=False,
            max_refinement_queries=0,
        )
    raw, out, edges, records = solve(
        root, arm, (injector, None, advisor), cfg, refinement_cpu_ms=(seconds * 1000 or None)
    )
    check = compare(uid, out, edges, records)
    check.update(
        project=NAMES[uid],
        arm=arm,
        uid=uid,
        solver_s=raw["solver_s"],
        accepted=raw["activation"]["open_seed_accepted"],
    )
    write(dest, check)
    print(
        uid,
        arm,
        check["counts"]["production"],
        len(check["before"]["closed_failures"]),
        len(check["after"]["closed_failures"]),
        flush=True,
    )


if __name__ == "__main__":
    sec = int(sys.argv[1])
    arms = sys.argv[2].split(",")
    for u in list(map(int, sys.argv[3:])) or DEV:
        for label in arms:
            run(u, label, sec)
