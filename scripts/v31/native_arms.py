"""Fresh, matched native runs. Admission, model choices and unary policy never receive a trace."""

from __future__ import annotations

import json
import sys
from collections import Counter

from scripts.v3.arms import configuration
from scripts.v31.native import (
    ART,
    DEV,
    NAMES,
    ROOT,
    audit,
    canonical,
    solve,
    truth_for,
    write,
)
from scripts.v31.profile import metrics
from scripts.v31.reach import audited

from pythonstan.clients_and_eval.three_valued_reachability_client import (
    discover_unified_entry_roots,
)
from pythonstan.tcb_core.gates.policy_v3 import PolicyAdvisor
from pythonstan.untrusted_llm.routed_seed import RoutedSeed
from pythonstan.untrusted_llm.schedule_v3 import tickets


class RolePolicy(PolicyAdvisor):
    def __init__(self, roles, overrides):
        super().__init__({**roles, **overrides})
        self.calls = Counter()
        self.changed = {s for s in overrides if overrides[s] != roles.get(s)}

    def select_strategy(self, telemetry):
        name = canonical(telemetry.hotspot_qualname)
        self.calls[name] += 1
        return super().select_strategy(telemetry)


def setup(uid, arm, root, limit, *, binding="plain"):
    legacy = arm not in {"AO2", "O2", "S2"}
    if not legacy:
        arm = arm[:-1]
    aliases = {"A": "H", "O": "H", "AO": "H", "S": "H"}
    cfg = configuration(aliases.get(arm, arm), limit)
    if arm in ("B", "U"):
        return cfg, None, None, {}
    plan = tickets(root)
    roles = {r.scope: r.role for r in plan}
    choices = {}
    if arm in ("A", "AO"):
        raw = json.loads((ART / "stage2/role_decisions.json").read_text())[str(uid)]
        choices = {k: v for k, v in raw.items() if k in roles}
    # The root layout is a source property. Accept either canonical spelling at the adapter.
    advisor = RolePolicy(roles, choices)
    advisor.roles.update({"src." + q: v for q, v in list(advisor.roles.items())})
    injector = RoutedSeed(limit=limit, fallback=True)
    if arm in ("O", "AO", "S"):
        from scripts.v31.link_lens import source_seed

        injector = source_seed(
            uid, limit, static=arm == "S", legacy_aliases=legacy, binding=binding
        )
    return cfg, advisor, injector, {r.scope: r.unary for r in plan if r.unary is not None}


def run(
    uid, arm, limit=200, *, cpu_ms=None, experiment="native", binding="plain", global_only=False
):
    dest = ART / f"stage3/{experiment}/{arm}/{uid}.json"
    root = ROOT / f"runs/v31/masked/{uid}"
    if not root.is_dir():
        raise FileNotFoundError(root)
    cfg, advisor, injector, unary = setup(uid, arm, root, limit, binding=binding)
    if global_only:
        from dataclasses import replace

        cfg = replace(
            cfg,
            enable_local_refine=False,
            enable_smt=False,
            enable_backfill=False,
            max_refinement_queries=0,
        )
    raw, out, edges, types = solve(
        root, arm, (injector, None, advisor), cfg, refinement_cpu_ms=cpu_ms
    )
    from scripts.v31.receiver_trials import evidence

    raw["receiver"] = evidence(out, injector, binding)
    raw["publication_guard"] = "v31"
    # The first trace access is after solver publication.
    obs, truth = truth_for(uid)
    audit(raw, out, edges, types, truth, NAMES[uid], None, None, None)
    roots = discover_unified_entry_roots(out)
    r10 = audited(out, edges, roots, {q for edge in obs for q in edge})
    scores = {
        view: metrics(raw, obs, view == "Production", sorted(map(canonical, roots)))
        for view in ("Production", "All")
    }
    rec = dict(
        uid=uid,
        arm=arm,
        project=NAMES[uid],
        max_queries=cfg.max_refinement_queries,
        unary=unary,
        partition=dict(advisor.counts) if advisor else {},
        role_calls=sum(advisor.calls.values()) if advisor else 0,
        changed_role_calls=sum(advisor.calls[k] for k in advisor.changed) if advisor else 0,
        seeds=dict(injector.stats) if injector else {},
        accepted=injector.decisions if injector else [],
        r10=r10,
        metrics=scores,
        **raw,
    )
    from scripts.v31.deadlines import counters

    rec["local_budget"] = counters(out)
    write(dest, rec)
    display(rec)


def display(rec):
    arm = rec["arm"]
    uid = rec["uid"]
    scores, r10 = rec["metrics"], rec["r10"]
    print(
        arm,
        NAMES[uid],
        rec["solver_s"],
        rec["exhausted"],
        scores["Production"]["hits"],
        scores["Production"]["exports"],
        rec["changed_role_calls"],
        len(r10["after"]["false_silences"]),
        rec["inclusion"]["normal_exit_dead_violations"],
        rec["seeds"],
        flush=True,
    )


if __name__ == "__main__":
    for n in list(map(int, sys.argv[2:])) or DEV:
        run(n, sys.argv[1])
