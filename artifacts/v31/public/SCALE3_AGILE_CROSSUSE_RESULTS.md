# Pyxis 3.1 · What did cross-use reasoning add to VerifyGate?

**S6D20 · Development results from the snapshot started 1 January 2027, 20:46 UTC**

**Four fresh Full comparisons gained 112 observed caller–target pairs while exporting 218 fewer pairs.** At the same number of offers, the guided policy improved recall from 86.08% to 91.04% and witnessed share from 36.89% to 40.70%. The complete Exact and Joint sets were unchanged. These four projects were the first with both arms scored. They do not include Celery or Supervisor.

The nine-project selection study and the four-project solver comparison answer different questions. DeepSeek nominated 502 more observed pairs across nine projects. The solver result measures new and removed pairs after verification, overlap with earlier advice and native graph export. Only the new allocation layer is independent in this comparison. Earlier guidance remains shared by the two arms.

All 48 blind projects remain sealed. DynMicro is frozen. No promotion or superiority claim on unseen code follows from this checkpoint.

## 1. Fresh end-to-end solves on four projects

| Project | Offers each | Observed | Guided hits | Guided exports | Static hits | Static exports | Gained | Lost | Exact each | Joint each |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DiskCache | 130 | 303 | 278 | 495 | 276 | 543 | 2 | 0 | 195 | 194 |
| WTForms | 131 | 248 | 200 | 481 | 191 | 495 | 9 | 0 | 48 | 29 |
| Lektor | 772 | 1,365 | 1,287 | 2,686 | 1,198 | 2,806 | 98 | 9 | 765 | 752 |
| Mezzanine | 198 | 339 | 288 | 1,382 | 276 | 1,418 | 13 | 1 | 195 | 189 |
| **Total** | 1,231 | 2,255 | 2,053 | 5,044 | 1,941 | 5,262 | 122 | 10 | 1,203 | 1,164 |

Across these four projects, 122 observed pairs occurred only in guided exports, 10 only in static exports and 1,931 in both. There were 229 guided-only and 447 static-only exported pairs including unwitnessed edges. The observed recall difference was +4.97 percentage points. Witnessed share changed by +3.81 points. Lektor accounts for 89 of 112 net hits. All three smaller projects also improved.

Each cell rebuilt the solver from source, used the normal local refinement scheduler with K = 200, settled, and passed receipt checks. The source, frame and type-table hashes match between arms within each project. Current receipts must agree with native calls at the exact statement, and an Exact receipt needs an independent anchor. No guidance-dependent Exact or Joint addition survived this test.

| Project | Guided recall | Static recall | Guided share | Static share | Guided solver s | Static solver s | Guided witness s | Static witness s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DiskCache | 91.75% | 91.09% | 56.16% | 50.83% | 141.25 | 140.87 | 9.25 | 5.85 |
| WTForms | 80.65% | 77.02% | 41.58% | 38.59% | 63.81 | 63.71 | 8.44 | 6.21 |
| Lektor | 94.29% | 87.77% | 47.92% | 42.69% | 197.23 | 195.59 | 17.24 | 17.44 |
| Mezzanine | 84.96% | 81.42% | 20.84% | 19.46% | 119.88 | 118.14 | 7.18 | 6.71 |

Times are process CPU seconds. Witness time is a component of solver time. Variations in individual timings are descriptive. Precomputing menus and waiting for model responses are outside the solver timer. All four comparisons use the same fresh engine snapshot. Allocate receives only the per-project offer count for this intervention and can choose different sites and widths. It shares earlier role, seed, property and producer choices with the guided run. The completely model-free Allocate and P0 comparisons require the unified engine.

### How much did additional scanning buy?

| Project | Arm | Offers | Hits | Exports | Share | Net hits vs Skip | Net exports | Solver s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| WTForms | Skip | 0 | 165 | 437 | 37.76% | 0 | 0 | 66.69 |
| WTForms | Allocate | 131 | 191 | 495 | 38.59% | 26 | 58 | 63.71 |
| WTForms | Model | 131 | 200 | 481 | 41.58% | 35 | 44 | 63.81 |
| WTForms | Scan | 439 | 220 | 781 | 28.17% | 55 | 344 | 69.48 |
| Mezzanine | Skip | 0 | 262 | 1,330 | 19.70% | 0 | 0 | 134.81 |
| Mezzanine | Allocate | 198 | 276 | 1,418 | 19.46% | 14 | 88 | 118.14 |
| Mezzanine | Model | 198 | 288 | 1,382 | 20.84% | 26 | 52 | 119.88 |
| Mezzanine | Scan | 1,118 | 292 | 2,309 | 12.65% | 30 | 979 | 133.65 |

Skip removes the cross-use directions only. Scan sends all eligible directions to the verifier. On WTForms, Scan recovered 20 more observed pairs than the model and issued 308 extra offers. On Mezzanine, 920 extra offers bought four more observed pairs. The remaining projects lack a complete four-arm result at this cutoff. Full-system savings must use metered attempts including failed checks.

## 2. Why the model selected more useful candidates

A one-hop spelling often makes the correct method obvious. E4 instead groups related uses, identifies their possible producers and argument shapes, and asks for a small set of coherent receiver choices. An input based on production source and unassisted static evidence is frozen before voting. The independent static order favors construction, lexical receiver and hierarchy evidence. The model can abstain. Each project contributes the same number of final offers to each matched arm.

**E4 matched 2,102 of 3,842 offers (54.71%).** Allocate matched 1,600 (41.64%). The guided queue and static queue shared 2,688 decisions at pair level. Among the 1,154 exchanged positions, the guided side recovered 569 observed pairs and gave up 67. Eight projects improved and one tied. The two largest gains came from Celery and Lektor, together accounting for 381 of 502. Within the same source span the comparison was 2,078 versus 1,577.

| Project | Offers each | Guided hits | Static hits | Gained | Lost | Scan offers | Scan hits | Guided same span | Beyond S6Xg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Supervisor | 689 | 184 | 166 | 19 | 1 | 2,970 | 192 | 182 | 4 |
| PyJWT | 5 | 5 | 0 | 5 | 0 | 35 | 5 | 5 | 0 |
| DiskCache | 130 | 118 | 82 | 38 | 2 | 459 | 127 | 117 | 0 |
| Arrow | 54 | 48 | 44 | 6 | 2 | 174 | 70 | 46 | 0 |
| WTForms | 131 | 108 | 85 | 26 | 3 | 439 | 139 | 106 | 2 |
| Lektor | 772 | 547 | 374 | 188 | 15 | 4,363 | 596 | 541 | 14 |
| Celery | 1,824 | 963 | 755 | 251 | 43 | 13,893 | 1,083 | 953 | 29 |
| Furl | 39 | 39 | 39 | 0 | 0 | 108 | 52 | 39 | 0 |
| Mezzanine | 198 | 90 | 55 | 36 | 1 | 1,118 | 93 | 89 | 5 |
| **Total** | 3,842 | 2,102 | 1,600 | 569 | 67 | 23,559 | 2,357 | 2,078 | 54 |

### Selection sensitivity on the same frozen pool

| Queue | Offers | Observed | Observed per offer | Same span | Beyond S6P | Beyond S6Xg | Share of Scan hits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Core | 2,843 | 1,672 | 58.81% | 1,650 | 286 | 21 | 70.94% |
| AllocateCore | 2,843 | 1,446 | 50.86% | 1,431 | 247 | 29 | 61.35% |
| Model | 3,842 | 2,102 | 54.71% | 2,078 | 432 | 54 | 89.18% |
| Allocate | 3,842 | 1,600 | 41.64% | 1,577 | 298 | 32 | 67.88% |
| Wide | 4,048 | 2,150 | 53.11% | 2,125 | 448 | 59 | 91.22% |
| AllocateWide | 4,048 | 1,620 | 40.02% | 1,597 | 306 | 33 | 68.73% |
| Hash | 3,842 | 479 | 12.47% | 467 | 112 | 23 | 20.32% |
| Scan | 23,559 | 2,357 | 10.00% | 2,305 | 580 | 112 | 100.00% |

Core, Model and Wide are frozen confidence cutoffs. The corresponding static queues receive just the resulting project totals. Hash is a reproducible lottery. Scan is exhaustive over this signed domain. The primary model queue captured 89.18% of its observed candidates on 83.69% fewer offers. A stricter threshold improved hits per offer but missed important cases. Its 21 hits beyond S6Xg trail the static queue's 29. The primary threshold captured 54 against 32. These are intersections with archived omissions. They cannot be summed with native improvements.

The analysis uses observed production pairs after filtering both endpoints. Same-span requires matching the full source coordinates of the dispatch expression and the destination. Recall divides recovered pairs by observed pairs. Witnessed share divides them by exported pairs. Trace coverage is incomplete, so the complement of witnessed share is not a false-positive rate. All comparisons concern repeatedly inspected development repositories. Project and call-site outcomes are dependent.

## 3. Ordered descriptors and two-hop reads

E5 reconstructs a property from the actual class body order. A getter and a setter can share a Python name. An optional downstream use must also pass the field-return, initializer, constructor, binding and use checks. The universe excludes covered or duplicated source pairs unless a parent can support a new downstream use. The measurement below concerns the nominated parent only.

| Project | Eligible | Guided offers | Guided hits | Static hits | Scan hits | Guided same span | Guided beyond S6Xg |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DiskCache | 2 | 0 | 0 | 0 | 0 | 0 | 0 |
| Lektor | 45 | 0 | 0 | 0 | 0 | 0 | 0 |
| Celery | 407 | 73 | 59 | 50 | 59 | 58 | 49 |
| Mezzanine | 1 | 1 | 1 | 1 | 1 | 1 | 1 |

The model recovered all 60 observed candidates using 74 of 455 offers, including 59 at the same expression. Static allocation reached 51 and Hash reached 12. Guided selection covered 50 historical omissions against 43 for the allocator. All nine additional matches were on Celery. Lektor and DiskCache received zero guided offers in this experiment. The other five projects had no eligible candidates. The concentration makes this a useful mechanism test with limited evidence for transfer.

The next native pilot tests whether these paths survive closed-receiver conflicts, duplicate publication and other evidence already available to the solver. Positive dispatch preserves open uncertainty. A receiver guess cannot close a slot, mark an exit dead or supply its own Exact anchor.

## 4. Baselines, ties and adverse evidence

The historical S6D15 prototype now has all nine matched static controls. Its guided arm recovered **5,725 of 6,716** in 15,006 exports. The static arm recovered **5,627** in 15,048. This is 116 newly observed pairs and 18 losses, with 42 fewer exports overall. Recall went from 83.78% to 85.24% and witnessed share from 37.39% to 38.15%. Both arms had 3,486 Exact hits and 3,333 Joint hits. The complete Exact and Joint sets were identical between these arms. The historical static comparator shared the guided site and width mask. This archive predates tighter interference and client attribution guards. Its results stay separate from fresh runs.

At this checkpoint 53 of 63 archived cells had receipts. The missing archived cells belong to other comparisons. The new engine uses ordinary native solver calls in isolated source snapshots. Old overlay launchers remain confined to the historical run.

### Smaller native experiments

* **E1** added receiver-role directions on WTForms, Lektor and Celery. None improved observed exports over its own Skip. Celery produced three additional unobserved exports.
* **E2** directed producer paths. PyJWT gained two observed pairs over Allocate, reaching 91 in 220 exports. Scan reached 98 in 229. On Lektor both guided and static producers added one hit. WTForms stayed flat.
* **E3** recovered 16 of 17 additional exports on WTForms. All three active policies made the same 18 offers and tied at 195 hits in 493 exports. A separate field-to-callable pilot then gained 18 of 19 additional exports, reaching 213 in 512. Both mechanisms helped the analyzer. They provide no evidence that the model alone earned those gains.
* **E4** changed the earlier allocation while retaining shared upstream decisions. This explains why its WTForms configuration reached 200 in 481, below the field-to-callable pilot's 213 observed pairs. Combining complementary offers is an open test. Ranking solely by observed hits would conceal these different precision tradeoffs.

### Unassisted library solves available at the cutoff

| Project | P0 hits | P0 exports | E3 Skip hits | Skip exports | P0 Joint | Skip Joint | P0 closed | Skip closed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Supervisor | 731 | 1,994 | 767 | 2,558 | 559 | 559 | 675 | 675 |
| WTForms | 113 | 393 | 179 | 478 | 24 | 24 | 146 | 146 |
| Celery | 1,960 | 4,971 | 2,452 | 6,163 | 1,017 | 1,017 | 1,202 | 1,202 |

These cells share the E3 source snapshot. P0 uses static decisions. E3 Skip retains earlier model advice and withholds only the new producer directions. This is a diagnostic for the complete advice stack. It provides no isolated attribution to the new VerifyGate policies.

## 5. Native safety and cost

The snapshot contains **56 scored pilot solves** across different engine versions, with 49 Full and 7 independently built Library cells. Every solver settled. Solver CPU totaled 9,976.84 seconds. Instrumented process CPU was 12,582.07 seconds. Each repeated arm contributes another check at the same coordinate. The denominators below measure checks across cells and do not count independent sites.

| View | Closed checks | Raw flags | Real residuals | Retained negatives | False silences |
| --- | --- | --- | --- | --- | --- |
| Production | 19,597 | 0 | 0 | 0 | 0 |
| All files in Full builds | 43,992 | 39 | 0 | 0 | 0 |

The 39 raw flags are three Lektor test-local owner spelling differences repeated across 13 Full cells. The file-backed audit reconciles test_publisher with tests.test_publisher at the same declarations. No solver type was opened to erase a mismatch. There were no dead exits or false silences. **Negative safety is vacuous in this sample** because no certified negatives were retained by the primary policy. A nonempty check is still needed to demonstrate useful negative coverage. The zero-error result concerns observed runtime evidence only.

Joint support is a witnessed caller–target pair with a common Exact caller, target and source line in the native and client views. Multiple calls on one line can share that measurement. The distinct receipt audit still checks physical statement identity. A candidate, an opened frame and a successful signature check do not independently qualify an edge for Joint credit.

### Paid inference

| Wave | Attempts | Valid | Nonempty | Input tokens | Output tokens | Max output | Upper cost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| E1 | 274 | 253 | 159 | 320,680 | 886,877 | 20,190 | $1.139194 |
| E2 | 89 | 89 | 86 | 156,971 | 320,739 | 25,522 | $0.427688 |
| E3 | 201 | 201 | 198 | 430,179 | 332,342 | 22,332 | $0.500355 |
| E4 | 1,218 | 1,217 | 980 | 5,136,861 | 7,645,800 | 31,861 | $10.566393 |
| E5 | 67 | 67 | 33 | 191,407 | 116,563 | 8,989 | $0.192406 |
| Total | 1,849 | 1,827 | 1,456 | 6,236,098 | 9,302,321 | 31,861 | $12.826036 |

High effort remained enabled for DeepSeek Flash with 32,768 completion tokens. All 1,849 attempts finished without a length stop. E1 rejected 21 answers at validation and E4 had one invalid JSON answer. Rejections consumed budget and supplied no selection. The E4 high-water mark was 31,861 tokens. The model received no dynamic labels. No private reasoning or reply text is in this report.

The E4 transport amendment retained the eight initial calls. It fixed mixed operation labels in 17 unsent dossiers and replaced the remaining 1,210 jobs. All 1,218 selected jobs were reconstructed. The original public manifests are retained to account for the revision. Only receipts represent charges.

Across E1–E5, 15,538,419 input and output tokens cost an estimated $6.413018244 with a conservative upper charge of **$12.826036488**. The inclusive upper total is **$60.533022570** after the opening $47.706986082. The discovery allowance has $37.173963512 remaining and the cumulative $200 cap has $139.466977430 remaining. No estimate is a provider invoice.

## 6. Next experiments and decision rule

1. **Preserve the four-arm comparisons.** Complete the remaining E4 solves, including the two largest outstanding cells. Retain all regressions, missed pairs and rejection counts. Hold the production catalogs constant within each comparison.
2. **Verify longer chains.** Replay constructor-to-initializer uses, class-installed descriptors, qualified imports, mapping-backed attributes, lazy proxy access, callback closures and variadic forwarding. The highest-priority question is whether a backward producer check can justify an independent current ingress. A clean positive-only edge still leaves the receiver open.
3. **Test the combined policy.** Assess the union of earlier and cross-use choices with a fresh mask-free source allocator, the same project-wide quotas and the same verifier. Keep a separate exhaustive run. Account for shared menu construction, all failed checks, CPU and selection effects independently.
4. **Graduate only after convergence.** Move the survivors into one source tree. Run the full nine-project Full and Library matrix with fresh P0, NoV, −V, guided L, static Allocate, metered Scan and both collapsed controls. Require zero real closure errors and false silences, positive Joint improvement over −V, at least 20% fewer attempts than Scan, and gains in recall and witnessed share over P0 and Allocate. Blind-48 remains locked for final sign-off even if the development gate passes.

## 7. Audit trail

The [56-cell native ledger](scale3_agile_crossuse_native.csv) records engine, input, label, receipt, type and frame digests and timing. [Paired membership](scale3_agile_crossuse_pairs.csv) records observed additions and losses. [Cross-use selections](scale3_agile_crossuse_candidates.csv) and [ordered property selections](scale3_agile_ordered_candidates.csv) include every project and control, including zeros. Read the [E3](SCALE3_AGILE_FRONTIER_PROOFS.md), [E4](SCALE3_AGILE_CROSS_USE.md), [amendment](SCALE3_AGILE_CROSS_USE_R1.md) and [E5](SCALE3_AGILE_ORDERED_USE.md) protocols for the original commitments.

Run these offline consistency checks at the project root.

```bash
python -ISB scripts/s3/agile_crossuse_audit.py verify
python -ISB scripts/s3/agile_crossuse_pairs.py verify
```

These commands check public totals, paired arithmetic, digest identities and the cost ledgers. Reconstructing actual sets requires the corresponding private, frozen receipts. No benchmark checkout, source excerpts, credentials, raw calls, prompts or replies are distributed with this milestone.
