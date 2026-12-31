# Scale-3 CPython 3.12 reference census

31 December 2026 UTC · [Registered design](SCALE3_REGISTRATION.md) · [Acquisition protocol](SCALE3_OBSERVER_PROTOCOL.md) · [Project and scope counts](body_scale_census.csv) · [Observer counts](body_scale_cases.csv) · [Signed counts and source hashes](scale3_census.json)

**The three primary checkouts yielded 5,112 common passing tests, 18,314 distinct caller–callee pairs and 41,175 observed type coordinates.** Restricting both call endpoints to production gives 5,301 pairs. There are 17,714 production type coordinates, including 3,895 return coordinates. All totals sum disjoint projects. The production rows are subsets of the all-file rows.

## 1. Inputs and cost calibration

| Project | Exact upstream revision | Python files | Lines | Initial IR statements | Initial CPU s | Initial wall s |
|---|---|---:|---:|---:|---:|---:|
| Supervisor | [a7cb60d58b5eb610feb76c675208f87501d4bc4b](https://github.com/Supervisor/supervisor/commit/a7cb60d58b5eb610feb76c675208f87501d4bc4b) | 70 | 37,272 | 87,399 | 178.78 | 1,209.92 |
| Lektor | [74bce9096116caffe27ab69327ed4ba274e66e1e](https://github.com/lektor/lektor/commit/74bce9096116caffe27ab69327ed4ba274e66e1e) | 94 | 22,731 | 63,888 | 118.35 | 942.36 |
| Celery | [e54780f8003a16295ff91009f6eb380d8c0e1a06](https://github.com/celery/celery/commit/e54780f8003a16295ff91009f6eb380d8c0e1a06) | 336 | 80,151 | 218,902 | 603.47 | 2,458.63 |
| Total | | 500 | 140,154 | 370,189 | 900.60 | |

Line counting yields six fewer Celery lines than the charter estimate. The pins and source hashes take precedence. The initial unguided pilots include graph and type extraction and have no package proof intervention. All settled without a solver step cutoff. Celery already exceeds 240 CPU seconds in this pilot. The [repaired Furl comparison](SCALE3_CALIBRATION_REPORT.md) is a separate measurement. Its result cannot establish a time bound for larger repositories. Concurrent jobs make wall-clock comparisons unreliable. The S1 matrix records solver CPU, CPU through graph and type export, and total acquisition CPU separately.

## 2. Passing-phase inclusion

| Project | Collected | Passing in both | Failed calls per observer | Setup skips | Call skips including expected failures | Cases with types | Cases with calls | Monitor / profile CPU s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 1,375 | 1,375 | 0 | 0 | 0 | 1,375 | 1,361 | 23.78 / 28.65 |
| Lektor | 1,132 | 1,121 | 3 | 5 | 3 | 1,121 | 1,029 | 296.26 / 357.71 |
| Celery | 2,642 | 2,616 | 5 | 17 | 4 | 2,614 | 2,581 | 821.02 / 981.74 |
| Total | 5,149 | 5,112 | 8 | 22 | 7 | 5,110 | 4,971 | |

The two observers agreed on the pass list for every project. A successful subtest stays inside its parent case. Celery had 134 such subtests in each capture. The eight failed cases per observer concern Lektor plugin installation and video tools, plus Celery filesystem cleanup, asynchronous result deletion and three privilege checks. Their names, skips, statuses, test-list and capture digests appear in the JSON. No events from failed or skipped cases enter the reference.

The [first Celery pair](scale3_interrupted_capture.json) was discarded after a timeout disabled one observer. In the replacement pair both observers performed 2,625 call-phase entry and exit checks. There were zero interruptions, zero hook restorations and no events rescued from the discarded pair. This is a replacement capture on the same pin.

## 3. Agreement before projection

A match requires the same record in at least one common passing case. A record observed only by one of the two mechanisms contributes no credit. The exact per-case event sets can still differ even when both runs pass the same tests.

| Project | Distinct call records, union | Matched | Cases with identical call sets | Type records, union | Matched | Cases with identical type sets | Shared identity records |
|---|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 6,828 | 6,828 | 1,375 | 19,929 | 19,927 | 1,374 | 379 |
| Lektor | 2,848 | 2,810 | 650 | 10,960 | 10,915 | 614 | 254 |
| Celery | 14,372 | 14,360 | 2,588 | 50,711 | 50,514 | 1,210 | 1,006 |
| Total | 24,048 | 23,998 | 4,613 | 81,600 | 81,356 | 3,198 | 1,639 |

The intersection removes 50 unique call records and 244 type records. In all three projects the number seen by each observer exclusively in different passing cases was zero. Identity matching uses the intersection of type labels, metaclass identity and hierarchy records referenced by the accepted observations.

## 4. Independent references and downstream denominators

| Project | DynaPyt pairs / precise caller | Commit-matched archive pairs | All-file CPython pairs | Production CPython pairs | Exact span and target, all / prod | Distinct exact sites, all / prod |
|---|---:|---:|---:|---:|---:|---:|
| Supervisor | 1,775 / 1,762 | 1,337 | 5,756 | 822 | 6,632 / 1,122 | 6,397 / 1,092 |
| Lektor | 12 / 10 | 1,813 | 2,247 | 1,365 | 1,683 / 1,085 | 1,482 / 959 |
| Celery | 116 / 106 | 4,432 | 10,311 | 3,114 | 8,791 / 2,898 | 8,008 / 2,590 |
| Total | 1,903 / 1,878 | 7,582 | 18,314 | 5,301 | 17,106 / 5,105 | 15,887 / 4,641 |

The DynaPyt inventory supplies counts only. The archived call lists are a distinct secondary endpoint with 247 checked source files. Never add either reference to the primary CPython count. A local call may lack an exact call-expression span. Of 23,998 matched call records, 17,106 mapped to a unique call, 6,891 mapped to other spans and one Celery record was ambiguous. Zero modules were unaligned. No ambiguous position receives exact expression credit.

| Project | Type points, all / prod | Type coordinates, all / prod | Return coordinates, all / prod | Class-object coordinates, all / prod |
|---|---:|---:|---:|---:|
| Supervisor | 14,400 / 4,280 | 13,336 / 3,458 | 2,635 / 717 | 731 / 78 |
| Lektor | 6,993 / 4,770 | 5,985 / 3,827 | 1,334 / 879 | 46 / 42 |
| Celery | 30,335 / 18,459 | 21,854 / 10,429 | 5,082 / 2,299 | 610 / 344 |
| Total | 51,728 / 27,509 | 41,175 / 17,714 | 9,051 / 3,895 | 1,387 / 464 |

One coordinate can have several runtime labels. A return coordinate is distinct from an independently checked reachable normal exit. Finite test coverage supports measured recall and observed share. It cannot establish true precision or universal soundness. Library-only runs must be scored on the production view of the same trace, with their own independently built IR and open inputs.

## Recheck

Run `python -m scripts.v31.s3_census` to revalidate both CSVs against the compact JSON and observer receipts. The [protocol](SCALE3_OBSERVER_PROTOCOL.md) describes the source and runtime inputs required to collect fresh observations. This checkpoint did not use model responses to select projects, tests or events.
