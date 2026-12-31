"""Measure optional bounded receiver checks against immutable source and policy inputs."""
from __future__ import annotations

import sys
from dataclasses import replace
from unittest.mock import patch

from pythonstan.tcb_core.gates.fixpoint_v31 import AdmittedContracts
from pythonstan.tcb_core.options import ContractKind as K
from scripts.v31 import fp_decorator_trial as matched
from scripts.v31 import fp_micro_interventions as baseline
from scripts.v31.fp_domain import digest
from scripts.v31.fp_property_trial import queries

NAMES = ("bounded", "scan")
_configuration = baseline.configuration
_solve = matched.solve
_propagate = AdmittedContracts.propagate


def configuration(root, uid, entry, arm, recipe, changes, phases):
    cfg, seed, advisor, info = initial = _configuration(root, arm, uid, recipe, changes)
    if arm in ("B", "U"):
        return initial
    exhaustive = matched.TREATMENT == "scan"
    # -V receives the static verifier. -O keeps the model's verification directions.
    policy = {"-V": "P0", "-O": "L"}.get(arm, arm)
    verifier = seed
    if not exhaustive and policy != arm:
        verifier = _configuration(root, policy, uid, recipe, {})[1]
    fresh = () if exhaustive else tuple(replace(q, kind=K.FINITE_METHOD) for q in queries(verifier.plan))
    plan = cfg.pointer.fixpoint
    rebuilt = replace(plan, queries=plan.queries + fresh, finite_root=".".join(entry),
                      enumerate_finite_methods=exhaustive)
    rows = [(q.scope, q.subject, q.members) for q in fresh]
    info = dict(info, finite_directions=rows, finite_hash=digest(rows),
                finite_scan=exhaustive, finite_phases=phases)
    return replace(cfg, pointer=replace(cfg.pointer, fixpoint=rebuilt)), seed, advisor, info


def stage(checker):
    s = checker.ctx.s
    phases = []
    for owner in s.contracts.owned.values():
        w = owner.write
        if not w.family.endswith("FiniteMethod"):
            continue
        assert not (w.narrow or w.use_only or owner.removed)
        assert w.inputs_current(s) and not any(v.v_heur for _, v in w.inputs)
        link, = w.uses
        target = s._intern.get_atom(link.target)
        result = s.get_slot_val(w.slot)
        assert result.v_exact.contains(link.source)
        phases.append([link.site, target.qualname, w.family, link.observe_only, bool(result.omega_open),
                       bool(s._intern.get_slot(w.slot).version_tag), len(w.inputs)])
    proof = checker.receiver_proof
    return dict(completed=proof is not None, offers=len(proof.candidates) if proof else 0,
                steps=proof.steps if proof else 0, owners=sorted(phases))


def solve(root, uid, entry, arm, group, changes):
    phases = []

    def propagate(checker):
        count = _propagate(checker)
        if checker.ctx.s.settled_publication() is not None:
            phases.append(stage(checker))
        return count

    def config(root_, arm_, uid_, recipe, substitutions):
        return configuration(root_, uid_, entry, arm_, recipe, substitutions, phases)

    with patch.object(AdmittedContracts, "propagate", propagate), patch.object(
        baseline, "configuration", config
    ):
        row = _solve(root, uid, entry, arm, group, changes)
    if arm not in ("B", "U"):
        assert row["finite_hash"] == digest(row["finite_directions"])
        assert row["finite_scan"] == (matched.TREATMENT == "scan") and row["finite_phases"]
    return row


def run(arm, name, selected):
    with patch.object(matched, "TREATMENT", name), patch.object(matched, "solve", solve):
        matched.run(arm, selected)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or sys.argv[2] not in NAMES:
        raise RuntimeError("Run ARM bounded or scan with CPython 3.12 and assertions")
    run(sys.argv[1], sys.argv[2], set(sys.argv[3:]))
