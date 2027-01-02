# Pyxis v3.1 · What a stricter proof check changes

**Study D, S6D23 · 2 January 2027 UTC · Registered development evaluation**

A stricter path check prevented three unsupported initializer claims. It also rejected 28 of 40 deliberately constructed reachable calls. The revised check accepts all 40 reachable calls and rejects all 40 blocked calls in that diagnostic. On a real Full build, PyJWT, guided verification adds 14 observed exports, one Exact hit and one Joint hit over the upgraded `-V` control. The new Joint hit uses a test driver. These findings establish a working proof mechanism on that build. Generalization and the nine-project Joint comparison remain open.

The [protocol](../../../scripts/s3/coupled9/PROTOCOL.md), [matrix seal](scale3_s6d23_seal.json) and [18 per-build plans](scale3_s6d23_presolve.json) cover 216 new cells. Earlier pilots are separate from that evaluation. Nothing in this registration authorizes opening the 48 blind projects.

## Why strictness had two effects

A concrete caller can pass inputs that rule out the proposed path. An earlier implementation could identify a raising branch and the right constructor without proving that the caller could take it. In the investigated path, the default list is empty and two optional arguments are absent. Three proposed constructor uses lose Exact support. Their positive exports remain available. The same correction applies to both comparison arms.

The converse problem is an unknown operation in a path that can actually execute. The new bounded interpreter checks the prefix leading to the proposed call on private literal data. It handles guarded lookups, copies, truth tests, short circuits, selected built-ins, comparisons and finite loops. Unknown effects, shadowed built-ins and unresolved control flow stop the proof. The verifier never executes project code.

| Targeted contrast set | Reachable calls accepted | Reachable calls missed | Blocked calls accepted |
| --- | ---: | ---: | ---: |
| Initial feasibility check | 12 / 40 | 28 | 0 / 40 |
| With checked literal operations | 40 / 40 | 0 | 0 / 40 |

The [80 paired cases](scale3_s6d23_calibration.csv) cover 20 deliberately selected guard expressions in two proof families under two input conditions. The [test definitions](../../../tests/soundness/test_prefix_controls_v31.py) identify every expression. The contrast set was designed to expose a limitation and cannot estimate a production false-negative rate.

## Physical evidence and its limits

The [historical screen](scale3_s6d23_origin.csv) accounts for all 599 distinct caller and target pairs, 763 event occurrences and 762 request-bearing occurrences. The sample mixes seven Full and two Library views. Each pair has at least one request. Membership in a set of same-name Exact callers does not identify the object reaching the use.

| Project | Historical build | Pairs | Current entry | Bound | Physical caller | Same first parameter | Traced allocation | Rooted allocation |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | Library | 36 | 35 | 24 | 16 | 14 | 6 | 6 |
| PyJWT | Full | 14 | 12 | 7 | 1 | 1 | 0 | 0 |
| DiskCache | Full | 13 | 5 | 2 | 0 | 0 | 0 | 0 |
| Arrow | Full | 14 | 9 | 9 | 8 | 8 | 0 | 0 |
| WTForms | Full | 13 | 2 | 1 | 1 | 1 | 0 | 0 |
| Lektor | Full | 170 | 143 | 107 | 28 | 19 | 0 | 0 |
| Celery | Library | 301 | 259 | 207 | 60 | 28 | 3 | 1 |
| Furl | Full | 5 | 4 | 4 | 0 | 0 | 0 | 0 |
| Mezzanine | Full | 33 | 30 | 27 | 1 | 1 | 1 | 0 |
| Total | Mixed diagnostic | 599 | 499 | 388 | 115 | 72 | 10 | 7 |

The columns test different predicates and need not be nested. No original event supplied a matching immediate receiver allocation at the terminal use. Of the seven rooted allocations, two reached the use with a different class. The host evidence and the object used by the callee have to be proved separately.

For PyJWT the active call at statement 16207 has a configured Full driver and a separate object created at statement 16202. The exported method alias refers to another object, created at 3731. At the actual use, 4074, the proof can follow the module binding to slot 3257 and confirm the exact captured receiver. The verifier checks the signed method order, binding, feasible prefix, interference and 31 watched inputs. The call can stay open. The receipt expires if the driver, frame, settled revision, operand identity, source or binding evidence stops matching. It contributes no negative reachability decision. This proof is contingent on a Full driver and supplies no production-only root.

In a separate fixture experiment, 19 candidate alias paths and three initializer paths passed the new receiver checks. Eighteen alias paths still lacked proof of the preceding computation. The extension added zero observed pairs and zero Joint hits. Fixture discovery can also collapse competing registrations to one apparent provider. The extension remains outside the registered engine.

## Discovery pilots

These [16 isolated runs](scale3_s6d23_pilots.csv) are small development comparisons. Only compare rows from the same pilot. No pilot is substituted into the main matrix.

| PyJWT Full, 40x | Hits / 104 | Exports | Recall | Witnessed Share | Exact | Joint |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 84 | 206 | 80.77% | 40.78% | 84 | 81 |
| P0 | 88 | 221 | 84.62% | 39.82% | 84 | 81 |
| -V | 88 | 220 | 84.62% | 40.00% | 84 | 81 |
| Allocate | 97 | 231 | 93.27% | 41.99% | 84 | 81 |
| L | 102 | 235 | 98.08% | 43.40% | 85 | 82 |

In 42x, L, ProofScan and OpenScan all recover 102 hits and 82 Joint pairs. L and ProofScan each export 235 pairs. OpenScan exports 261. The isolated sweep spends 142 additional auxiliary offers without gaining an observed pair. ProofScan uses 72 property visits to L's 42. Both check two module aliases.

| Additional comparison | B hits | L hits | B Joint | L Joint | Joint gained | Joint lost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Celery Library, 43x | 1,106 | 2,792 | 1,032 | 1,018 | 1 | 15 |
| Lektor Full, 44x | 646 | 1,319 | 634 | 752 | 125 | 7 |

The two pilots preserve every witnessed B export. The Joint losses have a separate cause from the historical nine Mono flags. The seven Lektor losses occur in four dormant methods with no recorded exact caller. The Celery losses occur on the external boundary where unknown caller inputs remain open. Under the native duplicate filter the Celery Library visible Mono count rises from 2,271 journal singletons to 2,282. A second diagnostic that removes nested effects reports 2,318. The visible result is the preregistered one. Projected counts alone cannot authorize promotion.

## Fair comparison before final review

The [proposal audit](scale3_s6d23_additions.csv) verifies that E24 retains 5,886 rows and adds 59. E31 retains 274 and adds 74, of which 52 are in Celery. There are zero deletions. The source-only control receives the same budget in each family. The [ordinary reservations](scale3_s6d23_ordinary.csv) and [234 project and family rows](scale3_s6d23_offers.csv) record the counts and SHA-256 commitments to the static orders and selections.

| Auxiliary menu per build | Offered units | Grouped queries | Members |
| --- | ---: | ---: | ---: |
| L | 7,323 | 6,389 | 9,825 |
| Allocate | 7,323 | 6,167 | 9,825 |
| Scan | 46,498 | 20,705 | 59,184 |

L and Allocate each receive 3,250 Full and 3,249 Library seed reservations, 1,202 ordinary requests and 1,634 ordinary members per build. The auditor reproduced all 81 variable static orders. Equality of reserved budgets leaves open the actual number of proof checks, solver time and accepted calls.

The matrix records the cost of both OpenScan passes and compares standalone menu widths separately. The 20 percent savings gate uses coupled Scan. The full protocol keeps Full and Library separate, retains observed gains and losses, and reports real closure errors, raw traces including test replacements, and false silences. DynMicro stays frozen.

This work incurs zero new API charges. The [prior usage accounting](SCALE3_AGILE_JOINT_FRONTIER.md) remains at a conservative $34.327258908 of $50 for discovery and $82.034244990 of $200 overall. The figures use recorded token charges and remain subject to invoice reconciliation.

## Reproduce the public checks

At the registered source revision, run `python -ISB scripts/s3/check_s6d23.py --source`. Omit the source option to recheck the historical tables on a later revision. The [checker](../../../scripts/s3/check_s6d23.py) validates the engine, registration, counts and commitments using the Python standard library. The public tables alone cannot reproduce private trace membership, underlying proposal order, model replies or a solver execution. Full native replay also needs the pinned development inputs, frozen offer store and observation archives.
