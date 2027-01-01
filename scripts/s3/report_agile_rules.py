"""Independent design transfers and predeclared nomination comparisons on All-9."""

from __future__ import annotations

import sys

from scripts.s3 import (
    agile_rule_results as results,
    agile_spending as spend,
    report_agile_routed as previous,
)
from scripts.v31.s3_tables import emit

z = results.z
d = results.d
p = d.p
U = results.U
OUT = results.a.PUB / "SCALE3_AGILE_RULE_RESULTS.md"
TARGET = "consensus"
CONTROL = "remove_votes"
block = previous.block
pct = previous.fmt
sgn = previous.signed
METRICS = ("hits", "aligned", "primary")


def rates(a, b):
    return (
        a["retained"] > 0
        and b["retained"] > 0
        and a["hits"] * b["retained"] >= b["hits"] * a["retained"]
    )


def decide(a, b):
    return a["hits"] > b["hits"] and a["aligned"] > b["aligned"] and rates(a, b)


def tests(index, policy, quarter, metric):
    def diff(k):
        high = index[k, quarter, "residual", TARGET]
        low = index[k, quarter, "residual", policy]
        return high[metric] - low[metric]

    deltas = [diff(f"p{u}") for u in U]
    assert sum(deltas) == diff("All9")
    tail, space = previous.pilot.flip(deltas)
    other = [sum(deltas) - d for d in deltas]
    return dict(
        quarter=quarter,
        control=policy,
        metric=metric,
        net=sum(deltas),
        wins=sum(v > 0 for v in deltas),
        ties=deltas.count(0),
        losses=sum(v < 0 for v in deltas),
        tail=tail,
        space=space,
        minimum=min(other),
        maximum=max(other),
        **{f"without_{u}": item for u, item in zip(U, other, strict=True)},
    )


def all_tests(index):
    return [
        tests(index, policy, q, m)
        for policy in z.NAMES
        if policy != TARGET
        for q in z.BUDGETS
        for m in METRICS
    ]


def line(one):
    return (
        one["policy"],
        one["picks"],
        one["menus"],
        one["repeated"],
        one["retained"],
        one["hits"],
        one["aligned"],
        one["primary"],
        pct(one["hits"], one["retained"]),
        one["hits_gained"],
        one["hits_lost"],
    )


def labels(index):
    def full(name, panel="All9", q=4, scope="residual"):
        return index[panel, q, scope, name]

    def cells(panel):
        a = full(TARGET, panel)
        b = full(CONTROL, panel)
        return (
            a["picks"],
            a["retained"],
            b["retained"],
            a["hits"],
            b["hits"],
            sgn(a["hits"] - b["hits"]),
            a["aligned"],
            b["aligned"],
            pct(a["hits"], a["retained"]),
            pct(b["hits"], b["retained"]),
        )

    def curve(name):
        scores = [full(name, q=q) for q in z.BUDGETS]
        a = scores[-1]
        return (
            name,
            *(x["hits"] for x in scores),
            a["aligned"],
            a["retained"],
            pct(a["hits"], a["retained"]),
            a["hits_gained"],
            a["hits_lost"],
        )

    def contrast(policy, metric):
        t = tests(index, policy, 4, metric)
        return (
            policy,
            metric,
            sgn(t["net"]),
            t["wins"],
            t["ties"],
            t["losses"],
            sgn(t["minimum"]),
            sgn(t["maximum"]),
            f"{t['tail']}/{t['space']}",
        )

    a = full(TARGET)
    b = full(CONTROL)
    v = tests(index, CONTROL, 4, "hits")
    alt = [k for k in z.NAMES if k != TARGET and full(k)["hits"] >= a["hits"]]
    header = "Policy|Picks|Sites|Repeated|Eligible pairs|Hits|Span|Offer|Share|Gained|Lost"
    output = [
        "# Which scheduling decisions benefit from model advice?",
        "**Pyxis 3.1 · Study D · L05 · Nine development projects**",
        f"**The prespecified nomination check {'passed' if decide(a, b) else 'did not pass'}.** "
        f"At {a['picks']:,} choices, adding local votes to the shared rule yielded "
        f"**{a['hits']} versus {b['hits']}** distinct additional observed pairs "
        f"({b['hits_gained']} gained, {b['hits_lost']} lost). "
        f"Expression matches changed from {b['aligned']} to {a['aligned']}. "
        f"The observed share of distinct eligible predictions changed from "
        f"{pct(b['hits'], b['retained'])} to {pct(a['hits'], a['retained'])}. "
        f"The net effect after leaving out one project ranged from {sgn(v['minimum'])} "
        f"to {sgn(v['maximum'])}.",
        "The [registered comparison](SCALE3_AGILE_RULE_PLAN.md) concerns a schedule of "
        "candidate checks. It cannot establish additional exported calls or new Joint proofs. "
        "Each project contributed only to the other eight projects' weights. Earlier tuning on "
        "these same projects limits generalization. All 48 blind projects stay sealed.",
        "## Primary and competing policies",
        block(header, [line(full(k)) for k in z.BUILTIN]),
        "Consensus combines structural information with two ranks and a producer-support bit. "
        "Remove_votes preserves the same structural weights and removes those three inputs. "
        "Consensus_static is a separately designed source-only alternative. Fixed orders the "
        "static candidates by established priority, preferring distinct pairs. Allocate uses "
        "the same priority without duplicate deferral. Semantic uses the individual decisions "
        "in their original menus. Shuffled follows candidate hashes. All policies inherit the "
        "same per-project quota from the semantic policy.",
        f"The source-only Fixed comparator found {full('fixed')['hits']} eligible matches. "
        f"Consensus_static found {full('consensus_static')['hits']}, "
        f"and the original Semantic selector found {full('semantic')['hits']}. "
        f"{len(alt)} of the other 30 policies matched or exceeded the consensus total. "
        "The complete curves appear below. Choosing the best of these after inspection "
        "would require a new comparison.",
        "Eligible pairs exclude C-L and the previously covered receiver and family union. "
        "Share divides hits by distinct eligible pairs. Traces are incomplete. "
        "Span requires support at independent expression coordinates. Offer uses the narrower "
        "registered evaluation coordinates. Repeated counts duplicate endpoint nominations "
        "before the exclusions. Gained and lost are consensus relative to each row.",
        "## Per-project changes",
        block(
            "Group|Picks|Pairs mixed|Pairs masked|Hits mixed|Hits masked|Net|"
            "Span mixed|Span masked|Share mixed|Share masked",
            [(n, *cells(n)) for n in ("All9", "Dev6", "Scale3")]
            + [(previous.PROJECT[u], *cells(f"p{u}")) for u in U],
        ),
        "Nine projects are the units of sensitivity. The entries below give all nine net "
        "changes when each named project is excluded from the scoring total. This is "
        "separate from excluding the project's own design ballots when computing its weights.",
        block(
            "Excluded|Hits|Span|Offer",
            [
                (
                    previous.PROJECT[u],
                    *(sgn(tests(index, CONTROL, 4, k)[f"without_{u}"]) for k in METRICS),
                )
                for u in U
            ],
        ),
        "## Sign and budget sensitivity",
        block(
            "Comparison|Metric|Net|Wins|Ties|Losses|Min excluded|Max excluded|Two-sided flips",
            [contrast(k, m) for k in z.BUILTIN if k != TARGET for m in ("hits", "aligned")],
        ),
        "Each tail counts sign assignments with at least the observed absolute aggregate "
        "difference. Tied projects do not increase the denominator. Shared training inputs "
        "and prior comparisons limit interpretation. No per-edge tests were used.",
        block(
            "Budget|Picks|Mixed|Masked|Net|Span net|Mixed share|Masked share|Check",
            [
                (
                    str(25 * q) + "%",
                    x["picks"],
                    x["hits"],
                    y["hits"],
                    sgn(x["hits"] - y["hits"]),
                    sgn(x["aligned"] - y["aligned"]),
                    pct(x["hits"], x["retained"]),
                    pct(y["hits"], y["retained"]),
                    "pass" if decide(x, y) else "miss",
                )
                for q in z.BUDGETS
                for x, y in [(full(TARGET, q=q), full(CONTROL, q=q))]
            ],
        ),
        "## All policies, without selecting a winner",
        block("Policy|25%|50%|75%|100%|Span|Pairs|Share|Gained|Lost", [curve(k) for k in z.NAMES]),
        "Budgets are rounded up per project. Curves count witnessed pairs, one credit "
        "per project, caller and target. The remaining columns use the full quota. "
        "Letter prefixes refer to the twelve [roadmap tracks](SCALE3_AGILE_RESEARCH_ROADMAP.md).",
        "## Alternative exclusions",
        "Before removing any earlier coverage, the same policies yield the following counts.",
        block(header, [line(full(k, scope="all")) for k in z.BUILTIN]),
        "Removing C-L alone gives the following counts.",
        block(header, [line(full(k, scope="increment")) for k in z.BUILTIN]),
    ]
    return output


def settlement(designs):
    review = spend.check(5)
    files = dict(review["ledgers"])
    for name in ("carry08", d.NAME):
        files[name] = p.sha((results.a.PUB / f"scale3_agile_{name}_cost.csv").read_bytes())
    rows = spend.audit(files)
    assert len(rows) == 4843 and designs == rows[-108:]
    assert review["attempts"] == 4549
    high = sum(int(x["peak"]) for x in rows)
    estimate = sum(int(x["estimate"]) for x in rows)
    full = high + d.m.INHERITED
    assert full < d.m.bank.LIMIT
    return rows, dict(peak=high, estimate=estimate, full=full, left=d.m.bank.LIMIT - full)


def accounting(receipts, stages):
    rows, cost = settlement(receipts)

    def summary(name, items):
        def val(k):
            return sum(int(x[k]) for x in items)

        return (
            name,
            len(items),
            sum(int(x["valid"]) for x in items),
            sum(x["finish"] == "length" for x in items),
            f"{val('input'):,}",
            f"{val('output'):,}",
            f"{val('reasoning'):,}",
            p.money(val("estimate")),
            p.money(val("peak")),
        )

    extension = rows[-3878:-108]
    assert len(extension) == 3770 and len(receipts) == 108
    return [
        "## Work and inference cost",
        block(
            "Jobs|Attempts|Valid|Length stops|Input tokens|Output tokens|Reasoning within output|"
            "Estimate USD|Upper USD",
            [summary("Individual", extension), summary("Designs", receipts)],
        ),
        "One structural request returns two bounded vectors. A missing or malformed "
        "answer contributes neither. There was no repair. All controls reuse the "
        "same nine nomination totals. Designing the structural rules incurred model cost, "
        "even when they receive no local advice. The fixed source rule uses no design ballots.",
        block(
            "Preparation|Process CPU s", [(k, f"{v / 1e9:.3f}") for k, v in sorted(stages.items())]
        ),
        f"Across {len(rows):,} Study D requests through this checkpoint the recorded estimate "
        f"was USD {p.money(cost['estimate'])} with an upper charge of USD {p.money(cost['peak'])}. "
        f"With the previous reserve and prior studies, the cumulative ceiling used was "
        f"**USD {p.money(cost['full'])} of 200**, leaving USD {p.money(cost['left'])}. "
        "Each request is counted once. These are conservative accounting bounds.",
        "## Reproduction",
        "[Precommitment](SCALE3_AGILE_RULE_PLAN.md) · [Individual nomination results]"
        "(SCALE3_AGILE_EXTENSION_RESULTS.md) · [Frozen schedules and integer vectors]"
        "(scale3_agile_designs_fixed.json) · [All 4,464 measurements]"
        "(scale3_agile_designs_totals.csv) · [Sensitivity]"
        "(scale3_agile_designs_sensitivity.csv) · [Design costs](scale3_agile_designs_cost.csv)",
        "The public route commitment can be reproduced from the published features, "
        "local vote codes and integer design vectors. Run both checks at the repository root.",
        "```sh\npython -m scripts.s3.agile_rule_results --check\n"
        "python -m scripts.s3.report_agile_rules --check\n```",
    ]


def main(write):
    index, receipts, session = results.build(False)
    rows = all_tests(index)
    emit("agile_designs_sensitivity", rows, write)
    text = "\n\n".join(labels(index) + accounting(receipts, session["stages"])) + "\n"
    if write:
        OUT.write_text(text)
    assert text == OUT.read_text()
    print(text.splitlines()[4])


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in (["--build"], ["--check"]):
        raise SystemExit("Use --build or --check")
    main(sys.argv[1] == "--build")
