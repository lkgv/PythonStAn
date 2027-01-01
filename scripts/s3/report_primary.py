"""Render the full K=200 policy matrix, safety checks and project sensitivity."""
from __future__ import annotations

import sys

from scripts.s3 import negative_segments
from scripts.s3.report_inference import NAMES, count, number, read, table
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import MAIN_TREATMENTS, UIDS

FILE = PUB / "SCALE3_PRIMARY_REPORT.md"
SCOPES = (("full", "Production", "Full build · production"),
          ("full", "All", "Full build · all files"),
          ("library", "Production", "Library build · production"))
PANELS = (("Dev9", "All nine"), ("Scale3", "Scale-3"), ("Dev6", "Dev-6"))


def load(section):
    return read("scale3_" + section)


def subset(items, **filters):
    for r in items:
        if all(r[k] == str(v) for k, v in filters.items()):
            yield r


def index(items, *args, **filters):
    result = {}
    for r in subset(items, **filters):
        key = tuple(r[a] for a in args)
        assert key not in result
        result[key] = r
    return result


def display(a, b, field, digits=None):
    def format_value(r):
        return number(r, field, digits) if digits is not None else count(r, field)
    return format_value(a) + " → " + format_value(b)


def portion(r, field, total):
    return count(r, field) + " / " + count(r, total)


def row(name, r):
    assert int(r["exported_hits"]) <= min(int(r["labels"]), int(r["exported"]))
    assert int(r["joint_hits"]) <= int(r["exact_hits"])
    assert int(r["residual"]) + int(r["external"]) == int(r["closed_violations"])
    return (name, count(r, "exported"), portion(r, "exported_hits", "labels"), number(r, "recall_pct"),
            number(r, "fraction_observed"), count(r, "joint_hits"), count(r, "singleton"),
            count(r, "closed"), count(r, "residual"), count(r, "dead"), count(r, "false_silences"),
            count(r, "wrong1"), count(r, "wrong5"), number(r, "solver_cpu", 1))


def panel_matrix(summaries, mode, view):
    header = ("Cohort / arm", "Exports", "Hits / seen", "R %", "W %", "Joint", "Mono", "Closed",
              "Flags", "Dead", "Silent", "D1", "D5", "CPU s")
    rows = []
    for panel, title in PANELS:
        data = index(summaries, "arm", panel=panel, mode=mode, view=view)
        assert len(data) == len(MAIN_TREATMENTS)
        for arm in MAIN_TREATMENTS:
            rows.append(row(title + " · " + arm, data[arm,]))
    return table(header, rows)


def project_matrix(views, pairs, mode, view):
    anchors = index(views, "uid", "arm", mode=mode, view=view, k=200)
    contrasts = index(pairs, "uid", control="P0", arm="L", mode=mode, view=view)
    header = ("Project", "Seen", "Hits", "Gains / losses", "Exports", "R %", "W %", "Joint", "Mono",
              "Closed", "Flags", "D5", "CPU s")
    rows = []
    for uid in map(str, UIDS):
        a, b = anchors[uid, "P0"], anchors[uid, "L"]
        p = contrasts[uid,]
        assert a["labels"] == b["labels"]
        assert int(p["exported_new"]) - int(p["exported_lost"]) == int(b["exported_hits"])-int(a["exported_hits"])
        rows.append((NAMES[uid], count(a, "labels"), display(a, b, "exported_hits"),
                     portion(p, "exported_new", "exported_lost"), display(a, b, "exported"),
                     display(a, b, "recall_pct", 2), display(a, b, "fraction_observed", 2),
                     display(a, b, "joint_hits"), display(a, b, "singleton"), display(a, b, "closed"),
                     display(a, b, "residual"), display(a, b, "wrong5"), display(a, b, "solver_cpu", 1)))
    return table(header, rows)


def group_totals(summaries):
    header = ("View", "Arm", "Covered / sites", "Closed %", "Raw violations", "Resolved", "Residual",
              "Dead / exits", "Silent / checked", "Open escapes", "Closed escapes", "Absent escapes")
    rows = []
    for mode, view, title in SCOPES:
        data = index(summaries, "arm", mode=mode, view=view, panel="Dev9")
        for arm in ("B", "U", "P0", "L", "C0", "CL"):
            a = data[arm,]
            rows.append((title, arm, portion(a, "covered", "sites"), number(a, "closed_pct"),
                         count(a, "closed_violations"), count(a, "external"), count(a, "residual"),
                         portion(a, "dead", "exits"), portion(a, "false_silences", "checked"),
                         count(a, "escaped_open"), count(a, "escaped_closed"), count(a, "escaped_absent")))
    return table(header, rows)


def project_roots(surfaces):
    header = ("Library · L", "Roots", "Externally open", "Private omitted", "Retained",
              "Nested", "Private", "Other", "False / checked")
    data = index(surfaces, "uid", "roots", arm="L", k=200)
    rows = []
    for uid in map(str, UIDS):
        for policy in ("inclusive", "convention"):
            a = data[uid, policy]
            rows.append((NAMES[uid], policy, count(a, "externally_opened"), count(a, "private_omitted"),
                         count(a, "retained"), count(a, "nested"), count(a, "private"), count(a, "other"),
                         portion(a, "false_silence_count", "checked")))
    return table(header, rows)


def sensitivity(stats):
    header = ("Cohort · full production", "Measure", "Pooled Δ", "Project + / = / −", "Leave-one range",
              "Extreme / swaps", "p", "Holm p")
    rows = []
    for panel, title in PANELS:
        data = index(stats, "metric", panel=panel, mode="full", view="Production", left="P0", right="L")
        for metric, label in (("recall", "Recall pp"), ("share", "Witnessed pp"), ("joint", "Joint"),
                              ("wrong1", "D1"), ("wrong5", "D5")):
            r = data[metric,]
            signs = " / ".join(r["project_" + name] for name in ("positive", "tied", "negative"))
            interval = number(r, "leave_one_low", 3) + " to " + number(r, "leave_one_high", 3)
            rows.append((title, label, number(r, "delta", 3), signs, interval,
                         portion(r, "extreme", "swaps"), number(r, "p", 4), number(r, "p_holm", 4)))
    return table(header, rows)


def resources(clocks, runtime):
    header = ("Project · full", "IR", "B CPU s", "P0 CPU s", "L CPU s", "L + export s",
              "L treatment s", "L solver wall s", "L OS wall s", "L peak MiB", "L deferred")
    rows = []
    rt = index(runtime, "uid", "arm", mode="full", k=200)
    meter = index(clocks, "uid", mode="full", k=200, arm="L")
    for uid in map(str, UIDS):
        b, p, l = (rt[uid, k] for k in ("B", "P0", "L"))
        d = meter[uid,]
        assert l["statements"] == p["statements"] == b["statements"]
        assert d["receipt"] == l["receipt"]
        rows.append((NAMES[uid], count(l, "statements"), number(b, "solver_cpu"), number(p, "solver_cpu"),
                     number(l, "solver_cpu"), number(l, "cpu_with_clients"), number(l, "total_cpu"),
                     number(d, "solver_wall_s"), number(d, "os_wall_s"),
                     f"{int(d['peak_rss_kib'])/1024:,.1f}", count(l, "deadline")))
    return table(header, rows)


GUIDE = """# Pyxis 3.1 · Scale-3 primary comparisons

[Registration](SCALE3_S2R_PREFLIGHT.md) · [Reference coverage](SCALE3_CENSUS.md) · [Inference](SCALE3_INFERENCE.md) · [AdaptPolicy](SCALE3_ADAPTPOLICY.md) · [VerifyGate](SCALE3_VERIFYGATE.md) · [OpenSeed](SCALE3_OPENSEED.md) · [Per-project matrix](scale3_primary.csv) · [All treatments](scale3_views.csv)

**Guided selection improved observed recovery on the nine development projects.** At K = 200, L recovered 4,029 of 6,716 production pairs, up 187 from P0. It added 242 and lost 55 while exporting 33 fewer pairs. The share of exports with witnesses improved in all nine projects. Joint exact recovery rose by ten pairs, all on Dev-6. L and P0 retained the same 15 Scale-3 production type violations. These results keep the 48 remaining projects blind.

![Changes in production recall and witnessed share](scale3_recovery.svg)

Read the [18 inspected decisions](SCALE3_CASES.md) with the [two follow-up studies](SCALE3_FOLLOWUP_PROTOCOL.md). Their development findings remain separate from the registered matrix. The [score verification](scale3_rescore.json) preserves the ten counters logged for each recomputed production score. The curve adapter restores the omitted interpretation count from the measured evaluations, including repeated descriptor IDs. It verifies that each ID was visited.

The nine main policies at K = 200 account for 162 independent solves. They yield 243 scores because each full build has two views. The additional NoV control brings these totals to 180 solves and 270 scores. Scheduling sweeps, the frame control and Scan account for the remaining 106 solves. The full and library builds are independent. The two scores for any full build share the same solver run and must never be summed.

## How to read the tables

Each project row gives static P0 → guided L. Gains and losses count changed witnessed caller–callee pairs in the two sets, even when their total sizes tie. A cohort row pools raw counts before division. The two development cohorts are shown separately and also pooled as all nine. Percentages use the available passing-phase traces.

| Column | Interpretation |
|---|---|
| R | Observed production or all-file pairs recovered, divided by observed pairs in that view |
| W | Observed pairs recovered, divided by all exported project pairs. Dynamic observations are incomplete, so this is a precision proxy |
| Joint | Observed pairs receiving both native exact and client support at a common source line. Expression-span and proof-ownership checks are separate |
| Mono | Physical call sites with one closed exact target, admissible binding and no heuristic alternative |
| Closed | Witnessed type coordinates given a closed prediction |
| Flags | Residual identity-checked type violations, including inherited failures. Library ancestry resolutions appear separately |
| Dead | Witnessed normal exits classified dead |
| Silent | Witnessed functions receiving the measured native negative verdict |
| D1 / D5 | Unwitnessed direct and five-hop destinations at observed callers. D5 removes self and witnessed direct neighbors. Smaller is better |
| CPU | Process seconds in the solver. The timing table separates later work and elapsed time |

B is the global baseline. U adds unguided local refinement. P0 uses static selection, deterministic contracts and topology roles. L uses the guided choices. C0 and CL collapse provenance on their respective inputs. −A restores topology scheduling, −V keeps deterministic verification, and −O restores the single static choice at each eligible seed menu. NoV removes both verification stages. Uniform is a separate scheduling control with L's seed and verification inputs.

See [paired changes](scale3_paired.csv), [integer denominators](scale3_summary.csv) and [operator costs](scale3_runtime.csv)."""


def dependence():
    fields = ("count", "only_none", "only_A", "only_V", "only_O", "multiple", "supported")
    header = ("Project", "Change", "Pairs", "None", "A only", "V only", "O only", "Several", "Proof")
    data = load("contrast_overlap")
    rows = [(NAMES[r["uid"]], r["direction"], *(count(r, k) for k in fields))
            for r in subset(data, mode="full", view="Production", metric="exported")]
    assert len(rows) == len(UIDS)*2
    return """## Which ablations change the same observed pairs?

A gain is a pair L recovers and P0 misses on production code in the full build. A loss is the reverse. Letters mark removals that erase a gain or restore a loss. A changes the roles, V removes the added contracts and O restores static seed choices. The five buckets from None to Several partition each row. Proof counts pairs with a live proof-linked hit in L. It overlaps the other columns.

Ablations apply across each project. Changing several inputs independently can affect the same pair. These are membership tests and cannot assign sole credit to a particular prompt. See [all overlaps](scale3_contrast_overlap.csv) and [all marginal differences](scale3_contrast_margins.csv).

""" + table(header, rows)


def report():
    views, pairs = load("views"), load("paired")
    summaries = load("summary")
    clocks, runtime, stats = load("clocks"), load("runtime"), load("inference")
    assert len(summaries) == 90 and len(views) == 431 and len(clocks) == len(runtime) == 286
    assert len({r["receipt"] for r in clocks}) == 286
    measured = sum(bool(r["os_wall_s"]) for r in clocks)
    assert len(stats) == int(stats[0]["family_size"])
    aborts = sum(int(r["aborted_launches"]) for r in clocks)
    failed = sum(float(r["aborted_cpu_s"]) for r in clocks)
    sections = [GUIDE]
    for mode, view, title in SCOPES:
        sections.extend(("## " + title, "### P0 → L by project", project_matrix(views, pairs, mode, view),
                         "### Policy totals", panel_matrix(summaries, mode, view)))
    sections.extend((dependence(), """## Safety and coverage

Each flag concerns a coordinate with an observation outside a closed prediction. A zero count means no detected counterexample on this evidence. An open or absent prediction earns no closure credit. The final three columns cover the previously registered escaped coordinates only. The ancestry adjustment is confined to the library build. Raw violations precede that adjustment.

[Safety and repeatability](SCALE3_SAFETY.md) · [Coordinate ledger](scale3_flags.json) · [Paired introductions and resolutions](scale3_risk_deltas.csv) · [Failures outside collapsed controls](scale3_protected_incidents.csv)""",
                     group_totals(summaries),
                     """### Library negatives under two public API assumptions

Inclusive opens all addressable named surfaces. Convention allows uncalled private helpers to remain negative only under its stated public API assumption. Both views evaluate the same solved library graph. External ports and private omissions describe its construction and therefore repeat in the two rows. Read them separately from retained negatives. Strictly nested functions take precedence over the private-name bucket. An empty retained set provides no evidence of useful negative detection.

[All policies and arms](scale3_library_retention.csv) · [Withdrawals](scale3_library_withdrawals.csv) · [Names and reason counts](scale3_library_negative_names.json)""",
                     project_roots(load("library_retention")), negative_segments.narrative(),
                     f"""## Project sensitivity

These are signed L minus P0 differences. A negative value for D1 or D5 favors L. The range drops each project once and recomputes the pooled difference. The two-sided paired test swaps both arms within each project in all possible combinations. The last column adjusts across all {len(stats)} tests in the [complete family](scale3_inference.csv). Only eight assignments exist on Scale-3. These are development projects selected for their behavior, so the results do not establish generalization.""",
                     sensitivity(stats),
                     f"""## Resource use

All 286 solves have native process clocks. The treatment timer includes input preparation and downstream measurement. It ends before final validation and saving. The client clock includes the solver. Each column is cumulative and the columns should never be added. The solver wall clock includes runner setup. OS wall time additionally spans interpreter startup, validation, persistence and teardown. Concurrent workloads make elapsed seconds sensitive to scheduling. Deferred counts on K = 200 anchors refer to CPU cutoffs. At K = 512 use the [native worklist reconciliation](scale3_native_worklist.csv) to distinguish the producer ceiling from a CPU cutoff.

The separate OS meter covered {measured} of 286 successful launches. Its {aborts} failed launches used {failed:.3f} CPU seconds and produced no scores. OS coverage excludes the earlier pre-score input staging errors and the retired pilot. See [launch history](SCALE3_ALIGNMENT.md), [time breakdown](scale3_clocks.csv) and [OS records](scale3_clocks.json).""",
                     resources(clocks, runtime)))
    return "\n\n".join(sections) + "\n"


def render(build):
    text = report()
    if build:
        FILE.write_text(text)
    assert FILE.read_text() == text
    print(FILE.name, len(text))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build once, or no arguments for replay")
    render(bool(sys.argv[1:]))
