# Pyxis 3.1 M70 · DynMicro-160 coupled results

31 December 2026 · [Comparison plan](FIXPOINT_COMPARISON_PLAN.md) · [Execution](COUPLED_EXECUTION.md) · [Per-program evidence](coupled_micro.json)

**The locked model treatment reduces native false positives by five but still ties the static policy at 470 hits and 457 exact-supported hits.** It misses the 99% whole-graph F1 target on all three primary measures. Its native F1 is 94.85368%, its entry-specific F1 is 98.09810%, and its profiler-compatible F1 is 98.50449%. Both protected policies pass the observed safety checks. Both single-layer controls fail. This panel alone supplies no basis for a 57-project promotion.

## 1. Denominators and native output

All 1,440 primary sessions completed. We compared 160 isolated programs, 504 case-local reference pairs and 182 targeted pairs in each arm. A perfect program has an empty whole-graph symmetric difference. A target score uses the benchmark's target and caller rules. Precision, recall and F1 pool counts first. A native exact-supported hit is an observed pair with at least one exact derivation in the actual export. In a collapsed control, this label has lost the original provenance distinction.

| Arm | Whole TP / FP / FN | P % | R % | F1 % | Perfect | Exact hits / pairs | Target TP / FP / FN | Target F1 % | Decoy FP |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 337 / 60 / 167 | 84.88665 | 66.86508 | 74.80577 | 15 | 329 / 388 | 57 / 48 / 125 | 39.72125 | 44 |
| U | 458 / 19 / 46 | 96.01677 | 90.87302 | 93.37411 | 116 | 457 / 476 | 147 / 12 / 35 | 86.21701 | 10 |
| P0 | 470 / 22 / 34 | 95.52846 | 93.25397 | 94.37751 | 124 | 457 / 474 | 157 / 17 / 25 | 88.20225 | 15 |
| L | 470 / 17 / 34 | 96.50924 | 93.25397 | 94.85368 | 122 | 457 / 474 | 157 / 12 / 25 | 89.45869 | 10 |
| C0 | 470 / 22 / 34 | 95.52846 | 93.25397 | 94.37751 | 124 | 469 / 491 | 157 / 15 / 25 | 88.70056 | 14 |
| CL | 470 / 17 / 34 | 96.50924 | 93.25397 | 94.85368 | 122 | 469 / 486 | 157 / 10 / 25 | 89.97135 | 9 |
| -A | 470 / 17 / 34 | 96.50924 | 93.25397 | 94.85368 | 122 | 457 / 474 | 157 / 12 / 25 | 89.45869 | 10 |
| -V | 470 / 17 / 34 | 96.50924 | 93.25397 | 94.85368 | 122 | 457 / 474 | 157 / 12 / 25 | 89.45869 | 10 |
| -O | 470 / 22 / 34 | 95.52846 | 93.25397 | 94.37751 | 124 | 457 / 474 | 157 / 17 / 25 | 88.20225 | 15 |
| signature | 475 / 17 / 29 | 96.54472 | 94.24603 | 95.38153 | 127 | 457 / 474 | 162 / 12 / 20 | 91.01124 | 10 |

B is the global base. U adds uniform local analysis. P0 is Pyxis-0 and L is Pyxis-LLM with integrated scheduling, verification and open calls. C0 and CL are their paired collapsed controls. The minus arms substitute the static policy for one component in L. The signature row is a separate decoding diagnostic described below. C0 and CL reproduce the total native FP counts of their counterparts. Safety failures are visible in type and negative judgments even where this count stays unchanged.

## 2. Which programs changed

| Family | Cases | P0 TP / FP / FN | L TP / FP / FN | L F1 % | L events F1 % | Signature native TP / FP / FN |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| D1 | 18 | 61 / 0 / 0 | 61 / 0 / 0 | 100.0 | 100.0 | 61 / 0 / 0 |
| D2 | 20 | 72 / 3 / 2 | 72 / 3 / 2 | 96.6443 | 100.0 | 72 / 3 / 2 |
| D3 | 18 | 45 / 3 / 2 | 46 / 2 / 1 | 96.84211 | 98.94737 | 46 / 2 / 1 |
| D4 | 18 | 36 / 0 / 0 | 36 / 0 / 0 | 100.0 | 100.0 | 36 / 0 / 0 |
| D5 | 20 | 56 / 6 / 7 | 56 / 6 / 7 | 89.6 | 94.48819 | 56 / 6 / 7 |
| D6 | 20 | 71 / 0 / 0 | 71 / 0 / 0 | 100.0 | 100.0 | 71 / 0 / 0 |
| D7 | 24 | 79 / 4 / 11 | 79 / 4 / 11 | 91.32948 | 100.0 | 79 / 4 / 11 |
| D8 | 22 | 50 / 6 / 12 | 49 / 2 / 13 | 86.72566 | 94.01709 | 54 / 2 / 8 |

The five gains and five losses occur across nine programs. Five false positives disappear and none appear. Perfect native graphs fall from 124 to 122. A tie in hit totals hides this churn. See the [edge ledger](coupled_micro_changes.csv) for both endpoints and all views.

| Case | New hit | Lost hit | Removed FP |
| :--- | ---: | ---: | ---: |
| D3-13 | dialects.PostgresDialect.compile | — | dialects.OracleDecoyDialect.compile |
| D8-04 | gw.HttpGw.serve | — | gw.GrpcDecoyGw.serve |
| D8-06 | — | rpc_ext.make_xmlrpc_server | rpc_ext.FastcgiDecoyServer.serve_call |
| D8-07 | text_stages.StripHtmlStage.apply | — | text_stages.DropAllDecoyStage.apply |
| D8-08 | — | cli_pkg.AdminCli.run | — |
| D8-09 | drivers.RedisDrv.get_key | drivers.MemcacheDrv.get_key | — |
| D8-12 | — | telemetry.sinks.OtlpBatchSink.export | — |
| D8-15 | stores.RocksDbStore.put | — | stores.InMemDecoyStore.put |
| D8-19 | — | validators_ext.ConfiguredJwtValidator.verify | — |

D8-09 exchanges one feasible implementation for another. A single preferred driver cannot cover both settings. D8-06 exchanges a decoy and an observed factory for omissions. This explains why higher pooled precision can coexist with fewer perfect graphs.

## 3. Entry and event views

The shared client checks a specific invocation. The basic interpreter succeeds in 39 cases. The extended interpreter succeeds in 57, and the descriptor fallback adds two. These sets overlap with the basic interpreter. All 59 checked scalar results agree and none of 65 certified inactive functions are observed. The event view adds four observed ancestor links under the profiler's asynchronous caller convention. These links receive no solver credit. The final column adds an older connected structural heuristic for historical context only.

| Arm | Entry TP / FP / FN | F1 % | Events TP / FP / FN | F1 % | Events perfect | Historical events F1 % |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 384 / 39 / 120 | 82.8479 | 388 / 39 / 116 | 83.35124 | 68 | 86.12245 |
| U | 484 / 7 / 20 | 97.28643 | 488 / 7 / 16 | 97.6977 | 145 | 97.27626 |
| P0 | 492 / 8 / 12 | 98.00797 | 496 / 8 / 8 | 98.4127 | 150 | 97.28155 |
| L | 490 / 5 / 14 | 98.0981 | 494 / 5 / 10 | 98.50449 | 148 | 97.56573 |
| C0 | 492 / 10 / 12 | 97.81312 | 496 / 10 / 8 | 98.21782 | 149 | 97.09302 |
| CL | 490 / 7 / 14 | 97.9021 | 494 / 7 / 10 | 98.30846 | 147 | 97.37609 |
| -A | 490 / 5 / 14 | 98.0981 | 494 / 5 / 10 | 98.50449 | 148 | 97.56573 |
| -V | 490 / 5 / 14 | 98.0981 | 494 / 5 / 10 | 98.50449 | 148 | 97.56573 |
| -O | 492 / 8 / 12 | 98.00797 | 496 / 8 / 8 | 98.4127 | 150 | 97.28155 |
| signature | 495 / 5 / 9 | 98.60558 | 499 / 5 / 5 | 99.00794 | 153 | 97.56573 |

## 4. Uncertainty and the decoder diagnostic

| Pair | View | Δ F1 pp | 95% interval | Fewer / tied / more errors | Sign p |
| :--- | ---: | ---: | ---: | ---: | ---: |
| P0 → L | native | 0.476173 | [-0.328348, 1.395766] | 4 / 153 / 3 | 1.0 |
| P0 → L | entry | 0.09013 | [-0.513222, 0.790166] | 2 / 155 / 3 | 1.0 |
| P0 → L | events | 0.091788 | [-0.508356, 0.788358] | 2 / 155 / 3 | 1.0 |
| L → signature | native | 0.527843 | [0.105578, 1.038221] | 5 / 155 / 0 | 0.0625 |
| L → signature | entry | 0.50748 | [0.10129, 1.001714] | 5 / 155 / 0 | 0.0625 |
| L → signature | events | 0.50345 | [0.100489, 0.993648] | 5 / 155 / 0 | 0.0625 |

Intervals use 20,000 paired resamples of 160 programs with replacement, seed 314159, with F1 recomputed from pooled counts. The two-sided exact sign test counts programs with a change in FP + FN. Estimates describe sensitivity to case mix. The suite is curated, many programs share mechanisms, and the exploratory tests have no multiplicity correction.

Fourteen model replies copied an entire displayed signature instead of a symbolic ID. The locked parser rejected them. An offline diagnostic accepts only a unique, non-truncated exact display match, then reruns the standard gate. The 14 affected sessions increased admissions from five to thirteen. New true positives are in D8-06, 07, 08, 12 and 19. The other three incremental admissions add no net observed hit. The other 146 sessions are unchanged. The diagnostic reaches 99.00794% only on the profiler-compatible measure. It stays at 457 native exact hits. Selection after inspection and the sign test of 0.0625 limit the inference. This diagnostic does not replace the primary treatment.

## 5. Safety and negative coverage

All arms score 791 sidecar type sites and 546 normal exits. Covered means the analyzer returned a corresponding record. A missing record is a coverage gap. We separately track closed claims that omit an observation, open observations absent from the positive set, and incorrectly dead exits. The reachability audit checks all 647 observed functions among 667 distinct executed endpoints summed per program. The other 20 endpoints are class or module scopes. All 166 inactive decoys are checked. One case has a module excluded by the library filter. Nine independent rechecks reproduce the original graphs, type projections and admitted supports, recovering the full function scope. No labels enter verdict construction.

| Arm | Covered | Closed | Open misses | Violations | Dead exits | Silences before | After | In use | Negatives | Retained decoys |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 415 | 98 | 8 | 0 | 0 | 35 | 13 | 13 | 70 | 55 |
| U | 411 | 131 | 8 | 0 | 0 | 7 | 0 | 0 | 66 | 64 |
| P0 | 425 | 152 | 9 | 0 | 0 | 7 | 0 | 0 | 65 | 63 |
| L | 423 | 152 | 9 | 0 | 0 | 7 | 0 | 0 | 66 | 64 |
| C0 | 395 | 253 | 7 | 3 | 0 | 8 | 0 | 8 | 142 | 126 |
| CL | 394 | 251 | 7 | 3 | 0 | 7 | 0 | 7 | 142 | 127 |
| -A | 423 | 152 | 9 | 0 | 0 | 7 | 0 | 0 | 66 | 64 |
| -V | 423 | 152 | 9 | 0 | 0 | 7 | 0 | 0 | 66 | 64 |
| -O | 425 | 152 | 9 | 0 | 0 | 7 | 0 | 0 | 65 | 63 |
| signature | 429 | 152 | 9 | 0 | 0 | 7 | 0 | 0 | 66 | 64 |

P0 and L lose seven false silences each when R10 withdraws unsupported negatives. L retains 64 of 166 inactive decoys (38.55%) and P0 retains 63 (37.95%). B still has 13 false silences. C0 and CL deliberately use the pre-withdrawal column. Applying R10 alone removes those silences in a diagnostic, so this experiment cannot attribute all protection to the value split. Each collapsed control has three independent closed-type failures even under the current guarded type projection. The older projection has four. The protected policies show none. A zero on the observed subset provides no universal guarantee.

| Case | Coordinate | Collapsed closed prediction | Observed |
| :--- | :--- | :--- | :--- |
| D2-15 | main.entry.b | NoneType | units.SubUnit |
| D5-19 | main.entry return | coro_sm.DispatchCmd | builtins.int |
| D8-18 | main.pick_region return | reg_plugins.UsCcpaDecoyPlugin | reg_plugins.EuGdprPlugin |

| Case | Arms | Executed function certified unreachable |
| :--- | ---: | ---: |
| D3-13 | C0 | dialects.PostgresDialect.compile |
| D7-04 | C0, CL | jobs.hi |
| D7-06 | C0, CL | specs_mod.StrictIsoSpec.parse |
| D7-08 | C0, CL | buckets_mod.AuditHook.record |
| D7-08 | C0, CL | buckets_mod.emit |
| D7-09 | C0, CL | quorum.LeaderState.replicate |
| D7-10 | C0, CL | pipeline.verify_csrf_step |
| D7-24 | C0, CL | layers.HardenedProdAuth.check |

## 6. Treatment and cost accounting

All 320 protected-to-collapsed pairs pass source, policy, incoming support, admission and pre-merge checks. The controls rebuild the propagation state after the matched gate. All primary sessions settled without exhaustion or deferred local queries. Timings are sums of instrumented solver measurements on a shared machine. They exclude the provider and are sensitive to concurrency.

| Arm | Chosen | Source atoms | Admitted | Model queries offered | Changed visits | Local visits | Writes | Linked calls | CPU s | Wall s |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 19.57 | 18.07 |
| U | 0 | 0 | 0 | 0 | 0 | 1887 | 0 | 0 | 60.88 | 71.97 |
| P0 | 74 | 45 | 76 | 0 | 0 | 1924 | 1 | 1 | 57.28 | 74.61 |
| L | 57 | 36 | 67 | 64 | 761 | 1918 | 1 | 1 | 74.22 | 99.94 |
| C0 | 74 | 45 | 76 | 0 | 0 | 1227 | 0 | 0 | 41.71 | 48.31 |
| CL | 57 | 36 | 67 | 64 | 496 | 1229 | 0 | 0 | 43.72 | 72.9 |
| -A | 57 | 36 | 67 | 64 | 0 | 1918 | 1 | 1 | 48.77 | 56.96 |
| -V | 57 | 36 | 67 | 0 | 761 | 1918 | 1 | 1 | 67.01 | 82.8 |
| -O | 74 | 45 | 76 | 64 | 764 | 1924 | 1 | 1 | 67.71 | 81.0 |
| signature | 71 | 44 | 75 | 64 | 762 | 1923 | 1 | 1 | 74.51 | 109.1 |

Chosen targets count the explicit panel. Source atoms count accepted source choices, and admissions include further native supports. The support count can therefore exceed the number of chosen targets. Offered queries are nonlocal solver requests. Changed visits count visits in scopes with a changed policy. A stored proof can confirm an existing call. The single exported link in both protected policies is D6-01, the builder-recency proof for main.entry calling drivers.LiveDriver.send at line 7. This pair already occurs in B. Removing model A or V changes no native pair on this panel. Substituting static O reproduces P0 totals. This provides evidence of a selection effect and no incremental verified-call gain on these cases.

The [333 micro requests](micro_requests.json) used 557,487 input tokens, including 401,664 cached, and 6,582 output tokens. Estimated cost is $0.057055284, with zero truncations. Of 99 nonlocal responses, 64 offered hypotheses. Of 74 selection decisions, 57 were compatible, 14 copied displays, two failed the override rule, and one explicitly declined. No provider calls were necessary for outcome scoring, expanded coverage, the decoder comparison or resampling.

## 7. Reproduction and remaining checks

[Graph counts by family](coupled_micro_views.csv) · [Type, reach and budget counts](coupled_micro_safety.csv) · [Paired uncertainty](coupled_micro_paired.json) · [Decoder replay](micro_signature_diagnostic.json) · [Normalized decisions](micro_decisions.json)

Use CPython 3.12 with the repository dependencies, Z3, assertions enabled and PYTHONHASHSEED=0. From the repository root the first three commands check published evidence. Rebuilding raw sessions additionally requires the isolated benchmark sources. Every arm runs in its own process. Existing raw files are reused, so a fresh checkout gives the cleanest recheck.

~~~sh
python -m scripts.v31.fp_micro_tables
python -m scripts.v31.fp_paired_intervals
python -m scripts.v31.fp_micro_report

for arm in B U P0 L C0 CL -A -V -O
do
    python -m scripts.v31.fp_micro "$arm" micro
done
python -m scripts.v31.fp_all_functions
python -m scripts.v31.fp_signature_replay
python -m scripts.v31.fp_micro_scores --record
python -m scripts.v31.fp_micro_tables
~~~

Rebuilding records can change timings. Compare the counts, inputs and output digests separately. A subsequent candidate needs prospectively fixed decoding, an independent check of new exact receiver-target proofs and another full protected-versus-collapsed comparison. The Dev-6 and transfer criteria remain as specified in the plan.
