"""Measure stage-by-stage attrition and overlap at the exact same proposal keys."""

from __future__ import annotations

import sys
from collections import Counter

from scripts.v31.check_public import load as csv
from scripts.v31.native import NAMES
from scripts.v31.native_report import PUB, pooled
from scripts.v31.order_report import verify_file
from scripts.v31.proposal_flow import GLOBAL, MATCHED, data, tickets, variant

STATUSES = ("absent", "other_line", "open", "exact")


def decision(t, src, attempt, flags):
    target = t[src]
    matched = target in t["verified_menu"]
    assert int(matched) == t[src + "_hit"]
    supported = target in t["supported"]
    observed_span = t["exact_span"] is not None and target in t["exact_span"]
    assert not supported or matched
    chosen = target is not None
    assert len(flags) == 3 and set(flags) <= set(STATUSES)
    if not chosen:
        assert flags == ["absent"] * 3 and attempt is None
    present = bool(attempt)
    tags = attempt["raw"] if present else []
    shield = chosen and t["protected"]
    return dict(
        chosen=chosen,
        matched=matched,
        line=supported,
        span=observed_span,
        shield=shield,
        missing_anchor=chosen and not shield and not present,
        admitted=present,
        installed=present and attempt["action"] == "coarse",
        raw=bool(tags),
        raw_hint="HeuristicSeed" in tags,
        raw_hint_only=tags == ["HeuristicSeed"],
        raw_exact="Exact" in tags,
        pair=flags[0] != "absent",
        export=flags[0] in ("exact", "open"),
        exact=flags[0] == "exact",
        baseline=flags[1] in ("exact", "open"),
        rival=flags[2] in ("exact", "open"),
    )


def attrition(t):
    line = t["line"]
    return dict(
        shield_line=line and t["shield"],
        no_anchor_line=line and t["missing_anchor"],
        admitted_line=line and t["admitted"],
        rejected_line=all((line, t["admitted"], not t["raw"])),
        filtered_line=all((line, t["raw"], not t["export"])),
        raw_line=line and t["raw"],
    )


def line_metrics(t):
    new = t["export"] and not t["baseline"]
    past = t["raw"] and t["export"]
    on_path = t["line"] and past
    return dict(
        **attrition(t),
        credited=t["line"] and t["export"],
        through_line=on_path,
        through_span=t["span"] and past,
        through_exact=on_path and t["exact"],
        through_new=on_path and new,
        through_other_missing=on_path and not t["rival"],
        through_new_both=all((on_path, new, not t["rival"])),
        added_without_line_witness=all((t["raw"], new, not t["line"])),
    )


def distinct_pairs(rows):
    def count(*flags):
        return len({(r["scope"], r["target"]) for r in rows if all(r[k] for k in flags)})

    return dict(
        raw_witnessed_pairs=count("raw", "matched"),
        source_suggestions=count("admitted"),
        source_witnessed=count("admitted", "matched"),
        source_witnessed_exported=count("admitted", "matched", "pair"),
    )


def tally(group, arm, receipt, aligned):
    src = variant(arm)
    stats = Counter()
    items = []
    for key, t in group.items():
        flags = receipt["projection"].get(key, ["absent"] * 3)
        x = decision(t, src, aligned.get(key), flags)
        items.append(dict(scope=t["scope"], target=t[src], **x))
        stats.update({k: int(v) for k, v in dict(tickets=1, **x, **line_metrics(x)).items()})
    assert stats["line"] == stats["shield_line"] + stats["no_anchor_line"] + stats["admitted_line"]
    assert (
        stats["admitted_line"]
        == stats["rejected_line"] + stats["filtered_line"] + stats["through_line"]
    )
    assert stats["through_line"] <= stats["credited"] <= stats["line"]
    return dict(**stats, **distinct_pairs(items))


def crosscheck(rows, label):
    expected = {
        (r["project"], r["left"]): r for r in csv("line_contrasts.csv") if r["cohort"] == "all"
    }
    other = {}
    if label == MATCHED:
        other = {
            (r["project"], r["arm"]): r
            for r in csv("matched_dev6.csv")
            if r["view"] == "Production"
        }
    for row in rows:
        k = "left" if variant(row["arm"]) == "model" else "right"
        e = expected[row["project"], "model"]
        assert row["line"] == int(e[k + "_lines"]) and row["chosen"] == int(e[k + "_picks"])
        if other:
            base = other[row["project"], row["arm"]]
            assert all(
                row[f] == int(base[f])
                for f in ("source_suggestions", "source_witnessed", "source_witnessed_exported")
            )


def report(label, record=False):
    table = tickets()
    rows = []
    for uid, arm, receipt, mapping in data(label, table, record):
        rows.append(dict(project=NAMES[uid], arm=arm, **tally(table[uid], arm, receipt, mapping)))
    result = pooled(rows, ("arm",), lambda _: {})
    crosscheck(result, label)
    verify_file(PUB / (label + "_flow.csv"), result, record)
    for x in result:
        if x["project"] == "Dev-6":
            print(
                label,
                x["arm"],
                x["line"],
                "line matches",
                x["admitted_line"],
                "admitted",
                x["raw_line"],
                "raw",
                x["through_line"],
                "through",
                x["through_new"],
                "new vs baseline",
            )


def run():
    if not __debug__ or len(sys.argv) not in (2, 3) or sys.argv[1] not in (GLOBAL, MATCHED):
        raise SystemExit("Use method or matched, optional record")
    if sys.argv[2:] not in ([], ["record"]):
        raise SystemExit("Expected record or no mode")
    report(sys.argv[1], len(sys.argv) == 3)


if __name__ == "__main__":
    run()
