# Study D · Native receiver pilot · All nine development projects

The guided arm recovered **5,009/6,716 observed production pairs**, a net change of **+981** over Study C. With the same direction count, guidance gained 79 and gave up 27 witnessed pairs versus the matched static ordering. The corresponding difference in Joint was **+0**, with 0 gains and 0 losses.

The two new arms moved Joint from 3,101 to 3,160 matched and 3,160 guided. A model request has no authority to certify a target. Physical paths are derived first from the same solver state, so a tie in Joint is expected here. The comparison tests the use of suggested names in a second pass. Both arms inherit the same earlier model decisions.

These fresh development solves use the [pilot design](SCALE3_AGILE_NATIVE_PLAN.md), separate from the suspended Study D matrix. Tuning preceded this comparison. It cannot establish out-of-sample superiority or authorize opening the blind sample.

## Production graphs

| Scope | Policy | Labels | Exports | Observed | Recall | Witnessed share | Exact hits | Joint hits |
|---|---|---|---|---|---|---|---|---|
| All projects | C | 6716 | 10911 | 4028 | 59.98% | 36.92% | 3300 | 3101 |
| All projects | Matched | 6716 | 13340 | 4957 | 73.81% | 37.16% | 3314 | 3160 |
| All projects | Guided | 6716 | 13264 | 5009 | 74.58% | 37.76% | 3314 | 3160 |
| p6 | C | 822 | 2050 | 699 | 85.04% | 34.10% | 587 | 560 |
| p6 | Matched | 822 | 2524 | 763 | 92.82% | 30.23% | 587 | 561 |
| p6 | Guided | 822 | 2516 | 764 | 92.94% | 30.37% | 587 | 561 |
| p39 | C | 1365 | 2030 | 880 | 64.47% | 43.35% | 641 | 627 |
| p39 | Matched | 1365 | 2422 | 1125 | 82.42% | 46.45% | 641 | 627 |
| p39 | Guided | 1365 | 2418 | 1143 | 83.74% | 47.27% | 641 | 627 |
| p40 | C | 3114 | 3936 | 1455 | 46.72% | 36.97% | 1266 | 1193 |
| p40 | Matched | 3114 | 5270 | 1990 | 63.90% | 37.76% | 1269 | 1204 |
| p40 | Guided | 3114 | 5265 | 2022 | 64.93% | 38.40% | 1269 | 1204 |
| p15 | C | 104 | 213 | 84 | 80.77% | 39.44% | 84 | 81 |
| p15 | Matched | 104 | 215 | 84 | 80.77% | 39.07% | 84 | 81 |
| p15 | Guided | 104 | 215 | 86 | 82.69% | 40.00% | 84 | 81 |
| p17 | C | 303 | 427 | 241 | 79.54% | 56.44% | 200 | 199 |
| p17 | Matched | 303 | 470 | 250 | 82.51% | 53.19% | 202 | 202 |
| p17 | Guided | 303 | 439 | 249 | 82.18% | 56.72% | 202 | 202 |
| p23 | C | 170 | 299 | 108 | 63.53% | 36.12% | 97 | 96 |
| p23 | Matched | 170 | 347 | 129 | 75.88% | 37.18% | 97 | 96 |
| p23 | Guided | 170 | 342 | 128 | 75.29% | 37.43% | 97 | 96 |
| p28 | C | 248 | 366 | 106 | 42.74% | 28.96% | 53 | 34 |
| p28 | Matched | 248 | 401 | 129 | 52.02% | 32.17% | 53 | 34 |
| p28 | Guided | 248 | 396 | 129 | 52.02% | 32.58% | 53 | 34 |
| p41 | C | 251 | 287 | 201 | 80.08% | 70.03% | 178 | 123 |
| p41 | Matched | 251 | 327 | 220 | 87.65% | 67.28% | 187 | 165 |
| p41 | Guided | 251 | 319 | 221 | 88.05% | 69.28% | 187 | 165 |
| p46 | C | 339 | 1303 | 254 | 74.93% | 19.49% | 194 | 188 |
| p46 | Matched | 339 | 1364 | 267 | 78.76% | 19.57% | 194 | 190 |
| p46 | Guided | 339 | 1354 | 267 | 78.76% | 19.72% | 194 | 190 |

Recall divides observed exports by the observed reference size. Witnessed share divides the same hits by all exported edges. Unseen pairs can be valid, so this share is a coverage proxy. Exact counts the client label. Joint requires the same exact caller, callee and source line in raw and client graphs.

### Guidance at matched width

| Scope | Graph | Guided only | Matched only | Net |
|---|---|---|---|---|
| Pool | exported | 79 | 27 | 52 |
| Pool | joint | 0 | 0 | 0 |
| Pool | exact | 0 | 0 | 0 |
| p6 | exported | 1 | 0 | 1 |
| p6 | joint | 0 | 0 | 0 |
| p6 | exact | 0 | 0 | 0 |
| p39 | exported | 22 | 4 | 18 |
| p39 | joint | 0 | 0 | 0 |
| p39 | exact | 0 | 0 | 0 |
| p40 | exported | 49 | 17 | 32 |
| p40 | joint | 0 | 0 | 0 |
| p40 | exact | 0 | 0 | 0 |
| p15 | exported | 2 | 0 | 2 |
| p15 | joint | 0 | 0 | 0 |
| p15 | exact | 0 | 0 | 0 |
| p17 | exported | 0 | 1 | -1 |
| p17 | joint | 0 | 0 | 0 |
| p17 | exact | 0 | 0 | 0 |
| p23 | exported | 0 | 1 | -1 |
| p23 | joint | 0 | 0 | 0 |
| p23 | exact | 0 | 0 | 0 |
| p28 | exported | 4 | 4 | 0 |
| p28 | joint | 0 | 0 | 0 |
| p28 | exact | 0 | 0 | 0 |
| p41 | exported | 1 | 0 | 1 |
| p41 | joint | 0 | 0 | 0 |
| p41 | exact | 0 | 0 | 0 |
| p46 | exported | 0 | 0 | 0 |
| p46 | joint | 0 | 0 | 0 |
| p46 | exact | 0 | 0 | 0 |

The matched arm takes the original static ordering at precisely the selected sites and counts. Both arms share Study C's L inputs. This isolates guidance during the additional search. It cannot measure a fully model-free system. No new inference was used.

### Physical evidence and runtime locations

| Metric | Policy | Added | Removed | New hits | Lost hits | Exact path | New export | Offer match | Full span | Exact line + span |
|---|---|---|---|---|---|---|---|---|---|---|
| exported | Guided | 2354 | 1 | 981 | 0 | 11 | 981 | 732 | 974 | 11 |
| exported | Matched | 2430 | 1 | 929 | 0 | 11 | 929 | 696 | 922 | 11 |
| joint | Guided | 62 | 0 | 59 | 0 | 59 | 11 | 4 | 59 | 59 |
| joint | Matched | 62 | 0 | 59 | 0 | 59 | 11 | 4 | 59 | 59 |
| exact | Guided | 15 | 1 | 14 | 0 | 14 | 11 | 4 | 14 | 14 |
| exact | Matched | 15 | 1 | 14 | 0 | 14 | 11 | 4 | 14 | 14 |

Added and removed count all changed production pairs against C. New hits and lost hits restrict to the reference. Exact path counts newly witnessed pairs with an independently rooted positive witness. New export counts the subset absent from the entire earlier export. A Joint upgrade may involve a pair the client had already exported.

Offer match uses the ordinary explicit-call coverage metric restricted to added witnesses. The auxiliary Full span column also checks attribute and subscription operations. It maps annotation-stripped syntax to the original only when the full module AST agrees, requires a unique expression, matches both observers on all four coordinates, and checks that a corresponding client edge has the recorded line and provenance. The final column further requires exact provenance. Dev-6 uses intersections over passing cases. Scale-3 uses intersections within each common passing case. These auxiliary counts never change the official score.

### Where Joint evidence originates

| View | Policy | Gains | Production allocation | All steps production |
|---|---|---|---|---|
| Production | Matched | 59 | 21 | 19 |
| Production | Guided | 59 | 21 | 19 |
| All | Matched | 251 | 23 | 19 |
| All | Guided | 251 | 23 | 19 |

Production filters the caller and callee. Full mode includes statically analyzed driver code. Production allocation requires a retained exact witness rooted at a production allocation. All steps production additionally excludes every listed step in a driver. A matching path is sufficient for each count. These recorded paths do not establish that every input survives a separate library build. Other paths can be absent from the retained witness.

## Safety and costs

| View | Policy | Closed | Open escapes | Raw flags | Residual | Dead | Negatives | False silences |
|---|---|---|---|---|---|---|---|---|
| Production | C | 3084 | 49 | 0 | 0 | 0 | 0 | 0 |
| Production | Matched | 3084 | 49 | 0 | 0 | 0 | 0 | 0 |
| Production | Guided | 3084 | 49 | 0 | 0 | 0 | 0 | 0 |
| All | C | 10926 | 49 | 3 | 0 | 0 | 0 | 0 |
| All | Matched | 10926 | 49 | 3 | 0 | 0 | 0 | 0 |
| All | Guided | 10926 | 49 | 3 | 0 | 0 | 0 | 0 |

All runs match the signed C type, closure and alarm identities within each project. Escaped inputs stay open. A zero with no certified negatives provides no evidence about negative retention. The complete negative diagnostic digests differ on 6, 39, 40, 17, 23, 28, 46. The evidence includes the original negative and false-silence counts separately.

| Policy | Directions | Proposals | Checks | Binder | Failed | Events | Updates | Width | Depth | Exhausted | Pass CPU s | Run CPU s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0/0 | 0.000 | 1980.755 |
| Matched | 3119 | 3205 | 31928 | 9717 | 281 | 9537 | 40081 | 114689 | 31 | 0/0 | 64.680 | 2255.243 |
| Guided | 3119 | 3205 | 32032 | 9765 | 273 | 9593 | 40002 | 114694 | 36 | 0/0 | 75.769 | 2417.980 |

The counts cover full-project solves, including test code. Checks include repeated receiver transfers. Binder counts unique argument shapes. Failed counts transfer attempts rejected at argument binding. Width and depth count refused propagation steps. Exhausted counts the global propagation and solver stops, in that order. Run CPU includes the extra pass. Concurrent scheduling makes wall times unsuitable for ranking.

## All files

| Scope | Policy | Labels | Exports | Observed | Recall | Witnessed share | Exact hits | Joint hits |
|---|---|---|---|---|---|---|---|---|
| All projects | C | 23349 | 29619 | 12328 | 52.80% | 41.62% | 9434 | 8705 |
| All projects | Matched | 23349 | 32077 | 13274 | 56.85% | 41.38% | 9464 | 8956 |
| All projects | Guided | 23349 | 32007 | 13326 | 57.07% | 41.63% | 9464 | 8956 |
| p6 | C | 5756 | 7969 | 4382 | 76.13% | 54.99% | 2410 | 2361 |
| p6 | Matched | 5756 | 8443 | 4446 | 77.24% | 52.66% | 2410 | 2362 |
| p6 | Guided | 5756 | 8435 | 4447 | 77.26% | 52.72% | 2410 | 2362 |
| p39 | C | 2247 | 2812 | 1227 | 54.61% | 43.63% | 976 | 959 |
| p39 | Matched | 2247 | 3204 | 1472 | 65.51% | 45.94% | 976 | 959 |
| p39 | Guided | 2247 | 3200 | 1490 | 66.31% | 46.56% | 976 | 959 |
| p40 | C | 10311 | 11795 | 3614 | 35.05% | 30.64% | 3229 | 2867 |
| p40 | Matched | 10311 | 13138 | 4150 | 40.25% | 31.59% | 3232 | 2894 |
| p40 | Guided | 10311 | 13139 | 4182 | 40.56% | 31.83% | 3232 | 2894 |
| p15 | C | 675 | 1104 | 647 | 95.85% | 58.61% | 647 | 643 |
| p15 | Matched | 675 | 1106 | 647 | 95.85% | 58.50% | 647 | 643 |
| p15 | Guided | 675 | 1106 | 649 | 96.15% | 58.68% | 647 | 643 |
| p17 | C | 950 | 1455 | 684 | 72.00% | 47.01% | 634 | 589 |
| p17 | Matched | 950 | 1498 | 693 | 72.95% | 46.26% | 636 | 635 |
| p17 | Guided | 950 | 1467 | 692 | 72.84% | 47.17% | 636 | 635 |
| p23 | C | 1215 | 952 | 529 | 43.54% | 55.57% | 518 | 516 |
| p23 | Matched | 1215 | 1000 | 550 | 45.27% | 55.00% | 518 | 516 |
| p23 | Guided | 1215 | 995 | 549 | 45.19% | 55.18% | 518 | 516 |
| p28 | C | 1035 | 1315 | 428 | 41.35% | 32.55% | 310 | 223 |
| p28 | Matched | 1035 | 1367 | 467 | 45.12% | 34.16% | 326 | 297 |
| p28 | Guided | 1035 | 1362 | 467 | 45.12% | 34.29% | 326 | 297 |
| p41 | C | 651 | 742 | 482 | 74.04% | 64.96% | 446 | 299 |
| p41 | Matched | 651 | 785 | 501 | 76.96% | 63.82% | 455 | 400 |
| p41 | Guided | 651 | 777 | 502 | 77.11% | 64.61% | 455 | 400 |
| p46 | C | 509 | 1475 | 335 | 65.82% | 22.71% | 264 | 248 |
| p46 | Matched | 509 | 1536 | 348 | 68.37% | 22.66% | 264 | 250 |
| p46 | Guided | 509 | 1526 | 348 | 68.37% | 22.80% | 264 | 250 |

## Single-target calls

Both new arms lost 9 single-target flags at the same production sites. Each already had one closed exact callee. A duplicate heuristic record for that same target disqualified the original Mono classification. The target sets, closed-call count and closed type coordinates stayed fixed at these sites. The receipts keep the original loss and include one digest per site. The change affects the provenance of a target that was already exported.

## Reproduce the tables

Run `python -m scripts.s3.report_agile_native nine` at the repository root. This verifies the source commitment, paired receipts, changed pair IDs, position records and all published tables offline. Rebuilding raw observations or redoing the solves requires the private snapshot and traces.

[Receipts](scale3_agile_native_nine.json) · [Totals](scale3_agile_native_nine_totals.csv) · [Pair changes](scale3_agile_native_nine_deltas.csv) · [Matched effects](scale3_agile_native_nine_effects.csv) · [Costs](scale3_agile_native_nine_costs.csv) · [Coordinates](scale3_agile_positions_nine.csv) · [Coordinate record](scale3_agile_positions_nine.json) · [Origin counts](scale3_agile_paths_nine.csv) · [Record](scale3_agile_paths_nine.json)
