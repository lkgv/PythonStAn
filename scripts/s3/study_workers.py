"""Order finite study cells. Each callback must run in an independent process."""
from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from scripts.s3.study_launch import selected, STUDIES
from scripts.v31.s3_solve import filename


def launch_ready(pool, slots, active, pending, available, home, tag, cell):
    for key, item in list(pending.items()):
        if len(active) == slots:
            break
        uid, mode, arm, _ = item
        if arm == "B" or (uid, mode) in available:
            active[pool.submit(cell, home, tag, key, item)] = key
            del pending[key]
    if not active:
        raise ValueError("A required baseline has no successful receipt", sorted(pending))


def baselines(plan, home, tag):
    return {(u, m) for u, m, a, k in plan.values() if a == "B"
            and filename(home, tag, m, u, a, k).is_file()}


def execute(home, tag, slots, order, cell):
    assert tag in STUDIES and 1 <= slots <= 16 and len(set(order)) == len(order)
    plan = selected(tag)
    assert set(order) <= set(plan)
    pending = {k: plan[k] for k in order}
    available = baselines(plan, home, tag)
    active, failed = {}, []
    with ThreadPoolExecutor(slots) as pool:
        while pending or active:
            launch_ready(pool, slots, active, pending, available, home, tag, cell)
            done, _ = wait(active, return_when=FIRST_COMPLETED)
            for future in done:
                name = active.pop(future)
                u, m, a, _ = plan[name]
                if not future.result():
                    failed.append(name)
                elif a == "B":
                    available.add((u, m))
    print("finished", len(order), "issues", failed, flush=True)
    if failed:
        raise SystemExit(1)
