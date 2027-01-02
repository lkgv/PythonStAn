# Pyxis v3.1 · All-9 final results

**S6D23 · 2 January 2027 UTC · Blind-48 remains on hold**

**L improved recall and Witnessed Share over independent static allocation on every project in both builds.** The improvement in proof credit was much smaller. Compared with the matched `-V` control, L added 1,086 observed exports in Full and 1,237 in Library without losing an observed pair. One addition in Full qualified for Joint. None did in Library.

**Strict review failed.** Library tied on a criterion requiring positive Joint lift. Separately, the OpenScan sweep removed two client Exact exports on Supervisor in each build. The individual scores are complete. The failed comparisons remain disqualified for an isolation claim. The registered engine is unchanged. There were no blind inputs, new API calls or new charges.

[49 statistical tables](SCALE3_VERIFYGATE_APPENDIX.md) · [Decision criteria](scale3_s6d23/gates.csv) · [Panel failures](scale3_s6d23_isolation.csv) · [Result manifest](scale3_s6d23/manifest.json) · [Registered protocol](../../../scripts/s3/coupled9/PROTOCOL.md)

## Decision criteria

Each build has 108 cells across nine development projects and twelve arms. Both use the same 6,716 observed production caller–callee pairs. Full includes tests during analysis. Library uses external entry points without the test tree. Since their observations overlap, each build has its own totals.

| Registered criterion for L | Full | Library |
|---|---:|---:|
| Zero real closed-type errors | 0 / 3,084 | 0 / 3,054 |
| Zero witnessed false silences | 0 / 5,179 | 0 / 5,179 |
| Strictly positive observed Joint gain over −V | **+1** | **0 · missed** |
| At least 20% less counted work than coupled Scan | 70.24% | 75.92% |
| Recall gain over P0 | +17.35 pp | +19.76 pp |
| Witnessed Share gain over P0 | +0.74 pp | +1.56 pp |
| Recall gain over mask-free Allocate | +6.03 pp | +6.45 pp |
| Witnessed Share gain over mask-free Allocate | +6.72 pp | +7.18 pp |
| **Numerical criteria met** | **8 / 8** | **7 / 8** |
| Separate OpenScan isolation requirement | Failed on Supervisor | Failed on Supervisor |

The eight checks use the registered [integer comparisons](../../../scripts/s3/s6d23_review/aggregate.py). The efficiency gate compares L against coupled Scan. OpenScan is a separate diagnostic. Its failure invalidates the additive isolation claim in both builds. A pass in the Full numerical column cannot authorize generalization.

## What improved

Recall is the share of observed pairs the client exported. Witnessed Share is the share of exports seen in the recorded executions. It measures selectivity under those tests. Unwitnessed exports could be feasible. Exact counts observed client Exact pairs. Joint additionally requires native Exact support on the same caller, callee and line before projection to pairs. Entry into a method and successful completion of an earlier constructor are separate obligations.

| Build | Arm | Hits | Exports | Recall | Witnessed Share | Exact | Joint |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full | B | 3,233 | 9,451 | 48.14% | 34.21% | 3,206 | 3,043 |
| Full | P0 | 5,065 | 12,836 | 75.42% | 39.46% | 3,425 | 3,226 |
| Full | NoV | 4,029 | 10,903 | 59.99% | 36.95% | 3,273 | 3,092 |
| Full | -V | 5,144 | 12,653 | 76.59% | 40.65% | 3,425 | 3,227 |
| Full | Allocate | 5,825 | 17,398 | 86.73% | 33.48% | 3,425 | 3,226 |
| Full | L | 6,230 | 15,499 | 92.76% | 40.20% | 3,426 | 3,228 |
| Full | ProofScan | 6,230 | 15,499 | 92.76% | 40.20% | 3,426 | 3,228 |
| Full | OpenScan | 6,309 | 39,229 | 93.94% | 16.08% | 3,426 | 3,228 |
| Full | Scan | 6,309 | 39,226 | 93.94% | 16.08% | 3,426 | 3,228 |
| Full | StaticScan | 6,309 | 39,278 | 93.94% | 16.06% | 3,426 | 3,227 |
| Full | C0 | 4,767 | 12,420 | 70.98% | 38.38% | 3,576 | 3,336 |
| Full | CL | 5,821 | 14,504 | 86.67% | 40.13% | 3,750 | 3,530 |
| Library | B | 2,956 | 8,905 | 44.01% | 33.19% | 2,925 | 2,785 |
| Library | P0 | 4,891 | 12,477 | 72.83% | 39.20% | 2,916 | 2,776 |
| Library | NoV | 3,716 | 10,242 | 55.33% | 36.28% | 2,914 | 2,775 |
| Library | -V | 4,981 | 12,172 | 74.17% | 40.92% | 2,915 | 2,776 |
| Library | Allocate | 5,785 | 17,227 | 86.14% | 33.58% | 2,916 | 2,776 |
| Library | L | 6,218 | 15,256 | 92.58% | 40.76% | 2,915 | 2,776 |
| Library | ProofScan | 6,218 | 15,256 | 92.58% | 40.76% | 2,915 | 2,776 |
| Library | OpenScan | 6,298 | 38,969 | 93.78% | 16.16% | 2,915 | 2,776 |
| Library | Scan | 6,298 | 38,969 | 93.78% | 16.16% | 2,915 | 2,776 |
| Library | StaticScan | 6,297 | 39,036 | 93.76% | 16.13% | 2,916 | 2,776 |
| Library | C0 | 4,689 | 12,126 | 69.82% | 38.67% | 3,390 | 3,169 |
| Library | CL | 5,840 | 14,451 | 86.96% | 40.41% | 3,582 | 3,366 |

B is unassisted. P0 includes all shared deterministic upgrades. NoV keeps guided seeds and scheduling with verification disabled. The `-V` control keeps those inputs and deterministic verification. Allocate chooses offers independently of L’s sites or widths. ProofScan enumerates property and alias proofs. Scan combines that search with exhaustive auxiliary enumeration. StaticScan uses static allocation inputs. C0 and CL collapse P0 and L to a single evidence layer. Their additional proof labels come with observed safety failures. The OpenScan rows are descriptive only.

### Guided versus independent selection

| Build | Observed gained / lost | Net hits | Net exports | Net unwitnessed exports | Projects ahead on both rates |
|---|---:|---:|---:|---:|---:|
| Full | 423 / 18 | +405 | −1,899 | −2,304 | 9 / 9 |
| Library | 449 / 16 | +433 | −1,971 | −2,404 | 9 / 9 |

The comparison matches nominal seed, legacy and auxiliary budgets. L and Allocate each received 7,323 auxiliary units and 9,825 members. Their groupings and executed visits differ. L consumed 19,913 versus 19,722 counted units in Full, and 13,128 versus 12,988 in Library. This is a comparison of equal offered capacity. L executed 0.97% and 1.08% more counted work, respectively.

Removing any single project left L ahead of Allocate. The smallest remaining recall and share gains were +5.33 and +5.68 points in Full, and +5.94 and +6.13 in Library. For each of these four comparisons, only two of the 512 complete project swaps reached the observed absolute pooled difference. The Holm-adjusted tail was 24/512 across the twelve prespecified comparisons. These are descriptive checks on reused development projects. The smaller Full share gain over P0 was sensitive to project composition, reaching −0.014 points in one omission.

[Paired contrasts](scale3_s6d23/contrasts.csv) · [Project sensitivity](scale3_s6d23/sensitivity.csv) · [Leave-one-out results](scale3_s6d23/leave_one_out.csv)

### Which projects drove the result?

Each hit column gives L’s observed production pairs. Changes compare L to the indicated control in the same build. The figures are gross gains less losses. For the `-V` comparison, the loss count was zero in every row.

| Project | Observed | Full hits | Δ vs −V | Δ vs Allocate | Library hits | Δ vs −V | Δ vs Allocate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 822 | 794 | +42 | +12 | 789 | +48 | +12 |
| Lektor | 1,365 | 1,319 | +197 | +93 | 1,318 | +262 | +97 |
| Celery | 3,114 | 2,782 | +675 | +213 | 2,792 | +705 | +219 |
| PyJWT | 104 | 102 | +14 | +5 | 102 | +14 | +5 |
| DiskCache | 303 | 288 | +17 | +13 | 280 | +48 | +29 |
| Arrow | 170 | 162 | +31 | +19 | 157 | +46 | +19 |
| WTForms | 248 | 227 | +76 | +27 | 227 | +80 | +29 |
| Furl | 251 | 238 | +4 | +1 | 235 | +4 | +1 |
| Mezzanine | 339 | 318 | +30 | +22 | 318 | +30 | +22 |

Celery contributed 675 of 1,086 Full gains and 705 of 1,237 Library gains over `-V`. L beat `-V` on recall in all nine projects and on Witnessed Share in six. Pooled Witnessed Share fell by 0.46 percentage points in Full and 0.16 points in Library. This limits the selectivity claim to the specific controls L beat.

## What the verifier established

| Evolution of observed pairs | Full | Library |
|---|---:|---:|
| NoV → −V, net observed exports | +1,115 | +1,265 |
| NoV → −V, net Joint | +135 | +1 |
| −V → L, absent to weak only | +1,085 | +1,237 |
| −V → L, absent to Joint | +1 | 0 |
| −V → L, existing export upgraded to Joint | 0 | 0 |
| −V → L, Joint lost | 0 | 0 |
| L versus Allocate, Joint gained / lost | 2 / 0 | 1 / 1 |

In Full, the sole marginal Joint hit was `PyJWT.decode_complete → PyJWS.decode_complete` at line 57. The driver allocated an object at statement 16202 and called it at 16207. The use at 4074 instead required the captured receiver from allocation 3731, capture 3733 and slot 3257. The verifier linked these identities with a Full-only driver. Against Allocate, Full also gained a Joint pair in Arrow. Library gained one in Arrow and lost one in Mezzanine.

The [constructor audit](SCALE3_VERIFYGATE_CONSTRUCTORS.md) explains the interpretation. The receipt identifies the object and recorded route. It does not independently prove that every earlier configuration-dependent factory returns normally. The [prespecified evidence-removal check](scale3_s6d23/stress.csv) removes the Full increment when the affected lines or entire pairs are excluded symmetrically, leaving 3,227 versus 3,227. Library stays at 2,776 versus 2,776. This sensitivity calculation leaves the registered scores intact.

The lexical screen flagged two shared receipt locations. Celery’s dynamically installed descriptor is defined in a module-level helper, where `__getter` is outside class-private mangling. The class scan also sees private attributes elsewhere in the owner. DiskCache’s `Constant` construction at line 34 is in the module body. The function-and-class definition index had no entry for that module caller. The two locations were present in both `-V` and L. The additional PyJWT receipt had neither flag.

[Evidence transitions](scale3_s6d23_transitions.csv) · [Physical receipts](scale3_s6d23/authority.csv) · [Lexical audit](scale3_s6d23/lexical.csv)

### The original 599 incoming name matches

These were selected from earlier guided results, with seven Full and two Library builds. They are a fixed case list. They supply no extra observations to the All-9 endpoints. All 763 earlier event occurrences were matched, including 762 request-bearing occurrences. Each of the 599 pairs had at least one request.

| Project | Build | Cases | −V exports | L exports | L Exact | L Joint | Gains with production roots |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Lektor | Full | 170 | 94 | 170 | 1 | 0 | 0 |
| PyJWT | Full | 14 | 0 | 14 | 1 | 1 | 0 |
| DiskCache | Full | 13 | 9 | 13 | 0 | 0 | 0 |
| Arrow | Full | 14 | 8 | 14 | 0 | 0 | 0 |
| WTForms | Full | 13 | 1 | 13 | 0 | 0 | 0 |
| Furl | Full | 5 | 5 | 5 | 0 | 0 | 0 |
| Mezzanine | Full | 33 | 27 | 33 | 0 | 0 | 0 |
| Supervisor | Library | 36 | 20 | 36 | 0 | 0 | 0 |
| Celery | Library | 301 | 97 | 301 | 8 | 0 | 0 |

L retained all 599 exports, including 338 missing from the matching `-V` graph. Of these 599, **589 lacked client Exact, nine had client Exact without Joint, and one had a rooted instance receipt with Joint**. The one root required a Full driver. There were zero production-only rooted instance receipts on this cohort.

The strongest host evidence for 413 pairs lacked a path to a root, 108 lacked a bound entry, 39 had external hosts, 18 lacked a current entry and three had mixed frames. Seventeen had a production path and one had an additional driver path. Reaching the host alone does not supply the receiver token at the use.

[Historical pair evidence](scale3_s6d23_history/ingress/pairs.csv) · [Original and alternate builds](scale3_s6d23_cohort/contrasts.csv) · [Events](scale3_s6d23_history/ingress/events.csv)

## Duplicate support, Mono and the old losses

The registered engine defines closed exact values by an empty open boundary and heuristic support contained in exact support. It skips seed admission to populated closed exact slots and checks again at commit. It keeps derivations needed for retraction. At publication, only the same ordinary invocation at the same closed, successfully bound statement can shadow a duplicate weak record. Nested calls remain visible.

| L production measure | Full | Library |
|---|---:|---:|
| Unfiltered journal Mono | 6,226 | 6,048 |
| Duplicate sites / Mono restored | 0 / 0 | 20 / 17 |
| Visible Mono used for comparison | 6,226 | 6,065 |
| Direct-target diagnostic Mono | 6,298 | 6,141 |
| Visible Mono gained / lost against −V | 0 / 53 | 0 / 55 |
| Visible departures explained by nested effects | 53 | 55 |
| Observed Joint gained / lost against B | 219 / 34 | 16 / 25 |

All nine S6D18 Celery Full statements now have the original singleton target and same-statement native support for Joint. Their Library counterparts remain open. Against `-V`, the direct-target totals were identical in each build. The 53 and 55 visible departures reflect nested effects. Treating the direct-target diagnostic as the primary score would conceal those effects.

The historical S6D22 Joint losses against B are distinct from duplicate support. All seven Lektor Full, 15 Celery Library and two Supervisor Library pairs remain exported without Joint in L. The seven Lektor frames were dormant. Of the 17 Library cases, 16 had an external entry without ordinary support and one was unresolved. In the fresh comparison, 31 of 34 Full and all 25 Library Joint losses against B remained exported. None overlapped a duplicate restoration.

[Historical Mono statements](scale3_s6d23_history/support/crosswalk.csv) · [Prior losses](scale3_s6d23_history/support/joint_retest.csv) · [Fresh departures](scale3_s6d23_history/support/joint_losses.csv) · [Mono by arm](scale3_s6d23/mono.csv)

## Search cost and computation

| Measure | Full | Library |
|---|---:|---:|
| L / coupled Scan work | 19,913 / 66,920 | 13,128 / 54,521 |
| Registered work saved | 70.24% | 75.92% |
| Extended work saved | 69.95% | 75.61% |
| L / ProofScan property and alias checks | 11,363 / 19,208 | 4,783 / 7,013 |
| Proof checks saved | 40.84% | 31.80% |
| Enumerated property candidates / refused in ProofScan | 9,585 / 9,585 | 3,488 / 3,488 |
| ProofScan enumeration CPU | 10.22 s | 5.14 s |
| L / Scan solver CPU | 1,330.37 / 1,431.54 s | 540.35 / 523.77 s |
| L / Scan CPU through client extraction | 1,476.02 / 1,582.23 s | 594.95 / 594.82 s |
| Scan’s observed hits retained by L | 98.75% | 98.73% |
| L Witnessed Share lead over Scan | +24.11 pp | +24.60 pp |

The work measure adds submitted seeds, property attempts and charged auxiliary offers. Extended work adds delivered nonproperty legacy requests, alias attempts and initializer checks. These are counts of search work. Solver CPU was 7.07% lower in Full and 3.17% higher in Library. Each arm ran once, so small timing differences carry uncertainty. All 216 solves settled with zero global budget exhaustion. Local refinement still used its bounded roster. Candidate truncation and watchdog counters are included in the [work records](scale3_s6d23/work.csv).

**ProofScan** produced identical exported, Exact and Joint pair sets to L in both builds. Its proof savings were below the historical 85% reference. **Coupled Scan** found 79 and 80 extra observed pairs while exporting a net 23,727 and 23,713 more pairs. Its Joint sets matched L. These are the comparisons used for proof efficiency and the cumulative work gate.

**OpenScan** attempted an extra exhaustive pass. The standalone offer counts were 7,323 and 46,498 per build, a difference of 84.25%. The failed isolation check below bars a claim that this second pass only added weak targets.

[Work and timing](scale3_s6d23/costs.csv) · [Enumeration](scale3_s6d23/scans.csv) · [Unrounded set turnover](scale3_s6d23/turnover.csv)

## Safety and the scope of zero

| Build and arm | Real errors / closed | False silences / checked | Certified negatives retained | Dead exits |
|---|---:|---:|---:|---:|
| Full L | 0 / 3,084 | 0 / 5,179 | 0 | 0 |
| Full C0 | 401 / 4,377 | 49 / 5,179 | 52 | 0 |
| Full CL | 403 / 4,412 | 47 / 5,179 | 49 | 0 |
| Library L | 0 / 3,054 | 0 / 5,179 | 0 | 0 |
| Library C0 | 360 / 4,217 | 227 / 5,179 | 285 | 0 |
| Library CL | 352 / 4,258 | 179 / 5,179 | 225 | 0 |

L had zero production raw type flags in Full. Library had four, all on `self` in PyJWT’s `_validate_aud`, `_validate_claims`, `_validate_iss` and `_validate_required_claims`. The Full B hierarchy identifies the observed `CompressedPyJWT` as an external test subclass. Both builds had zero residual trace errors and zero real errors. No test-mock exclusion was required. L closed 3,084 and 3,054 of 23,412 production type sites. It retained **zero certified negatives**. Zero observed false silence therefore gives limited evidence about useful negative inference.

Full including tests is a separate diagnostic. L recovered 14,571 of 23,349 observations in 34,303 exports with 8,837 Joint hits. Three raw flags resolved under identity matching. There were zero real errors among 10,926 closed sites, no dead exits and zero false silences in 5,195 checks.

[Safety strata](scale3_s6d23/safety.csv) · [Full including tests](scale3_s6d23/full_all.csv)

## Strict review incident

The [frozen panel check](../../../scripts/s3/coupled_report/pairs.py#L65) stopped on Supervisor Full and Library. The pre-expansion invariance digest matched in all 18 project-builds. The final client output did not retain two unwitnessed Exact pairs in each Supervisor build.

| Production caller | Line | L client target | OpenScan weak target |
|---|---:|---|---|
| `supervisor.http.deferring_http_request.done` | 182 | `supervisor.http.NOT_DONE_YET` | `supervisor.templating._MeldElementInterface.insert` |
| `supervisor.medusa.http_server.http_request.done` | 210 | `supervisor.http.NOT_DONE_YET` | `supervisor.templating._MeldElementInterface.insert` |

Both statements call `self.outgoing.insert(...)`. The earlier client-only labels lacked native Exact support. OpenScan supplied a weak candidate at each site. The result is consistent with the client’s candidate-dependent [arity filter](../../../pythonstan/clients_and_eval/call_protocols_proj.py#L304). The saved scores establish the change in output, without a separate causal intervention. Neither lost pair was observed. All native Exact and Joint sets stayed fixed. The protocol requires every export to survive the sweep.

The scorer emitted **216 individual scores and 16 of 18 complete panels**. It retained all settled records and rejected both affected panels. The unchanged review command stops at the missing comparison commitments. No missing digest was synthesized. The 16 complete panels supply 304 comparisons. The original individual comparison function passed another 36 in the two affected panels. The two remaining L versus OpenScan rows use direct descriptive set differences. Their values are included in the tables with the stated qualification.

The report uses the existing per-cell checks, paired arithmetic and gate functions on the saved inputs. It reconciles 3,078 pair-metric rows, 90 lineage snapshots, 198 evidence-state comparisons and the selected 599 cases. An independent implementation matched 768 sensitivity quantities. The supplement records all gate outcomes, including the failure. No registered engine, input, threshold, score or panel was repaired.

## Record and disposition

- The [registered engine](https://github.com/lkgv/PythonStAn/tree/e35cd8267653dd0739e19d526ff869b4bb997c84) and [scoring methods](https://github.com/lkgv/PythonStAn/tree/9e1cea3f7af246c36051e395d2cc1f727ae708cc) stayed unchanged. The [registration](SCALE3_VERIFYGATE_REGISTRATION.md) covers the deterministic upgrades, additive E24 selection and 74 restored routes. The [secondary plans](SCALE3_VERIFYGATE_METHODS.md) were fixed before scoring.
- Engine SHA-256 is `2dfe509e0c7933e8c1ccb1bc8a8eb06c5cd7549841645b175ce84b12112096e5`. Matrix SHA-256 is `505b1770b2472f31f9f7e33455c23eaa6c184ddebcbf635dfb9415579824365f`.
- The [individual commitments](scale3_s6d23/fingerprints.csv) preserve both missing comparison hashes as empty fields. The [result manifest](scale3_s6d23/manifest.json) records the strict failure and table hashes. The [historical commitments](scale3_s6d23_history/pins.json) and [public checksums](scale3_s6d23_SHA256SUMS.txt) cover the additional evidence. Replaying the solves requires private signed inputs. The public tables permit independent arithmetic checks.
- The scheduler finished 216 launches in 11,224.38 seconds, about 3 h 7 min. All nine projects contributed 24 cells. DynMicro remained frozen. No holdout repository was opened. No new model request was issued.

**The campaign is paused.** The evidence supports guided open-edge recovery over independent static allocation. It does not establish a reproducible Library Joint advantage. The original solver stays in place. Blind-48 remains sealed pending a separate instruction.
