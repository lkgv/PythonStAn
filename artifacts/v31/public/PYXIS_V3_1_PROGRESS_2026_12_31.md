# Pyxis v3.1 research progress

**31 December 2026 · 04:09 UTC checkpoint · supplementary evidence through 04:16 UTC**

[PythonStAn](https://github.com/lkgv/PythonStAn) · [Reviewed source at milestone 41](https://github.com/lkgv/PythonStAn/tree/67cf622765b24d0e4830a348ad73eaaca60194f7) · [Experiment history](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/RESEARCH_NOTEBOOK.md)

**Recommendation. Keep v3.1 in development and finish the paired six-project study.** The strongest measured benefit from DeepSeek is choosing a likely target from an ambiguous list. The strongest counterevidence is that the additional graph edges have not raised the count of exact-supported hits, and more distant graph paths include many unwitnessed destinations. Promotion to the 57-project campaign remains on hold.

This is a dated progress report. Sections 2–7 and 10 use published experiments through milestone 41. Sections 1, 8 and 9 also report local work in progress. The current source descends from recovered archives. The old v3.0 build `e39fe192`, its original 30-ticket evaluation lock and its complete spending ledger were unavailable. The published v2 and v3 branches preserve the recovered histories. Historical scores below are contextual.

## Executive scorecard

| Question | Result | Interpretation |
| :--- | :--- | :--- |
| Does source selection help? | 107 vs 49 observed matches in 236 ambiguous menus | DeepSeek recovered 59 of 70 static misses with a witnessed alternative. One earlier match was lost. |
| Does that produce new production edges? | 774 vs 756 hits with tests present, 782 vs 737 in the separate library-only getter study | The two studies use different inputs. Do not add their gains. |
| Does it improve precision? | 62 fewer unwitnessed direct pairs, 292 more unwitnessed five-hop destinations in the getter study | Direct evidence improves. The longer-range cost still needs explanation. |
| Does the additional evidence prove more calls? | Both library-only getter treatments have 535 exact-supported hits | Model suggestions remain heuristic. |
| Does the small benchmark pass? | Whole-graph F1 99.21%, 504 true positives, 8 false positives and 0 misses | The static and model-assisted variants tie. The superiority requirement remains unmet. |
| Is the source runnable? | Offline replay passed. 4,563 tests passed and 2 skipped in an isolated full run | The independently staged DyPyBench PASS inputs are missing. Timed Z3 checks were sensitive to CPU contention. |
| What did the provider work cost? | 1,500 attempts, estimated $0.199573 for the recovered campaign | No additional model calls for the new tracing and replication studies. |

## 1. Engineering status and scope

The remote branch heads below were verified directly. The hashes identify the exact code under review before this report was added.

| Branch | Reviewed revision | Verification |
| :--- | :--- | :--- |
| [pyxis-2](https://github.com/lkgv/PythonStAn/tree/pyxis-2) | [`10da89755362`](https://github.com/lkgv/PythonStAn/commit/10da8975536215ceaf5a09a3e0e8c28664aa59f8) | 153 focused tests passed |
| [pyxis-3](https://github.com/lkgv/PythonStAn/tree/pyxis-3) | [`18906c1469c8`](https://github.com/lkgv/PythonStAn/commit/18906c1469c8c6c422a1e66fb8ba529b89b910f4) | 153 focused tests passed |
| [pyxis-3.1](https://github.com/lkgv/PythonStAn/tree/pyxis-3.1) | [`67cf622765b2`](https://github.com/lkgv/PythonStAn/commit/67cf622765b24d0e4830a348ad73eaaca60194f7) | 2,046 Git blobs verified, clean replay passed |

### Experimental runs at the checkpoint

| Workstream | Completed | Planned | Completed share | Remaining |
| :--- | ---: | ---: | ---: | ---: |
| Blinded solver publications | 39 | 48 | 81.2% | 9 |
| Independent solver publications | 42 | 48 | 87.5% | 6 |
| Pairs available on both trees | 33 | 48 | 68.8% | 15 |
| Solver performance trials | 43 | 72 | 59.7% | 29 |
| Receiver routing variants | 51 | 54 | 94.4% | 3 |
| Same-line call attribution | 40 | 54 | 74.1% | 14 |
| Additional queue-completion runs | 9 | 11 | 81.8% | 2 |
| Primary and supplementary type captures in the final collection | 10 | 12 | 83.3% | 2 |
| Exact expression captures | 10 | 12 | 83.3% | 2 |

Each workstream has its own denominator. They overlap and cannot be summed into a single research completion percentage. The 48 solver cells are six projects times eight arms. The second publication is an independently staged repetition. There were 33 complete pairs at the checkpoint.

**Reproducibility.** All 33 pairs agreed on the eight output signatures, including edges, types, suggestions, receiver evidence and partitions. Thirty of 33 pairs (90.91%) also agreed on all 17 recorded signatures. The remaining three changed the internal activation counter hash. Their other 16 signatures matched.

| DiskCache arm | Pruned in blind run | Pruned in repeat | Narrowing passes | Output changed |
| :--- | ---: | ---: | :--- | :--- |
| U | 303 | 302 | unchanged | No |
| AS2 | 156 | 157 | unchanged | No |
| O2 | 150 | 151 | 11 → 10 | No |

All three processed 200 of 200 scheduled queries. Diagnostic reruns compare elapsed-time and bounded thread-CPU clocks. Original per-query timing logs are unavailable. A repeated counter change would show a possible mechanism but would not identify the original event.

**Test evidence.** The first M41 run completed with 4,559 passes, four failures in timed Z3 tests and two skips. The two affected test files then passed 72/72 twice. The final full run on a dedicated CPU passed all 4,563 runnable tests in 309.95 seconds with the original limits. The two skips require the independent PASS input manifest. No skipped test is counted as passed.

### Reading the measurements

- A **hit** is an exported, distinct caller–callee pair previously observed in a runtime trace. Recall divides hits by observed pairs. Witnessed share divides hits by exported pairs. This is a precision proxy. Traces do not establish the infeasibility of an unwitnessed call.
- **Unwitnessed** counts exports minus hits. **Bloat** below is total exports divided by hits. Width is the average number of targets on an exported call site. A call site and a distinct caller–callee pair are different units.
- **Production** excludes edges with a test endpoint. **All files** includes test endpoints. Filtering the score still allows test code to influence a solve. The library-only study removes that code before solving.
- **Exact-supported** requires an exact-tagged export for that pair. A closed type record is a separate unit. No conversion of closed records into historical exact-type totals is justified.
- **B** is minimal, **U** is uniform heavy static analysis and **H** is the adaptive static heuristic. **A** adds model role choices. **S2** uses rank one and **O2** uses a DeepSeek choice or abstention. **AS2** and **AO2** add model role choices to those selectors. The proof experiments are reported separately. A combined AVO result has not been established.
- Decimal percentages are rounded after pooling counts. Project-level sensitivity checks treat a project as the unit. These six projects informed design choices, so all resulting tests are exploratory.

## 2. Full source tree with separate production and all-file scores

This controlled global solve uses the same coarse bound-method adapter on both arms. Local refinement is disabled. All six projects have runtime call evidence. The two reference totals are 1,412 production pairs and 5,009 pairs across all files.

### Production endpoints

| Project | Arm | Observed | Hits | Recall | Exports | Unwitnessed | Witnessed share | Bloat × | Width | Exact hits |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | S2 | 103 | 85 | 82.52% | 226 | 141 | 37.61% | 2.659 | 1.173 | 85 |
| PyJWT | O2 | 103 | 85 | 82.52% | 226 | 141 | 37.61% | 2.659 | 1.173 | 85 |
| DiskCache | S2 | 267 | 176 | 65.92% | 425 | 249 | 41.41% | 2.415 | 1.156 | 164 |
| DiskCache | O2 | 267 | 180 | 67.42% | 420 | 240 | 42.86% | 2.333 | 1.161 | 164 |
| Arrow | S2 | 170 | 84 | 49.41% | 267 | 183 | 31.46% | 3.179 | 1.154 | 67 |
| Arrow | O2 | 170 | 87 | 51.18% | 268 | 181 | 32.46% | 3.080 | 1.155 | 67 |
| WTForms | S2 | 282 | 113 | 40.07% | 370 | 257 | 30.54% | 3.274 | 1.224 | 46 |
| WTForms | O2 | 282 | 119 | 42.20% | 369 | 250 | 32.25% | 3.101 | 1.224 | 46 |
| Furl | S2 | 251 | 144 | 57.37% | 234 | 90 | 61.54% | 1.625 | 1.221 | 126 |
| Furl | O2 | 251 | 148 | 58.96% | 237 | 89 | 62.45% | 1.601 | 1.204 | 126 |
| Mezzanine | S2 | 339 | 154 | 45.43% | 1,045 | 891 | 14.74% | 6.786 | 1.099 | 140 |
| Mezzanine | O2 | 339 | 155 | 45.72% | 1,034 | 879 | 14.99% | 6.671 | 1.100 | 140 |
| Dev-6 | S2 | 1,412 | 756 | 53.54% | 2,567 | 1,811 | 29.45% | 3.396 | 1.148 | 628 |
| Dev-6 | O2 | 1,412 | 774 | 54.82% | 2,554 | 1,780 | 30.31% | 3.300 | 1.149 | 628 |

### All files

| Project | Arm | Observed | Hits | Recall | Exports | Unwitnessed | Witnessed share | Bloat × | Width | Exact hits |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | S2 | 627 | 600 | 95.69% | 1,112 | 512 | 53.96% | 1.853 | 1.244 | 600 |
| PyJWT | O2 | 627 | 600 | 95.69% | 1,112 | 512 | 53.96% | 1.853 | 1.244 | 600 |
| DiskCache | S2 | 844 | 637 | 75.47% | 1,472 | 835 | 43.27% | 2.311 | 1.266 | 616 |
| DiskCache | O2 | 844 | 641 | 75.95% | 1,467 | 826 | 43.69% | 2.289 | 1.268 | 616 |
| Arrow | S2 | 1,217 | 451 | 37.06% | 989 | 538 | 45.60% | 2.193 | 1.695 | 434 |
| Arrow | O2 | 1,217 | 454 | 37.30% | 990 | 536 | 45.86% | 2.181 | 1.696 | 434 |
| WTForms | S2 | 1,161 | 426 | 36.69% | 1,227 | 801 | 34.72% | 2.880 | 1.479 | 319 |
| WTForms | O2 | 1,161 | 432 | 37.21% | 1,226 | 794 | 35.24% | 2.838 | 1.479 | 319 |
| Furl | S2 | 651 | 308 | 47.31% | 527 | 219 | 58.44% | 1.711 | 1.306 | 235 |
| Furl | O2 | 651 | 312 | 47.93% | 530 | 218 | 58.87% | 1.699 | 1.302 | 235 |
| Mezzanine | S2 | 509 | 217 | 42.63% | 1,192 | 975 | 18.20% | 5.493 | 1.105 | 192 |
| Mezzanine | O2 | 509 | 218 | 42.83% | 1,181 | 963 | 18.46% | 5.417 | 1.106 | 192 |
| Dev-6 | S2 | 5,009 | 2,639 | 52.69% | 6,519 | 3,880 | 40.48% | 2.470 | 1.337 | 2,396 |
| Dev-6 | O2 | 5,009 | 2,657 | 53.04% | 6,506 | 3,849 | 40.84% | 2.449 | 1.337 | 2,396 |

The model adds 18 production hits while removing 13 net exports. This gives 31 fewer unwitnessed production pairs. Production recall rises by 1.27 percentage points and witnessed share rises by 0.85 points. The all-file hit advantage is also 18. Production exact-supported hits tie at 628. Both arms have 2,923 closed typed records.

### Work and safety accounting for the full source tree

The following are solver wall seconds summed where indicated. Jobs overlapped on shared workers. A sum of wall times is neither elapsed campaign time nor a fair speed comparison. Source requests, solver seed applications and final distinct edge counts have different denominators.

| Project | Requests S2 / O2 | Applied seeds | Wall seconds | Global exhaustion | Old closed checks | Old flags | Dead exits |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 2 / 2 | 200 / 200 | 317.4 / 319.2 | 0 / 0 | 424 / 424 | 0 / 0 | 0 / 0 |
| DiskCache | 49 / 40 | 200 / 200 | 369.6 / 353.0 | 0 / 0 | 382 / 382 | 0 / 0 | 0 / 0 |
| Arrow | 47 / 33 | 178 / 184 | 831.2 / 860.3 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| WTForms | 62 / 59 | 196 / 197 | 88.5 / 71.2 | 0 / 0 | 478 / 478 | 0 / 0 | 0 / 0 |
| Furl | 21 / 18 | 199 / 200 | 107.5 / 74.9 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| Mezzanine | 62 / 41 | 198 / 199 | 755.5 / 544.6 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| Dev-6 | 243 / 193 | 1,171 / 1,180 | 2,469.7 / 2,223.1 | 0 / 0 | 1,284 / 1,284 | 0 / 0 | 0 / 0 |

Both columns in a paired cell use S2 first and O2 second. The archived type traces covered only PyJWT, DiskCache and WTForms. A project with zero closed checks contributes no evidence of type inclusion. Section 8 supplies a new six-project stress test.

[method_global.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/method_global.csv) · [method_global_checks.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/method_global_checks.csv) · [method_summary.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/method_summary.csv) · [method_inference.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/method_inference.csv)

## 3. Library-only comparison with conditional getters

This experiment removes test code before solving but retains the production reference set. The complete source-selection experiment scheduled 363 requests and selected 291 targets. A getter is an attribute read that can call a property method. The optional client adds that possibility under explicit conditions. It cannot certify an arbitrary receiver or turn a model suggestion into an exact call.

| Arm | Client | Hits | Recall | Exports | Unwitnessed | Witnessed share | Width | 5-hop supported | 5-hop unwitnessed |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| H · static heuristic | base | 595 | 42.14% | 2,262 | 1,667 | 26.30% | 1.139 | 730 | 2,817 |
| H · static heuristic | getter | 652 | 46.18% | 2,319 | 1,667 | 28.12% | 1.147 | 767 | 2,832 |
| S2 · static rank one | base | 703 | 49.79% | 2,490 | 1,787 | 28.23% | 1.155 | 1,152 | 3,518 |
| S2 · static rank one | getter | 737 | 52.20% | 2,524 | 1,787 | 29.20% | 1.160 | 1,186 | 3,524 |
| O2 · DeepSeek | base | 742 | 52.55% | 2,467 | 1,725 | 30.08% | 1.146 | 1,287 | 3,806 |
| O2 · DeepSeek | getter | 782 | 55.38% | 2,507 | 1,725 | 31.19% | 1.158 | 1,325 | 3,816 |

The getter adds 57, 34 and 40 production hits to H, S2 and O2 respectively. All 40 new O2 pairs had a witness at the source line. Exact position evidence was available for nine in that experiment and corroborated all nine. The model’s 45-hit advantage over S2 includes a 39-hit difference already present before getters. The getter interaction accounts for six more. Against H with getters, O2 gains 130 hits but exports 58 more unwitnessed pairs.

### Where the model advantage comes from

| Project | Observed | S2 / O2 hits | Net | S2 recall | O2 recall | S2 / O2 exports | Gained / lost | Δ unwitnessed | Δ 5-hop supported | Δ 5-hop unwitnessed |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 103 | 85 / 85 | 0 | 82.52% | 82.52% | 220 / 220 | 0 / 0 | 0 | 0 | 0 |
| DiskCache | 267 | 143 / 155 | +12 | 53.56% | 58.05% | 352 / 346 | 13 / 1 | −18 | +63 | +105 |
| Arrow | 170 | 82 / 84 | +2 | 48.24% | 49.41% | 275 / 262 | 3 / 1 | −15 | +2 | −22 |
| WTForms | 282 | 109 / 115 | +6 | 38.65% | 40.78% | 364 / 364 | 9 / 3 | −6 | +11 | 0 |
| Furl | 251 | 162 / 186 | +24 | 64.54% | 74.10% | 260 / 276 | 25 / 1 | −8 | +60 | +197 |
| Mezzanine | 339 | 156 / 157 | +1 | 46.02% | 46.31% | 1,053 / 1,039 | 2 / 1 | −15 | +3 | +12 |
| Dev-6 | 1,412 | 737 / 782 | +45 | 52.20% | 55.38% | 2,524 / 2,507 | 52 / 7 | −62 | +139 | +292 |

**Size and concentration.** O2 gains 52 witnessed pairs and loses seven. Its 96 additions and 113 removals reduce total exports by 17. Unwitnessed exports fall from 1,787 to 1,725. The pooled recall gain is 3.19 percentage points. The equal-project mean gain is 2.94 points. Five projects improve and one ties. Removing one project at a time leaves a net gain ranging from 21 to 45 hits. A two-sided exact sign-flip test on the six project hit differences gives p = 0.0625. The corresponding signed-rank test gives p = 0.0625 before adjustment and p = 1.00 after Holm correction across 40 comparisons. This small, post hoc study does not establish generalization.

**Longer-range precision.** A supported five-hop destination can be reached along observed hops under the study’s fixed roots. Several routes to the same destination count once per root. O2 adds 139 supported and 292 unwitnessed destinations relative to S2. The exact-supported destination count stays at 698. Direct hit rates and longer-range exposure should be evaluated independently.

| Omitted project | Remaining hit gain | Pooled gain in remaining projects | Remaining Δ unwitnessed direct | Remaining Δ unwitnessed 5-hop |
| :--- | ---: | ---: | ---: | ---: |
| PyJWT | +45 | +3.44 pp | −62 | +292 |
| DiskCache | +33 | +2.88 pp | −44 | +187 |
| Arrow | +43 | +3.46 pp | −47 | +314 |
| WTForms | +39 | +3.45 pp | −56 | +292 |
| Furl | +21 | +1.81 pp | −54 | +95 |
| Mezzanine | +44 | +4.10 pp | −47 | +280 |

### Exact support and openness

| Arm with getters | Exact hits | Closed typed records | Typed records | Open records | Exact-supported five-hop destinations |
| :--- | ---: | ---: | ---: | ---: | ---: |
| H | 535 | 2,923 | 4,806 | 9,082 | 698 |
| S2 | 535 | 2,923 | 4,970 | 9,222 | 698 |
| O2 | 535 | 2,923 | 4,914 | 9,172 | 698 |

Closed typed records count normalized solver outputs. The runtime coverage denominator in section 8 counts observed coordinates. These quantities differ by design. The earlier v3.0 open-operation target cannot be certified by substituting today’s open-record count.

[getter_view_effects.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/getter_view_effects.csv) · [getter_view_pairs.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/getter_view_pairs.csv) · [getter_replication.json](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/getter_replication.json) · [complete_panel_inventory.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/complete_panel_inventory.csv) · [complete_panel_arms.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/complete_panel_arms.csv) · [open_properties.md](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/open_properties.md)

## 4. OpenSeed selection, position sensitivity and retrieval

The static selector takes the first candidate in the descending score order. Lexicographic order breaks score ties. The menu contains up to 20 candidates. DeepSeek may select one candidate or abstain. Graph-level matches below count tickets. They are not counts of unique graph edges. Duplicate callers and repeated lines can credit the same pair repeatedly.

There were 371 inventory items, including 366 scheduled items and five unscheduled. Among the scheduled items, 130 had one candidate and 236 had multiple candidates. Static rank one matched 122 of 366. The canonical model selected 285, matched 180 and abstained 81 times. It agreed with static on 174 of 366, or 61.05% of the 285 selections. On the 130 singleton menus there were 40 model abstentions.

### All 236 multi-candidate decisions

| Condition | Selected | Abstain | Hits | Hits / all | Hits / picks | Rank-one agreement / all | Agreement / picks | First displayed | Recovered / eligible | Lost |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Static rank one | 236 | 0 | 49 | 20.76% | 20.76% | 100.00% | 100.00% | 236 | 0/70 (0.00%) | 0 |
| DeepSeek canonical | 195 | 41 | 107 | 45.34% | 54.87% | 35.59% | 43.08% | 49 | 59/70 (84.29%) | 1 |
| Static order | 194 | 42 | 108 | 45.76% | 55.67% | 38.14% | 46.39% | 90 | 59/70 (84.29%) | 0 |
| Reverse order | 199 | 37 | 108 | 45.76% | 54.27% | 37.71% | 44.72% | 34 | 60/70 (85.71%) | 1 |
| No source lookup | 198 | 38 | 102 | 43.22% | 51.52% | 34.75% | 41.41% | 47 | 59/70 (84.29%) | 6 |

For the canonical model, **84/236 (35.59%)** agreed with static rank one, or **84/195 (43.08%)** among selections. When rank one was unwitnessed but the menu contained an observed alternative, the model recovered **59/70 (84.29%)**. “Wrong” here means no matching trace evidence for that choice. Multiple legitimate targets can coexist.

In 119 of 236 ambiguous menus the archived reference contained at least one ranked target. This is conditional coverage of a difficult scheduled subset. It cannot replace a retrieval-rate calculation over the original held-out cohort. The older 30-ticket benchmark is also unavailable.

| Project | Menus | Model picks | Static hits | Model hits | Δ hits | Rank-one agreements | Rescues | Lost | Menu contains witness |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 4 | 4 | 0 | 2 | +2 | 2 | 2/3 (66.67%) | 0 | 75.00% |
| DiskCache | 40 | 32 | 1 | 6 | +5 | 4 | 5/5 (100.00%) | 0 | 15.00% |
| Arrow | 23 | 20 | 1 | 20 | +19 | 1 | 19/19 (100.00%) | 0 | 86.96% |
| WTForms | 49 | 46 | 24 | 29 | +5 | 35 | 6/9 (66.67%) | 1 | 67.35% |
| Furl | 40 | 39 | 11 | 37 | +26 | 9 | 26/26 (100.00%) | 0 | 92.50% |
| Mezzanine | 80 | 54 | 12 | 13 | +1 | 33 | 1/8 (12.50%) | 0 | 25.00% |
| Dev-6 | 236 | 195 | 49 | 107 | +58 | 84 | 59/70 (84.29%) | 1 | 50.42% |

### Paired choice changes and position bias

| Comparison | Left only | Right only | Both hit | Neither | Different decisions | Different selected targets | Project flip p |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| model vs static | 59 | 1 | 48 | 128 | 152 | 111 | 0.03125 |
| model vs no_tools | 6 | 1 | 101 | 128 | 28 | 11 | 0.5 |
| forward vs reverse | 1 | 1 | 107 | 127 | 20 | 9 | 1 |

Reversing the display changes 20 decisions, including nine switches between selected targets. Both orders score 108, with one exclusive hit apiece. The first displayed selection count moves from 90 to 34. Equal hit totals therefore do not establish order invariance. Source lookup adds five net pair hits on the canonical contrast. The p-values above are descriptive, unadjusted, and use whole-project sign flips. They do not test independent per-ticket effects.

[selector.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/selector.csv) · [order_scores.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/order_scores.csv) · [order_pairs.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/order_pairs.csv) · [line_alignment.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/line_alignment.csv) · [pilot_sites.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/pilot_sites.csv)

## 5. Computational budget and policy effects

This earlier diagnostic used a pre-guard solver, a fixed queue of up to 200 queries per project and a CPU allowance for local refinement. It is separate from the guarded experiments above. All 30 project-arm cells were run at each budget. The 300-second controls still show two closed-type discrepancies per arm under the old three-project type evidence.

| Arm | Hits at 60 s | Hits at 300 s | Net | Visited 60 / 300 | Deferred | Projects cut off | Global exhaustion | Total local CPU seconds |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| H | 707 | 726 | +19 | 504 / 1,004 | 696 / 196 | 5 / 3 | 0 / 0 | 354.8 / 1,290.0 |
| A | 707 | 726 | +19 | 522 / 922 | 678 / 278 | 5 / 3 | 0 / 0 | 364.8 / 1,326.4 |
| S2 | 707 | 724 | +17 | 543 / 943 | 657 / 257 | 5 / 3 | 0 / 0 | 374.6 / 1,254.2 |
| O2 | 716 | 729 | +13 | 553 / 887 | 647 / 313 | 5 / 4 | 0 / 0 | 365.2 / 1,375.3 |
| AO2 | 711 | 729 | +18 | 540 / 949 | 660 / 251 | 5 / 3 | 0 / 0 | 346.5 / 1,245.4 |

| Source arm | Witnessed proposals | At 60 s | At 300 s | Recovered | On advanced statements | Also in H | Still absent | Still deferred |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| S2 | 64 | 8 | 15 | 7 | 5 | 7 | 49 | 2 |
| O2 | 82 | 18 | 22 | 4 | 2 | 4 | 60 | 2 |
| AO2 | 82 | 13 | 22 | 9 | 7 | 9 | 60 | 2 |

AO2 recovered nine of 82 witnessed source proposals. Seven of those improvements coincide with newly visited statements. All nine are also available under H at the longer budget. Of the 60 still absent, only two share a still-deferred statement. This establishes budget sensitivity without assigning every missing export to a model mistake or a solver timeout. Nine of the eleven additional queue-completion runs had finished at the checkpoint.

A changes role choices while retaining H’s seed generator. At 300 seconds A and H tie at 726 production hits, with 278 versus 196 statements still deferred. AO2 and O2 tie at 729 hits, with 251 versus 313 deferred. Work allocation can change without a net recall gain. Interpreting this as full AVO synergy would require separate verifier integration and matched results.

[cpu60_runs.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/cpu60_runs.csv) · [cpu300_runs.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/cpu300_runs.csv) · [cpu_delta.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/cpu_delta.csv) · [cpu300_dev6.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/cpu300_dev6.csv)

## 6. DynMicro and verified proposals

The micro suite has 160 programs. The target set contains 182 edges and the whole-graph reference contains 504. F1 is computed as 2TP / (2TP + FP + FN). A high target F1 can hide errors elsewhere in the graph.

| Configuration | Prior whole F1 | Added TP | Target TP | FP | FN | Target F1 | Whole TP | FP | FN | Whole F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| native | 97.19% | 5 | 168 | 0 | 14 | 96.00% | 489 | 8 | 15 | 97.70% |
| connected | 98.71% | 5 | 182 | 0 | 0 | 100.00% | 504 | 8 | 0 | 99.21% |
| deliberate | 98.71% | 5 | 182 | 0 | 0 | 100.00% | 504 | 8 | 0 | 99.21% |
| deliberate_connected | 98.71% | 5 | 182 | 0 | 0 | 100.00% | 504 | 8 | 0 | 99.21% |
| plain_connected | 98.52% | 5 | 182 | 2 | 0 | 99.45% | 504 | 10 | 0 | 99.02% |

The optional loop-event view recovers five whole-graph misses across four programs. The connected static analysis and the model-assisted variants reach the same 504/8/0 whole-graph result. Whole-graph precision is 98.44% and recall is 100%. This clears the numeric F1 threshold under the optional view, but fails the requested strict lead over H. The historical 95.89% and 89.50% figures used earlier protocols. A cross-protocol difference would not estimate an improvement.

**Unreachability.** Withdrawing unsupported negative verdicts reduced false silences on the earlier macro audit from 30 to zero. The guard withdrew all 31 negatives, leaving zero negative verdicts. The micro audit withdrew 58 of 122, retaining 64 and reducing false silences from seven to zero. Coverage is essential to interpreting that safety result.

[loop_events.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/loop_events.csv) · [loop_events_summary.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/loop_events_summary.csv) · [loop_events_versions.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/loop_events_versions.csv) · [guard_totals.json](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/guard_totals.json)

## 7. VerifyGate and the limit of model attribution

| Proposal source | Checked | Verified | Yield | Loop facts | Return or lookup facts | Joint-only | New outer types |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Structural enumeration | 900 | 102 | 11.33% | 39 | 63 | 1 | 5 |
| Model first pass | 72 | 65 | 90.28% | 5 | 60 | 1 | 5 |
| Model retained plus repair | 69 | 68 | 98.55% | 5 | 63 | 1 | 5 |

The repaired set starts from 65 retained facts plus four new candidates. It is not an independent 69-request trial. A fact that needs joint verification may still be proposed by the zero-token structural search. The five new outer types are matched by the structural control.

| Later challenge | Static evidence | DeepSeek evidence | Finding |
| :--- | :--- | :--- | :--- |
| Dictionary paths, 16 bodies | 13 complete bodies and 14 paths | 12 complete bodies and 13 paths in the locked run | One Mezzanine result lost. A later simplification tied the structural result. |
| Tuple results, 29 production bodies | 22 unconditional proofs, 27 provable under some tested condition | 19 proposals, 16 accepted in five jobs | The inexpensive control matched accepted proposals. |
| DiskCache fallback paths | 2 conditional return rules covering 4 production callers | All four subsequent repair attempts abstained | Verification is useful. The model did not recover the additional rules. |

The DiskCache rules are conditional. With the relevant flags false, the method returns the supplied default or a pair. The caller must establish the identity of the sentinel it uses. The proof gives no unconditional width for arbitrary defaults.

[contracts.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/contracts.csv) · [contract_repair.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/contract_repair.csv) · [registry_model.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/registry_model.csv) · [tuple_proofs.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/tuple_proofs.csv) · [tuple_model.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/tuple_model.csv) · [sentinel_model.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/sentinel_model.csv) · [sentinel_calls.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/sentinel_calls.csv)

## 8. Supplemental soundness investigation

**Provisional measurements through 04:09 UTC, with a 04:16 UTC identity check.** The earlier Arrow, Furl and Mezzanine traces supplied call locations but lacked runtime types. A separate audit used CPython 3.12.14 with one profiling process and one interpreter-monitoring process per project, both in disconnected environments. All six annotated source trees were checked against their public revisions. Inference used separately masked inputs. Some initial anchor captures were used while repeat collections were still running.

Only passed test-call phases enter the main comparison. Setup, teardown, collection and failed calls are excluded. Type labels must agree at the same module, lexical scope and variable or return coordinate in both captures. Counts are finite evidence, and do not prove general absence of errors. A predicted type marked open remains unresolved even where an observed type is absent from its current set.

| Project | Collected | Call passed | Call failed | Coordinates | Covered S2 / O2 | Closed S2 / O2 | Raw flags S2 / O2 | Exit checks O2 | Dead exits O2 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 250 | 248 | 0 | 1873 | 1,228 / 1,228 | 465 / 465 | 0 / 0 | 340 | 0 |
| DiskCache | 243 | 243 | 0 | 2447 | 1,240 / 1,215 | 467 / 467 | 0 / 0 | 499 | 0 |
| Arrow | 1841 | 1839 | 0 | 2834 | 1,254 / 1,251 | 767 / 767 | 0 / 0 | 803 | 0 |
| WTForms | 340 | 340 | 0 | 2090 | 1,108 / 1,115 | 490 / 490 | 0 / 0 | 521 | 0 |
| Furl | 77 | 74 | 3 | 939 | 583 / 587 | 224 / 224 | 0 / 0 | 203 | 0 |
| Mezzanine | 89 | 84 | 1 | 2051 | 675 / 670 | 334 / 334 | 10 / 10 | 376 | 0 |

Call-passed counts use pytest event outcomes. They include Arrow’s one unexpected pass. Skipped or expected-failure cases do not enter the numerator. Furl reproduced the three upstream failures in `test_hosts`, `test_netloc` and `test_odd_urls`. Mezzanine reproduced the thumbnail-generation failure. All failed calls stay outside the primary audit.

| View | Publication | Sites | Covered | Coverage | Closed | Raw flags | Open misses | Exit checks | Dead exits |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Production | Earlier H | 5,698 | 2,415 | 42.38% | 729 | 11 | 505 | 1,088 | 0 |
| Production | Earlier S2 | 5,698 | 2,420 | 42.47% | 729 | 11 | 513 | 1,088 | 0 |
| Production | Earlier O2 | 5,698 | 2,378 | 41.73% | 729 | 11 | 481 | 1,088 | 0 |
| Production | Guarded S2 | 5,698 | 2,479 | 43.51% | 669 | 5 | 505 | 1,088 | 0 |
| Production | Guarded O2 | 5,698 | 2,457 | 43.12% | 669 | 5 | 504 | 1,088 | 0 |
| All | Earlier H | 12,234 | 5,996 | 49.01% | 2,850 | 18 | 664 | 2,742 | 0 |
| All | Earlier S2 | 12,234 | 6,000 | 49.04% | 2,850 | 18 | 672 | 2,742 | 0 |
| All | Earlier O2 | 12,234 | 5,958 | 48.70% | 2,850 | 18 | 640 | 2,742 | 0 |
| All | Guarded S2 | 12,234 | 6,088 | 49.76% | 2,747 | 10 | 691 | 2,742 | 0 |
| All | Guarded O2 | 12,234 | 6,066 | 49.58% | 2,747 | 10 | 690 | 2,742 | 0 |

A raw flag means that an observed type was outside a closed prediction according to the original inclusion auditor. Open misses are reported separately. The earlier and guarded publications also differ in method handling, so the difference in flag count is descriptive. The guarded arms each retain 2,747 closed sites in the all-file audit, 103 fewer than the earlier 2,850. The same ten flags occur in both selectors and in the no-model B baseline at identical coordinates.

### Mezzanine metaclass check

Two additional isolated processes collected the metaclass ancestry by object identity. The same ten sites failed the original comparison. The abstract types are parameterized class objects. At runtime, the type of a class can itself be a user-defined metaclass. Comparing only type names can miss this inheritance relation. The additional check reads the built-in MRO descriptor and looks for the actual Python `type` object. The audit also checks the predicted class name before erasure.

| Scope | Function | Binding | Metaclass | Extra evidence |
| :--- | :--- | :--- | :--- | :--- |
| Prod | `mezzanine.blog.feeds.PostsRSS.__init__` | `Page` | OrderableBase | Module identity |
| Prod | `mezzanine.conf.Settings._load` | `Setting` | ModelBase | Module identity |
| Prod | `mezzanine.core.fields.MultiChoiceField.formfield` | `CheckboxSelectMultiple` | MediaDefiningClass | Module identity |
| Prod | `mezzanine.core.forms.get_edit_form` | `EditForm` | ModelFormMetaclass | Local name |
| Prod | `mezzanine.generic.fields.KeywordsField.formfield` | `KeywordsWidget` | MediaDefiningClass | Module identity |
| Test | `tests.test_core.CoreTests.test_dynamic_inline_admins_fields_tuple` | `MyModelInline` | MediaDefiningClass | Local name |
| Test | `tests.test_core.CoreTests.test_dynamic_inline_admins_fields_without_order` | `MyModelInline` | MediaDefiningClass | Local name |
| Test | `tests.test_core.CoreTests.test_dynamic_inline_admins_fieldsets` | `MyModelInline` | MediaDefiningClass | Local name |
| Test | `tests.test_core.CoreTests.test_richtext_widget` | `RichTextModel` | ModelBase | Local name |
| Test | `tests.test_pages.PagesTests.test_clean_slug` | `TestPageAdminForm` | ModelFormMetaclass | Local name |

**Result.** All ten values are actual class objects in both observers. The unerased predicted class names also agree in both guarded arms. Four globally bound classes additionally matched their module objects by identity. The remaining six are locally defined, so this check establishes the qualified name and outer type but does not establish identity with a persistent module binding. This explains the ten outer-type discrepancies on the observed values. The original audit still reports ten. The production solver and original score are unchanged.

The earlier H publication also has eight other all-file flags. For example, `WTForms BaseForm.__contains__.name` predicts a list where the test passes a string. On Arrow, `Arrow.__getattr__.self` predicts a string where an Arrow instance was observed. The guarded controls make these coordinates open. They do not infer a new exact type from the witness.

## 9. Arrow case study and a stronger static control

**Post hoc evidence.** On Arrow’s 23 multi-candidate tickets the model had 20 archived pair hits and static rank one had one. The exact-expression check confirmed nine for the model and one for static. All eleven gaps shared the caller `Arrow.humanize` and the proposed method `Locale.describe`. Calls on other lines had supplied the original pair credit.

A directed stress test then exercised all 16 scalar description sites and the one multi-unit site. It tried both time directions, all 187 registered locale names, and an extra default control. The profile and monitoring backends agreed on all 6,392 invocations. Of these, 6,112 returned normally and 280 raised `ValueError`. The class-balanced view below deduplicates the aliases into 80 concrete receiver classes. The default and alias populations overlap, so their rows must not be added to the class-balanced rows.

| Receiver weighting | Choice | Correct target on entry | Correct on normal return | Raised |
| :--- | :--- | ---: | ---: | ---: |
| class | Static | 34/2,720 (1.25%) | 34/2,620 (1.30%) | 100 |
| class | DeepSeek | 2,494/2,720 (91.69%) | 2,394/2,620 (91.37%) | 100 |
| alias | Static | 68/6,358 (1.07%) | 68/6,078 (1.12%) | 280 |
| alias | DeepSeek | 5,746/6,358 (90.37%) | 5,466/6,078 (89.93%) | 280 |
| default | Static | 0/34 (0.00%) | 0/34 (0.00%) | 0 |
| default | DeepSeek | 2/34 (5.88%) | 2/34 (5.88%) | 0 |

Seventy-three of 80 classes inherit the base scalar method. Only one uses the first-ranked Amharic implementation. The English default overrides the base scalar method, explaining the drop from 91.69% under equal class weights to 5.88% for the default. All eleven previously unconfirmed model choices were feasible at the correct source span in the directed run. All 98 menu-target combinations on these 17 sites had at least one normal-return witness. A single preferred target cannot represent that full set.

**Static challenge.** A source-only heuristic now breaks equal top scores using counts of class definitions inheriting each method. It changes 19 of 80 scheduled Arrow choices and three of 80 Mezzanine choices. The other four projects have identical choices. The change was designed after seeing Arrow. Native downstream checks were still running at the cutoff. None of these directed observations replaces a benchmark label.

## 10. Token, cost and runtime accounting

The ledger counts requests, including truncations and deliberately repeated inputs. Prices are estimates from logged tokens. Actual billing may differ. The pre-recovery spending ledger was unavailable.

| Experiment | Attempts | OK | Trunc. | Input | Cached input | Cache share | Output | Est. USD | P50 s | P95 s |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| arity | 5 | 5 | 0 | 2,278 | 384 | 16.86% | 110 | $0.000703 | 0.90 | 1.39 |
| contracts | 114 | 112 | 2 | 54,718 | 13,824 | 25.26% | 38,538 | $0.029298 | 1.74 | 6.80 |
| dyn | 52 | 52 | 0 | 21,133 | 512 | 2.42% | 861 | $0.003611 | 0.71 | 1.05 |
| entry | 66 | 66 | 0 | 32,759 | 384 | 1.17% | 8,475 | $0.009942 | 1.10 | 2.32 |
| lens | 526 | 526 | 0 | 454,212 | 103,808 | 22.85% | 6,463 | $0.056750 | 0.76 | 1.08 |
| order | 599 | 599 | 0 | 556,403 | 254,200 | 45.69% | 7,464 | $0.050571 | 0.84 | 1.27 |
| registry | 16 | 15 | 1 | 8,723 | 3,328 | 38.15% | 2,354 | $0.002232 | 0.87 | 2.23 |
| relay | 92 | 87 | 5 | 64,204 | 40,045 | 62.37% | 49,124 | $0.033218 | 0.93 | 19.69 |
| repair | 7 | 7 | 0 | 4,300 | 512 | 11.91% | 130 | $0.000648 | 0.80 | 0.90 |
| roles | 18 | 18 | 0 | 62,814 | 0 | 0.00% | 4,441 | $0.012087 | 1.25 | 1.50 |
| sentinel | 4 | 4 | 0 | 1,732 | 256 | 14.78% | 36 | $0.000488 | 0.95 | 0.97 |
| smoke | 1 | 1 | 0 | 66 | 0 | 0.00% | 25 | $0.000025 | 1.43 | 1.43 |
| total | 1,500 | 1,492 | 8 | 1,263,342 | 417,253 | 33.03% | 118,021 | $0.199573 | 0.83 | 1.77 |

- **Total tokens** were 1,381,363, comprising 1,263,342 input and 118,021 output. Of the input, 417,253 tokens were served from cache and 846,089 were uncached.
- **Estimated campaign cost** was $0.199572729. The conservative peak-price estimate was $0.397955418. Reserving $30 for unknown prior spend against a $50 cap leaves approximately $19.60 of conservative planning headroom. This is not a verified account balance.
- **Independence** matters. There were 1,456 distinct inference inputs, 26 repeated groups and 44 later attempts costing an estimated $0.020932212. Six groups varied in returned content. All 20 repeated selection groups retained the same decoded target.
- **Speedup scope** is limited to the evidence replay harness. Three paired M26 runs reduced median CPU time from 170.539 to 13.199 seconds, a 12.92× speedup. All six output digests matched. The native solver speed study is separate and remains incomplete.

| Replay pair | Isolated CPU s | Shared CPU s | CPU speedup | Isolated wall s | Shared wall s |
| :--- | ---: | ---: | ---: | ---: | ---: |
| 1 | 181.205 | 14.137 | 12.818 | 1125.171 | 90.616 |
| 2 | 160.171 | 13.199 | 12.135 | 1059.008 | 88.043 |
| 3 | 170.539 | 11.226 | 15.191 | 577.395 | 55.888 |

[api_accounting.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/api_accounting.csv) · [repeated_inputs.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/repeated_inputs.csv) · [replay_cost.csv](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/replay_cost.csv) · [transcript_review.md](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/v31/public/transcript_review.md)

[Per-attempt cost ledger](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/api_cost_ledger.csv) · [Experiment ledger](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/experiment_ledger.csv) · [Trust boundary changes](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/artifacts/TCB_DECOUPLING_LEDGER.md)

## 11. Promotion decision and next work

### Historical context

The earlier record reports 780/1,478 production hits for v2 static full (52.77%) and 1,015/1,478 for the prior v3.0 build (68.67%). Its H control was 1,011/1,478. It reported 1,991 and 1,855 exact types respectively, with 670 and 620 exact-supported hits. Today’s production reference contains 1,412 pairs. Source recovery, masking, scoring definitions and client configurations differ. A direct percentage-point comparison across generations would mix changes to the evaluator with changes to the solver.

| Promotion requirement | Current evidence | Decision |
| :--- | :--- | :--- |
| DynMicro F1 ≥96.2% and a strict lead over H | 99.21% whole-graph F1 with the optional analysis, tied with static | Unmet |
| Over 2,020 exact types, over 680 exact-supported hits and under 8,500 open operations on the locked scale | Historical exact-type and open-operation units unavailable. Best matched global pair in section 2 tied at 628 exact hits | Unverified |
| A useful joint proof inaccessible to the zero-token search | New conditional facts and stronger structural controls, no exclusive verified model result | Unmet |
| ≥14 hits on the historical 30-ticket lock and ≤1 hit of order variance | Equal forward/reverse totals on the separate 236-item schedule. Original 30-ticket file unavailable | Unverified |
| Simultaneous production recall, precision and certified exactness gains over H | Higher recall in some settings. Equal exact support and more unwitnessed five-hop destinations | Unmet |

**None of the five gates is fully established.** This checkpoint supports continued development. It does not authorize a release claim, a 57-project scale-up or a claim about unseen cohorts.

### Research priorities

1. **Finish the six-project soundness audit.** Publish the original counts, identity-aware interpretation and per-site failures together. Reject a name-only fix for metaclass handling. Keep runtime evidence outside the solver.
2. **Complete all 48 matched pairs and all 72 timing trials.** Report exact replication, graph and type agreement, counter differences, and per-project CPU medians. Retain each differing run.
3. **Separate compute limits from model choice.** Complete the deferred-queue study and attribute same-line calls at exact source spans. Distinguish missed admission, missing binding, scheduling and publication.
4. **Test the inheritance control.** Compare the 22 changed choices against S2 and O2 in native solves. Show results with Arrow removed and with the motivating call family removed. A gain confined to the motivating example has weak transfer evidence.
5. **Make the promotion decision from the completed evidence.** Publish the remaining milestone tables, dashboard and final monograph. Leave the historical baseline explicitly unavailable unless its locked source and labels can be restored.

## 12. Reproduction and evidence limits

The published evidence through M41 can be checked offline in a configured Python 3.12 checkout. The branch’s [dependency file](https://github.com/lkgv/PythonStAn/blob/67cf622765b24d0e4830a348ad73eaaca60194f7/research/requirements-v31.txt) lists the environment. In the checked-out repository, run

```sh
bash scripts/replay_v3_1.sh
```

The wrapper checks archived records without a model key. It does not regenerate the separate pending measurements described in this report. Independent reconstruction of live traces needs the pinned public projects and isolated test dependencies. Actual credentials, raw project traces and caches are excluded from this document.

**Statistical scope.** Each pair is counted once per project and view. Menu results are per scheduled call. Five-hop results are destination counts per root. The six projects were used for development, the locale grid was selected after inspecting discrepancies, and repeated runs on identical sources are checks of reproducibility rather than new projects. No population-wide confidence claim follows from these samples.
