# Pyxis 3.1 M77 · Which call does the observer count?

31 December 2026 UTC · DynMicro-160 · CPython 3.12 · Frozen DeepSeek decisions · Zero additional inference calls

**Pyxis-LLM recovers 472 of 504 reference pairs with 16 extra pairs, five fewer than Pyxis-0.** Both policies recover 459 pairs tagged exact in the export and 325 backed by exact evidence at the same source line in native storage. Pyxis-LLM's whole-graph F1 rises to **95.161%**, short of the 99% gate. Its protected negative verifier retains 64 of 166 decoys with zero observed false silences. The matched collapsed treatment records seven false silences and three type violations.

A read-only model of CPython body entry reaches **497/504 with no extras**, or **99.301% F1**, after accounting for asynchronous task attribution, lazy generators and synthetic construction. This is a post hoc diagnostic. The ordinary call graph, proof counts and safety checks stay unchanged. No scale-up credit is assigned for changing the observer.

## 1. Experiment and definitions

* The two independent solver configurations share the M73 receiver correction and current frontend. Both preserve the provider choices locked at M70. The reference disables the two M76 transfer rules. The treatment enables literal method callers and known consumption through starred tuple expansion together. A separate signature decoder accepts unambiguous displayed names for 14 previously rejected replies. Its data are isolated throughout.
* Each configuration contains 160 programs × nine arms plus 14 programs × four decoder repeats. The two panels total **2,992 solver receipts** (2,880 locked and 112 decoder). Each project was staged in isolation. The input audit covers 325 Python files, 17 other program resources and 27 source-derived configuration cues. It checks file contents separately from the earlier Python-only digest. Neither the analyzer nor the proposal generator reads the reference labels.
* B denotes global Target-0. U denotes uniform local Target-1B. P0 and L are Pyxis-0 and Pyxis-LLM. C0 and CL merge the corresponding proposals into one layer and disable verified negative withdrawal for the scored control. The minus arms replace the model contribution to AdaptPolicy, VerifyGate and OpenSeed respectively with the matching P0 roles, queries or selections. The static machinery stays active. Inspect the policy hashes in [the panel](body_both.json) for each case.
* All whole-graph figures pool the 504 unique case-local caller and callee pairs. A perfect program has no missing or extra pair. The targeted task uses 182 designated pairs and its own caller rules. TP/FP/FN always appear in that order. Precision divides TP by predicted pairs, recall divides TP by reference pairs, and F1 is their harmonic mean. An extra means unmatched under this benchmark's observation model. A static edge feasible in another execution can therefore count as an FP.
* The same 160 programs supply the reference and treatment. Repeats increase the number of solver receipts without increasing the independent sample size. The comparisons are exploratory.

## 2. Ordinary export with both rules enabled

| Arm | Whole TP/FP/FN | P % | R % | F1 % | Perfect / 160 | Target TP/FP/FN | Decoy FP |
|---|---:|---:|---:|---:|---:|---:|---:|
| B | 341/62/163 | 84.62 | 67.66 | 75.193 | 16 | 61/49/121 | 45 |
| U | 460/18/44 | 96.23 | 91.27 | 93.686 | 117 | 149/10/33 | 9 |
| P0 | 472/21/32 | 95.74 | 93.65 | 94.684 | 125 | 159/15/23 | 14 |
| L | 472/16/32 | 96.72 | 93.65 | 95.161 | 123 | 159/10/23 | 9 |
| C0 | 470/23/34 | 95.33 | 93.25 | 94.283 | 124 | 157/15/25 | 14 |
| CL | 470/18/34 | 96.31 | 93.25 | 94.758 | 122 | 157/10/25 | 9 |
| -A | 472/16/32 | 96.72 | 93.65 | 95.161 | 123 | 159/10/23 | 9 |
| -V | 472/16/32 | 96.72 | 93.65 | 95.161 | 123 | 159/10/23 | 9 |
| -O | 472/21/32 | 95.74 | 93.65 | 94.684 | 125 | 159/15/23 | 14 |

The five fewer extras improve pooled F1 by 0.477 percentage points. The model and static exports disagree on nine programs. Across those programs the model gains five reference pairs, loses five others and removes five unmatched pairs. Four programs improve on F1, four get worse, and one changes its graph without changing F1. The paired interval includes zero. The evidence supports a precision effect on these cases and leaves transfer uncertain.

| Program | Hits gained by L | Hits lost by L | Extras added | Extras removed |
|---|---:|---:|---:|---:|
| d3_13 | main.entry → dialects.PostgresDialect.compile | — | — | main.entry → dialects.OracleDecoyDialect.compile |
| d8_04 | main.entry → gw.HttpGw.serve | — | — | main.entry → gw.GrpcDecoyGw.serve |
| d8_06 | — | main.boot_rpc → rpc_ext.make_xmlrpc_server | — | main.entry → rpc_ext.FastcgiDecoyServer.serve_call |
| d8_07 | main.run_pipe → text_stages.StripHtmlStage.apply | — | — | main.run_pipe → text_stages.DropAllDecoyStage.apply |
| d8_08 | — | main.launch → cli_pkg.AdminCli.run | — | — |
| d8_09 | main.entry → drivers.RedisDrv.get_key | main.entry → drivers.MemcacheDrv.get_key | — | — |
| d8_12 | — | main.init_sink → telemetry.sinks.OtlpBatchSink.export | — | — |
| d8_15 | main.open_store → stores.RocksDbStore.put | — | — | main.open_store → stores.InMemDecoyStore.put |
| d8_19 | — | main.task_check → validators_ext.ConfiguredJwtValidator.verify | — | — |

## 3. What reaches exact storage

| Arm | Raw exact hits/pairs | Export exact hits/pairs | Joint hits/pairs | Proof-linked hits | Entry F1 % | Event F1 % | Body F1 % | Body TP/FP/FN |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B | 326/386 | 333/394 | 326/386 | 0 | 83.136 | 83.636 | 84.211 | 392/35/112 |
| U | 334/398 | 459/477 | 331/347 | 0 | 97.395 | 97.804 | 98.495 | 491/2/13 |
| P0 | 327/384 | 459/475 | 325/338 | 1 | 98.113 | 98.516 | 99.205 | 499/3/5 |
| L | 327/384 | 459/475 | 325/338 | 1 | 98.204 | 98.608 | 99.301 | 497/0/7 |
| C0 | 358/432 | 469/492 | 355/375 | 0 | 97.716 | 98.121 | 98.608 | 496/6/8 |
| CL | 360/424 | 469/487 | 357/372 | 0 | 97.804 | 98.211 | 98.701 | 494/3/10 |
| -A | 327/384 | 459/475 | 325/338 | 1 | 98.204 | 98.608 | 99.301 | 497/0/7 |
| -V | 327/384 | 459/475 | 325/338 | 1 | 98.204 | 98.608 | 99.301 | 497/0/7 |
| -O | 327/384 | 459/475 | 325/338 | 1 | 98.113 | 98.516 | 99.205 | 499/3/5 |

Raw counts distinct pairs in exact solver records. Export exact counts pairs with an exact exported derivation. Joint matching intersects exact caller, target and line triples before collapsing lines. Two calls on a line can still differ, so the proof-linked column separately checks statement-level contract receipts. The raw, exact-export and joint pair sets agree between P0 and L on 160, 160 and 160 of 160 programs respectively. A collapsed control's exact label includes merged proposals and cannot certify the same guarantee.

## 4. Paired changes from the two M76 transfer rules

| Arm | Switches off | Switches on | Δ TP | Δ FP | Δ joint hits | Δ closed | Δ false silences |
|---|---:|---:|---:|---:|---:|---:|---:|
| B | 337/60/167 | 341/62/163 | 4 | 2 | 4 | 0 | 0 |
| U | 458/18/46 | 460/18/44 | 2 | 0 | 4 | 0 | 0 |
| P0 | 470/21/34 | 472/21/32 | 2 | 0 | 2 | 0 | 0 |
| L | 470/16/34 | 472/16/32 | 2 | 0 | 2 | 0 | 0 |
| C0 | 470/23/34 | 470/23/34 | 0 | 0 | 0 | 0 | 0 |
| CL | 470/18/34 | 470/18/34 | 0 | 0 | 0 | 0 | 0 |
| -A | 470/16/34 | 472/16/32 | 2 | 0 | 2 | 0 | 0 |
| -V | 470/16/34 | 472/16/32 | 2 | 0 | 2 | 0 | 0 |
| -O | 470/21/34 | 472/21/32 | 2 | 0 | 2 | 0 | 0 |

The comparison holds the updated frontend fixed. Historical changes from M70 to this common reference are listed separately in [body_historical.csv](body_historical.csv). Relative to M70, L loses two unmatched BaseRec calls in D2-10 and acquires one unmatched caller of run_probe in D5-11 before either switch is enabled. Turning both on then adds the two check methods to D5-11 at statement 66 and leaves L's unmatched count at 16. The two protected arms both receive those effects. The improvements do not identify a provider-specific contribution.

## 5. Safety and retained negatives

| Arm | Closed/sites | Violations | Dead/exits | Negatives | False silences | Decoys retained/checked | Withdrawals logged | Admissions/attempts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B | 98/791 | 0 | 0/546 | 70 | 13 | 55/166 | 35 | 0/0 |
| U | 131/791 | 0 | 0/546 | 66 | 0 | 64/166 | 75 | 0/0 |
| P0 | 152/791 | 0 | 0/546 | 65 | 0 | 63/166 | 75 | 76/76 |
| L | 152/791 | 0 | 0/546 | 66 | 0 | 64/166 | 75 | 67/67 |
| C0 | 253/791 | 3 | 0/546 | 142 | 8 | 126/166 | 77 | 76/76 |
| CL | 251/791 | 3 | 0/546 | 142 | 7 | 127/166 | 76 | 67/67 |
| -A | 152/791 | 0 | 0/546 | 66 | 0 | 64/166 | 75 | 67/67 |
| -V | 152/791 | 0 | 0/546 | 66 | 0 | 64/166 | 75 | 67/67 |
| -O | 152/791 | 0 | 0/546 | 65 | 0 | 63/166 | 75 | 76/76 |

The analyzer returned records for 426 of 791 measured type sites in P0 and 424 in L. We check 546 normal exits and all 647 observed function endpoints. The remaining 20 of 667 case-local endpoints are classes or modules. An uncovered site contributes no closed claim. Zero observed violations therefore has limited scope. More certified negatives in a collapsed arm come with empirically false conclusions. Withdrawals are the verified client's audit trail, including the counterfactual check run on the collapsed graphs. The collapsed scores themselves use the pre-withdrawal verdicts. This experiment changes both the abstract value domain and negative release. It cannot attribute the safety difference wholly to either one.

## 6. Observer and proposal decoding

| Policy | View | Whole TP/FP/FN | P % | R % | F1 % | Perfect / 160 |
|---|---:|---:|---:|---:|---:|---:|
| P0 | native | 472/21/32 | 95.740 | 93.651 | 94.684 | 125 |
| P0 | entry | 494/9/10 | 98.211 | 98.016 | 98.113 | 149 |
| P0 | events | 498/9/6 | 98.225 | 98.810 | 98.516 | 150 |
| P0 | bodies | 499/3/5 | 99.402 | 99.008 | 99.205 | 155 |
| L | native | 472/16/32 | 96.721 | 93.651 | 95.161 | 123 |
| L | entry | 492/6/12 | 98.795 | 97.619 | 98.204 | 147 |
| L | events | 496/6/8 | 98.805 | 98.413 | 98.608 | 148 |
| L | bodies | 497/0/7 | 100.000 | 98.611 | 99.301 | 153 |
| L with decoder | native | 477/16/27 | 96.755 | 94.643 | 95.687 | 128 |
| L with decoder | entry | 497/6/7 | 98.807 | 98.611 | 98.709 | 152 |
| L with decoder | events | 501/6/3 | 98.817 | 99.405 | 99.110 | 153 |
| L with decoder | bodies | 502/0/2 | 100.000 | 99.603 | 99.801 | 158 |

**Entry** specializes one invocation on finite source-checked fragments. **Events** keeps invocation pairs and additionally models a scheduling ancestor. **Bodies** predicts the immediate project caller at frame entry. Each retains a distinct pair set. The body observer conditions on an ordinary CPython 3.12 task factory, the standard library and the recognized source patterns in [the plan](BODY_OBSERVER_PLAN.md). It rejects ambiguous additional invocations or unsupported dispatch. These are its complete changes from the L event view.

| Program | Change | Caller | Callee | Observed |
|---|---:|---:|---:|---:|
| d3_14 | removed | drivers.TransportConfig | drivers.TransportConfig.__post_init__ | no |
| d5_05 | removed | main.handle_req | main.verify_in_task | no |
| d5_11 | added | main.entry | probes.run_probe | yes |
| d5_11 | removed | main.fanout | probes.run_probe | no |
| d5_15 | removed | main.run_with_cb | exporters.on_done | no |
| d5_15 | removed | main.run_with_cb | main.job | no |
| d5_20 | removed | main.entry | pruning.lazy_stream | no |

The five decoder recoveries are D8-06, D8-07, D8-08, D8-12 and D8-19. They improve native L hits from 472 to 477 and leave exact support unchanged. The remaining body-view misses are D8-05, the decorated registry target, and D8-09, the alternate environment-selected cache driver. The configuration file in D8-09 is a cue. Its presence cannot establish that the program actually reads that data or that a particular environment variable has a fixed value.

## 7. Family and difficulty breakdown

| Subset | Programs | P0 native | L native | P0 F1 % | L F1 % | L bodies | L body F1 % |
|---|---:|---:|---:|---:|---:|---:|---:|
| D1 | 18 | 61/0/0 | 61/0/0 | 100.000 | 100.000 | 61/0/0 | 100.000 |
| D2 | 20 | 72/1/2 | 72/1/2 | 97.959 | 97.959 | 74/0/0 | 100.000 |
| D3 | 18 | 45/3/2 | 46/2/1 | 94.737 | 96.842 | 47/0/0 | 100.000 |
| D4 | 18 | 36/0/0 | 36/0/0 | 100.000 | 100.000 | 36/0/0 | 100.000 |
| D5 | 20 | 58/7/5 | 58/7/5 | 90.625 | 90.625 | 63/0/0 | 100.000 |
| D6 | 20 | 71/0/0 | 71/0/0 | 100.000 | 100.000 | 71/0/0 | 100.000 |
| D7 | 24 | 79/4/11 | 79/4/11 | 91.329 | 91.329 | 90/0/0 | 100.000 |
| D8 | 22 | 50/6/12 | 49/2/13 | 84.746 | 86.726 | 55/0/7 | 94.017 |
| anchor | 24 | 49/1/1 | 49/1/1 | 98.000 | 98.000 | 50/0/0 | 100.000 |
| core_2hop | 136 | 423/20/31 | 423/15/31 | 94.314 | 94.843 | 447/0/7 | 99.223 |
| all | 160 | 472/21/32 | 472/16/32 | 94.684 | 95.161 | 497/0/7 | 99.301 |

D1–D8 partition the suite by mechanism. Anchor and core rows partition the same programs again by tier. All row counts are program counts. Raw values by arm, decoder and view are available in [body_graphs.csv](body_graphs.csv).

## 8. Paired inference

| Contrast | View | Changed graphs | Wins/ties/losses | Δ F1 pp | 95% interval, pp | Two-sided p | Holm p |
|---|---:|---:|---:|---:|---:|---:|---:|
| P0 to L | native | 9 | 4/152/4 | 0.477 | -0.320 to 1.392 | 0.37500 | 1.0000 |
| P0 to L | exact | 0 | 0/160/0 | 0.000 | 0.000 to 0.000 | 1.00000 | 1.0000 |
| P0 to L | joint | 0 | 0/160/0 | 0.000 | 0.000 to 0.000 | 1.00000 | 1.0000 |
| P0 to L | events | 7 | 2/154/4 | 0.092 | -0.505 to 0.799 | 1.00000 | 1.0000 |
| P0 to L | bodies | 7 | 2/154/4 | 0.096 | -0.502 to 0.804 | 1.00000 | 1.0000 |
| L decoder | native | 5 | 5/155/0 | 0.526 | 0.105 to 1.026 | 0.06250 | 1.0000 |
| L decoder | exact | 0 | 0/160/0 | 0.000 | 0.000 to 0.000 | 1.00000 | 1.0000 |
| L decoder | joint | 0 | 0/160/0 | 0.000 | 0.000 to 0.000 | 1.00000 | 1.0000 |
| L decoder | events | 5 | 5/155/0 | 0.501 | 0.100 to 0.981 | 0.06250 | 1.0000 |
| L decoder | bodies | 5 | 5/155/0 | 0.500 | 0.100 to 0.978 | 0.06250 | 1.0000 |
| L implementation | native | 1 | 1/159/0 | 0.212 | 0.000 to 0.660 | 1.00000 | 1.0000 |
| L implementation | exact | 1 | 1/159/0 | 0.217 | 0.000 to 0.679 | 1.00000 | 1.0000 |
| L implementation | joint | 1 | 1/159/0 | 0.201 | 0.000 to 0.643 | 1.00000 | 1.0000 |
| L implementation | events | 1 | 1/159/0 | 0.202 | 0.000 to 0.631 | 1.00000 | 1.0000 |
| L implementation | bodies | 1 | 1/159/0 | 0.402 | 0.000 to 1.249 | 1.00000 | 1.0000 |

The bootstrap samples complete programs with replacement 10,000 times using seed 31077 and recomputes pooled F1 on each draw. Interval endpoints are the 250th and 9,750th ordered differences. The two-sided paired randomization test swaps each program's entire comparison. An integer dynamic program counts pooled numerator and denominator outcomes with absolute F1 difference at least as large as observed. Holm adjusts the entire family of 21 comparisons, including the two views omitted from the condensed table. Full precision is in [body_inference.csv](body_inference.csv). Wins and losses compare per-program F1. A changed graph can tie. This test describes sensitivity under within-program exchangeability, with shared mechanisms and post hoc analysis limiting interpretation.

## 9. Cost and solver work

| Arm | Visits | Deferred | Exhausted | CPU s | Elapsed sum s | Median s | P95 s | Max s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B | 0 | 0 | 0 | 11.68 | 29.90 | 0.114 | 0.596 | 1.148 |
| U | 1888 | 0 | 0 | 68.72 | 226.32 | 0.778 | 4.634 | 7.819 |
| P0 | 1925 | 0 | 0 | 88.50 | 300.55 | 1.186 | 6.639 | 9.641 |
| L | 1919 | 0 | 0 | 90.20 | 280.35 | 0.998 | 5.633 | 11.898 |
| C0 | 1229 | 0 | 0 | 60.79 | 203.83 | 0.832 | 4.081 | 7.723 |
| CL | 1231 | 0 | 0 | 59.16 | 178.87 | 0.719 | 3.843 | 5.912 |
| -A | 1919 | 0 | 0 | 97.04 | 348.14 | 1.383 | 6.496 | 11.383 |
| -V | 1919 | 0 | 0 | 64.04 | 197.62 | 0.851 | 3.128 | 7.116 |
| -O | 1925 | 0 | 0 | 63.33 | 195.54 | 0.600 | 4.322 | 7.749 |

Times above are for the 1,440 locked treatment receipts. The two complete panels total 1,192.68 process CPU seconds, zero solver exhaustions and 0 deferred local visits. Recorded elapsed times include substantial concurrent CPU sharing. They are unsuitable for speedup claims. Inference remained at the pre-existing locked campaign cost. The additional model charge for this experiment was $0.

## 10. Reproduction and decision

Run `bash scripts/replay_v3_1.sh` in a clean CPython 3.12 checkout with the project dependencies. The M77 checks verify staged input hashes and re-derive all six CSVs from the published case panels without a provider, private traces or fresh solves. The checks can be run individually with `python -m scripts.v31.fp_body_inputs`, `python -m scripts.v31.fp_body_tables` and `python -m scripts.v31.fp_body_inference`. The private score join and receipt compaction are separate, explicitly invoked build steps.

[Input audit](body_inputs.json) · [Switches off](body_corrected.json) · [Switches on](body_both.json) · [Pair changes](body_changes.csv) · [Attribution changes](body_attribution.csv) · [Safety and timing](body_safety.csv)

**Decision.** Retain the two transfer rules as a common positive control. Continue looking for receiver proofs whose targets depend on the proposal and remain exact in the exported graph. Keep native whole-graph F1 and the matched proof test as prerequisites for the 57-project study. Treat the body observer and decoder as separately labelled diagnostics.
