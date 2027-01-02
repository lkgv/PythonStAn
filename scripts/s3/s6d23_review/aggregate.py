"""Descriptive S6D23 results. Gate decisions use integer cross-products."""

from __future__ import annotations

from fractions import Fraction
from itertools import product

from scripts.s3.s6d23_review import common as c

RULES = (
    "closure",
    "silence",
    "joint",
    "work",
    "recall_P0",
    "witnessed_P0",
    "recall_Allocate",
    "witnessed_Allocate",
)


def frequency(x, n):
    return Fraction(x * 100, n) if n else None


def percent(x, n):
    q = frequency(x, n)
    return "" if q is None else f"{float(q):.6f}"


def pooling(rows):
    rows = list(rows)
    assert rows
    numbers = {}
    for k, v in rows[0].items():
        if k != "uid" and type(v) in (int, float):
            numbers[k] = sum(row[k] for row in rows)
    return numbers


def total(tables, section, mode, arm, view=None):
    suffix = (view,) if view else ()
    return pooling(tables[section][mode, u, arm, *suffix] for u in c.UIDS)


def display_metrics(r):
    result = {
        k: r[k]
        for k in (
            "labels",
            "exported",
            "exported_hits",
            "exact",
            "exact_hits",
            "raw",
            "raw_hits",
            "joint",
            "joint_hits",
            "singleton",
        )
    }
    result.update(
        recall_pct=percent(r["exported_hits"], r["labels"]),
        witnessed_pct=percent(r["exported_hits"], r["exported"]),
        joint_pct=percent(r["joint_hits"], r["labels"]),
        unwitnessed=r["exported"] - r["exported_hits"],
    )
    return result


def rates(tables):
    for m, view in (("full", "Production"), ("library", "Production"), ("full", "All")):
        for a in c.ARMS:
            n = total(tables, "counts" if view == "Production" else "full_all", m, a)
            safe = total(tables, "safety", m, a, view)
            mono = total(tables, "mono", m, a, view)
            yield dict(
                mode=m,
                view=view,
                arm=a,
                **display_metrics(n),
                journal_mono=mono["journal_mono"],
                direct_mono=mono["direct_mono"],
                **{
                    k: safe[k]
                    for k in (
                        "sites",
                        "closed",
                        "raw_flags",
                        "identity_errors",
                        "external",
                        "trace_errors",
                        "patch_resolved",
                        "real_closed",
                        "real_errors",
                        "dead",
                        "negatives",
                        "checked",
                        "false_silences",
                        "inclusive_false_silence_count",
                        "convention_false_silence_count",
                    )
                },
            )


def time_table(tables):
    for m, a in product(c.MODES, c.ARMS):
        row = total(tables, "work", m, a)
        yield dict(
            mode=m, arm=a, **{k: f"{v:.9f}" if type(v) is float else v for k, v in row.items()}
        )


def concentration(rows, key):
    ordered = sorted(((row[key], row["uid"]) for row in rows), key=lambda t: (-t[0], t[1]))
    total = sum(n for n, _ in ordered)
    top = ordered[0][0]
    return {
        key + "_largest": top,
        key + "_leaders": "|".join(str(uid) for n, uid in ordered if n == top and top > 0),
        key + "_top1_pct": percent(top, total),
        key + "_top3_pct": percent(sum(n for n, _ in ordered[:3]), total),
    }


def turnover(tables):
    for m, (a, b), metric in product(c.MODES, c.COMPARISONS, c.METRICS):
        matched = [tables["pairs"][m, u, a, b, metric] for u in c.UIDS]
        all_rows = pooling(matched)
        more, less = all_rows["more"], all_rows["less"]
        gain, loss, common = (all_rows[k] for k in ("gain", "loss", "common"))
        diffs = [r["gain"] - r["loss"] for r in matched]
        yield dict(
            mode=m,
            arm=a,
            control=b,
            metric=metric,
            common=common,
            gain=gain,
            loss=loss,
            net=gain - loss,
            more=more,
            less=less,
            volume=more - less,
            extra_unwitnessed=more - gain,
            fewer_unwitnessed=less - loss,
            win=sum(d > 0 for d in diffs),
            tie=diffs.count(0),
            lose=sum(d < 0 for d in diffs),
            same_all_pairs=int(more == less == 0),
            same_observed=int(gain == loss == 0),
            retention_pct=percent(common, common + loss),
            hits_ratio_pct=percent(common + gain, common + loss),
            added_share_pct=percent(gain, more),
            **concentration(matched, "gain"),
            **concentration(matched, "loss"),
        )


def better(left, right, denominator):
    assert left["labels"] == right["labels"]
    n, d = left[denominator], right[denominator]
    if not n or not d:
        return ""
    return int(left["exported_hits"] * d > right["exported_hits"] * n)


def verdict(counts, safety, work):
    target = counts["L"]
    spent, control = work["L"]["offered_total"], work["Scan"]["offered_total"]
    # Budget exhaustion invalidates scoring upstream. No denominator is rounded.
    # Leave a gate blank when there is nothing to check. It cannot count as a pass.
    assert min(spent, control, safety["real_closed"], safety["checked"]) >= 0
    checks = dict(
        closure=int(safety["real_errors"] == 0) if safety["real_closed"] else "",
        silence=int(safety["false_silences"] == 0) if safety["checked"] else "",
        joint=int(target["joint_hits"] > counts["-V"]["joint_hits"]),
        work=int(5 * spent <= 4 * control) if control else "",
    )
    for arm in ("P0", "Allocate"):
        checks["recall_" + arm] = better(target, counts[arm], "labels")
        checks["witnessed_" + arm] = better(target, counts[arm], "exported")
    assert tuple(checks) == RULES
    return dict(
        **checks,
        passed=sum(v == 1 for v in checks.values()),
        total=len(checks),
        all_pass=int(all(checks.values())),
        savings_pct=percent(control - spent, control),
        joint_net=target["joint_hits"] - counts["-V"]["joint_hits"],
    )


def gates(tables):
    for mode in c.MODES:
        panel = {k: {a: total(tables, k, mode, a) for a in c.ARMS} for k in ("counts", "work")}
        target = total(tables, "safety", mode, "L", "Production")
        decision = verdict(panel["counts"], target, panel["work"])
        yield dict(mode=mode, **decision)


def outputs(tables):
    return dict(
        summary=list(rates(tables)),
        costs=list(time_table(tables)),
        turnover=list(turnover(tables)),
        gates=list(gates(tables)),
    )
