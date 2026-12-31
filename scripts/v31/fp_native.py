"""Native fixpoint charter, phase one. No captured observations are used here."""

from __future__ import annotations

import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path
from time import process_time_ns

from scripts.v3.arms import configuration
from scripts.v31.input_audit import require_tree
from scripts.v31.native import DEV, NAMES, ROOT, solve, write
from scripts.v31.receiver_trials import evidence
from scripts.v31.replay_receiver import build
from scripts.v31.type_audit import matched
from pythonstan.clients_and_eval.type_inference_client import _TypeLookup
from pythonstan.tcb_core.lattice.intern_table import AtomId, SlotKind
from pythonstan.untrusted_llm.routed_seed import RoutedSeed


def parameters(out):
    """Exact and heuristic formal producers, before any type formatting policy."""
    lookup = _TypeLookup(out)
    known = {unit.scope_id: unit for unit in lookup.scopes_by_name.values()}
    for i in range(out.intern.slot_count()):
        desc = out.intern.get_slot(i)
        if desc.kind is not SlotKind.PARAM or desc.version_tag or desc.owner_id not in known:
            continue
        value = out.pt_solver.get_slot_val(i)
        if not value.all_known_atoms():
            continue
        scope = known[desc.owner_id]
        key = scope.module_qualname, scope.qualname.removeprefix(scope.module_qualname + "."), desc.key_label

        def names(values):
            return sorted({lookup.atom_type(AtomId(a)) for a in values})

        yield (*key, names(value.v_exact), names(value.v_heur), len(value.omega_open))


def agent(uid, root, arm):
    if arm in ("S2", "O2"):
        return build(uid, root, arm, "coarse")
    if arm == "H":
        return RoutedSeed(limit=200, fallback=True)
    if arm in ("B", "U"):
        return None
    raise ValueError(arm)


def calculate(uid, root, arm):
    require_tree(uid, root)
    cfg = replace(
        configuration(arm if arm in ("B", "U") else "H", 200),
        enable_local_refine=False,
        enable_smt=False,
        enable_backfill=False,
        max_refinement_queries=0,
    )
    start = process_time_ns()
    seed = agent(uid, root, arm)
    raw, out, _, records = solve(root, arm, (seed, None, None), cfg)
    cpu = process_time_ns() - start
    log = matched(out, records)
    legacy = sorted(
        (r.module, r.lexical_scope, r.var_location, r.inferred_types, r.has_open_boundary)
        for r in log.original
    )
    actions = Counter(
        action for ev in out.telemetry_events if ev.event_name == "method_binding"
        for action, _ in ev.counters
    )
    raw.update(
        uid=uid, arm=arm, project=NAMES[uid], cpu_ns=cpu,
        accepted=seed.decisions if seed else [], methods=dict(actions),
        receiver=evidence(out, seed, "coarse"), legacy=legacy,
        parameters=sorted(parameters(out)), withdrawal=log.changes,
    )
    return raw


def main(argv):
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise SystemExit("Requires CPython 3.12 with assertions")
    source, dest, selectors, *projects = argv
    for uid in map(int, projects or DEV):
        if uid not in DEV:
            raise ValueError(uid)
        root = Path(source) / str(uid)
        for arm in selectors.split(","):
            path = Path(dest) / f"{arm}/{uid}.json"
            if path.exists():
                raise FileExistsError(path)
            rec = calculate(uid, root, arm)
            write(path, rec)
            print(uid, arm, "settled", rec["settled"], "edges", len(rec["edges"]),
                  "cpu", rec["cpu_ns"], "methods", rec["methods"], flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
