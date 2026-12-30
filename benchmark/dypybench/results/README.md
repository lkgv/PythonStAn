# DyPyBench PASS-cohort evaluation

The archived benchmark uses the 44 projects that both appear in the local
50-project registry and passed the deployment. The staged snapshots pin each
source checkout and observation artifact. This run covers eight presets under
Conda Python 3.12.16. [Input inventory](../README.md) ·
[Trace normalization](../trace_normalization.md)

## Archived call-graph observations

| Preset | OK | Macro recall | Edge-weighted recall | Closed misses | Median wall (s) | P95 wall (s) | Median peak RSS (MiB) | Median tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Target-0 | 44/44 | 15.26% | 18.95% | 0 | 1.05 | 12.46 | 52.0 | 0 |
| Target-1A | 44/44 | 11.43% | 13.77% | 0 | 0.81 | 5.60 | 45.2 | 0 |
| Target-1B | 44/44 | 15.26% | 18.95% | 0 | 1.72 | 14.61 | 52.2 | 0 |
| Target-2A | 44/44 | 15.26% | 18.95% | 0 | 2.36 | 24.27 | 52.5 | 46,104 |
| Target-2B | 44/44 | 15.26% | 18.95% | 0 | 1.87 | 14.13 | 52.4 | 0 |
| Target-2C | 44/44 | 15.26% | 18.95% | 0 | 1.68 | 13.75 | 52.4 | 264 |
| Target-Full | 44/44 | 15.26% | 18.95% | 0 | 2.47 | 24.46 | 52.5 | 46,296 |
| Pure-LLM | 44/44 | 0.00% | 0.00% | — | 0.06 | 0.47 | 44.2 | 43,850 |

All 352 cases completed. All 308 audited cases reported zero closed misses.
Target-Full matched 2,384 of 12,583 observed pairs and retained open evidence
for the remaining 10,199. Its recall matched Target-0 and Target-1B on each
project. Target-2A, Target-2B, and Target-2C also matched Target-1B on each
project in this fixture run. Target-1A matched 1,733 pairs, with 25 projects
showing a different recall from Target-1B.

Macro recall weights projects equally. Edge-weighted recall divides the sum of
matched caller–callee pairs by the sum of observed pairs across successful
projects. The reference includes 12,583 distinct project-local pairs. Misses
with open evidence remain in both recall denominators. Pure-LLM uses the
fixture model and has no trusted closure audit. The zeros in its
`closed_fn_bugs` CSV column are a placeholder.

The archived graphs contain zero runtime type observations, so the type
recall and coverage fields are blank. Direct comparison with a live LLM
requires another run with a shared model and accounting policy.

## Resource use

Each project and preset ran in a separate Linux worker with a 240-second
wall-clock limit, a 2 GiB virtual-address-space limit, and a fixed
`PYTHONHASHSEED` of zero. The launcher used up to eight workers. Each case
had a cap of 12 refinement queries and a fresh 50,000-token ledger. The
package's general-purpose query cap is 500. The measured wall times include
analysis and scoring inside the worker. The execution receipt also covers
process startup and truth loading. Each worker reports its own peak RSS.
P95 is the nearest-rank percentile. Token counts belong to local fixture
replay. [Run command](../README.md#reproduce-the-offline-cohort)

Target-Full's median paired wall time was 0.39 seconds above Target-1B.
Its per-project stage time medians were 0.64 seconds for the global solver,
0.82 ms for SMT, and 0.10 seconds for the LLM stage. The observed wall time
peaked at 66.38 seconds for akshare in Target-1A, and the highest observed RSS
was 341.2 MiB for akshare in Target-Full. In the earlier run under the same
limits, akshare's Target-2A and Target-Full spent 177.96 and 142.19 seconds
in the LLM stage. Detecting oversized clue packs against an empty private
cache lowered those measurements to approximately 0.10 seconds each. The
call-graph recall, closure counts, and replay tokens matched the earlier run
across all 352 cases.

[Per-case CSV](cohort.csv) · [Execution receipts and environment](execution.json)

![Wall time, peak RSS, and replay tokens by discovered Python LOC](resource_scaling.png)

## Precision review and external comparisons

The 100 call-edge cards cover three project size strata and retain both
independent labels as unreviewed. Manual precision and inter-rater agreement
require completed reviewer annotations. [Call-edge review cards](call_edge_review_cards.md)

The separate runtime-type pilot executes the deployed tests for schedule and
PickleDB in isolation. It provides observed type metrics for those two
projects. The pilot uses its newly collected call traces as well, so its
recall denominators differ from the archived call-graph evaluation. All 16
pilot cases completed and the trusted modes recorded zero closed misses after
the return-boundary fix. The affected runtime types remain open gaps.
[Runtime type pilot](runtime_type_pilot.md)

The type pilot also supplies six unreviewed prediction cards at observed
coordinates. The annotation scorer accepts independent reviewer columns and
calculates decisive-label precision and Cohen's κ when the denominators permit.
[Type review cards and method](type_review_cards.md) · [Annotation scorer](score_manual_review.py)

PyCG has a 44-project execution table and an aligned observed-edge comparison
on the projects both tools completed. PoTo+ and PoToCG ran a library-only
native pilot. Type4Py ran locally on staged files from three projects, with
paired runtime-type measurements on the two pilot projects. These runs provide
different success sets and entry scopes. A four-baseline, full-cohort common
comparison and a live-model ablation remain outstanding.
[PyCG and PoTo results](external_baselines/README.md) ·
[Type4Py results](type4py/README.md)
