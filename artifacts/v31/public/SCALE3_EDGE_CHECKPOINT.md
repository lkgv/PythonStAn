# Pyxis 3.1 · Which edges did VerifyGate recover?

**Interim evidence on 1 January 2027** · Nine projects, K = 200. The original Study D queue has been suspended. This report covers Studies B and C. The 48 blind projects remain untouched.

**Study B restored one observed export and added nine Joint pairs over the deterministic pass.** The restored export was present before that pass. Against NoV, the complete B stack added 18 Joint pairs while preserving exactly the same observed export set. All of these changes occurred in Furl. In Study C, enabling the cached guided verifier changed neither observed export IDs nor Joint IDs on any of the nine projects. There is no evidence here of a net export advantage over NoV for B, or over −V for C.

## 1. Production, full build

The 6,716 observed reference pairs are deduplicated within each project. Recall is observed hits divided by the observations. Witnessed share is hits divided by every exported pair. A trace can miss real calls, so witnessed share is a proxy for precision. Joint counts observed pairs supported by the exact native graph and by the export. An owned two-hop proof and a supporting link are separate events.

| Study / arm | Hits | Recall | All exports | Witnessed share | Exact hits | Joint | Owned writes | Links | Type errors | Dead | Silent |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B / NoV | 4029 | 59.991% | 10903 | 36.953% | 3273 | 3092 | 0 | 0 | 0 | 0 | 0 |
| B / -V | 4028 | 59.976% | 10911 | 36.917% | 3300 | 3101 | 0 | 0 | 0 | 0 | 0 |
| B / L | 4029 | 59.991% | 10912 | 36.923% | 3309 | 3110 | 14 | 14 | 0 | 0 | 0 |
| C / -V | 4028 | 59.976% | 10911 | 36.917% | 3300 | 3101 | 0 | 0 | 0 | 0 | 0 |
| C / L | 4028 | 59.976% | 10911 | 36.917% | 3300 | 3101 | 0 | 0 | 0 | 0 | 0 |

NoV disables the verifier. The −V arm enables the ordinary deterministic layer, and L adds the registered S3 directions. B and C in the first column refer to study versions. Every row uses the same nine projects. Type errors refer to residual closed-type flags after identity and external ancestry checks. No test mock discount was necessary for a zero residual result in these production comparisons.

## 2. Gains and losses by pair identity

| Study | Step | Hits gained | Hits lost | Joint gained | Joint lost | Δ attempts | Δ contract CPU s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| B | NoV → -V | 0 | 1 | 9 | 0 | 9108 | +15.007 |
| B | -V → L | 1 | 0 | 9 | 0 | 56 | +20.140 |
| B | NoV → L | 0 | 0 | 18 | 0 | 9164 | +35.147 |
| C | -V → L | 0 | 0 | 0 | 0 | 1666 | +28.193 |

### Why seven additional admissions left both metrics unchanged

The [statement records](scale3_c_extra_admissions.json) identify every extra directed approval. None had an observed expression target. All five statements already held the exact nominated target in native storage under −V and exported that same exact pair at the same line. Neither recorded propagation stage retained a new property owner.

| Project | Caller | Target | Lines | Events | Sites |
| --- | --- | --- | --- | ---: | ---: |
| Supervisor | default_handler.handle_request | os_filesystem.stat | 61, 77 | 4 | 2 |
| Furl | Fragment.load | Query.load | 906, 909, 914 | 3 | 3 |
| Total | | | | 7 | 5 |

The unit of the headline result is a distinct observed caller–callee pair within a project. Even before checking trace coverage, repeated approvals collapse to two distinct pairs, both present in the comparison arm.

## 3. Project detail

The four numbers in each Hits or Joint column follow B NoV / B −V / B L / C L. C −V matches B −V on both counts in each project. Exports, recall, directed attempts and surviving two-hop links are from C L.

| Project | Seen | Hits | Joint | C exports | C recall | C directed attempts | C links |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Supervisor | 822 | 699 / 699 / 699 / 699 | 560 / 560 / 560 / 560 | 2050 | 85.036% | 716 | 0 |
| Lektor | 1365 | 880 / 880 / 880 / 880 | 627 / 627 / 627 / 627 | 2030 | 64.469% | 162 | 0 |
| Celery | 3114 | 1455 / 1455 / 1455 / 1455 | 1193 / 1193 / 1193 / 1193 | 3936 | 46.724% | 528 | 0 |
| PyJWT | 104 | 84 / 84 / 84 / 84 | 81 / 81 / 81 / 81 | 213 | 80.769% | 6 | 0 |
| DiskCache | 303 | 241 / 241 / 241 / 241 | 199 / 199 / 199 / 199 | 427 | 79.538% | 136 | 0 |
| Arrow | 170 | 108 / 108 / 108 / 108 | 96 / 96 / 96 / 96 | 299 | 63.529% | 24 | 0 |
| WTForms | 248 | 106 / 106 / 106 / 106 | 34 / 34 / 34 / 34 | 366 | 42.742% | 18 | 0 |
| Furl | 251 | 202 / 201 / 202 / 201 | 114 / 123 / 132 / 123 | 287 | 80.080% | 76 | 0 |
| Mezzanine | 339 | 254 / 254 / 254 / 254 | 188 / 188 / 188 / 188 | 1303 | 74.926% | 0 | 0 |

## 4. The Furl regression

Fourteen guided sites map to nine observed caller/callee pairs. The restored column marks the export restored by B relative to −V. All nine gained Joint support under B. “Expression” requires evidence at a precise call expression. A positive at pair granularity may have been observed elsewhere in the same caller. The last column reports the final recorded C rejection location for each corresponding site. A final location can mask an earlier refusal on an alternative path.

| Caller | Callee | Lines | Restored | Expression | C refusal |
| --- | --- | --- | --- | --- | --- |
| Fragment.set | Query.load | 929 | no | yes | _separate@236 |
| furl.add | Fragment.add | 1235 | no | yes | _parents@202 |
| furl.add | Query.add | 1231, 1233 | no | yes | _separate@236 |
| furl.load | Fragment.load | 1060 | no | yes | establish@185 |
| furl.load | Query.load | 1059 | yes | yes | establish@185 |
| furl.remove | Fragment.remove | 1402 | no | yes | _parents@202 |
| furl.remove | Query.remove | 1396, 1398, 1400 | no | yes | _separate@236 |
| furl.set | Fragment.load | 1338 | no | yes | _binding@42 |
| furl.set | Query.load | 1332, 1334, 1336 | no | yes | _binding@42 |

The six separation vetoes required a concrete receiver free of heuristic facts. Four argument checks lacked the required single producer. Two caller checks exhausted the admissible entries, and two class checks rejected custom lookup. The study versions used identical property query plans on Furl. None of these facts alone authorizes weakening a proof rule.

## 5. Verification cost

| Study / arm | Total checks | Directed checks | Admitted | Property CPU s | Contract CPU s | Solver CPU s |
| --- | --- | --- | --- | --- | --- | --- |
| B / NoV | 0 | 0 | 0 | 0.000 | 0.000 | 1813.2 |
| B / -V | 9108 | 0 | 6 | 13.160 | 15.007 | 1834.4 |
| B / L | 9164 | 1710 | 62 | 18.681 | 35.147 | 1917.9 |
| C / -V | 9108 | 0 | 6 | 12.615 | 13.903 | 1538.0 |
| C / L | 10774 | 1666 | 13 | 12.524 | 42.096 | 1772.3 |

Checks are visits and may repeat at different solver revisions. In B, 1,710 directed visits are part of the 9,164 total. The difference from the 9,108 visits in −V is only 56. In C, 1,666 extra directed visits follow the ordinary pass. Comparing only the number of directed visits would obscure this scheduling change. CPU clocks overlap. Contract time contains property time, and both are inside solver time. These are one-run measurements. Separate interrupted jobs are excluded. Two unfinished outputs were compared with complete replacements and agreed on every non-timing field. The incomplete outputs alone account for at least 2,049.47 seconds of CPU. Other interrupted work has unknown cost.

## 6. Is the proposal the bottleneck?

The [signed quorum](scale3_c_quorum.json) contains 184 observed matches from cached S3 nominations on Scale-3. The verifier reached 160 and rejected all 160. The remaining 24 were never reached. The [post-solve audit](scale3_d_preflight.json) identified 121 missing observed exports at the candidate expressions on all nine projects. Only 104 are in the menus. Dialogue chose 100, original S3 chose 91 and static Bind1 chose 54. These are upper bounds on **direct opportunities** at these expressions.

Holding the C engine fixed on Celery gives the following comparison after both scoring passes.

| Proposal | Directed | Total checks | Admitted | Links | Hits | Joint | Contract CPU s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S3 cached | 528 | 4760 | 0 | 0 | 1455 | 1193 | 22.679 |
| First | 246 | 4478 | 0 | 0 | 1455 | 1193 | 20.463 |
| Dialogue | 324 | 4556 | 0 | 0 | 1455 | 1193 | 23.412 |

All three treatments have identical observed hit sets. A reduction in checked candidates is measurable. It does not establish a gain in recall or proportional CPU savings.

## 7. Production, library build

| Study / arm | Hits | Recall | All exports | Witnessed share | Exact hits | Joint | Owned writes | Links | Type errors | Dead | Silent |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B / NoV | 3716 | 55.331% | 10242 | 36.282% | 2914 | 2775 | 0 | 0 | 0 | 0 | 0 |
| B / -V | 3716 | 55.331% | 10253 | 36.243% | 2914 | 2775 | 0 | 0 | 0 | 0 | 0 |
| B / L | 3716 | 55.331% | 10253 | 36.243% | 2914 | 2775 | 0 | 0 | 0 | 0 | 0 |
| C / -V | 3716 | 55.331% | 10253 | 36.243% | 2914 | 2775 | 0 | 0 | 0 | 0 | 0 |
| C / L | 3716 | 55.331% | 10253 | 36.243% | 2914 | 2775 | 0 | 0 | 0 | 0 | 0 |

These are separate solves on the same observations. Do not combine them with the full-build counts.

## 8. Scope and remaining evidence

The B and C comparisons above are preliminary scores from completed solver receipts. The full cross-check, enumeration controls, other arms, all-files views, raw-vs-real type audit and final promotion decision are pending. No exploratory result can override the registered decision. [Study D](SCALE3_STUDY_D_PROTOCOL.md) registered 72 offline solves with a single signed engine. Its suspended queue cannot support a promotion decision. Its primary contrast needs seven additional observed exports and seven Joint pairs over −V, positive attributable Scale-3 gains, reduced refusal, search efficiency and all safety, scheduling and recovery conditions. The [inference ledger](SCALE3_C_DIALOGUE_RESULTS.md) is unchanged.

The D scorer initially applied the historical three-project Scan constraint to a development project. Replaying the unchanged PyJWT files through the same nine-project panel used by the signed worker passed both scoring checks. This correction affects the scoring wrapper only.

The four D locks were checked before the first solve. Regression testing recorded 6,286 passes, two skips and nine predeclared deselections due to missing external inputs. The 386 focused passes are a subset. The boundary audit covered 673 files. The [preflight commit](https://github.com/lkgv/PythonStAn/commit/0006be075c16c28e79d50bf7e3acb2c767855473) was verified against 2,925 files.

## 9. Study D redesign

The [queue record](scale3_d_pause.json) preserves all 72 original assignments. At the research owner's change of direction, 13 had completed, five were in flight and 54 had not started. Only the in-flight work was allowed to finish. The original engine, controls and signatures stay intact. The partial study is descriptive. It supplies no primary decision.

The revised Study D uses exploratory experiments on the same nine projects. It tests recovery through incoming arguments, descriptor protocols, constructor and field summaries, and model-directed proof search outside the old two-hop question set. Track observed and Joint gains and losses, candidate volume, unobserved exports, permanent proof ownership, costs and safety separately. Distinguish success on a conditional hypothesis from an independently grounded exact result. A new prospective comparison must freeze before the corresponding evaluation. The blind projects remain sealed.

The [92 arm summaries](scale3_edge_checkpoint.json) include signed differences in observed pair IDs. The [interrupted-run audit](scale3_recovered_outputs.json) checks two earlier incomplete outputs against the newly completed replacements after excluding documented clock fields. Their incomplete work accounts for at least 2,049.47 CPU seconds outside the completed-cell figures.

Run the following checks from the repository with the pinned Python 3.12 environment.

```sh
python -m scripts.s3.trial_restart
python -m scripts.s3.trial_checkpoint
python -m scripts.s3.agile_admissions
python -m scripts.s3.agile_pause
```

These offline checks verify released counts, digests, evidence associations and the original queue partition. Reconstructing private site contents requires the corresponding native receipts.
