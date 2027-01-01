"""Replay observed-pair, allocation and within-site contrasts using public records."""

from __future__ import annotations

import math
import sys
from collections import Counter
from statistics import median

from scripts.s3 import agile_routed_results as data, report_agile_frontier as pilot
from scripts.v31.s3_tables import read

PUB = data.PUB
NAMES = dict(pilot.NAMES, native="Native matched", native_first="Native first")
PROJECT = {
    6: "Supervisor",
    39: "Lektor",
    40: "Celery",
    15: "PyJWT",
    17: "DiskCache",
    23: "Arrow",
    28: "WTForms",
    41: "Furl",
    46: "Mezzanine",
}
fmt = pilot.pct
block = pilot.block


def signed(x):
    return f"{x:+,d}"


def distribution(values):
    assert values
    return median(values), sorted(values)[math.ceil(0.95 * len(values)) - 1], max(values)


def indexes(rows):
    d = {(r["scope"], r["panel"], r["policy"]): r for r in rows}
    assert len(d) == len(rows)
    return lambda k, arm, scope="increment": d[scope, k, arm]


def primary(panel):
    return "residual" if panel == "inner" else "increment"


def review(rows, policy, scope):
    deltas = [rows("p" + str(k), policy, scope)["net"] for k in PROJECT]
    a, b = pilot.flip(deltas)
    exclude = [sum(deltas) - v for v in deltas]
    assert sum(deltas) == rows("All9", policy, scope)["net"]
    return (
        NAMES[policy],
        sum(v > 0 for v in deltas),
        deltas.count(0),
        sum(v < 0 for v in deltas),
        f"{signed(min(exclude))} to {signed(max(exclude))}",
        f"{a}/{b} ({a / b:.4f})",
    )


def overview(rows, arms, scope):
    for k in arms:
        r = rows("All9", k, scope)
        yield (
            NAMES[k],
            r["used"],
            r["picks"],
            r["pairs"],
            r["observed"],
            r["aligned"],
            fmt(r["observed"], r["pairs"]),
            r["model_only"],
            r["control_only"],
            signed(r["net"]),
        )


def subgroup(rows, scope, key, label):
    m = rows(key, "model", scope)
    a = rows(key, "allocate", scope)
    s = rows(key, "static", scope)
    all0 = rows(key, "all", scope)
    return (
        label,
        m["menus"],
        m["picks"],
        m["pairs"],
        m["observed"],
        m["aligned"],
        a["picks"],
        a["observed"],
        signed(a["net"]),
        s["observed"],
        all0["observed"],
    )


def description(panel):
    if panel == "inner":
        return [
            "# Study D · Dispatch in nested functions and generators",
            "The [nested protocol](SCALE3_AGILE_INNER_PLAN.md) tested "
            "whether DeepSeek could identify useful checks inside local "
            "functions and generator expressions. The caller retains "
            "its full lexical identity. The main table below emphasizes "
            "the additional opportunities beyond earlier receiver and "
            "family search. The other populations follow, including "
            "the unfiltered comparison.",
            "There were 333 raw groups and 844 options. One group failed "
            "lexical alignment. Before any inference, we removed 29 "
            "duplicate masked presentations from all arms in a fixed "
            "hash permutation. This left 303 distinct prompts and 793 "
            "candidates. Five projects supplied these prompts. All nine "
            "remain in the tables.",
        ]
    return [
        "# Study D · Replication on remaining receiver operations",
        "The [continuation protocol](SCALE3_AGILE_EXTENSION_PLAN.md) "
        "excluded all 360 groups from the pilot. A single allocation "
        "per project covers the entire remaining sample. The transport "
        "batches do not define separate comparisons. These nine "
        "projects were already available during development. This "
        "tests new operations on familiar code.",
        "The main comparison excludes pairs already exported by "
        "Study C. Combined figures with the earlier pilot are shown "
        "separately because distinct receiver groups can share a "
        "caller and destination.",
    ]


def technical(panel):
    if panel == "inner":
        h = read(data.routing.inner.SPEC)
        parts = []
        for mode in ("none", "replay"):
            total = Counter()
            for r in h["sources"]:
                total.update(r["enumeration"][mode])
            parts.append(
                (
                    mode,
                    total["units"],
                    total["demands"],
                    total["class_attempts"],
                    total["refused"],
                    total["binders"],
                    total["binding_refused"],
                    total["menus"],
                    total["options"],
                    f"{total['enumeration_ns'] / 1e9:.4f}",
                )
            )
        return [
            "## Enumeration",
            block(
                "Prior receiver directions|Units|Demands|Classes checked|Rejected|Bindings|Binding "
                "failures|Raw menus|Options|CPU seconds",
                parts,
            ),
            "These isolated enumeration times exclude the input solver, "
            "source rendering, provider inference and subsequent publication. "
            "The control runs differ in their incoming receiver directions. "
            "The revealed options were identical. A refusal may also "
            "appear among binding failures.",
        ]
    return [
        "## Relationship to the first pilot",
        block(
            "Policy|Pilot pairs|New pairs|Shared pairs|Union|Pilot hits|New "
            "hits|Shared hits|Union hits|Aligned union",
            [
                (NAMES[r["policy"]], *(v for k, v in r.items() if k != "policy"))
                for r in data.union(read(data.record(panel))["decisions"].values())
            ],
        ),
        "Unions deduplicate within each arm and project. The two "
        "waves have independent allocation totals. Neither model "
        "rankings nor static allocation have been recomputed across "
        "the pilot boundary. The [batch register](scale3_agile_extension.json) "
        "and [union table](scale3_agile_extension_combined.csv) "
        "describe the comparison. The static eligibility work was "
        "shared with the first pilot.",
    ]


def report(panel, totals, costs, decisions):
    which = primary(panel)
    rows = indexes(totals)
    controls = ("allocate", "static", "original", "hash", "scatter") + (
        ("native",) if panel == "inner" else ()
    )
    arms = (
        ("model", *controls, "first")
        + (("native_first",) if panel == "inner" else ())
        + ("producer", "all")
    )
    assert set(arms) == set(data.routing.arms(panel))
    g = rows("All9", "model", which)
    a = rows("All9", "allocate", which)
    s = rows("All9", "static", which)
    units = list(PROJECT)
    largest = max(units, key=lambda u: rows(f"p{u}", "model", which)["menus"])
    unpaired = rows("p" + str(largest), "allocate", which)
    assert g["picks"] == a["picks"] == s["picks"]
    scope_labels = {
        "increment": "Outside C-L",
        "total": "All eligible pairs including C-L",
        "residual": "Outside C-L, initial receiver replay and exhaustive family replay",
    }
    secondary = ["total", "increment", "residual"]
    secondary.remove(which)
    eligible = rows("All9", "all", which)
    out = description(panel)
    out.extend(
        [
            f"## {scope_labels[which]}",
            f"**DeepSeek nominated {g['observed']:,} observed pairs. "
            f"Allocate nominated {a['observed']:,} at the same {g['picks']:,} "
            f"checks. Static nominated {s['observed']:,} at the same "
            "sites and widths.** "
            f"Across all choices, {eligible['observed']:,} observed pairs "
            f"were available. Relative to Allocate, the model found {a['model_only']:,} "
            f"unique witnessed pairs and missed {a['control_only']:,}, "
            f"a net difference of {signed(a['net'])}.",
            "These are distinct caller and callee nominations on development "
            "projects. Expression alignment requires the recorded call "
            "at the same masked source coordinates. These observations "
            "establish neither solver admission nor a gain in Joint. "
            "The 48 blind projects remain sealed.",
            block(
                "Policy|Sites used|Checks|Pairs|Hits|Aligned|Witnessed share|Model "
                "only|Control only|Net",
                overview(rows, arms, which),
            ),
            "Net is the model hit count minus the named control. Counts "
            "of sites and checks precede pair filtering. Witnessed share "
            "divides hits by unique nominated pairs after filtering. "
            "Unseen calls can be valid. An aligned pair has at least "
            "one nomination at a recorded expression.",
            "Allocate ranks options within a project by static source "
            "evidence, permitting up to two at each site. Scatter distributes "
            "the same project total by hash. Static, Original and Hash "
            "retain the model's chosen sites and widths. First takes "
            "one static choice at every site. Producer retains the model's "
            "producer claims. All inspects every alternative. A producer "
            "claim is untrusted. Equal nominations can entail different "
            "solver work.",
        ]
    )
    if panel == "inner":
        out.append(
            "Native first takes the enumerator's preferred receiver "
            "including constructor evidence. Native matched tries that "
            "receiver first at the model's sites, filling any remaining "
            "width by source rank. Neither native preference nor the "
            "model's choices enter the source-only ranker."
        )
    labels = [(f"p{u}", PROJECT[u]) for u in units] + [
        ("Dev6", "Dev-6"),
        ("Scale3", "Scale-3"),
        ("All9", "All nine"),
    ]
    head = (
        "Group|Sites|Checks|Pairs|Hits|Aligned|Allocate checks|"
        "Allocate hits|Net|Static hits|All hits"
    )
    out.extend(
        [
            "## Distribution by project",
            block(head, [subgroup(rows, which, k, n) for k, n in labels]),
            f"The largest contribution to request volume came from {PROJECT[largest]} "
            f"with {unpaired['menus']:,} operations. Removing that project "
            f"leaves {signed(a['net'] - unpaired['net'])} observed pairs "
            "versus Allocate.",
            block(
                "Control|Wins|Ties|Losses|Net excluding any one project|Two-sided sign flips",
                [review(rows, k, which) for k in controls],
            ),
            "Each project contributes one paired difference. The descriptive "
            "sign-flip calculation enumerates both signs of each nonzero "
            "difference. Zero-opportunity projects count as ties. Concentration, "
            "prior development and related controls limit statistical "
            "interpretation.",
            "## Operation and menu breakdown",
            block(
                head,
                [
                    subgroup(rows, which, k, k)
                    for k in ("method", "attribute", "subscript", "one", "multi")
                ],
            ),
            "One and multi denote the number of options at a site. A "
            "pair may be offered in multiple strata. Static reallocation "
            "matches project totals, so the checks by stratum can differ.",
            "## Sensitivity to prior coverage",
        ]
    )
    for other in secondary:
        out.extend(
            [
                f"### {scope_labels[other]}",
                block(
                    "Policy|Sites used|Checks|Pairs|Hits|Aligned|Witnessed share|Model "
                    "only|Control only|Net",
                    overview(rows, arms, other),
                ),
            ]
        )
    out.extend(technical(panel))
    valid = sum(int(r["valid"]) for r in costs)
    missed = len(costs) - valid
    abstain = sum(r["answers"] == [] for r in decisions)
    spent = sum(int(r["peak"]) for r in costs)
    slots = max(int(r["attempt"]) for r in costs)
    receipts = sorted(costs, key=lambda r: int(r["attempt"]))
    assert int(receipts[-1]["attempt"]) == slots
    _, _, series = data.routing.source(panel)
    out.extend(
        [
            "## Inference accounting",
            f"Of {len(costs):,} attempts, {valid:,} decoded successfully, "
            f"{abstain:,} were valid abstentions and {missed:,} supplied "
            "no valid answer. "
            f"{sum(r['finish'] == 'length' for r in receipts):,} reached "
            "the generation limit. Invalid or truncated replies supplied "
            "zero choices. There were no retries.",
            block(
                "Metric|Total|Median|95th percentile|Max",
                [
                    (key, f"{sum(items):,}", *(f"{n:,}" for n in distribution(items)))
                    for key in ("input", "hit", "output", "reasoning", "latency")
                    for items in [[round(float(r[key] or 0)) for r in costs]]
                ],
            ),
            "Hit in this accounting table denotes input cache hits. "
            "Token counts are provider reported. Latency is in milliseconds. "
            "Summed request times overlap during concurrent dispatch.",
            f"Conservative charge for these attempts was ${data.p.money(spent)}. "
            f"The recorded estimate was ${data.p.money(sum(int(r['estimate']) for r in costs))}. "
            "These are components of the same cumulative budget. Count "
            "each attempt once.",
            "## Reproduction",
            f"[Decisions and outcomes](scale3_agile_{panel}_record.json) "
            f"· [All strata](scale3_agile_{panel}_totals.csv) "
            "· [Scorer](../../../scripts/s3/agile_routed_results.py) "
            "· [Public checks](../../../scripts/s3/report_agile_routed.py)",
            " · ".join(f"[{n} costs](scale3_agile_{n}_cost.csv)" for n in series),
            f"Run `python -m scripts.s3.report_agile_routed {panel}` "
            "to check commitments, decoded choices, budgets and aggregates "
            "in this report. Private sources, model responses and traces "
            "are required to repeat the original evidence join. No provider "
            "key is required for public checks.",
        ]
    )
    return "\n\n".join(out) + "\n"


def run(panel, save=False):
    assert panel in ("inner", "extension")
    records, costs, decisions = data.tables(panel, False)
    content = report(panel, records, costs, decisions)
    path = PUB / f"SCALE3_AGILE_{panel.upper()}_RESULTS.md"
    if save:
        path.write_text(content)
    assert path.read_text() == content
    print(content.split("**")[1], flush=True)
    return content


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (2, 3) or sys.argv[2:] not in ([], ["--build"]):
        raise SystemExit("Use PANEL [--build]")
    run(sys.argv[1], len(sys.argv) == 3)
