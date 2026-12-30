"""Aggregate native Dev-6 runs without publishing traces or source trees."""

from __future__ import annotations

import hashlib
import json
import sys
from collections import defaultdict

from scripts.v31.native import ART, DEV, NAMES, ROOT, canonical, pairs, truth_for, write
from scripts.v31.profile import csv_rows, index, metrics, prod, site_widths

COMMON = ("H", "A", "S2", "O2", "AO2")
STANDARD = ("B", "U", *COMMON)
DATA = ART / "stage3"
PUB = ART / "public"


def load(experiment, arm, uid):
    stored = arm
    if experiment == "native" and uid != 28:
        # Only WTForms has two spellings in the old snapshot. Other runs are reused explicitly.
        stored = arm.removesuffix("2")
    p = DATA / experiment / stored / f"{uid}.json"
    v = json.loads(p.read_text())
    if v["uid"] != uid or v["arm"] != stored:
        raise ValueError("Snapshot mismatch")
    return v


def valid(view, pair):
    return view == "All" or prod(pair)


def verified(raw, view, *, source=False):
    rows = []
    for row in raw["accepted"]:
        if not row[5] or (source and row[6:] != ["source"]):
            continue
        pair = (canonical(row[0]), canonical(row[4]))
        if valid(view, pair):
            rows.append((pair, row[2]))
    return rows


def seed_summary(raw, view, edges, observed):
    accepted = verified(raw, view)
    proposed = {e for e, _ in accepted}
    correlated = proposed & observed
    direct = {e for e, _ in verified(raw, view, source=True)}
    return dict(
        admitted=len(accepted),
        seeded_stmts=len({stmt for _, stmt in accepted}),
        admitted_pairs=len(proposed),
        admitted_observed=len(correlated),
        admitted_observed_exported=len(correlated & edges),
        source_suggestions=len(direct),
        source_witnessed=len(direct & observed),
        source_witnessed_exported=len(direct & observed & edges),
    )


def relative(current, control, observed):
    gained = current - control
    lost = control - current
    return dict(
        added=len(gained),
        removed=len(lost),
        new_hits=len(gained & observed),
        lost_hits=len(lost & observed),
        new_unwitnessed=len(gained - observed),
        removed_unwitnessed=len(lost - observed),
    )


def exact(raw, view):
    return {e for e in pairs([row for row in raw["edges"] if row[3] == "Exact"]) if valid(view, e)}


def measure(raw, static, obs, view, roots):
    def keep(e):
        return valid(view, e)

    m = metrics(raw, obs, view == "Production", roots)
    if any(v != raw["metrics"][view][k] for k, v in m.items() if not k.startswith("reach")):
        raise ValueError("metric drift")
    for k in ("recall_pct", "observed_share_pct", "bloat_per_hit", "mean_width"):
        del m[k]
    m["width_sum"] = sum(map(len, site_widths(raw, keep).values()))
    edges = {e for e in pairs(raw["edges"]) if keep(e)}
    baseline = {e for e in pairs(static["edges"]) if keep(e)}
    before, after = exact(static, view), exact(raw, view)
    return dict(
        **m,
        roots=len(roots),
        **relative(edges, baseline, obs),
        exact_hit_additions=len((after - before) & obs),
        exact_hit_losses=len((before - after) & obs),
        **seed_summary(raw, view, edges, obs),
    )


def instrumentation(raw):
    inc = raw["inclusion"]
    info = raw.get("local_budget") or {}
    r = raw["r10"]
    return dict(
        wall_s=raw["solver_s"],
        global_exhausted=int(raw["exhausted"]),
        unsettled=int(not raw["settled"]),
        slices=raw["activation"]["local_slices_executed"],
        applied=raw["activation"]["open_seed_accepted"],
        changed_role_calls=raw["changed_role_calls"],
        r10_matched=r["after"]["checked"],
        before_withdrawal=len(r["before"]["false_silences"]),
        false_silences=len(r["after"]["false_silences"]),
        negatives=r["after"]["negatives"],
        exit_checks=inc["normal_exit_checked_funcs"],
        exit_flags=inc["normal_exit_dead_violations"],
        closed_checks=inc["certified_closed_sites"],
        closed_violations=inc["certified_closed_violations"],
        timed=int(bool(info)),
        cpu_ms=info.get("cpu_used_ms", 0),
        scheduled=info.get("scheduled", 0),
        visited=info.get("visited", 0),
        deferred=info.get("deferred", 0),
        cutoffs=int(bool(info.get("deferred"))),
    )


def ratio(a, b, scale=1):
    return round(a * scale / b, 5) if b else None


def derive(d):
    return dict(
        recall_pct=ratio(d["hits"], d["observed"], 100),
        observed_share_pct=ratio(d["hits"], d["exports"], 100),
        exports_per_hit=ratio(d["exports"], d["hits"]),
        mean_width=ratio(d["width_sum"], d["sites"]),
        narrow_pct=ratio(d["narrow_sites"], d["sites"], 100),
        mean_type_width=ratio(d["typed_width_sum"], d["typed"]),
        seeds_per_seeded_stmt=ratio(d["admitted"], d["seeded_stmts"]),
        seeds_per_exported_site=ratio(d["admitted"], d["sites"]),
        reach3_per_root=ratio(d["reach3"], d["roots"]),
        reach5_per_root=ratio(d["reach5"], d["roots"]),
    )


def pooled(rows, group, compute):
    groups = defaultdict(list)
    for item in rows:
        groups[tuple(item[k] for k in group)].append(item)
    results = []
    for key, items in groups.items():
        assert len(items) == len(DEV)
        summary = {
            k: round(sum(x[k] for x in items), 6) for k in items[0] if k not in (*group, "project")
        }
        results.append(dict(project="Dev-6", **dict(zip(group, key, strict=True)), **summary))
    return [dict(**r, **compute(r)) for r in rows + results]


def fingerprint(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def summarize(experiment, arms):
    results, perf = [], []
    receipts = []
    for uid in DEV:
        scopes = sorted(index(ROOT / f"runs/v31/masked/{uid}"))
        obs, _ = truth_for(uid)
        static = load(experiment, "H", uid)
        for arm in arms:
            r = load(experiment, arm, uid)
            for view in ("Production", "All"):
                roots = [q for q in scopes if valid(view, (q, q))]
                results.append(
                    dict(
                        project=NAMES[uid],
                        arm=arm,
                        view=view,
                        **measure(r, static, obs, view, roots),
                    )
                )
            perf.append(dict(project=NAMES[uid], arm=arm, **instrumentation(r)))
            receipts.append(
                dict(
                    uid=uid,
                    arm=arm,
                    source_arm=r["arm"],
                    seeds=fingerprint(r["accepted"]),
                    edges=fingerprint(r["edges"]),
                    types=fingerprint(r["types"]),
                    closed_failures=r["closed_failures"],
                )
            )
        print(experiment, NAMES[uid], flush=True)
    csv_rows(PUB / f"{experiment}_dev6.csv", pooled(results, ("arm", "view"), derive))
    csv_rows(PUB / f"{experiment}_runs.csv", pooled(perf, ("arm",), lambda _: {}))
    write(PUB / f"{experiment}_audits.json", receipts)


if __name__ == "__main__":
    for name in sys.argv[1:] or ["native"]:
        if name not in ("native", "cpu60", "cpu300", "cpu3600", "fixed"):
            raise ValueError("unknown cohort")
        summarize(name, STANDARD if name == "native" else COMMON)
