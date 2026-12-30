"""Identify unsound closed parameters through fixed global-only seed interventions.

This diagnostic takes a previously found failing callee as an argument. It never participates
in treatment selection and does not run local refinement or alter model prompts.
The output recreates the old flag for this pre-fix diagnosis only.
"""

import sys
from dataclasses import replace

from scripts.v31.native import ART, NAMES, ROOT, audit, canonical, solve, truth_for, write
from scripts.v31.native_arms import setup
from scripts.v31.type_audit import matched

from pythonstan.clients_and_eval.type_inference_client import _scope_values, _TypeLookup
from pythonstan.tcb_core.lattice.intern_table import AtomId


class Filter:
    def __init__(self, inner, needle, intervention):
        self.inner = inner
        self.needle = needle
        self.intervention = intervention
        self.matched = []

    def propose_verified_seeds(self, ports, symbols, intern, norm):
        result = []
        for receipt in self.inner.propose_verified_seeds(ports, symbols, intern, norm):
            if not receipt.accepted or receipt.verified_atom is None:
                continue
            hit = canonical(intern.get_atom(receipt.verified_atom).qualname) == self.needle
            if hit:
                self.matched.append(int(receipt.target_slot))
            if (
                self.intervention == "all"
                or (self.intervention == "focus" and hit)
                or (self.intervention == "omit" and not hit)
            ):
                result.append(receipt)
        return tuple(result)


def support(out, callee, name):
    lookup = _TypeLookup(out)
    matches = [sc for sc in lookup.scopes_by_name.values() if canonical(sc.qualname) == callee]
    (sc,) = matches
    vals = _scope_values(sc, lookup)
    value = vals[name]
    record = lookup.record(sc, name, value)
    closed = lookup.solved and out.pt_solver.is_all_callers_closed(sc.scope_id)
    return dict(
        exact=sorted({lookup.atom_type(AtomId(i)) for i in value.v_exact}),
        heuristic=sorted({lookup.atom_type(AtomId(i)) for i in value.v_heur}),
        ports=len(value.omega_open),
        unproved=value.relies_on_heuristic(),
        callers_closed=out.pt_solver.is_all_callers_closed(sc.scope_id),
        reported_open=bool(value.omega_open) or (not record.inferred_types and not closed),
    )


def run(uid, callee, name, arm):
    root = ROOT / f"runs/v31/masked/{uid}"
    cfg, advisor, seeds, _ = setup(uid, "H", root, 200)
    cfg = replace(
        cfg,
        enable_local_refine=False,
        enable_smt=False,
        enable_backfill=False,
        max_refinement_queries=0,
    )
    injector = Filter(seeds, callee, arm)
    raw, out, edges, types = solve(root, "global-only", (injector, None, advisor), cfg)
    ev = support(out, callee, name)
    _, truth = truth_for(uid)
    original = matched(out, types).original
    audit(raw, out, edges, original, truth, NAMES[uid], None, None, None)
    matches = [r for r in seeds.decisions if canonical(r[4]) == callee and r[5]]
    row = dict(
        project=NAMES[uid],
        arm=arm,
        callee=callee,
        formal=name,
        values=ev,
        matched=matches,
        applied=raw["activation"]["open_seed_accepted"],
        failures=raw["closed_failures"],
    )
    print(uid, arm, ev, row["applied"], len(matches), len(row["failures"]), flush=True)
    write(ART / f"stage3/interventions/{uid}-{arm}.json", row)


if __name__ == "__main__":
    for uid, callee, name in (
        (28, "wtforms.form.BaseForm.__contains__", "name"),
        (17, "diskcache.core.Cache._sql", "self"),
    ):
        for arm in sys.argv[1:] or ("focus", "omit", "all", "none"):
            if arm not in ("focus", "omit", "all", "none"):
                raise ValueError("unrecognized intervention")
            run(uid, callee, name, arm)
