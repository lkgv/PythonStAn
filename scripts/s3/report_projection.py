"""Quantify the first repair's coverage cost and each prior exclusion."""
from __future__ import annotations

from collections import Counter
import json
from statistics import median
import sys

from scripts.s3.report_primary import SCOPES, count, display, index, load, NAMES, subset, table
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import PANEL, UIDS, read

REPORT = PUB / "SCALE3_PROJECTION_REPORT.md"
SHARED = ("B", "P0", "L")
GROUPS = {"Dev9": UIDS, "Scale3": PANEL, "Dev6": tuple(u for u in UIDS if u not in PANEL)}


def rate(a, b):
    return f"{100 * int(a) / int(b):.2f}%" if int(b) else "—"


def add(items, field):
    return sum(int(row[field]) for row in items)


def groups(widths, source, panel, arm, mode, view):
    rows = list(subset(widths, source=source, arm=arm, view=view, mode=mode))
    ids = set(GROUPS[panel])
    result = [r for r in rows if int(r["uid"]) in ids]
    assert len(result) == len(ids) and {int(r["uid"]) for r in result} == ids
    return result


def sum_width(rows):
    assert rows
    totals = {k: add(rows, k) for k in rows[0] if k not in
              ("source", "study", "uid", "mode", "arm", "view")}
    w = Counter(totals)
    assert w["before_closed"] == w["closed_to_closed"] + w["closed_to_absent"] + w["closed_to_open"]
    assert w["after_closed"] == w["closed_to_closed"] + w["absent_to_closed"] + w["open_to_closed"]
    assert sum(w["reopened_" + k] for k in ("wider", "identical", "lost_members")) == w["closed_to_open"]
    assert w["closed_to_open"] == w["reopened_missing"] + w["reopened_observed_subset"]
    assert w["closed_to_closed"] == sum(w["kept_" + s] for s in ("equal", "widened", "narrowed", "replaced"))
    for label, field in (("retained", "closed"), ("reopened", "open"), ("removed", "absent")):
        assert w["closed_to_" + field] == sum(w[label + "_" + k] for k in ("clean", "external", "errors"))
    assert w["before_closed"] == w["prior_clean"] + w["prior_errors"] + w["prior_external"]
    return totals


def anchors(widths, before, after):
    a, b = [index(rows, "panel", "mode", "view", "arm") for rows in (before, after)]
    for (panel, mode, view, arm), y in b.items():
        x = a[panel, mode, view, arm]
        w = sum_width(groups(widths, "s2r", panel, arm, mode, view))
        assert w["before_closed"] == int(x["closed"]) and w["after_closed"] == int(y["closed"])
        assert w["prior_errors"] == int(x["residual"]) and w["prior_external"] == int(x["external"])
        yield panel, mode, view, arm, w, x, y


def scenario(mode, view):
    return "Library" if mode == "library" else ("All files" if view == "All" else "Production")


def totals(records):
    rows = []
    for panel, m, v, arm, w, x, y in records:
        if panel != "Dev9":
            continue
        assert x["sites"] == y["sites"]
        line = [scenario(m, v), arm, count(y, "sites"), display(x, y, "closed"),
                rate(w["closed_to_closed"], x["closed"]), display(x, y, "residual"),
                display(x, y, "external"), display(x, y, "open_misses"),
                count(y, "dead"), count(y, "false_silences")]
        rows.append(line)
    assert len(rows) == 9
    return table(("Scope", "Arm", "Observed", "Closed", "Kept", "Exclusions",
                  "External", "Open misses", "Dead", "Silent"), rows)


def cohort(records):
    rows = []
    for panel, m, v, arm, w, x, y in records:
        if panel == "Dev9" or v == "All":
            continue
        rows.append((panel, scenario(m, v), arm, display(x, y, "closed"), display(x, y, "residual"),
                     display(x, y, "exported_hits"), display(x, y, "joint_hits"), display(x, y, "linked_hits"),
                     display(x, y, "singleton")))
    return table(("Panel", "Scope", "Arm", "Closed", "Exclusions", "Hits", "Joint", "Linked", "Mono"), rows)


def project_lines(widths, old, new):
    rows = []
    left, right = (index(data, "uid", mode="full", arm="L", k=200, view="Production") for data in (old, new))
    details = index(widths, "uid", source="s2r", mode="full", arm="L", view="Production")
    for uid in map(str, UIDS):
        x, y, row = left[uid,], right[uid,], details[uid,]
        w = sum_width([row])
        assert w["before_closed"] == int(x["closed"]) and w["after_closed"] == int(y["closed"])
        rows.append((NAMES[uid], count(y, "sites"), display(x, y, "closed"), display(x, y, "residual"),
                     w["reopened_errors"], w["reopened_clean"], w["kept_widened"], w["closed_to_absent"],
                     w["open_to_closed"] + w["absent_to_closed"], display(x, y, "open_misses")))
    return table(("Project", "Observed", "Closed", "Exclusions", "Reopened errors",
                  "Reopened clean", "Widened", "Removed", "Newly closed", "Open misses"), rows)


def retention(records):
    retained, opened = [], []
    for panel, m, v, arm, w, _, _ in records:
        if panel != "Dev9":
            continue
        prefix = (scenario(m, v), arm)
        retained.append((*prefix, w["closed_to_closed"], w["kept_equal"], w["kept_widened"],
                         w["kept_narrowed"], w["kept_replaced"], w["before_kept_members"],
                         w["after_kept_members"], w["before_single"], w["after_single"]))
        opened.append((*prefix, w["closed_to_open"], w["reopened_errors"], w["reopened_external"],
                       w["reopened_clean"], w["reopened_identical"], w["reopened_wider"],
                       w["reopened_lost_members"], w["reopened_observed_subset"], w["reopened_missing"]))
    return (table(("Scope", "Arm", "Kept", "Equal", "Wider", "Narrower", "Other", "Members S2R",
                   "Members A", "Single S2R", "Single A"), retained),
            table(("Scope", "Arm", "Reopened", "Error", "External", "Clean", "Equal", "Wider", "Lost any",
                   "Cover seen", "Miss seen"), opened))


def clean_name(label):
    assert "\n" not in label
    return label.replace("|", "&#124;").replace(chr(96), "'")


def code(label):
    return chr(96) + clean_name(label) + chr(96)


def incident(row):
    if row is None:
        return "—"
    w = row["width_before"] + "→" + row["width_after"]
    result = row["status"]
    if result in ("added", "persistent"):
        result += " error"
    return result + " " + w


def ledger(cases):
    # Partition by file using the full build. Keep library outcomes independent.
    rows = list(subset(cases, arm="L", source="s2r"))
    full = index(rows, "uid", "coordinate", mode="full", view="All")
    prod = index(rows, "uid", "coordinate", mode="full", view="Production")
    library = index(rows, "uid", "coordinate", mode="library")
    assert prod.keys() <= full.keys()
    for k, r in prod.items():
        assert {**r, "view": "All"} == full[k]
    out = []
    for key in sorted(full.keys() | library.keys()):
        a, b = full.get(key), library.get(key)
        info = a or b
        module, scope, slot = json.loads(key[1])
        section = "Test" if a and key not in prod else "Prod"
        missing = json.loads(info["missed_before"] or "[]") or json.loads(info["missed_after"])
        desc = ", ".join(missing)
        out.append((section, code(module + "." + scope), code(slot), code(desc), incident(a), incident(b)))
    return table(("File", "Scope", "Slot", "Missed type", "Full", "Library"), out)


def repeatability(deltas, clocks):
    compare = list(subset(deltas, source="s2r", view="Production"))
    checks = ("roles_plan", "queries_plan", "selection_plan", "visits", "interpreted",
              "attempts", "admissions", "raw", "edges", "types")
    assert len(compare) == len(clocks) == 66
    assert {r["right"] for r in compare} == {c["receipt"] for c in clocks}
    out = []
    for arm in (*SHARED, "NoV", "-V"):
        sample = list(subset(compare, arm=arm))
        assert len(sample) == (18 if arm in SHARED else 6)
        out.append((arm, len(sample), *(len(sample) - add(sample, "same_" + k) for k in checks)))
    return table(("Arm", "Runs", "Roles", "Queries", "Seeds", "Visits", "Interpreted", "Attempts",
                  "Accepts", "Raw", "Export", "Types"), out)


def resources(tag, count_expected):
    rows = load(tag + "_clocks")
    assert len(rows) == count_expected and all(r["os_user_s"] for r in rows)
    hours = lambda key: sum(float(r[key]) for r in rows) / 3.6e12
    wall = [float(r["os_wall_s"]) for r in rows]
    os_total = sum(float(r["os_user_s"]) + float(r["os_system_s"]) for r in rows)
    costs = sum(float(r["aborted_cpu_s"]) for r in rows)
    return dict(runs=len(rows), solver=hours("solver_cpu_ns"), clients=hours("to_export_cpu_ns"),
                treatment=hours("treatment_cpu_ns"), os=os_total/3600, median=median(wall), maximum=max(wall),
                rss=max(int(r["peak_rss_kib"]) for r in rows)/1024, aborted=add(rows, "aborted_launches"), failed=costs)


def sample_cost(measurements, deltas, primary):
    out = []
    for arm in (*SHARED, "NoV", "-V"):
        chosen = list(subset(measurements, arm=arm))
        matched = {r["right"]: r["left"] for r in subset(deltas, view="Production", source="s2r", arm=arm)}
        base = {r["receipt"]: r for r in primary if r["receipt"] in matched.values()}
        assert len(chosen) == len(matched) == len(base)
        old = [base[matched[r["receipt"]]] for r in chosen]
        def measurement(rows, key):
            return format(add(rows, key)/1e9, ",.1f")
        out.append((arm, len(chosen), measurement(old, "solver_cpu_ns"),
                    measurement(chosen, "solver_cpu_ns"), measurement(old, "export_overhead_cpu_ns"),
                    measurement(chosen, "export_overhead_cpu_ns"),
                    measurement(old, "treatment_cpu_ns"), measurement(chosen, "treatment_cpu_ns")))
    return table(("Arm", "Runs", "Solver S2R", "Solver A", "Export S2R", "Export A", "All S2R", "All A"), out)


def headline(record):
    _, _, _, _, w, x, y = record
    held = w["closed_to_closed"]
    return (f"Guided analysis on production files went from **{count(x, 'residual')} to "
            f"{count(y, 'residual')}** observed closed-type exclusions. It retained **{held:,} of "
            f"{count(x, 'closed')}** previously closed predictions ({rate(held, x['closed'])}). "
            f"{w['reopened_errors']:,} previous errors and {w['reopened_clean']:,} previously clean "
            f"predictions became open. The new total includes {w['open_to_closed'] + w['absent_to_closed']:,} "
            f"newly closed coordinates.")


def module_rows(tag, widths):
    data = load(tag + "_module_coverage")
    # Every individual project must reconcile before any cross-project ranking.
    for row in subset(widths, source="s2r", arm="L"):
        batch = [r for r in subset(data, mode=row["mode"], uid=row["uid"])
                 if row["view"] == "All" or r["section"] == "Production"]
        assert batch
        for left, right in (("prior", "before_closed"), ("current", "after_closed"),
                            ("kept", "closed_to_closed"), ("opened", "closed_to_open"),
                            ("removed", "closed_to_absent"), ("reopened_missing", "reopened_missing")):
            assert add(batch, left) == int(row[right])
        assert add(batch, "gained") == int(row["open_to_closed"]) + int(row["absent_to_closed"])
    columns = ("prior", "kept", "lost", "gained", "current", "lost_returns", "lost_receiver_names",
               "lost_others", "reopened_missing")
    rows = []
    for mode, section, title in (("full", "Production", "Full · prod"), ("full", "Tests", "Full · tests"),
                                 ("library", "Production", "Library")):
        batch = list(subset(data, mode=mode, section=section))
        assert batch
        sums = {k: add(batch, k) for k in columns}
        assert sums["lost"] == sums["lost_returns"] + sums["lost_receiver_names"] + sums["lost_others"]
        rows.append((title, "All modules", *(count(sums, k) for k in columns)))
        cases = sorted(batch, key=lambda r: (-int(r["lost"]), int(r["uid"]), r["module"]))
        for r in cases[:5]:
            if int(r["lost"]):
                rows.append((title, code(r["module"]), *(count(r, k) for k in columns)))
    return table(("Tree", "Module", "Prior", "Kept", "Lost", "New", "Now", "Return",
                  "self or cls", "Other", "Open misses"), rows)


def report():
    widths = load("s6a_width")
    records = list(anchors(widths, load("summary"), load("s6a_summary")))
    [anchor] = [r for r in records if r[:4] == ("Dev9", "full", "Production", "L")]
    kept, reopened = retention(records)
    timing, deltas = load("s6a_clocks"), load("s6a_deltas")
    incidents = load("s6a_type_incidents")
    costs = resources("s6a", 66)
    plan = read(PUB / "scale3_s6a_design.json")
    qa = plan["regression"]
    assert len(widths) == len(deltas) == 99
    checks = index(load("s6a_summary"), "panel", "mode", "view", "arm")
    for panel, m, v, arm, w, x, y in records:
        batch = [r for r in subset(incidents, source="s2r", mode=m, view=v, arm=arm)
                 if int(r["uid"]) in GROUPS[panel]]
        assert sum(r["status"] != "added" for r in batch) == int(x["residual"])
        assert sum(r["status"] in ("persistent", "added") for r in batch) == int(y["residual"])
    l = checks["Dev9", "full", "Production", "L"]
    b = checks["Dev9", "full", "Production", "B"]
    p0 = checks["Dev9", "full", "Production", "P0"]
    return f"""# Pyxis 3.1 · What the first repair changed

{headline(anchor)}

Study A isolates changes to type publication on the nine development projects. The [registered results](SCALE3_PRIMARY_REPORT.md) remain the reference. Study A reran 66 treatments with their original inputs and cached decisions. [Independent recomputation](scale3_s6a_rescore.json) covered all 99 build and view combinations. There were no new model queries.

## What changed in the client

The type client checks how a value reached a slot before publishing a closed prediction. This includes exception handlers, zero-iteration paths, generator completion, cell bindings, imports performed inside functions, unresolved assignments and dynamic class creation. A new obligation propagates along the relevant dependencies. A possible normal fallthrough can add a concrete alternative. A still unknown writer can keep a result open even when it also has a known type.

Study A already withheld exclusive type publication for function-local imports lacking a stability guarantee across calls. This conservative client rule can cost coverage. It leaves solver facts in place. Neither this audit nor the subsequent verifier work adds a global exception for ordinary functions, imports or class attributes. The [patch](scale3_s6a.patch) applies the same structural checks to all projects.

The [type audit](SCALE3_TYPE_FORENSICS.md) gives the two accuracy denominators, the underlying production definitions and the test evidence for every discounted observation. The tables below retain the full trace, including test-harness substitutions.

## Coverage and observed safety

All arrows compare S2R with study A on the same inputs. The library build excludes tests. The production view filters the full build after solving. These views overlap. Counts across views must stay separate.

* **Kept** is the fraction of the original closed coordinates still closed, including those whose type set changed. A newly closed coordinate cannot compensate for a lost one in this percentage.
* **Exclusions** count observations missing from closed predictions after applying the registered identity check and the library ancestry rule. **External** counts exclusions resolved separately by that ancestry rule.
* **Open misses** count predictions with an open boundary and positive named members that do not cover every observation. They help track displaced uncertainty. **Dead** and **Silent** count contradicted normal-exit and negative reachability claims.

{totals(records)}

In the full production view, observed closed-type exclusions are {count(b, 'residual')} under unassisted B, {count(p0, 'residual')} under static P0 and {count(l, 'residual')} under guided L. The denominators are {count(l, 'sites')} observed slots, {count(l, 'exits')} checked normal exits and {count(l, 'checked')} checked executions under L. This evidence comes from passing traces. It cannot certify safety for unseen executions.

### Production files by project under L

![Survival of prior closed predictions on each of the nine projects](scale3_s6a_coverage.svg)

“Clean” means that a closed prediction had no observed exclusion, including before the ancestry adjustment. Widened here requires a strict superset at a coordinate that stayed closed. Removed means the old closed coordinate became absent.

{project_lines(widths, load("views"), load("s6a_views"))}

### Where did guided coverage decline?

Each group starts with all modules and then shows up to five modules losing the most previous closures. Full production and full tests are disjoint. The library is independent. Return, self or cls, and other slot names partition the losses by lexical spelling. The last column counts reopened predictions missing an observed type. Concentration within a module does not establish the cause.

{module_rows("s6a", widths)}

[All module totals](scale3_s6a_module_coverage.csv) · [Module ranges and slot classes](scale3_coordinate_strata.json)

## Did the client widen predictions or withdraw them?

The first table holds the set of coordinates fixed to the intersection. “Other” is a set replacement that is neither contained nor containing. Members count the named types in that intersection. Single counts the single-member predictions over **all** closed coordinates in each run.

{kept}

The second table follows just the coordinates that were closed and became open. Error, External and Clean partition their original status. Equal, Wider and Lost any partition the relation between the positive member sets. The last two columns check whether those members still cover the observed types. Neither outcome restores a proof of closure.

{reopened}

[Full state transition tables](scale3_s6a_width.csv) · [Type predictions, observed identities and outcomes at exceptions](scale3_s6a_type_incidents.csv)

## Every L counterexample

A row appears if the guided arm has a residual type exclusion in either study. The two numbers are the old and new positive set sizes. **Covered** means the coordinate stayed closed and now covers the observation. **Open** and **absent** withdraw the old claim. **External** applies the registered library ancestry rule. A dash indicates no residual in either arm of that comparison, or no library coordinate for a test. The CSV gives the separate missed sets for each build, arm and study.

{ledger(incidents)}

## What happened to the call graph?

B uses the unassisted solver. P0 and L are the static and model-guided policies. On the large panel, NoV disables verification and −V keeps deterministic verification only. Hits count ordinary observed exports. Joint requires exact support in both native storage and export. Linked counts observed joint hits with a proof link. Mono counts monomorphic sites.

{cohort(records)}

### Counts of runs with different recorded digests or sequences

Every comparison fixes project, build, arm, observations and K. Visits and interpreted count unequal sequences, including repeated evaluations. Other columns compare the stored digests. The table uses one row per solve even where two views were scored. It can reveal unintended changes to the graph or selection independently of the accuracy metrics.

{repeatability(deltas, timing)}

[Per-arm deltas and identities](scale3_s6a_deltas.csv) · [Paired policy changes](scale3_s6a_paired.csv) · [All 99 views](scale3_s6a_views.csv) · [Group totals](scale3_s6a_summary.csv)

## Measurement and costs

The matched sums are process CPU seconds. Export covers the interval after solver completion through client export. “All” covers processing through the end of the treatment. It includes validation and other work inside the timer. Shared hardware and overlapping runs limit runtime inference.

{sample_cost(timing, deltas, load("clocks"))}

Study A used **{costs['solver']:.3f} solver CPU hours**, {costs['clients']:.3f} through export and {costs['treatment']:.3f} through treatment completion. The successful OS processes used {costs['os']:.3f} CPU hours including interpreter overhead. Their median wall time was {costs['median']:.1f} s and their maximum was {costs['maximum']:.1f} s. Peak per-process resident memory was {costs['rss']:.1f} MiB.

On the first launch two library baselines reached a measurement assertion. PyJWT and WTForms exposed an openness reason the original logger did not recognize. The other 16 processes were interrupted. None of those attempts supplied a score. The [separately recorded adapter](scale3_s6a_measurement.json) recognizes the new obligation and still checks every measured record against the actual client. The [process ledger](scale3_s6a_clocks.csv) charges all {costs['aborted']} unsuccessful processes separately at {costs['failed']:.3f} CPU seconds.

## Reproduction and status

* [Design and source digests](scale3_s6a_design.json) · [Protocol](SCALE3_FOLLOWUP_PROTOCOL.md) · [New projection code and tests](scale3_s6a.patch)
* The isolated tree passed **{qa['tests']}**. The boundary result was **{qa['boundary']}**.
* The reconstructed source digest is {code(plan['sources'])}. The release preserves the original engine. Apply the cumulative patch in a separate checkout to inspect study A. No patch is required to run the [public replay](../../../scripts/replay_v3_1.sh).
* [Verifier costs](scale3_s6a_property_costs.csv) · [Nomination outcomes](scale3_s6a_nomination_checks.csv) · [Host state snapshots](scale3_s6a_hosts.csv) · [Observation CPU](scale3_s6a_host_cpu.csv)

Study B adds two-hop eligibility checks to this projection and repeats all 286 treatment choices. The [Scan extension](SCALE3_SCAN_EXTENSION.md) adds Dev-6 comparison arms. A separately approved [Study C](SCALE3_STUDY_C_PROTOCOL.md) tests non-closing dispatch. This projection checkpoint alone does not authorize opening the remaining 48 projects.
"""


def render(build=False):
    body = report()
    if build:
        REPORT.write_text(body)
    assert REPORT.read_text() == body
    print(REPORT.name, len(body))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build or no arguments")
    render(bool(sys.argv[1:]))
