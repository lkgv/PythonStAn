"""Paired development contrasts from the recorded production counts.

Every row has either one project or a single pooled build. The arm on
the left minus the named control fixes the sign for every difference.
"""

from __future__ import annotations

from fractions import Fraction
from itertools import product

from scripts.s3.s6d23_review import aggregate as a, common as c, exposure

NAMES = {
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


def difference(x, y, denom):
    if not x[denom] or not y[denom]:
        return ""
    d = Fraction(x["exported_hits"], x[denom]) - Fraction(y["exported_hits"], y[denom])
    return f"{float(d * 100):.6f}"


def computed_totals(tables, mode, arm, uid=None, view="Production"):
    def section(key, *suffix):
        if uid is not None:
            return tables[key][mode, uid, arm, *suffix]
        return a.pooling(tables[key][mode, u, arm, *suffix] for u in c.UIDS)

    return (
        section("counts" if view == "Production" else "full_all"),
        section("work"),
        section("safety", view),
    )


def side(x, y):
    return dict(
        labels=x["labels"],
        hits=x["exported_hits"],
        reference_hits=y["exported_hits"],
        exports=x["exported"],
        reference_exports=y["exported"],
        net_hits=x["exported_hits"] - y["exported_hits"],
        net_exports=x["exported"] - y["exported"],
        recall_pp=difference(x, y, "labels"),
        witnessed_pp=difference(x, y, "exported"),
        extra_unwitnessed_net=x["exported"]
        - y["exported"]
        - x["exported_hits"]
        + y["exported_hits"],
        net_singleton=x["singleton"] - y["singleton"],
        net_exact_hits=x["exact_hits"] - y["exact_hits"],
        net_joint_hits=x["joint_hits"] - y["joint_hits"],
        net_native_exact_hits=x["raw_hits"] - y["raw_hits"],
    )


def trend(left, right):
    out = {}
    for key in (
        "offered_total",
        "extended_total",
        "proof_checks",
        "property",
        "primary_offers",
        "solver",
        "raw_cpu",
        "contracts",
        "witness_cpu",
        "process_cpu",
    ):
        out[key + "_saved_pct"] = (
            a.percent(right[key] - left[key], right[key])
            if type(left[key]) is int
            else (f"{100 * (1 - left[key] / right[key]):.6f}" if right[key] else "")
        )
    return out


def contrasts(tables):
    for mode, (arm, ref), uid in product(c.MODES, c.COMPARISONS, (*c.UIDS, None)):
        ids = (uid,) if uid else c.UIDS
        x, xw, xs = computed_totals(tables, mode, arm, uid)
        y, yw, ys = computed_totals(tables, mode, ref, uid)
        assert x["labels"] == y["labels"]
        extra = {}
        for metric in ("exported", "exact", "joint"):
            m = a.pooling(tables["pairs"][mode, u, arm, ref, metric] for u in ids)
            assert m["gain"] - m["loss"] == x[metric + "_hits"] - y[metric + "_hits"]
            for k in ("gain", "loss", "more", "less", "common"):
                extra[f"{metric}_{k}"] = m[k]
            extra[f"{metric}_retained_pct"] = a.percent(m["common"], y[metric + "_hits"])
            extra[f"{metric}_ratio_pct"] = a.percent(x[metric + "_hits"], y[metric + "_hits"])
            if metric == "joint":
                extra.update({k: v for k, v in m.items() if k.startswith("receipt_")})
        yield dict(
            mode=mode,
            uid=uid or "pooled",
            arm=arm,
            control=ref,
            **side(x, y),
            **extra,
            **trend(xw, yw),
            closed_change=xs["real_closed"] - ys["real_closed"],
            silence_change=xs["false_silences"] - ys["false_silences"],
            real_error_change=xs["real_errors"] - ys["real_errors"],
        )


def split_scans(tables):
    for mode, uid in product(c.MODES, (*c.UIDS, None)):

        def work(arm, mode=mode, uid=uid):
            return computed_totals(tables, mode, arm, uid)[1]

        lm, proof, sweep, coupled, static = map(
            work, ("L", "ProofScan", "OpenScan", "Scan", "StaticScan")
        )
        assert lm["primary_offers"] == sweep["primary_offers"] == proof["primary_offers"]
        assert lm["property"] == sweep["property"]
        assert sweep["expanded"] == coupled["primary_offers"] == static["primary_offers"]
        assert sweep["offers"] == lm["primary_offers"] + sweep["expanded"]

        # Compare property visits and the combined proof visit ledger separately.
        def saving(left, right):
            return a.percent(right - left, right)

        p = lm["property"]
        yield dict(
            mode=mode,
            uid=uid or "pooled",
            L_property=p,
            proof_property=proof["property"],
            property_saving_pct=saving(p, proof["property"]),
            L_proof=lm["proof_checks"],
            proof_visits=proof["proof_checks"],
            proof_saving_pct=saving(lm["proof_checks"], proof["proof_checks"]),
            proof_enumerated=proof["enumerated"],
            proof_refused=proof["visit_enumerated_refused"],
            proof_alias_candidates=proof["alias_checks"],
            proof_alias_refused=proof["alias_refused"],
            L_menu=lm["primary_offers"],
            sweep_menu=sweep["expanded"],
            menu_saving_pct=saving(lm["primary_offers"], sweep["expanded"]),
            sweep_charged=sweep["offers"],
            sweep_added=sweep["expanded_endpoints"],
            additive_menu_saving_pct=saving(lm["primary_offers"], sweep["offers"]),
            L_total=lm["offered_total"],
            sweep_total=sweep["offered_total"],
            additive_total_saving_pct=saving(lm["offered_total"], sweep["offered_total"]),
            coupled_total=coupled["offered_total"],
            coupled_saving_pct=saving(lm["offered_total"], coupled["offered_total"]),
            L_extended=lm["extended_total"],
            coupled_extended=coupled["extended_total"],
            extended_saving_pct=saving(lm["extended_total"], coupled["extended_total"]),
            enumeration_seconds=f"{proof['enumeration']:.9f}",
            sweep_seconds=f"{sweep['expanded_cpu']:.9f}",
        )


def allocation_sensitivity(stress):
    by, lookup = stress
    for m, g, f in product(c.MODES, exposure.GROUPS, exposure.FORMS):

        def cell(arm, m=m, g=g):
            return a.pooling(by[m, u, arm, g] for u in c.UIDS)

        guided, control = map(cell, ("L", "-V"))
        d = a.pooling(lookup[m, u, g, f] for u in c.UIDS)
        assert d["gain"] - d["loss"] == guided[f + "_hits"] - control[f + "_hits"]
        yield dict(
            mode=m,
            scenario=g,
            unit=f,
            L_events=guided["events"],
            control_events=control["events"],
            L_observed=guided["observed"],
            control_observed=control["observed"],
            L_remaining=guided[f + "_hits"],
            control_remaining=control[f + "_hits"],
            common=d["common"],
            gain=d["gain"],
            loss=d["loss"],
            net=d["gain"] - d["loss"],
        )


def outputs(tables, stress):
    assert set(NAMES) == set(c.UIDS)
    return dict(
        **a.outputs(tables),
        contrasts=list(contrasts(tables)),
        scans=list(split_scans(tables)),
        stress=list(allocation_sensitivity(stress)),
    )
