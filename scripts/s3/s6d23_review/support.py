"""Trace Joint gains back to signed statement evidence and quantify exposure."""

from scripts.s3.s6d23_review import common as c, derive, exposure, tally as t

SCENARIOS = {
    "bound_module_alias": "Module-bound method",
    "driver_application": "Driver class application",
    "self_call": "Self call",
    "prior_allocation": "Any earlier allocation",
    "all_driver": "Any driver",
    "all_receipt": "Any receipt",
    "all_events": "Any Exact witness event",
}


def observed(b):
    rows = []
    for k in c.ARMS:
        w = b.agg("authority", k)
        rows.append(
            (
                k,
                w["all_records"],
                w["all_both_lines"],
                w["all_production"],
                w["all_observed"],
                w["instance_observed"],
                w["class_observed"],
                w["guided_observed"],
                w["driver_observed"],
            )
        )
    return t.table("Arm|Records|Matched|Production|Observed|Instance|Class|Requested|Driver", rows)


def additional(b):
    rows = []
    for uid, title in [*derive.NAMES.items(), ("pooled", "Total")]:
        v = b.contrasts("-V", uid)
        rows.append(
            (
                title,
                v["joint_gain"],
                v["joint_loss"],
                v["receipt_all"],
                v["receipt_instance"],
                v["receipt_class"],
                v["receipt_guided"],
                v["receipt_driver"],
                v["joint_gain"] - v["receipt_all"],
            )
        )
    return t.table(
        "Project|Joint gained|Lost|Receipted|Instance|Class|Requested|Driver|Other gains", rows
    )


def stress(b):
    assert tuple(SCENARIOS) == exposure.GROUPS
    rows = []
    for key, name in SCENARIOS.items():

        def scenario(unit, key=key):
            return b.row("stress", scenario=key, unit=unit)

        x, y = scenario("line"), scenario("pair")
        rows.append(
            (
                name,
                t.fraction(x["L_events"], x["control_events"]),
                t.fraction(x["L_observed"], x["control_observed"]),
                t.fraction(x["L_remaining"], x["control_remaining"]),
                t.signed(x["net"]),
                t.fraction(y["L_remaining"], y["control_remaining"]),
                t.signed(y["net"]),
            )
        )
    return t.table(
        "Removed evidence|Events L / -V|Observed affected|After line cut|"
        "Δ Joint|After pair cut|Δ Joint",
        rows,
    )


def prerequisites(b):
    rows = []
    for k in ("B", "P0", "-V", "Allocate", "L", "ProofScan", "Scan", "StaticScan", "CL"):
        r = b.mask("prior_allocation", k)
        rows.append(
            (
                k,
                r["events"],
                r["class_target"],
                r["prior_steps"],
                r["recorded_prior"],
                r["located_prior"],
                r["init_at_prior"],
                r["unique_init_at_prior"],
                r["observed"],
            )
        )
    return t.table(
        "Arm|Events|Class targets|Earlier steps|Recorded|Located|With init|"
        "Unique init|Observed pairs",
        rows,
    )


def screen(b):
    rows = []
    for k in c.ARMS:
        r = b.agg("lexical", k)
        rows.append(
            (
                k,
                r["files"],
                r["unparsed"],
                r["private_functions"],
                t.fraction(r["receipt_flagged"], r["receipt"]),
                t.fraction(r["exact_flagged"], r["exact"]),
                t.fraction(r["weak_flagged"], r["weak"]),
                r["receipt_formal"],
                r["receipt_missing"],
                r["receipt_ambiguous"],
            )
        )
    return t.table(
        "Arm|Files|Unparsed|Flagged functions|Receipts flagged / total|"
        "Other Exact|Weak|Formal|Missing|Ambiguous",
        rows,
    )


def panels(b):
    return [
        f"## {b.title} proof evidence",
        "A record is a statement-level proof with a signed identity and live dependencies. "
        "Matched records also have same-line native and client Exact support. Production "
        "and observed columns count distinct pairs per project after those checks. "
        "The final four columns show overlapping subsets of observed pairs.",
        observed(b),
        "### Evidence on added Joint hits over -V",
        "Requested means a contract query proposed the route. A deterministic policy can "
        "also issue a query. These columns provide attribution to proof records, without "
        "proving that only a model could discover a route. Other gains have no matching "
        "statement receipt on their observed Joint pair.",
        additional(b),
        "### Earlier allocations",
        "The audit distinguishes entering a target initializer from finishing an earlier one. "
        "Recorded counts earlier statements in the proof's creation history. Located counts "
        "matching native sites. An Exact initializer edge confirms an invocation only. "
        "It cannot prove that the constructor returned normally.",
        prerequisites(b),
        "### Sensitivity to stricter proof credit",
        "Each row starts from the registered sets. Paired columns give L / -V. "
        "The line cut removes all matching witness lines before projecting to pairs. "
        "The pair cut removes entire affected pairs even when a separate line supports them. "
        "Both cuts can discard genuine independent support. Neither reruns propagation.",
        stress(b),
        "### Private-name screen",
        "Counts cover the analyzed source build. The three event groups report flagged / "
        "total. The final columns are overlapping flags on statement receipts. A possible "
        "private binding, missing scope or ambiguous owner warrants inspection. "
        "A flag alone cannot identify a wrong edge.",
        screen(b),
    ]
