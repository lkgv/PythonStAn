# Study D · Native receiver pilot · First three projects

The guided arm recovered **1,450/1,720 observed production pairs**, a net change of **+285** over Study C. With the same direction count, guidance gained 25 and gave up 4 witnessed pairs versus the matched static ordering. The corresponding difference in Joint was **+0**, with 0 gains and 0 losses.

The two new arms moved Joint from 831 to 873 matched and 873 guided. A model request has no authority to certify a target. Physical paths are derived first from the same solver state, so a tie in Joint is expected here. The comparison tests the use of suggested names in a second pass. Both arms inherit the same earlier model decisions.

These fresh development solves use the [pilot design](SCALE3_AGILE_NATIVE_PLAN.md), separate from the suspended Study D matrix. Tuning preceded this comparison. It cannot establish out-of-sample superiority or authorize opening the blind sample.

## Production graphs

| Scope | Policy | Labels | Exports | Observed | Recall | Witnessed share | Exact hits | Joint hits |
|---|---|---|---|---|---|---|---|---|
| All projects | C | 1720 | 2530 | 1165 | 67.73% | 46.05% | 903 | 831 |
| All projects | Matched | 1720 | 2964 | 1429 | 83.08% | 48.21% | 912 | 873 |
| All projects | Guided | 1720 | 2952 | 1450 | 84.30% | 49.12% | 912 | 873 |
| p15 | C | 104 | 213 | 84 | 80.77% | 39.44% | 84 | 81 |
| p15 | Matched | 104 | 215 | 84 | 80.77% | 39.07% | 84 | 81 |
| p15 | Guided | 104 | 215 | 86 | 82.69% | 40.00% | 84 | 81 |
| p41 | C | 251 | 287 | 201 | 80.08% | 70.03% | 178 | 123 |
| p41 | Matched | 251 | 327 | 220 | 87.65% | 67.28% | 187 | 165 |
| p41 | Guided | 251 | 319 | 221 | 88.05% | 69.28% | 187 | 165 |
| p39 | C | 1365 | 2030 | 880 | 64.47% | 43.35% | 641 | 627 |
| p39 | Matched | 1365 | 2422 | 1125 | 82.42% | 46.45% | 641 | 627 |
| p39 | Guided | 1365 | 2418 | 1143 | 83.74% | 47.27% | 641 | 627 |

Recall divides observed exports by the observed reference size. Witnessed share divides the same hits by all exported edges. Unseen pairs can be valid, so this share is a coverage proxy. Exact counts the client label. Joint requires the same exact caller, callee and source line in raw and client graphs.

### Guidance at matched width

| Scope | Graph | Guided only | Matched only | Net |
|---|---|---|---|---|
| Pool | exported | 25 | 4 | 21 |
| Pool | joint | 0 | 0 | 0 |
| Pool | exact | 0 | 0 | 0 |
| p15 | exported | 2 | 0 | 2 |
| p15 | joint | 0 | 0 | 0 |
| p15 | exact | 0 | 0 | 0 |
| p41 | exported | 1 | 0 | 1 |
| p41 | joint | 0 | 0 | 0 |
| p41 | exact | 0 | 0 | 0 |
| p39 | exported | 22 | 4 | 18 |
| p39 | joint | 0 | 0 | 0 |
| p39 | exact | 0 | 0 | 0 |

The matched arm takes the original static ordering at precisely the selected sites and counts. Both arms share Study C's L inputs. This isolates guidance during the additional search. It cannot measure a fully model-free system. No new inference was used.

### Physical evidence and runtime locations

| Metric | Policy | Added | Removed | New hits | Lost hits | Exact path | New export | Offer match | Full span | Exact line + span |
|---|---|---|---|---|---|---|---|---|---|---|
| exported | Guided | 423 | 1 | 285 | 0 | 9 | 285 | 172 | 284 | 9 |
| exported | Matched | 435 | 1 | 264 | 0 | 9 | 264 | 168 | 263 | 9 |
| joint | Guided | 42 | 0 | 42 | 0 | 42 | 9 | 0 | 42 | 42 |
| joint | Matched | 42 | 0 | 42 | 0 | 42 | 9 | 0 | 42 | 42 |
| exact | Guided | 9 | 1 | 9 | 0 | 9 | 9 | 0 | 9 | 9 |
| exact | Matched | 9 | 1 | 9 | 0 | 9 | 9 | 0 | 9 | 9 |

Added and removed count all changed production pairs against C. New hits and lost hits restrict to the reference. Exact path counts newly witnessed pairs with an independently rooted positive witness. New export counts the subset absent from the entire earlier export. A Joint upgrade may involve a pair the client had already exported.

Offer match uses the ordinary explicit-call coverage metric restricted to added witnesses. The auxiliary Full span column also checks attribute and subscription operations. It maps annotation-stripped syntax to the original only when the full module AST agrees, requires a unique expression, matches both observers on all four coordinates, and checks that a corresponding client edge has the recorded line and provenance. The final column further requires exact provenance. Dev-6 uses intersections over passing cases. Scale-3 uses intersections within each common passing case. These auxiliary counts never change the official score.

### Where Joint evidence originates

| View | Policy | Gains | Production allocation | All steps production |
|---|---|---|---|---|
| Production | Matched | 42 | 9 | 8 |
| Production | Guided | 42 | 9 | 8 |
| All | Matched | 101 | 11 | 8 |
| All | Guided | 101 | 11 | 8 |

Production filters the caller and callee. Full mode includes statically analyzed driver code. Production allocation requires a retained exact witness rooted at a production allocation. All steps production additionally excludes every listed step in a driver. A matching path is sufficient for each count. These recorded paths do not establish that every input survives a separate library build. Other paths can be absent from the retained witness.

## Safety and costs

| View | Policy | Closed | Open escapes | Raw flags | Residual | Dead | Negatives | False silences |
|---|---|---|---|---|---|---|---|---|
| Production | C | 610 | 11 | 0 | 0 | 0 | 0 | 0 |
| Production | Matched | 610 | 11 | 0 | 0 | 0 | 0 | 0 |
| Production | Guided | 610 | 11 | 0 | 0 | 0 | 0 | 0 |
| All | C | 1686 | 11 | 3 | 0 | 0 | 0 | 0 |
| All | Matched | 1686 | 11 | 3 | 0 | 0 | 0 | 0 |
| All | Guided | 1686 | 11 | 3 | 0 | 0 | 0 | 0 |

All runs match the signed C type, closure and alarm identities within each project. Escaped inputs stay open. A zero with no certified negatives provides no evidence about negative retention. The complete negative diagnostic digests differ on 39. The evidence includes the original negative and false-silence counts separately.

| Policy | Directions | Proposals | Checks | Binder | Failed | Events | Updates | Width | Depth | Exhausted | Pass CPU s | Run CPU s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0/0 | 0.000 | 321.306 |
| Matched | 520 | 535 | 11777 | 2515 | 23 | 2492 | 5832 | 5738 | 12 | 0/0 | 11.535 | 362.118 |
| Guided | 520 | 535 | 11803 | 2538 | 22 | 2516 | 5795 | 5726 | 12 | 0/0 | 11.985 | 390.827 |

The counts cover full-project solves, including test code. Checks include repeated receiver transfers. Binder counts unique argument shapes. Failed counts transfer attempts rejected at argument binding. Width and depth count refused propagation steps. Exhausted counts the global propagation and solver stops, in that order. Run CPU includes the extra pass. Concurrent scheduling makes wall times unsuitable for ranking.

## All files

| Scope | Policy | Labels | Exports | Observed | Recall | Witnessed share | Exact hits | Joint hits |
|---|---|---|---|---|---|---|---|---|
| All projects | C | 3573 | 4658 | 2356 | 65.94% | 50.58% | 2069 | 1901 |
| All projects | Matched | 3573 | 5095 | 2620 | 73.33% | 51.42% | 2078 | 2002 |
| All projects | Guided | 3573 | 5083 | 2641 | 73.92% | 51.96% | 2078 | 2002 |
| p15 | C | 675 | 1104 | 647 | 95.85% | 58.61% | 647 | 643 |
| p15 | Matched | 675 | 1106 | 647 | 95.85% | 58.50% | 647 | 643 |
| p15 | Guided | 675 | 1106 | 649 | 96.15% | 58.68% | 647 | 643 |
| p41 | C | 651 | 742 | 482 | 74.04% | 64.96% | 446 | 299 |
| p41 | Matched | 651 | 785 | 501 | 76.96% | 63.82% | 455 | 400 |
| p41 | Guided | 651 | 777 | 502 | 77.11% | 64.61% | 455 | 400 |
| p39 | C | 2247 | 2812 | 1227 | 54.61% | 43.63% | 976 | 959 |
| p39 | Matched | 2247 | 3204 | 1472 | 65.51% | 45.94% | 976 | 959 |
| p39 | Guided | 2247 | 3200 | 1490 | 66.31% | 46.56% | 976 | 959 |

## What changed

Furl supplied all 42 production Joint gains. Nine were new exports. The other 33 already had client support. The expanded coordinate check corroborates all 42. Lektor supplied 263 of the 285 net new observed exports. Its largest improvements are still conditional.

Both treatments lost one previously unwitnessed Lektor client-only pair. A statement with a new receiver hypothesis had previously exported an unrelated nested function through client fallback. The original raw graph had no corresponding exact edge there. This is a real change to total client coverage. No observed hit or Joint pair disappeared relative to C. The client can prune earlier candidates at a call with multiple alternatives and a binding mismatch.

All-files Lektor retains three pre-existing raw type flags. There are zero residual flags in the reviewed stratum. No global expansion of closed types was used. The six-project extension must be judged separately.

## Reproduce the tables

Run `python -m scripts.s3.report_agile_native pilot` at the repository root. This verifies the source commitment, paired receipts, changed pair IDs, position records and all published tables offline. Rebuilding raw observations or redoing the solves requires the private snapshot and traces.

[Receipts](scale3_agile_native_pilot.json) · [Totals](scale3_agile_native_pilot_totals.csv) · [Pair changes](scale3_agile_native_pilot_deltas.csv) · [Matched effects](scale3_agile_native_pilot_effects.csv) · [Costs](scale3_agile_native_pilot_costs.csv) · [Coordinates](scale3_agile_positions_pilot.csv) · [Coordinate record](scale3_agile_positions_pilot.json) · [Origin counts](scale3_agile_paths_pilot.csv) · [Record](scale3_agile_paths_pilot.json)
