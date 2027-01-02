"""Reconcile first matched native arms and the E24 ablation from redacted tables."""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path

PUB = Path(__file__).resolve().parents[2] / "artifacts/v31/public"
ARMS = ("B", "P0", "-V", "Allocate", "L")


def read(label):
    with (PUB / ("scale3_agile_" + label + ".csv")).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def counts(row):
    return Counter({k: int(v) for k, v in row.items() if v.isdecimal()})


def summarize(items):
    return sum((counts(r) for r in items), Counter())


def subset(cells):
    """One ballot per project. Use build order only, never the scores."""
    candidates = defaultdict(lambda: defaultdict(dict))
    for r in cells:
        if r["mode"] != "full":
            continue
        arms = candidates[int(r["uid"])][r["build"]]
        assert r["arm"] not in arms
        arms[r["arm"]] = r
    chosen = {}
    for uid, builds in sorted(candidates.items()):
        for build, arms in sorted(builds.items()):
            if set(ARMS) <= arms.keys():
                for k in ("engine_sha", "source_sha", "roster_sha", "seal_sha", "labels_sha"):
                    assert len({arms[a][k] for a in ARMS}) == 1
                for k in ("base_seeds", "base_questions", "base_members", "choices"):
                    assert arms["L"][k] == arms["Allocate"][k]
                chosen[uid] = arms
                print(uid, build, [int(arms[a]["exported_hits"]) for a in ARMS])
                break
    return chosen


def rates(uid_arms, arms):
    totals = {a: summarize(r[a] for r in uid_arms.values()) for a in arms}
    for k, r in totals.items():
        h, e, n = r["exported_hits"], r["exported"], r["labels"]
        print(
            k,
            h,
            e,
            n,
            round(100 * h / n, 4),
            round(100 * h / e, 4),
            r["exact_hits"],
            r["joint_hits"],
            r["offered_total"],
            round(r["solver_ns"] / 1e9, 5),
        )
    return totals


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    cells, pairs, strata = (read("s6d22_" + k) for k in ("cells", "pairs", "strata"))
    assert (len(cells), len(pairs), len(strata)) == (103, 90, 186)
    full = subset(cells)
    assert list(full) == [15, 17, 23, 28, 39, 41, 46]
    t = rates(full, ARMS)
    for a, z in t.items():
        assert z["labels"] == 2780
        assert z["residual"] == z["dead"] == z["false_silences"] == z["negatives"] == 0
        if a == "L":
            continue
        paired = [
            p
            for p in pairs
            if p["mode"] == "full"
            and p["arm"] == "L"
            and p["control"] == a
            and int(p["uid"]) in full
            and p["build"] == full[int(p["uid"])]["L"]["build"]
        ]
        assert len({p["uid"] for p in paired}) == len(full) == len(paired)
        q = summarize(paired)
        for k in ("exported", "exact", "joint"):
            assert t["L"][k + "_hits"] == q[k + "_gain"] + q[k + "_shared"]
            assert z[k + "_hits"] == q[k + "_loss"] + q[k + "_shared"]
        assert t["L"]["exported"] - z["exported"] == q["exported_add"] - q["exported_drop"]
        print(
            a,
            *(q["exported_" + key] for key in ("gain", "loss", "shared", "add", "drop")),
            q["joint_gain"],
            q["joint_loss"],
        )
    both = {u: r for u, r in full.items() if "Scan" in r}
    assert list(both) == [15, 17, 28, 41, 46]
    z = rates(both, ("L", "Scan"))
    assert z["L"]["primary"] == z["Scan"]["primary"] == 1238
    print("attempt reduction", 1 - z["L"]["offered_total"] / z["Scan"]["offered_total"])
    for view in ("Production", "All"):
        for group in ("ordinary", "L", "collapsed"):
            rows = [
                r
                for r in strata
                if r["view"] == view
                and (
                    r["arm"] == "L"
                    if group == "L"
                    else (r["arm"] in ("C0", "CL")) == (group == "collapsed")
                )
            ]
            q = summarize(rows)
            print(
                view,
                group,
                len(rows),
                *(
                    q[k]
                    for k in (
                        "closed",
                        "raw_flags",
                        "residual",
                        "dead",
                        "checked",
                        "omitted",
                        "negatives",
                        "false_silences",
                        "expanded_checked",
                        "expanded_omitted",
                        "expanded_negatives",
                        "expanded_false",
                    )
                ),
            )
            if group != "collapsed":
                assert q["residual"] == q["dead"] == q["false_silences"] == q["negatives"] == 0
                assert q["expanded_false"] == int(view == "All" and group == "ordinary")
    menu = read("e24_candidates")
    for k in ("Baseline", "Model", "Add", "Veto", "Core", "Wide", "Allocate", "Hash", "Scan"):
        subset_rows = [r for r in menu if r["arm"] == k]
        q = summarize(subset_rows)
        assert len({r["uid"] for r in subset_rows}) == len(subset_rows) == 9
        assert q["hits"] == 2327 + q["new_hit"] - q["lost_hit"]
        print(k, *(q[s] for s in ("offers", "pairs", "hits", "aligned", "new_hit", "lost_hit")))
    costs = [r for i in range(1, 21) for r in read(f"sketch24{i:02}_cost")]
    assert len(costs) == len({r["request"] for r in costs}) == 1436
    assert sum(int(r["peak"]) for r in costs) == 8703486636
    print("E24", Counter(r["status"] for r in costs))


if __name__ == "__main__":
    main()
