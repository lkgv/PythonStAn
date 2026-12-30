"""Repeat native arms under explicit CPU deadlines and record actual deferred statement IDs."""

import sys

from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


def budgeted(path, cfg, agents, cpu_ms):
    return DemandDrivenOrchestrator().run_project(
        str(path),
        enable_global_base=cfg.enable_global_base,
        enable_local_refine=cfg.enable_local_refine,
        enable_smt=cfg.enable_smt,
        prefer_z3=cfg.prefer_z3,
        enable_backfill=cfg.enable_backfill,
        max_slice_funcs=cfg.max_slice_funcs,
        max_slice_stmts=cfg.max_slice_stmts,
        max_local_states=cfg.max_local_states,
        smt_branch_timeout_ms=cfg.smt_branch_timeout_ms,
        smt_chain_timeout_ms=cfg.smt_chain_timeout_ms,
        max_refinement_queries=cfg.max_refinement_queries,
        seed_injector=agents[0],
        loop_summarizer=agents[1],
        partition_advisor=agents[2],
        pointer_opts=cfg.pointer,
        ai_opts=cfg.ai,
        refinement_cpu_ms=cpu_ms,
    )


def counters(out):
    stats = [e.counters for e in out.telemetry_events if e.event_name == "refinement_budget"]
    if not stats:
        return None
    if len(stats) != 1:
        raise ValueError("ambiguous local budget")
    result = {k: v for k, v in stats[0] if k != "deferred_stmt"}
    result["deferred_stmt"] = [v for k, v in stats[0] if k == "deferred_stmt"]
    assert result["visited"] + result["deferred"] == result["scheduled"]
    return result


def main():
    import json

    from scripts.v31.native import ART, DEV
    from scripts.v31.native_arms import run

    seconds = int(sys.argv[1])
    arms = sys.argv[2].split(",")
    if not set(arms) <= {"H", "A", "S2", "O2", "AO2", "U", "AO", "O", "S"}:
        raise ValueError("unknown treatment")
    experiment = "cpu" + str(seconds)
    for uid in list(map(int, sys.argv[3:])) or DEV:
        for arm in arms:
            dest = ART / f"stage3/{experiment}/{arm}/{uid}.json"
            if not dest.exists():
                run(uid, arm, cpu_ms=seconds * 1000, experiment=experiment)
            r = json.loads(dest.read_text())
            v = r["local_budget"]
            assert v and v["cpu_limit_ms"] == seconds * 1000 and r["max_queries"] == 200
            print(
                "budget",
                seconds,
                arm,
                uid,
                v["scheduled"],
                v["visited"],
                v["deferred"],
                v["cpu_used_ms"],
                flush=True,
            )


if __name__ == "__main__":
    main()
