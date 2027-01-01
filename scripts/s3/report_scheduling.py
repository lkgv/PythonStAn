"""Generate descriptive budget and provenance contrasts for Track A."""
from __future__ import annotations

import json
import sys

from scripts.s3 import cluster_review, local_timing

from scripts.s3.report_inference import NAMES, count, number, table
from scripts.s3.report_primary import SCOPES, index, load, portion, subset
from scripts.v31.native_report import PUB
from scripts.v31.s3_schedule import CAPS
from scripts.v31.s3_solve import SCHEDULERS
from scripts.v31.s3_sources import PANEL

FILE = PUB / "SCALE3_ADAPTPOLICY.md"


def shape(curves, mode):
    data = index(curves, "uid", "arm", "k", mode=mode, view="Production")
    assert len(data) == len(PANEL) * len(SCHEDULERS) * len(CAPS)
    for uid in map(str, PANEL):
        group = [r for (u, _, _), r in data.items() if u == uid]
        for field in ("eligible", "oversize", "intersection_available", "intersection_scopes",
                      "model_available", "static_available", "union_available"):
            assert len({r[field] for r in group}) == 1
        r = group[0]
        assert int(r["union_available"]) + int(r["intersection_available"]) == (
            int(r["static_available"]) + int(r["model_available"]))
        yield (NAMES[uid], mode, count(r, "eligible"), count(r, "oversize"),
               count(r, "static_available"), count(r, "model_available"), count(r, "intersection_available"),
               count(r, "intersection_scopes"), count(r, "union_available"))


def quality(r):
    return (count(r, "exported_hits"), number(r, "recall_pct", 3), number(r, "fraction_observed", 3),
            count(r, "joint_hits"), count(r, "wrong5"), number(r, "solver_cpu", 2),
            number(r, "hits_per_solver_s", 4))


def costs(r):
    missed = int(r["intersection_available"]) - int(r["intersection_seen"])
    assert int(r["visited"]) + int(r["deadline"]) == int(r["scheduled"])
    assert int(r["scheduled"]) + int(r["outside"]) == int(r["eligible"])
    return (portion(r, "visited", "scheduled"), count(r, "outside"), count(r, "interpreted"),
            number(r, "local_ms", 1), count(r, "truncated"), count(r, "watchdog"),
            count(r, "intersection_seen"), count(r, "intersection_interpreted"), f"{missed:,}",
            count(r, "intersection_unvisited_scopes"))


def decisions(data):
    q = ("Arm / K", "Hits", "R %", "W %", "Joint", "D5", "CPU s", "Hits / s",
         "Frontier", "Same K", "Same-K wins over")
    c = ("Arm / K", "Visited / plan", "Outside", "Evals", "Local ms", "Cuts", "Watchdog",
         "Shared seen", "Evaluated", "Deferred", "Untouched scopes")
    rows, costs_by_arm = [], []
    for k in CAPS:
        for name in SCHEDULERS:
            row = data[name, str(k)]
            label = name + " / " + str(k)
            frontier = tuple("yes" if int(row[f]) else "no" for f in ("frontier", "same_cap_frontier"))
            beats = ", ".join(json.loads(row["same_cap_dominates"])) or "—"
            rows.append((label, *quality(row), *frontier, beats))
            costs_by_arm.append((label, *costs(row)))
    return table(q, rows), table(c, costs_by_arm)


def signed(a, b, key):
    return f"{int(b[key])-int(a[key]):+,}"


def comparable(data, mode):
    header = ("Project", "K", "Control", "Δ hits", "Δ joint", "Δ D5", "Δ W pp",
              "Δ CPU s", "Δ shared seen", "Δ shared deferred", "Δ untouched scopes")
    rows = []
    points = index(data, "uid", "arm", "k", view="Production", mode=mode)
    for uid in map(str, PANEL):
        for k in CAPS:
            current = points[uid, "L", str(k)]
            for other in ("Uniform", "-A"):
                old = points[uid, other, str(k)]
                cpu = float(current["solver_cpu"])-float(old["solver_cpu"])
                share = float(current["fraction_observed"])-float(old["fraction_observed"])
                labels = ("intersection_seen", "intersection_deferred", "intersection_unvisited_scopes")
                terms = [signed(old, current, field) for field in labels]
                rows.append((NAMES[uid], k, other, signed(old, current, "exported_hits"),
                             signed(old, current, "joint_hits"), signed(old, current, "wrong5"),
                             f"{share:+.3f}", f"{cpu:+.2f}", *terms))
    return table(header, rows)


def increments(data, mode):
    header = ("Arm", "Step", "Extra visits", "Gains", "Losses", "Δ hits", "Δ joint",
              "Δ CPU s", "Δ hits / extra visit", "Δ hits / extra s")
    rows = []
    points = index(data, "uid", "arm", "end", view="Production", mode=mode)
    for name in SCHEDULERS:
        for lo, hi in zip(CAPS[:-1], CAPS[1:], strict=True):
            group = [points[str(u), name, str(hi)] for u in PANEL]
            assert all(int(r["start"]) == lo for r in group)
            fields = ("visited_delta", "exported_gained", "exported_lost", "joint_gained", "joint_lost")
            added, won, lost, inc, dec = [sum(int(r[k]) for r in group) for k in fields]
            sec = sum(float(r["solver_s_delta"]) for r in group)
            delta = won - lost
            rows.append((name, f"{lo} → {hi}", added, won, lost, f"{delta:+}", f"{inc-dec:+}", f"{sec:+.2f}",
                         f"{delta/added:.4f}" if added > 0 else "—", f"{delta/sec:.4f}" if sec > 0 else "—"))
    return table(header, rows)


def overlap(a, field, digits=None):
    def fmt(t):
        return number(a, field+"_"+t, digits) if digits is not None else count(a, field+"_"+t)
    return fmt("shared") + " → " + fmt("split")


def isolation(data):
    rows = []
    header = ("Project", "View", "Mixed", "Admissions", "Hits", "Joint", "D1", "D5", "D5 / origin", "CPU s")
    by = index(data, "uid", "view")
    for uid in map(str, (*PANEL, 46)):
        for view in ("Production", "All"):
            r = by[uid, view]
            assert r["same_plan"] == "True"
            counts = [overlap(r, f) for f in ("mixed_frames", "admissions", "matched1", "joint_hits",
                                               "wrong1", "wrong5")]
            rows.append((NAMES[uid], view, *counts, overlap(r, "wrong5_per_origin", 3), overlap(r, "solver", 2)))
    return table(header, rows)


def exposure(data, mode):
    header = ("Arm · K ≤ 64", "Roles", "Planned", "Visits", "Direct", "Evals", "Repeats",
              "Both", "Always flagged", "Local s")
    rows = []
    for name in SCHEDULERS:
        for kind in ("joint", "static_only", "model_only", "other"):
            parts = [r for r in subset(data, arm=name, mode=mode, category=kind) if int(r["k"]) <= 64]
            assert len(parts) == 9
            cols = ("scheduled", "visited", "unique_evaluated", "evaluations", "repeated_evaluations",
                    "both_flags", "always_flagged")
            counts = [sum(int(r[k]) for r in parts) for k in cols]
            rows.append((name, kind, *counts, f"{sum(int(r['cpu_ns']) for r in parts)/1e9:.4f}"))
    return table(header, rows)


def report():
    points, curves = load("pooled_schedule"), load("curves")
    steps, roles = load("schedule_steps"), load("query_work_roles")
    assert len(points) == 54 and len(curves) == 162 and len(steps) == 135 and len(roles) == 432
    heads = ("Project", "Build", "Eligible", "Oversize", "Static critical", "Model critical",
             "Both", "Shared scopes", "Either")
    plan = table(heads, [entry for mode in ("full", "library") for entry in shape(curves, mode)])
    out = [INTRO, plan, READ, cluster_review.summary()]
    for mode, view, heading in SCOPES:
        q, work = decisions(index(points, "arm", "k", mode=mode, view=view))
        out.extend(("## " + heading, q))
        if view == "Production":
            out.extend(("### Query work", work, "### Role coverage at tight budgets", exposure(roles, mode),
                        "### Marginal gains", increments(steps, mode),
                        "### L minus each control at identical K", comparable(curves, mode)))
    out.extend((local_timing.summary(), FRAME, isolation(load("quarantine")), RECEIPTS))
    return "\n\n".join(out) + "\n"


INTRO = """# Pyxis 3.1 · Track A · AdaptPolicy and provenance

[Registration](SCALE3_REGISTRATION.md) · [Independent controls](SCALE3_PRIMARY_REPORT.md) · [Operating points](scale3_curves.csv)

Three schedulers share L's seed choices, contract requests and baseline eligibility list within each project and build. **Uniform** uses the native order without role guidance. **−A** orders by static topology. **L** uses the decoded roles. The U baseline in the main table has different inputs. This comparison measures scheduling and the associated role policy together. The separate frame comparison below changes only provenance splitting.

There are 108 measured scheduler points, including the twelve matches already present in the primary matrix. Every cap in a scheduler uses a prefix of the next cap's order. K is per project, so K = 16 permits up to 48 scheduled descriptors across the three projects. No additional model calls enter the sweep. Oversized roots are excluded before taking a prefix.

A **critical** descriptor belongs to a builder or router under the specified policy. Both counts descriptors on which the two policies agree about criticality. Shared scopes counts their distinct source scopes. Either counts the union. These are scheduling hypotheses. There is no labeled oracle for importance."""

READ = """![Budget curves on the full build](scale3_sweep.svg)

The full-build production curves have the same 3,034 witnessed exports and 13,934 unwitnessed five-hop destinations at all 18 points. The entire shift in observed share comes from one additional export at three points. The largest separation in joint exact recovery is nine observed pairs at K = 64. Static and model schedules both reach that higher level.

## Reading the comparisons

- R is observed recall and W is the percentage of exported pairs with a witness. Joint counts observed pairs with line-coincident native and client exact support. D5 counts unwitnessed five-hop destinations at observed callers after removing self and witnessed direct neighbors. Lower D5 is better.
- Each point pools counts and solver process seconds. A rival dominates only if it spends no more solver CPU and does at least as well on both R and W, with one strict improvement. Frontier compares all 18 pooled operating points in that view. Same K compares the three policies at the same cap. Timing is a single observation under concurrent load. Treat small clock-only differences cautiously.
- Local ms sums the native budget timer, including work outside individual evaluations. Truncations and watchdog events can coincide. Visits identify descriptors, and evaluations include repeated calls. A consumer can be visited without direct evaluation. Shared seen and evaluated count distinct descriptors considered critical by both role definitions. Deferred here means shared descriptors still unseen, including those outside K. Untouched scopes have no visited shared descriptor.
- The tight-budget role table sums descriptor opportunities across K = 16, 32 and 64. It counts each solve independently. Joint, static-only, model-only and other partition the eligible population. Both counts evaluations with both cut and watchdog flags. Always flagged counts directly evaluated descriptors for which every evaluation had at least one flag.
- Marginal gains pool the new and lost witnessed pairs versus the preceding cap. Ratios are left blank when the measured denominator did not increase. An improvement at a larger K can include losses. The project tables give signed differences at a fixed K, with W in percentage points."""

FRAME = """## One-bit split control at K = 200

Read each pair as Shared → L. The common-plan check verifies identical schedules plus seed, role and verification inputs. Native admission counts are shown because changed downstream evidence may alter the accepted set. Mixed counts describe the solve and repeat across the two views of a full build. D1 and D5 count observed-caller destinations with no matching observed path at the relevant depth. A lack of witness is inconclusive about an individual edge."""

RECEIPTS = """## Reproduction data

- [Per-project scheduling deltas](scale3_scheduling_effects.csv), [pooled Pareto tests](scale3_pooled_schedule.csv) and [adjacent caps](scale3_schedule_steps.csv)
- [Descriptor evaluations and cutoffs](scale3_query_work.csv), [critical role strata](scale3_query_work_roles.csv) and [treatment clocks](scale3_clocks.csv)
- [Frame controls and fan-out](scale3_quarantine.csv), [safety and coverage at every point](scale3_views.csv)"""


def render(build):
    content = report()
    if build:
        FILE.write_text(content)
    assert FILE.read_text() == content
    print(FILE.name, len(content))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build once, or no arguments for replay")
    render(bool(sys.argv[1:]))
