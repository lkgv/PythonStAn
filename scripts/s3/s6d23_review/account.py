"""Expose independent cost definitions, assignment quotas and safety denominators."""

from scripts.s3.s6d23_review import common as c, tally as t


def visits(b):
    rows = []
    for k in c.ARMS:
        w = b.agg("work", k)
        rows.append(
            (
                k,
                t.fraction(w["checks"], w["commits"]),
                t.fraction(w["property"], w["refusals"]),
                w["alias_checks"],
                w["init_checks"],
                w["legacy_nonproperty"],
                w["offers"],
                w["offered_total"],
                w["extended_total"],
            )
        )
    return t.table(
        "Arm|Seeds in / kept|Property tried / refused|Alias|Init|Other legacy|"
        "Auxiliary|Work|Extended",
        rows,
    )


def cpu(b):
    rows = []
    for k in c.ARMS:
        w = b.agg("work", k)
        times = [
            t.seconds(w[n])
            for n in (
                "solver",
                "raw_cpu",
                "process_cpu",
                "contracts",
                "property_cpu",
                "witness_cpu",
                "alias_cpu",
                "enumeration",
                "expanded_cpu",
            )
        ]
        rows.append((k, *times))
    return t.table(
        "Arm|Solver|Through export|Process|Contracts|Property|Witness|Alias|Enumeration|Open sweep",
        rows,
    )


def schedule(b):
    rows = []
    for k in ("P0", "-V", "Allocate", "L", "ProofScan", "OpenScan", "Scan", "StaticScan"):
        w = b.agg("work", k)
        rows.append(
            (
                k,
                w["quota_seeds"],
                w["quota_legacy"],
                w["quota_legacy_members"],
                w["primary_offers"],
                w["expanded"],
                w["eligible"],
                w["visited"],
                w["outside"],
                w["deadline"],
                w["exhausted"],
            )
        )
    return t.table(
        "Arm|Seed quota|Legacy queries|Legacy members|Main offers|Sweep|Eligible|"
        "Visited|Outside|Deadline|Exhausted",
        rows,
    )


def portfolio(b):
    rows = []
    for name in ("-V", "Allocate", "L", "ProofScan", "Scan", "StaticScan"):
        w = b.agg("work", name)
        rows.append(
            (
                name,
                w["primary"],
                w["directed"],
                w["enumerated"],
                w["visit_enumerated_refused"],
                t.fraction(w["property_unique_candidates"], w["property_unique_admitted"]),
                w["alias_checks"],
                w["alias_refused"],
                w["proof_checks"],
            )
        )
    return t.table(
        "Arm|Primary|Directed|Enumerated|Enum refused|Sites tried / admitted|"
        "Alias|Alias refused|Proof checks",
        rows,
    )


def scans(b):
    rows = []
    v = b.row("scans", uid="pooled")

    def add(name, left, right, key):
        rows.append((name, v[left], v[right], t.rate(v[key])))

    add("Property visits against ProofScan", "L_property", "proof_property", "property_saving_pct")
    add("Property plus alias against ProofScan", "L_proof", "proof_visits", "proof_saving_pct")
    add("Open offers against standalone menu", "L_menu", "sweep_menu", "menu_saving_pct")
    add(
        "Open offers against additive replay", "L_menu", "sweep_charged", "additive_menu_saving_pct"
    )
    add("Work against OpenScan", "L_total", "sweep_total", "additive_total_saving_pct")
    add("Work against coupled Scan", "L_total", "coupled_total", "coupled_saving_pct")
    add(
        "Extended work against coupled Scan",
        "L_extended",
        "coupled_extended",
        "extended_saving_pct",
    )
    return t.table("Accounting basis|L|Control|Saved", rows)


def set_checks(b):
    rows = []
    for arm, control in (
        ("L", "ProofScan"),
        ("L", "OpenScan"),
        ("L", "Scan"),
        ("L", "StaticScan"),
        ("Allocate", "StaticScan"),
        ("Scan", "StaticScan"),
    ):
        export = b.row("turnover", arm=arm, control=control, metric="exported")
        j = b.row("turnover", arm=arm, control=control, metric="joint")
        x = b.contrasts(control, left=arm)
        rows.append(
            (
                arm + " vs " + control,
                t.paired(x, "exported"),
                t.rate(export["retention_pct"]),
                t.rate(export["hits_ratio_pct"]),
                t.shift(x["witnessed_pp"]),
                t.paired(x, "joint"),
                t.fraction(j["more"], j["less"]),
                t.rate(x["solver_saved_pct"]),
            )
        )
    return t.table(
        "Arms|Hits + / -|Retained|Hit ratio|Share pp|Joint hits + / -|"
        "All Joint + / -|Solver CPU saved",
        rows,
    )


def workload(b):
    return [
        f"## {b.title} search and work",
        "### Enumeration comparisons",
        scans(b),
        "ProofScan changes the property and alias search. OpenScan preserves the entire "
        "primary result and adds an isolated sweep. Its additive comparison increases the "
        "denominator by construction. The standalone comparison uses the two menu widths. "
        "The gate uses cumulative work against coupled Scan.",
        set_checks(b),
        "Retained divides common observed hits by control hits. Hit ratio divides all hits "
        "in the first arm by control hits. The latter can hide turnover. All Joint counts "
        "include unwitnessed pairs. Equal set size alone cannot show identical membership.",
        "### Submitted and executed work",
        visits(b),
        "Work counts submitted seeds, all property visits and one unit per charged auxiliary "
        "route or grouped member. Extended work also counts delivered other legacy requests, "
        "alias attempts and initializer checks. Kept seeds count boundary admissions. "
        "Acceptance does not imply an additional exported pair.",
        portfolio(b),
        "Property counts include repeated checks. Distinct sites are deduplicated within "
        "a project and then summed. Proof checks add alias attempts to property visits.",
        schedule(b),
        "The first three columns after Arm are nominal reservations. L and Allocate share "
        "the family quotas. They can submit different sites and have different downstream costs. "
        "Outside counts eligible refinements beyond the roster. Deadline counts scheduled "
        "queries left unvisited. Solver exhaustion is reported separately.",
        "### CPU seconds",
        cpu(b),
        "Times are sums over nine solves. Through export includes solver CPU. Process "
        "includes instrumentation, including lineage capture for B, P0, -V, Allocate and L. "
        "Alias includes both registry class-alias and module-alias timers. The diagnostic "
        "timers can overlap. Each arm has one run per project. No speed confidence interval "
        "is implied. The full work table also records binder and operator subchecks.",
    ]


def safety(b, view="Production"):
    rows = []
    for arm in c.ARMS:
        r = b.agg("safety", arm, view)
        rows.append(
            (
                arm,
                r["sites"],
                r["covered"],
                r["raw_flags"],
                r["identity_errors"],
                r["external"],
                t.fraction(r["trace_errors"], r["trace_closed"]),
                r["patch_resolved"],
                t.fraction(r["real_errors"], r["real_closed"]),
                r["dead"],
            )
        )
    return t.table(
        "Arm|Sites|Covered|Raw flags|After identity|Ancestry resolved|"
        "Trace errors / closed|Patch resolved|Real errors / closed|Dead",
        rows,
    )


def silence(b, view="Production"):
    rows = []
    for arm in c.ARMS:
        x = b.agg("safety", arm, view)
        rows.append(
            (
                arm,
                x["negatives"],
                t.fraction(x["false_silences"], x["checked"]),
                x["omitted"],
                x["inclusive_retained"],
                t.fraction(x["inclusive_false_silence_count"], x["inclusive_checked"]),
                x["convention_retained"],
                t.fraction(x["convention_false_silence_count"], x["convention_checked"]),
            )
        )
    return t.table(
        "Arm|Retained|False / checked|Omitted|Inclusive kept|Inclusive false / checked|"
        "Convention kept|Convention false / checked",
        rows,
    )


def site_level(b):
    rows = []
    for name in c.ARMS:
        w = b.agg("mono", name, "Production")
        r = b.agg("counts", name)
        rows.append(
            (
                name,
                r["calls"],
                r["closed_sites"],
                w["journal_mono"],
                w["visible_mono"],
                w["direct_mono"],
                w["duplicate_sites"],
                w["changed_sites"],
                w["visible_closed_mixed"],
            )
        )
    return t.table(
        "Arm|Callsites|Closed|Journal Mono|Visible Mono|Direct Mono|Duplicates|"
        "Changed|Closed mixed",
        rows,
    )


def risks(b):
    return [
        f"## {b.title} production safety",
        safety(b),
        "Trace includes documented test replacements after identity checks and external "
        "ancestry resolution using Full B. The real denominator excludes only patch-only "
        "sites. A site with mixed evidence remains. Patch resolved counts removed flags. "
        "It need not equal the number of excluded sites.",
        silence(b),
        "Retained counts certified negatives. The false-silence denominator consists of "
        "checked observations. The last four columns show the inclusive and convention "
        "diagnostics with their own denominators. Dead exits are counted separately.",
        "### Singleton sites and redundant support",
        site_level(b),
        "Mono uses the visible all-calls projection. The journal preserves unfiltered support "
        "and the direct-target projection removes nested dispatch. A site with redundant "
        "speculative support may still be closed when every weak value already has independent "
        "Exact support and no unresolved alternative remains.",
    ]
