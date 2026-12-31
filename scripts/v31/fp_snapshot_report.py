"""Render a self-contained M60 progress report from public measurements."""

from __future__ import annotations

import csv
import itertools
import json
import statistics
from collections import Counter
from pathlib import Path

PUB = Path(__file__).resolve().parents[2] / "artifacts/v31/public"
OUT = PUB / "PYXIS_V3_1_FIXPOINT_PROGRESS_M60.md"
N = {15: "PyJWT", 17: "DiskCache", 23: "Arrow", 28: "WTForms", 41: "Furl", 46: "Mezzanine"}
A = {
    "prior": "M48 · replay",
    "B": "M50 · B",
    "H": "M50 · H",
    "S2": "M50 · S2",
    "O2": "M50 · replay",
    "split": "M57 · split",
}
SNAP = json.loads((PUB / "fixpoint_m60.json").read_text())
P = []


def add(s):
    P.append(s.strip() + "\n")


def display(x):
    if type(x) is int:
        return f"{x:,}"
    return str(x)


def table(cols, rows):
    def line(items):
        return "| " + " | ".join(display(t).replace("|", "\\|") for t in items) + " |"

    cols = cols.split("|")
    lines = [line(cols), line([":---"] + ["---:"] * (len(cols) - 1))]
    for r in rows:
        assert len(cols) == len(r), (cols, r)
        lines.append(line(r))
    add("\n".join(lines))


def pct(a, b):
    return f"{100 * a / b:.2f}%" if b else "–"


def pool(kind, ids=N, **kw):
    rows = [r for r in SNAP[kind] if r["uid"] in ids and all(r[k] == v for k, v in kw.items())]
    assert len(rows) == len(ids), (kind, ids, kw, len(rows))
    return Counter(
        {k: sum(x[k] for x in rows) for k, v in rows[0].items() if type(v) in (int, float)}
    )


def cg(arm, ids=N, view="Production"):
    return pool("direct", ids, arm=arm, view=view)


def inc(label, ids=N, view="Production"):
    return pool("audit", ids, label=label + ".O2", view=view)


def select(d, keys):
    return [d[k] for k in keys.split()]


def read(name):
    with (PUB / name).open(newline="") as fp:
        return list(csv.DictReader(fp))


def signflip(values):
    choices = list(itertools.product((-1, 1), repeat=len(values)))
    n = sum(
        abs(sum(x * y for x, y in zip(signs, values, strict=True))) >= abs(sum(values))
        for signs in choices
    )
    return f"{n / len(choices):.4f}"


def headline():
    a, b, c = cg("prior"), cg("split"), cg("O2")
    old, new = inc("Guarded"), inc("Native")
    assert select(b, "hits exact_hits exports n5_unsupported") == [878, 759, 2671, 3648]
    add("""# Pyxis 3.1 research progress through Milestone 60

**31 December 2026 UTC · PythonStAn · Dev-6 · CPython 3.12.14**

**Keep the changes on the research branch and hold the 57-project run.** The new global solver finds 104 more witnessed production calls and 131 more exact-supported calls on the same six projects. The latest pilot also drops four Furl hits relative to the preceding native run. The solver reused the source choices recorded during the earlier DeepSeek campaign. A fresh model advantage under the integrated solver remains unmeasured.

The two most important numbers for the soundness decision are **716** and **10**. The current pilot closes 716 production coordinates, up from 669 after the earlier guard. Of the 60 specific coordinates that the guard reopened, ten have closed again. The difference comes from changes elsewhere in the set of closed predictions. The recovery gate remains open.""")
    stats = []
    for label, k in (
        ("Witnessed production hits", "hits"),
        ("Exact-supported hits", "exact_hits"),
        ("Direct exports", "exports"),
        ("Unwitnessed direct exports", "unsupported"),
        ("Five-hop destinations with witnessed paths", "n5_supported"),
        ("Unwitnessed five-hop destinations", "n5_unsupported"),
    ):
        stats.append(
            [label, a[k], c[k], b[k], f"{b[k] - a[k]:+,}", f"{100 * (b[k] / a[k] - 1):+.2f}%"]
        )
    for label, num, den in (
        ("Direct recall", "hits", "observed"),
        ("Direct witnessed share", "hits", "exports"),
        ("Five-hop endpoint share", "n5_matched_endpoints", "n5_predictions"),
        ("Five-hop witnessed-path share", "n5_supported", "n5_predictions"),
    ):
        rates = [100 * r[num] / r[den] for r in (a, c, b)]
        stats.append([label, *[f"{v:.2f}%" for v in rates], f"{rates[-1] - rates[0]:+.2f} pp", "–"])
    table("Production metric|M48 replay|M50 replay|M57 split|M57 − M48|Relative", stats)
    add("""The denominator is 1,412 unique production caller–callee pairs observed across six repositories. The direct improvement consists of 116 newly recovered pairs and 12 lost pairs. Unwitnessed direct exports grew by 13 even as their fraction fell. The five-hop improvement reflects 911 fewer unwitnessed destinations. Runtime witnesses are incomplete, so an unwitnessed prediction remains unclassified.

The milestone numbers in this document are Git history numbers. The charter’s five work packages begin with the governance changes at M49. M42–48 had already been used for evidence and earlier controls.""")
    assert old["closed"] == 669 and new["closed"] == 716


def comparisons():
    add("""## 1. How to read the experiments

Each project has four M50 runs and one M57 pilot. The 30 current runs have settled global publications, zero global budget exhaustions and zero local slices. The comparison also uses six archived M48 control outputs. The full source trees include tests. The production view removes an edge when either endpoint belongs to test code. The all-files view keeps both endpoints. Neither is an independently rebuilt library-only tree.

- **M48 replay** used the earlier global solver, the receiver-binding intervention and recorded DeepSeek choices. It is the historical point of comparison.
- **M50 B** runs the native global base. **H** adds static routed seeds. **S2** uses the recorded first-ranked static source selection. **M50 replay** uses recorded DeepSeek selections with the same native engine.
- **M57 split** reuses that source policy with the opt-in fixpoint plan, versioned provenance contexts, structural verification and the receiver proof. Each solver determines which open anchors are available. Equal decision tables do not guarantee equal admissions.
- The two M50 selectors are the cleanest available comparison of earlier selection policies. The new Pyxis-0 with inheritance tie resolution, the live Pyxis-LLM and the collapsed controls have a separate evaluation pending.""")
    for view in ("Production", "All"):
        add(
            "### "
            + ("Production endpoints" if view == "Production" else "All files, including tests")
        )
        rows = []
        for arm, name in A.items():
            r = cg(arm, N, view)
            rows.append(
                [
                    name,
                    *select(r, "observed hits exact_hits exports unsupported"),
                    pct(r["hits"], r["observed"]),
                    pct(r["hits"], r["exports"]),
                    f"{r['exports'] / r['hits']:.3f}",
                ]
            )
        table(
            "Run|Observed|Hits|Exact hits|Exports|Unwitnessed|Recall|Witnessed share|Exports per hit",
            rows,
        )
    add("""**What the comparison establishes.** M50 replay beats S2 by 14 witnessed production pairs while exporting 36 fewer pairs. Their exact-supported hits tie at 759. H also reaches 759. The gain from 628 to 759 is shared across these native treatments. It cannot be credited to a new model request or to a fresh verification contract.

M57 versus M50 replay loses four production hits and removes 12 unwitnessed direct exports. Across all files the pilot loses 15 hits and five exact hits. The two changes deserve separate investigation. M50 and M57 differ in several solver features, so the effect of the provenance bit alone still needs an isolated ablation.""")
    add("## 2. Where production recall moved")
    rows = []
    for uid, name in N.items():
        views = [cg(a, [uid]) for a in A]
        r = views[-1]
        rows.append(
            [
                name,
                r["observed"],
                *[q["hits"] for q in views],
                r["gained"],
                r["lost"],
                f"{r['hits'] - views[0]['hits']:+d}",
                pct(r["hits"], r["observed"]),
            ]
        )
    table("Project|Observed|M48|B|H|S2|M50 replay|M57|New|Lost|Net|M57 recall", rows)
    rows = []
    for uid, name in N.items():
        a, b = cg("prior", [uid]), cg("split", [uid])
        rows.append(
            [
                name,
                a["exact_hits"],
                b["exact_hits"],
                *select(b, "exports unsupported"),
                f"{b['unsupported'] - a['unsupported']:+d}",
                pct(b["hits"], b["exports"]),
                f"{b['exports'] / b['hits']:.3f}",
            ]
        )
    table(
        "Project|Old exact hits|M57 exact hits|M57 exports|Unwitnessed|Δ unwitnessed|Witnessed share|Exports per hit",
        rows,
    )
    add("""**Mezzanine adds 54 net hits**, just over half the aggregate gain. DiskCache adds 25, Arrow 17 and Furl 11. PyJWT is unchanged. WTForms loses three despite gaining one exact-supported hit. In the transition from M50 replay to M57, all four net losses come from Furl.

### Sensitivity to the project mix""")
    rows = []
    for title, ids in (
        ("All six", list(N)),
        ("Without Arrow", [u for u in N if u != 23]),
        ("Without Mezzanine", [u for u in N if u != 46]),
        ("Original anchors", [23, 41, 46]),
        ("Other three", [15, 17, 28]),
    ):
        a, b = cg("prior", ids), cg("split", ids)
        rows.append(
            [
                title,
                b["observed"],
                a["hits"],
                b["hits"],
                b["hits"] - a["hits"],
                b["exact_hits"] - a["exact_hits"],
                pct(b["hits"], b["observed"]),
                pct(b["hits"], b["exports"]),
                b["n5_unsupported"] - a["n5_unsupported"],
            ]
        )
    table(
        "Subset|Observed|Old hits|M57 hits|Δ hits|Δ exact|M57 recall|Direct share|Δ unwitnessed N5",
        rows,
    )
    delta = [cg("split", [u])["hits"] - cg("prior", [u])["hits"] for u in N]
    macro = lambda arm: statistics.mean(
        100 * cg(arm, [u])["hits"] / cg(arm, [u])["observed"] for u in N
    )
    loo = [sum(delta) - v for v in delta]
    add(
        f"""The equal-project mean recall moves from {macro("prior"):.2f}% to {macro("split"):.2f}%. Four projects improve, one ties and one falls. The median change is {statistics.median(delta):+.1f} hits per project. Leaving out any one project gives a gain of {min(loo)} to {max(loo)} hits. A two-sided exact sign-flip check on the sum of the six paired hit differences gives p = {signflip(delta)} across 64 assignments. This is descriptive, with no adjustment for exploratory comparisons. The six projects are development data. No held-out generalization claim follows."""
    )


def reach():
    add("""## 3. Longer paths and the cost of extra edges

Each observed caller is a starting point. We traverse up to the indicated depth, then exclude the caller itself and its already observed one-hop destinations from both answer sets. Counts are distinct start–destination pairs. A destination match requires an endpoint in the observed graph. A stricter supported path requires that every edge on some predicted path was observed. An exact-supported path additionally requires exact support for each of those edges. These are graph paths assembled from finite traces, without a claim that the entire path ran in one stack.""")
    rows = []
    for depth in (3, 5):
        k = "n" + str(depth) + "_"
        for arm, name in A.items():
            r = cg(arm)
            items = [
                r[k + s]
                for s in (
                    "reference",
                    "predictions",
                    "matched_endpoints",
                    "supported",
                    "exact_supported",
                    "unsupported",
                )
            ]
            ref, n, match, s, _, _ = items
            rows.append([f"{depth} · {name}", *items, pct(match, n), pct(s, n), pct(s, ref)])
    table(
        "Depth · run|Observed|Predicted|Matched|Supported|Exact path|Unwitnessed|Endpoint share|Supported share|Supported recall",
        rows,
    )
    rows = []
    for uid, name in N.items():
        a, b, c = [cg(arm, [uid]) for arm in ("prior", "O2", "split")]
        rows.append(
            [
                name,
                a["n5_unsupported"],
                b["n5_unsupported"],
                c["n5_unsupported"],
                f"{c['n5_unsupported'] - a['n5_unsupported']:+d}",
                *select(c, "n5_supported n5_predictions"),
                pct(c["n5_matched_endpoints"], c["n5_predictions"]),
                pct(c["n5_supported"], c["n5_predictions"]),
            ]
        )
    table(
        "Production|Old unwitnessed|M50|M57|Δ vs old|M57 supported|M57 predicted|Endpoint share|Supported share",
        rows,
    )
    add("""The aggregate hides an exception. Mezzanine adds 430 unwitnessed destinations over the historical run. DiskCache removes 668 and Arrow removes 381. Moving from M50 to M57 cuts 83 unwitnessed destinations, 75 of them in Mezzanine, at the cost of three supported destinations. This is a reason to inspect the actual changed paths before attributing the improvement to any one mechanism.

### All-files five-hop comparison""")
    data = []
    for arm, name in A.items():
        r = cg(arm, N, "All")
        data.append(
            [
                name,
                *select(
                    r,
                    "n5_reference n5_predictions n5_matched_endpoints n5_supported n5_exact_supported n5_unsupported",
                ),
                pct(r["n5_supported"], r["n5_predictions"]),
            ]
        )
    table("Run|Observed|Predicted|Matched|Supported|Exact path|Unwitnessed|Supported share", data)


def sound():
    add("""## 4. Runtime inclusion and exit safety

Two separate CPython processes recorded profile and monitoring observations for each project. The main audit uses only coordinates and type labels agreed on in passing test-call phases. It excludes collection, setup, teardown and failed calls. The observer runs are paired measurements of the same tests, so the counts below are per project, without doubling them.""")
    rows = []
    for c in SNAP["captures"]:
        uid = c["uid"]
        a = inc("Native", [uid], "All")
        rows.append(
            [
                N[uid],
                *select(c, "collected passed failed"),
                c["collected"] - c["passed"] - c["failed"],
                *select(a, "sites covered closed raw_flags closed_violations exits dead"),
                str(c["original_match"]) + "/2",
            ]
        )
    t = pool("captures")
    a = inc("Native", N, "All")
    rows.append(
        [
            "Total",
            *select(t, "collected passed failed"),
            t["collected"] - t["passed"] - t["failed"],
            *select(a, "sites covered closed raw_flags closed_violations exits dead"),
            str(t["original_match"]) + "/12",
        ]
    )
    table(
        "Project|Collected|Passed|Failed|Other|Coordinates|Covered|Closed|Raw flags|Residual|Exits|Dead|Digest matches",
        rows,
    )
    add("""The twelve accepted captures match the earlier interpreter versions, observer modes, pytest versions, outcomes and collection sizes. Removing the extra identity fields reproduces eleven historical raw digests. Mezzanine monitoring differs. Its fresh observations enter the comparison with the other observer under the same intersection rule. PyJWT needed a repeat capture to restore comparable test outcomes. Three Furl cases involving host, network location and URL normalization and one Mezzanine thumbnail case failed in the project suites. These are distinct from the analyzer test suite.

Raw flags compare concrete labels to inferred types. Residual flags remain after checking the observed class object or the file binding. No blanket exception is made for a metaclass suffix. A closed prediction is one with a nonempty type set and no marked open boundary. “Covered” counts sites with usable labels and a nonempty prediction. Open misses are places where known alternatives fail to cover all observations but unknown alternatives are still possible.""")
    rows = []
    for view in ("Production", "All"):
        for label, title in (
            ("Earlier", "Earlier"),
            ("Guarded", "Guarded"),
            ("Native50", "M50"),
            ("Native", "M57"),
        ):
            r = inc(label, N, view)
            rows.append(
                [
                    view + " · " + title,
                    *select(r, "sites covered"),
                    pct(r["covered"], r["sites"]),
                    *select(r, "closed raw_flags closed_violations hits open_misses exits dead"),
                ]
            )
    table(
        "View · replay|Sites|Covered|Coverage|Closed|Raw flags|Residual|Fully included|Open misses|Exits|Dead",
        rows,
    )
    add("### What happened to the original 60 production coordinates")
    rows = []
    for uid, name in [*N.items(), (0, "Total")]:
        ids = [uid] if uid else N
        b = pool("bridge", ids, view="Production")
        earlier, guarded, latest = [inc(k, ids) for k in ("Earlier", "Guarded", "Native")]
        rows.append(
            [
                name,
                earlier["closed"],
                guarded["closed"],
                latest["closed"],
                f"{latest['closed'] - guarded['closed']:+d}",
                *select(b, "withdrawn closed open absent"),
                latest["closed_violations"],
                latest["dead"],
            ]
        )
    table(
        "Project|Earlier|Guarded|M57|Δ vs guard|Original losses|Reclosed|Still open|Absent|Residual|Dead",
        rows,
    )
    allb = pool("bridge", view="All")
    now = inc("Native")
    assert now["closed_violations"] == 0 and now["dead"] == 0
    add(f"""The pilot recovers **10/60 (16.67%)** of the original production coordinates. Another 47 remain open and three have no prediction. The net count of 716 is 13 short of the earlier 729. Across all files {allb["closed"]} of {allb["withdrawn"]} original losses reclose, {allb["open"]} remain open and {allb["absent"]} are absent. Reapplying the historical permissive publication rule would yield {inc("Counterfactual")["closed"]} production closures. Those extra claims lack the required support and are excluded from the result.

### Six concrete production sites from the earlier audit

The charter describes five binding examples and lists the WTForms protocol separately. The paired replay finds six affected production coordinates. The table shows what the actual client can currently claim.""")
    table(
        "Coordinate|Earlier prediction|M57 known alternatives, abbreviated|Boundary",
        [
            ["Cache._sql · self", "str", "Cache", "Open"],
            ["Arrow.__getattr__ · self", "str", "Arrow and a subclass", "Open"],
            [
                "Arrow._get_frames · cls",
                "Arrow instance",
                "type[Arrow] and a subclass object",
                "Open",
            ],
            [
                "DateTimeParser._generate_choice_re · choices",
                "DateTimeParser",
                "tuple only",
                "Open",
            ],
            ["BaseForm.__contains__ · name", "list", "str", "Open"],
            ["furl.__unicode__ · self", "str", "No separate prediction for this alias", "Absent"],
        ],
    )
    add("""**Safety is ahead of closure.** Four rows now include the expected kind of argument. The parser still lacks observed list and dictionary-view alternatives. The alias lacks an independent type record. None of these six rows is a recovered closed prediction. This explains why the zero production residual count alone cannot establish full recovery.

Two test-local Furl class objects still carry a lexical spelling discrepancy. CPython reports a name starting with "test_furl" while the prediction starts with "tests.test_furl". Both are named tester inside test_interface, once under TestFragmentCompositionInterface and once under TestQueryCompositionInterface. The strict auditor keeps these two flags. The all-files gate therefore remains open. The next check must establish the defining file and lexical owner independently before accepting any alias.""")


def workload():
    add("""## 5. Work performed and where seeds stop

The table reports process CPU seconds for the global solve harness. Timings include preparation of its agent and extraction of outputs. The workers ran concurrently with other experiments and were not randomized timing trials. Wall time is the sum of solver durations, not elapsed campaign time.""")
    rows = []
    for arm, name in list(A.items())[1:]:
        r = pool("work", arm=arm)
        times = [s["cpu_s"] for s in SNAP["work"] if s["arm"] == arm]
        rows.append(
            [
                name,
                f"{r['cpu_s']:.1f}",
                f"{statistics.median(times):.1f}",
                f"{max(times):.1f}",
                f"{r['wall_s']:.1f}",
                *select(r, "attempted accepted methods published"),
            ]
        )
    table(
        "Run|CPU s|Median CPU s|Max CPU s|Sum wall s|Seed rows|Native accepts|Source rows|At raw site",
        rows,
    )
    rows = []
    for uid, name in [*N.items(), (0, "Total")]:
        r = pool("work", [uid] if uid else N, arm="split")
        rows.append(
            [
                name,
                *select(
                    r,
                    "files stmts eligible_frames active_speculative mixed_frames provenance_routes structural_queries houdini_kept proved",
                ),
            ]
        )
    table(
        "M57 · project|Files|IR statements|Eligible frames|Speculative|Mixed|Routes|Stage 1 queries|Kept|Receiver proofs",
        rows,
    )
    add("""Of 194 recorded source proposals matched in the M57 pilot, 189 have a corresponding raw target at the same IR statement (97.42%). A matching edge may already have independent support. It does not establish an additional observed pair. The full injector also processes static fallback requests, which explains the different totals for native admissions and matched source rows. The 17 mixed frames identify places where the two provenance contexts can actually separate callers. A kept structural hypothesis is an intermediate result. It does not count as an extra exact-supported edge. The pilot used no newly generated class envelopes or semantic roles.

## 6. Selector evidence and the next live evaluation

### Historical controls on matched ambiguous sites

M45–48 matched each of 366 scheduled requests to a source expression. There were 236 ambiguous menus. The runtime comparison was restricted to the exact expression, avoiding accidental credit for another call from the same function.""")
    table(
        "Selector|Exact expression matches / 236|Rate|Outside Arrow / 213|Rate|Global hits|Exact hits",
        [
            [name, hit, pct(hit, 236), other, pct(other, 213), g, 628]
            for name, hit, other, g in (
                ("First static rank", 46, 45, 756),
                ("Inheritance tie rule", 54, 45, 760),
                ("Earlier DeepSeek", 114, 105, 774),
            )
        ],
    )
    add("""The earlier model leads the inheritance control by 60 exact-expression matches and 14 production graph hits, with zero exact-hit advantage. The inheritance rule was designed after examining Arrow. Across 17 Arrow sites it recovered the model’s choices. The original dispatch stress test gave 2,494 matches in 2,720 equally weighted class cases, but only two matches in 34 English-default cases. Receiver frequencies matter.

### M59 source directory""")
    inventory = json.loads((PUB / "fixpoint_directory.json").read_text())
    rows = []
    for uid, name in N.items():
        items = inventory[str(uid)]["directory"]["rows"]
        fixture = lambda q: any(x == "tests" or x.startswith("test_") for x in q.split("."))
        rows.append(
            [
                name,
                len(items),
                sum(len(t["choices"]) > 1 for t in items),
                sum(fixture(t["choices"][0]) for t in items),
                sum(any(map(fixture, t["extras"])) for t in items),
                sum(any(not fixture(q) for q in t["extras"]) for t in items),
                sum(t["static"]["rank"] > 1 for t in items),
            ]
        )
    rows.append(["Total", *[sum(r[i] for r in rows) for i in range(1, 7)]])
    assert rows[-1][1:] == [630, 292, 5, 41, 3, 22]
    table(
        "Project|Sites|Multiple choices|Fixtures only|Extra fixture names|Production overflow|Tie changes",
        rows,
    )
    add("""The new directory has 625 menus with a production candidate and five fixture-only menus. It differs from the older 366-site panel. Fixture names make the missing WTForms implementations discoverable. This has three further tests before it counts as a recovered edge. The selector must choose a compatible symbol, the solver must admit and publish it, and the publication must match an observation. Fixture-only successes do not increase production recall.

## 7. Test, inference and budget ledger

- The clean M58 checkout passed **4,825 tests**, up 262 from the M41 total of 4,563. The two skipped adapter tests require independently staged DyPyBench PASS inputs. The golden probe assertions remain in force. The boundary audit passed 468 files.
- The clean replay reproduced the earlier 756, 760 and 774 direct hit counts. The M59 change passed 521 focused tests, including 13 prompt and accounting tests. Focused and full counts overlap and must not be added together.
- The collapsed control passed four pairing tests. They check that identical proposals reach admission, the single-layer rederivation is real, and a later protected run reproduces its answer. Benchmark-level safety separation is pending.""")
    table(
        "Provider measure through this snapshot|Value",
        [
            ["Provider attempts, historical / new", "1,500 / 0"],
            ["Complete / truncated", "1,492 / 8 (0.53% truncated)"],
            ["Input / output tokens", "1,263,342 / 118,021"],
            ["Input cache hits", "417,253 (" + pct(417253, 1263342) + ")"],
            ["Estimated historical charges", "$0.199572729"],
            ["Historical conservative charge bound", "$0.397955418"],
            ["Reserved for unavailable earlier accounting", "$30.00"],
            ["Combined hard limit", "$50.00"],
            ["Conservative headroom", "$19.602044582"],
            ["Review interval", "$3.00"],
        ],
    )
    add("""The reserve is a safeguard against unknown earlier usage. Estimated charges come from reported token usage and the saved rate table. They are separate from an invoice or a provider balance. The live targets are at least 55% input-cache reuse, compact structured output, zero truncations and logged tail latency. Historical usage does not establish that these targets have been reached.

## 8. Promotion decision and next work""")
    table(
        "Requirement|Current evidence|Decision",
        [
            [
                "Production closed-type and exit safety",
                "0 residual closed flags and 0 / 1,088 dead exits",
                "Pass on these observations",
            ],
            ["All-files safety", "2 residual Furl tester flags and 0 / 2,742 dead exits", "Open"],
            ["Restore the original coordinates", "10 of 60 reclosed, 47 open and 3 absent", "Open"],
            [
                "Native graph improvement",
                "104 additional direct hits and 131 more exact hits vs historical replay",
                "Observed",
            ],
            [
                "Marginal exact lift vs strong static",
                "M50 replay and S2 tie at 759. New integrated arms pending",
                "Unproven",
            ],
            [
                "Lower graph cost at both depths",
                "Higher direct share but 13 additional unwitnessed direct pairs",
                "Mixed",
            ],
            [
                "DynMicro-160",
                "Historical 504 TP, 8 FP, 0 FN, 99.21% whole-graph F1. Static tie",
                "Fresh runs pending",
            ],
            [
                "Negative reachability and collapsed safety",
                "Paired control tested only on fixtures",
                "Unproven",
            ],
            ["57 projects and unseen cohorts", "Conditional on the preceding checks", "Held"],
        ],
    )
    add("""### Work in priority order

1. Check Furl lexical class identity against a file-backed witness and trace the four lost Furl graph hits. Improve alias and argument evidence. Keep unsupported types open.
2. Run an identical-source, identical-budget matrix for B, U, Pyxis-0, Pyxis-LLM, both collapsed controls and three component removals. Require equal proposal receipts before comparing collapsed and protected results.
3. Recheck all six CPython projects and DynMicro-160 with local refinement, verification and conditional seeding enabled together. Measure new exact support, abstentions, held-out transfer, direct and five-hop witnessed shares, and false silences. A missed result due to a solver cutoff must be separated from a missing or rejected model proposal.
4. Promote only if the integrated comparison meets safety, exact lift, recall and precision requirements. Preserve negative results and defer the 57-project run if any gate remains unmet.

## 9. Sources and reproduction

This is a dated research checkpoint. The immutable comparison inputs precede the next live requests. All project counts use distinct pairs within a project and are added across projects. Results can be checked with the published aggregates without API access.

- [M60 aggregate measurements](fixpoint_m60.json) and [M59 planning directory](fixpoint_directory.json)
- [Earlier matched direct counts](inheritance_direct.csv), [longer paths](inheritance_indirect.csv) and [exact-position audit](position_scores.csv)
- [Earlier runtime cases](runtime_witness_sites.csv), [metaclass audit](class_identity.csv) and [prior progress report](PYXIS_V3_1_PROGRESS_2026_12_31.md)
- [Cost ledger](../../api_cost_ledger.csv), [research notebook](../../RESEARCH_NOTEBOOK.md) and [trust boundary ledger](../../TCB_DECOUPLING_LEDGER.md)
- [Source checkpoint before this report](https://github.com/lkgv/PythonStAn/tree/d7571cd347cf6024a79f19a2389d4f50e301b03f) and the separate [Pyxis 2](https://github.com/lkgv/PythonStAn/tree/pyxis-2) and [Pyxis 3](https://github.com/lkgv/PythonStAn/tree/pyxis-3) histories.

From the pyxis-3.1 repository root, use the following commands to validate counts and re-render the document.

~~~bash
python -m scripts.v31.fp_progress
python -m scripts.v31.fp_snapshot_report
~~~

The first command checks arithmetic, set bounds and historical baselines. The second produces this Markdown from the published files. Full native replay also requires the pinned projects and observer outputs. The public snapshot omits raw test traces, private response envelopes and credentials.""")


def render():
    P.clear()
    headline()
    comparisons()
    reach()
    sound()
    workload()
    return "\n".join(P)


if __name__ == "__main__":
    OUT.write_text(render())
    print(OUT.name, OUT.stat().st_size)
