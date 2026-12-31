"""Assemble the M60 report from the public archive and its formatting helpers."""
from __future__ import annotations

import json
import statistics
from scripts.v31.fp_snapshot_parts import (
    A, N, OUT, PUB, SNAP, Document, inc, pct, pool, select,
    headline, comparisons, production, cohorts, reach, paths,
)

def captures(doc):
    doc.add("""## 4. Runtime inclusion and exit safety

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
    doc.table(
        "Project|Collected|Passed|Failed|Other|Coordinates|Covered|Closed|Raw flags|Residual|Exits|Dead|Digest matches",
        rows,
    )
    doc.add("""The twelve accepted captures match the earlier interpreter versions, observer modes, pytest versions, outcomes and collection sizes. Removing the extra identity fields reproduces eleven historical raw digests. Mezzanine monitoring differs. Its fresh observations enter the comparison with the other observer under the same intersection rule. PyJWT needed a repeat capture to restore comparable test outcomes. Three Furl cases involving host, network location and URL normalization and one Mezzanine thumbnail case failed in the project suites. These are distinct from the analyzer test suite.

Raw flags compare concrete labels to inferred types. Residual flags remain after checking the observed class object or the file binding. No blanket exception is made for a metaclass suffix. A closed prediction is one with a nonempty type set and no marked open boundary. “Covered” counts sites with usable labels and a nonempty prediction. Open misses are places where known alternatives fail to cover all observations but unknown alternatives are still possible.""")


def coverage(doc):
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
    doc.table(
        "View · replay|Sites|Covered|Coverage|Closed|Raw flags|Residual|Fully included|Open misses|Exits|Dead",
        rows,
    )


def withdrawals(doc):
    doc.add("### What happened to the original 60 production coordinates")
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
    doc.table(
        "Project|Earlier|Guarded|M57|Δ vs guard|Original losses|Reclosed|Still open|Absent|Residual|Dead",
        rows,
    )
    allb = pool("bridge", view="All")
    now = inc("Native")
    assert now["closed_violations"] == 0 and now["dead"] == 0
    doc.add(f"""The pilot recovers **10/60 (16.67%)** of the original production coordinates. Another 47 remain open and three have no prediction. The net count of 716 is 13 short of the earlier 729. Across all files {allb["closed"]} of {allb["withdrawn"]} original losses reclose, {allb["open"]} remain open and {allb["absent"]} are absent. Reapplying the historical permissive publication rule would yield {inc("Counterfactual")["closed"]} production closures. Those extra claims lack the required support and are excluded from the result.

### Six concrete production sites from the earlier audit

The charter describes five binding examples and lists the WTForms protocol separately. The paired replay finds six affected production coordinates. The table shows what the actual client can currently claim.""")


def examples(doc):
    doc.table(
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
    doc.add("""**Safety is ahead of closure.** Four rows now include the expected kind of argument. The parser still lacks observed list and dictionary-view alternatives. The alias lacks an independent type record. None of these six rows is a recovered closed prediction. This explains why the zero production residual count alone cannot establish full recovery.

Two test-local Furl class objects still carry a lexical spelling discrepancy. CPython reports a name starting with "test_furl" while the prediction starts with "tests.test_furl". Both are named tester inside test_interface, once under TestFragmentCompositionInterface and once under TestQueryCompositionInterface. The strict auditor keeps these two flags. The all-files gate therefore remains open. The next check must establish the defining file and lexical owner independently before accepting any alias.""")


def workload(doc):
    doc.add("""## 5. Work performed and where seeds stop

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
    doc.table(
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
    doc.table(
        "M57 · project|Files|IR statements|Eligible frames|Speculative|Mixed|Routes|Stage 1 queries|Kept|Receiver proofs",
        rows,
    )


def controls(doc):
    doc.add("""Of 194 recorded source proposals matched in the M57 pilot, 189 have a corresponding raw target at the same IR statement (97.42%). A matching edge may already have independent support. It does not establish an additional observed pair. The full injector also processes static fallback requests, which explains the different totals for native admissions and matched source rows. The 17 mixed frames identify places where the two provenance contexts can actually separate callers. A kept structural hypothesis is an intermediate result. It does not count as an extra exact-supported edge. The pilot used no newly generated class envelopes or semantic roles.

## 6. Selector evidence and the next live evaluation

### Historical controls on matched ambiguous sites

M45–48 matched each of 366 scheduled requests to a source expression. There were 236 ambiguous menus. The runtime comparison was restricted to the exact expression, avoiding accidental credit for another call from the same function.""")
    doc.table(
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
    doc.add("""The earlier model leads the inheritance control by 60 exact-expression matches and 14 production graph hits, with zero exact-hit advantage. The inheritance rule was designed after examining Arrow. Across 17 Arrow sites it recovered the model’s choices. The original dispatch stress test gave 2,494 matches in 2,720 equally weighted class cases, but only two matches in 34 English-default cases. Receiver frequencies matter.

### M59 source directory""")


def directory(doc):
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
    doc.table(
        "Project|Sites|Multiple choices|Fixtures only|Extra fixture names|Production overflow|Tie changes",
        rows,
    )
    doc.add("""The new directory has 625 menus with a production candidate and five fixture-only menus. It differs from the older 366-site panel. Fixture names make the missing WTForms implementations discoverable. This has three further tests before it counts as a recovered edge. The selector must choose a compatible symbol, the solver must admit and publish it, and the publication must match an observation. Fixture-only successes do not increase production recall.

## 7. Test, inference and budget ledger

- The clean M58 checkout passed **4,825 tests**, up 262 from the M41 total of 4,563. The two skipped adapter tests require independently staged DyPyBench PASS inputs. The golden probe assertions remain in force. The boundary audit passed 468 files.
- The clean replay reproduced the earlier 756, 760 and 774 direct hit counts. The M59 change passed 521 focused tests, including 13 prompt and accounting tests. Focused and full counts overlap and must not be added together.
- The collapsed control passed four pairing tests. They check that identical proposals reach admission, the single-layer rederivation is real, and a later protected run reproduces its answer. Benchmark-level safety separation is pending.""")


def ledger(doc):
    doc.table(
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
    doc.add("""The reserve is a safeguard against unknown earlier usage. Estimated charges come from reported token usage and the saved rate table. They are separate from an invoice or a provider balance. The live targets are at least 55% input-cache reuse, compact structured output, zero truncations and logged tail latency. Historical usage does not establish that these targets have been reached.

## 8. Promotion decision and next work""")


def promotion(doc):
    doc.table(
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
    reproduction(doc)


def reproduction(doc):
    doc.add("""### Work in priority order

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
    doc = Document()
    headline(doc)
    comparisons(doc)
    production(doc)
    cohorts(doc)
    reach(doc)
    paths(doc)
    captures(doc)
    coverage(doc)
    withdrawals(doc)
    examples(doc)
    workload(doc)
    controls(doc)
    directory(doc)
    ledger(doc)
    promotion(doc)
    return "\n".join(doc.parts)


if __name__ == "__main__":
    OUT.write_text(render())
    print(OUT.name, OUT.stat().st_size)
