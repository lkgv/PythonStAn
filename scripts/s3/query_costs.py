"""Account for budget exclusions, evaluations, revisits and both recorded cut flags.

A visit may consume a projected result. A recheck may interpret a descriptor
again. Neither a slice free of both flags nor a visit asserts a proof or hit.
"""
from __future__ import annotations

from collections import defaultdict
import json
import math
from pathlib import Path
import sys

from scripts.s3 import local_timing
from scripts.v31.fp_domain import digest
from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.s3_solve import SCHEDULERS, filename
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import collect, emit

EVENTS = PUB / "scale3_budget_events.json"
COSTS = PUB / "scale3_query_work.json"


def work(base, tag, row):
    path = filename(base, tag, row["mode"], row["uid"], row["label"], row["k"])
    raw = json.loads(path.read_bytes())
    assert digest(raw) == row["receipt"]
    return raw["schedule"]["costs"], raw["projection"]["telemetry"]


def ordered(row, costs):
    assert digest(costs) == row["execution"]["costs"]
    m, plan = row["measures"], row["execution"]["schedule"]
    selected, visits = set(plan["plan"]), set(plan["visits"])
    assert len(selected) == m["scheduled"] and visits <= selected
    assert len(visits) == m["visited"] and len(selected - visits) == m["deadline"]
    assert len(costs) == m["interpreted"] and set(plan["interpreted"]) <= visits
    assert sum(t[0] for t in costs) == m["local_cpu_ns"]
    assert sum(t[1] for t in costs) == m["truncated"]
    assert sum(t[3] for t in costs) == m["watchdog"]
    records = defaultdict(list)
    for descriptor, (ns, cut, size, wd) in zip(plan["interpreted"], costs, strict=True):
        assert ns >= 0 and size >= 0 and type(cut) is bool and type(wd) is bool
        records[descriptor].append((ns, cut, size, wd))
    return records


def times(run):
    cpu = sorted(v[0] for v in run)
    return dict(cpu_ns=sum(cpu), p50_ns=cpu[math.ceil(len(cpu)*.5)-1] if cpu else "",
                p95_ns=cpu[math.ceil(len(cpu)*.95)-1] if cpu else "", max_ns=max(cpu, default=""),
                sum_slice_sizes=sum(t[2] for t in run))


def outcomes(items):
    run = [v for attempts in items for v in attempts]
    clean = {j for j, calls in enumerate(items) if any(not cut and not w for _, cut, _, w in calls)}
    cut = sum(t[1] for t in run)
    watch = sum(t[3] for t in run)
    both = sum(t[1] and t[3] for t in run)
    clear = len(run) - cut - watch + both
    assert len(clean) <= clear
    return dict(evaluations=len(run), repeated_evaluations=len(run)-len(items), unique_evaluated=len(items),
                truncation=cut, watchdog=watch, both_flags=both, neither_flag=clear,
                ever_clear=len(clean), always_flagged=len(items)-len(clean), **times(run))


def from_pool(row, pool, category, seen):
    plan = row["execution"]["schedule"]
    planned, visits = set(plan["plan"]) & pool, set(plan["visits"]) & pool
    descriptors = [calls for key, calls in seen.items() if key in pool]
    assert 0 <= len(descriptors) <= len(visits) <= len(planned) <= len(pool)
    return dict(uid=row["uid"], mode=row["mode"], arm=row["label"], k=row["k"], category=category,
                eligible=len(pool), outside=len(pool-planned), scheduled=len(planned), deadline=len(planned-visits),
                visited=len(visits), visited_no_direct_evaluation=len(visits)-len(descriptors), **outcomes(descriptors))


def roles(spec):
    count = len(spec["scopes"])
    a, b = (set(spec["profiles"][name]["critical"]) for name in ("-A", "L"))
    rest = set(range(count)) - (a | b)
    blocks = {"joint": a & b, "static_only": a-b, "model_only": b-a, "other": rest}
    assert sum(map(len, blocks.values())) == count
    return blocks


def tables(groups, costs):
    all_rows, partitions = [], []
    for g in groups:
        strata = roles(g["critical"]) if g["uid"] in PANEL else {}
        for r in g["arms"]:
            if r["label"] == "B":
                continue
            by = ordered(r, costs[r["receipt"]])
            record = from_pool(r, set(range(r["measures"]["eligible"])), "all", by)
            all_rows.append(record)
            if strata and r["label"] in SCHEDULERS:
                parts = [from_pool(r, pool, key, by) for key, pool in strata.items()]
                for field in ("eligible", "visited", "evaluations", "cpu_ns", "always_flagged"):
                    assert sum(item[field] for item in parts) == record[field]
                partitions.extend(parts)
    return all_rows, partitions


def release(groups, base=None, tag="s2r"):
    rows = [r for g in groups for r in g["arms"] if r["label"] != "B"]
    if base:
        stored = {r["receipt"]: work(base, tag, r) for r in rows}
        write(COSTS, {k: value[0] for k, value in stored.items()})
        write(EVENTS, {k: value[1] for k, value in stored.items()})
    local_timing.release(rows, json.loads(EVENTS.read_bytes()), bool(base))
    costs = json.loads(COSTS.read_bytes())
    assert set(costs) == {r["receipt"] for r in rows} and len(costs) == 268
    all_rows, parts = tables(groups, costs)
    assert len(all_rows) == len(costs) and len(parts) == 432
    emit("query_work", all_rows, bool(base))
    emit("query_work_roles", parts, bool(base))


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 4 or sys.argv[1] != "--build")):
        raise ValueError("Use --build STAGING TAG or no arguments for public replay")
    args = (Path(sys.argv[2]), sys.argv[3]) if sys.argv[1:] else ()
    release(collect(), *args)
