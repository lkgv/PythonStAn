"""Matched production outcomes and influence of the nine development projects."""

from __future__ import annotations

from scripts.s3.s6d23_review import common as c, derive, tally as t

LABELS = (
    ("closure", "Zero real closed-type errors"),
    ("silence", "Zero false silences"),
    ("joint", "Positive Joint gain over -V"),
    ("work", "At least 20% work saved against Scan"),
    ("recall_P0", "Higher recall than P0"),
    ("witnessed_P0", "Higher Witnessed Share than P0"),
    ("recall_Allocate", "Higher recall than Allocate"),
    ("witnessed_Allocate", "Higher Witnessed Share than Allocate"),
)


def measurements(build):
    r, g = build.summary(), build.row("gates")
    out = dict(
        closure=t.fraction(r["real_errors"], r["real_closed"]),
        silence=t.fraction(r["false_silences"], r["checked"]),
        joint=t.signed(g["joint_net"]),
        work=t.rate(g["savings_pct"]),
    )
    for control in ("P0", "Allocate"):
        x = build.contrasts(control)
        for kind, field in (("recall", "recall_pp"), ("witnessed", "witnessed_pp")):
            amt = t.shift(x[field], 3)
            out[kind + "_" + control] = amt + " pp" if amt != t.EMPTY else amt
    return {k: out[k] + " · " + t.test(g[k]) for k, _ in LABELS}


def gates(builds):
    x, y = map(measurements, builds)
    text = t.table(
        "Registered production criterion|Full|Library", [(name, x[k], y[k]) for k, name in LABELS]
    )
    scores = " and ".join(
        b.title + " " + t.fraction(b.row("gates")["passed"], b.row("gates")["total"])
        for b in builds
    )
    return (
        "## Decision criteria\n\n"
        f"{scores} criteria met. Each check uses integer counts or exact cross-products. "
        "Strict improvement excludes ties. Empty denominators have no verdict. "
        "These are development results. Opening the 48 blind projects requires separate approval."
        f"\n\n{text}"
    )


def outcomes(b, view="Production"):
    rows = []
    for name in c.ARMS:
        v = b.summary(name, view)
        rows.append(
            (
                name,
                v["exported_hits"],
                v["exported"],
                t.rate(v["recall_pct"]),
                t.rate(v["witnessed_pct"]),
                v["unwitnessed"],
                v["raw_hits"],
                v["exact_hits"],
                v["joint_hits"],
                v["singleton"],
            )
        )
    return t.table(
        "Arm|Hits|Exports|Recall|Share|Unwitnessed|Native Exact|Client Exact|Joint|Mono", rows
    )


def project(b):
    rows = []
    for u, title in derive.NAMES.items():
        r = b.project("counts", u)
        rows.append(
            (
                title,
                r["labels"],
                r["exported_hits"],
                r["exported"],
                t.percent(r["exported_hits"], r["labels"]),
                t.percent(r["exported_hits"], r["exported"]),
                r["exact_hits"],
                r["joint_hits"],
                r["singleton"],
                b.project("work", u)["offered_total"],
            )
        )
    return t.table("Project|Labels|Hits|Exports|Recall|Share|Exact|Joint|Mono|Work", rows)


def shifts(b):
    rows = []
    for control in c.ARMS:
        if control == "L":
            continue
        x = b.contrasts(control)
        rows.append(
            (
                control,
                t.paired(x, "exported"),
                t.signed(x["net_hits"]),
                t.signed(x["net_exports"]),
                t.shift(x["recall_pp"]),
                t.shift(x["witnessed_pp"]),
                t.paired(x, "exact"),
                t.paired(x, "joint"),
                t.signed(x["net_joint_hits"]),
                t.signed(x["net_singleton"]),
            )
        )
    return t.table(
        "Control|Hits + / -|Δ hits|Δ exports|Δ recall pp|Δ share pp|"
        "Exact + / -|Joint + / -|Δ Joint|Δ Mono",
        rows,
    )


def by_project(b, control):
    rows = []
    for uid, name in derive.NAMES.items():
        r = b.contrasts(control, uid)
        rows.append(
            (
                name,
                t.paired(r, "exported"),
                t.signed(r["net_hits"]),
                t.fraction(r["exported_more"], r["exported_less"]),
                t.shift(r["recall_pp"]),
                t.shift(r["witnessed_pp"]),
                t.paired(r, "joint"),
                t.signed(r["net_singleton"]),
                t.signed(r["closed_change"]),
            )
        )
    return t.table(
        "Project|Hits + / -|Δ hits|Exports + / -|Δ recall pp|Δ share pp|"
        "Joint + / -|Δ Mono|Δ real closed",
        rows,
    )


def sensitivity(b):
    rows = []
    tails = []
    for x in b.stats:
        if x["mode"] != b.mode:
            continue
        label = x["control"] + " · " + ("recall" if x["endpoint"] == "recall" else "share")
        rows.append(
            (
                label,
                t.shift(x["micro_pp"], 3),
                t.shift(x["macro_pp"], 3),
                t.shift(x["median_pp"], 3),
                t.win(x),
                t.shift(x["loo_micro_min_pp"], 3),
                t.shift(x["loo_micro_max_pp"], 3),
                x["loo_micro_wins"],
            )
        )
        tails.append(
            (
                label,
                t.shift(x["within_pp"], 3),
                t.shift(x["mix_pp"], 3),
                t.tail(x["tail_count"], x["draws"]),
                t.tail(x["holm_count"], x["draws"]),
            )
        )
    return [
        t.table(
            "Control · rate|Pooled|Mean|Median|W / T / L|Omit one min|Omit one max|Omissions > 0",
            rows,
        ),
        t.table("Control · rate|Within pp|Mix pp|Swap tail|Holm adjusted", tails),
    ]


def section(b):
    n = b.summary()["labels"]
    first, second = sensitivity(b)
    return [
        f"## {b.title} production results",
        f"Each arm has {t.number(n)} observed production pairs. "
        "The Exact and Joint columns count observed hits. Mono counts visible singleton sites.",
        outcomes(b),
        "### L by project",
        project(b),
        "### L compared with each control",
        "All signed differences are L minus the control. A + / - column gives the counts gained "
        "and lost before subtraction. Export differences include pairs outside the traces.",
        shifts(b),
        *(
            part
            for ctrl in ("-V", "P0", "Allocate")
            for part in (f"### L compared with {ctrl} by project", by_project(b, ctrl))
        ),
        "### Project influence",
        "Rate differences are in percentage points. The mean weights each project equally. "
        "W / T / L gives project wins, ties and losses on defined rates. Each omission recomputes "
        "the pooled difference on the other eight projects.",
        first,
        "The midpoint decomposition separates changes in rates within a project from changes "
        "in each project's weight. Recall uses the same labels, so its mix term is zero. "
        "Share uses each arm's export count as the denominator.",
        second,
        "The swap tail counts the masks whose absolute pooled difference is at least as large "
        "as observed, including ties. All 512 whole-project row swaps include both numerators "
        "and denominators. Holm adjustment spans 12 contrasts across both builds. "
        "These reused projects had no random assignment. Treat these as sensitivity checks.",
    ]
