# M85 · Which call edges require model direction?

31 December 2026 UTC · Pyxis 3.1 · DynMicro-160 development study

**Acceptance update** — [DynMicro PASSED](DYNMICRO_ACCEPTANCE.md) under the clarified 96.2% native and 99% event thresholds. Micro-tuning is frozen.

**Model direction recovered one joint exact pair beyond the static directions. Exhaustive static enumeration recovered that pair and three more.** Both directed variants recovered the same four previously missed ordinary graph edges. The one extra model-directed joint hit, `main.run_all → sinks.MetricSink.flush`, already had an exact client export. The verifier supplied its missing native support. This is evidence that direction affects what gets proved. It provides no evidence of an edge attainable only with a model.

## 1. Paired design

The [development plan](FINITE_PRODUCER_PLAN.md) fixes the inputs and separates two ways to request the same check. Each experiment used 160 programs × nine policies, plus 56 marked repeats for the 14 cases where an exact displayed signature can be decoded. That is 1,496 fresh solves per experiment, 2,992 altogether. Both use the same 504 reference pairs and compare with the earlier [unified build](body_unified.json). The earlier decisions were replayed with zero new provider calls. No entry-only body supplement contributes to an ordinary graph score.

* **Directed** uses a proposed scope, source location and members. P0 supplies static proposals. L supplies the locked model proposals. The separate −V arm substitutes the static verification directions while retaining L's seed proposals. The −O arm substitutes static seeds while retaining L's verification directions.
* **Enumerated** considers all candidates reached by the bounded source interpreter, irrespective of the directions. Its static P0 arm is the deterministic competitor. The L arm still uses its own seeds and role assignments. Neither search consults the reference labels.
* **Shared verifier** requires a direct zero-argument entry and a complete source-only evaluation in at most 4,096 steps across at most 24 flat modules. Input reads, incomplete evaluation, missing source identity or a matching unresolved operation cause refusal. An existing allocation and exact class binding must survive at the original producer. The method, physical use, arity and supporting inputs are checked again. A positive may-witness can add the corresponding value. It cannot by itself exclude alternatives. The certificate is subject to removal and downstream rederivation.

## 2. Direct graph outcomes

The ordinary export includes all provenances. Exact counts the exact client export, raw counts exact native pairs, and joint requires caller, target and line to coincide across the two. When multiple calls share a line, a separate statement receipt is necessary for attribution. Perfect counts programs with an exactly matching ordinary graph.

| Verifier | Policy | Ordinary TP / FP / FN | F1 % | Perfect / 160 | Exact TP | Raw TP | Joint TP | Joint F1 % |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Existing | U | 460 / 18 / 44 | 93.686 | 117 | 459 | 335 | 332 | 77.934 |
| Existing | P0 | 472 / 21 / 32 | 94.684 | 125 | 459 | 328 | 326 | 77.343 |
| Existing | L | 472 / 16 / 32 | 95.161 | 123 | 459 | 328 | 326 | 77.343 |
| Directed | P0 | 476 / 21 / 28 | 95.105 | 128 | 463 | 332 | 330 | 77.922 |
| Directed | L | 476 / 16 / 28 | 95.582 | 126 | 463 | 333 | 331 | 78.066 |
| Enumerated | P0 | 477 / 21 / 27 | 95.210 | 129 | 464 | 336 | 334 | 78.496 |
| Enumerated | L | 477 / 16 / 27 | 95.687 | 127 | 464 | 336 | 334 | 78.496 |
| Directed | L with signature decoder | 481 / 16 / 23 | 96.104 | 131 | 463 | 333 | 331 | 78.066 |
| Enumerated | L with signature decoder | 482 / 16 / 22 | 96.208 | 132 | 464 | 336 | 334 | 78.496 |

The best ordinary graph misses 22 reference pairs and adds 16 extras. Its 96.208% F1 exceeds the 96.2% native threshold. The same decoder treatment yields 99.110% in the events view and 99.801% in the body view. The 99.301% figure is the body result for the original decoder. The 160 programs are development data. No generalization claim follows from this comparison.

## 3. Attribution by statement and program

The table lists every new L joint pair under enumeration. Directed P0 and L are compared with their own earlier outcomes. Each listed result holds in the locked run.

| Program | Caller → target | Directed P0 | Directed L | Newly exported under enumeration |
|---|---|---:|---:|---:|
| d4_01 | `main.entry → client.RpcClient.ping` | No | No | No |
| d4_17 | `main.entry → plugins.MetricsPlugin.on_finish` | No | No | No |
| d7_01 | `main.run_all → sinks.MetricSink.flush` | No | Yes | No |
| d7_05 | `main.run_frame → pkt_codecs.JsonCodec.decode` | No | No | Yes |
| d7_12 | `main.save_valid → records_sieve.ValidRecord.persist` | Yes | Yes | Yes |
| d7_22 | `main.trigger_plugin → plugins_reg.CoverageCollector.report` | Yes | Yes | Yes |
| d7_23 | `main.consume_pay → queues.PayJob.settle_funds` | Yes | Yes | Yes |
| d7_24 | `main.handle_admin → layers.HardenedProdAuth.check` | Yes | Yes | Yes |

The directed −V count falls to 330 joint hits. Both −O and −A retain 331. The enumerated P0 and L policies each reach 334, two more than U. U itself beats both directed policies on this particular count. Every protected P0 and L gain above is accompanied by zero lost reference pairs and zero added extras in the corresponding raw, exact, joint and ordinary comparisons.

The finite interpreter completed 47 of the 160 programs (29.38%) in each protected arm, with 3,249 recorded steps and 44 candidate offers across the panel. Of 74 static and 57 model directions, four and five respectively yielded retained statement certificates. Enumeration retained eight without any directions. All retained certificates kept the open alternative and all survived through publication. Each corresponded to a distinct new joint pair in the reference, with zero duplicate credits. The [certificate table](body_finite.csv) includes all substitutions and both collapsed controls.

## 4. Safety, work and uncertainty

| Variant | Closed / violations | Normal exits / dead | Kept negatives / false silences | Decoys kept / 166 | Seed admissions | Queries visited | CPU s |
|---|---:|---:|---:|---:|---:|---:|---:|
| Existing P0 | 153 / 0 | 546 / 0 | 65 / 0 | 63 | 76 | 1,923 | 63.49 |
| Directed P0 | 153 / 0 | 546 / 0 | 65 / 0 | 63 | 76 | 1,922 | 80.40 |
| Enumerated P0 | 153 / 0 | 546 / 0 | 65 / 0 | 63 | 76 | 1,920 | 68.29 |
| Existing L | 153 / 0 | 546 / 0 | 66 / 0 | 64 | 67 | 1,917 | 70.37 |
| Directed L | 153 / 0 | 546 / 0 | 66 / 0 | 64 | 67 | 1,916 | 66.64 |
| Enumerated L | 153 / 0 | 546 / 0 | 66 / 0 | 64 | 67 | 1,914 | 75.06 |
| Enumerated C0 | 258 / 3 | 546 / 0 | 142 / 8 | 126 | 76 | 1,221 | 47.58 |
| Enumerated CL | 254 / 3 | 546 / 0 | 142 / 7 | 127 | 67 | 1,225 | 47.80 |

Each arm is checked on 791 dynamic type coordinates. Both collapsed controls certify more coordinates and retain more negatives. They also exclude observed values at three coordinates apiece and incorrectly silence executed functions. Neither protected policy incurs those errors. All rows above have zero deadline deferrals and zero exhaustion. CPU totals are single measurements summed across programs under concurrent work. They do not establish a speedup from model direction.

Paired uncertainty uses 10,000 resamples of whole programs with replacement. The exact two-sided test swaps both treatments' entire predictions for each program. Holm adjustment covers 91 contrasts in each experiment.

| Locked L against previous L | Gain in F1 (points) | Paired 95% interval | Swap p | Holm p |
|---|---:|---:|---:|---:|
| Directed, ordinary | +0.421 | +0.102 to +0.865 | 0.125 | 1.000 |
| Directed, joint | +0.723 | +0.148 to +1.392 | 0.0625 | 1.000 |
| Enumerated, ordinary | +0.526 | +0.107 to +1.031 | 0.0625 | 1.000 |
| Enumerated, joint | +1.153 | +0.434 to +1.993 | 0.0078125 | 0.7109375 |

Only four to eight programs change in each comparison. None passes the multiplicity-adjusted 5% threshold. These intervals compare verifier versions within L. They cannot establish a significant advantage for L over P0.

The clarified native threshold is met. Large-project promotion has independent gates. The model's five fewer ordinary extras relative to static P0 were already present before the new verifier. For large projects the separate Scale-3 study measures nonlocal receiver contracts without a deterministic no-argument benchmark entry.

## 5. Reproduce

Run `bash scripts/replay_v3_1.sh` from the branch root. The portable replay recomputes both sets of tables from the signed study receipts. It does not need a model, provider cache or project checkouts. The [finite certificate summary](body_finite.csv) comes from the [first and last settlement receipts](finite_method.json).

| Study | Evidence | Ordinary and exact graphs | Type and reachability safety | Pair changes | Per-program audit | Uncertainty |
|---|---|---|---|---|---|---|
| Directed | [JSON](body_bounded.json) | [CSV](body_bounded_graphs.csv) | [CSV](body_bounded_safety.csv) | [CSV](body_bounded_changes.csv) | [CSV](body_bounded_audit.csv) | [CSV](body_bounded_inference.csv) |
| Enumerated | [JSON](body_scan.json) | [CSV](body_scan_graphs.csv) | [CSV](body_scan_safety.csv) | [CSV](body_scan_changes.csv) | [CSV](body_scan_audit.csv) | [CSV](body_scan_inference.csv) |
