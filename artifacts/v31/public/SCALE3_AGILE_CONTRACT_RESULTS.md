# VerifyGate · Which native proofs survive without clients?

**Study D · Completed S6R comparison on Arrow, Lektor and Furl**

Both directed verification and static enumeration added **19 observed Joint pairs and two observed exports** over the shared control in full builds. Neither lost an observed pair. Both methods produced the same witnessed sets across all six comparisons. In the three library-only builds neither found a further observed pair. The measurable benefit of direction in this experiment is the reduction in checks.

The complete 18 solves extend the [previous 10-cell checkpoint](SCALE3_AGILE_RESEARCH_ROADMAP.md). All ten original receipts and cost records have been checked again. All projects were previously used during development. These three contain 1,786 observed production pairs. Solver budgets, role assignments, seed choices and the supplemental receiver questions were held fixed within each build. No new inference was used.

## Observed production calls

| Build | Arm | Labels | Exports | Hits | Recall | Witnessed share | Exact hits | Joint hits | Joint total | Closed | Raw flags | Residual | False silences | Dead |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| full | -V | 1786 | 3129 | 1510 | 84.55% | 48.26% | 1049 | 1013 | 2218 | 605 | 0 | 0 | 0 | 0 |
| full | L | 1786 | 3132 | 1512 | 84.66% | 48.28% | 1068 | 1032 | 2238 | 605 | 0 | 0 | 0 | 0 |
| full | Scan | 1786 | 3132 | 1512 | 84.66% | 48.28% | 1068 | 1032 | 2238 | 605 | 0 | 0 | 0 | 0 |
| library | -V | 1786 | 2984 | 1433 | 80.24% | 48.02% | 813 | 786 | 1935 | 605 | 0 | 0 | 0 | 0 |
| library | L | 1786 | 2984 | 1433 | 80.24% | 48.02% | 813 | 786 | 1935 | 605 | 0 | 0 | 0 | 0 |
| library | Scan | 1786 | 2984 | 1433 | 80.24% | 48.02% | 813 | 786 | 1935 | 605 | 0 | 0 | 0 | 0 |

The control -V keeps the shared positive receiver pass, deterministic Stage 1 and direct constructor check. L adds directed field and registry checks. Scan replaces directed search with static enumeration in the same verifier. The [engine and launcher](scale3_agile_variants.json) fix the treatment definitions. L and Scan share the upstream decisions. This comparison isolates search in the contract stage.

An observed export needs a matching caller and target. Exact requires a native Exact export. Joint requires matching raw and exported Exact records on the same line. One pair is counted once within each project. Witnessed share divides observed hits by all production exports. Incomplete traces prevent a true precision estimate.

### Paired changes

| Project | Build | Control | Export gain | Loss | Joint gain | Loss | Control checks | Contract s | Solver s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Arrow | full | -V | 2 | 0 | 10 | 0 | 1012 | 1.241 | 268.650 |
| Arrow | full | Scan | 0 | 0 | 0 | 0 | 38714 | 13.429 | 291.618 |
| Arrow | library | -V | 0 | 0 | 0 | 0 | 52 | 0.124 | 36.860 |
| Arrow | library | Scan | 0 | 0 | 0 | 0 | 1894 | 1.438 | 40.227 |
| Lektor | full | -V | 0 | 0 | 0 | 0 | 1465 | 2.469 | 190.704 |
| Lektor | full | Scan | 0 | 0 | 0 | 0 | 24712 | 8.980 | 190.791 |
| Lektor | library | -V | 0 | 0 | 0 | 0 | 668 | 1.070 | 100.546 |
| Lektor | library | Scan | 0 | 0 | 0 | 0 | 8634 | 3.421 | 107.478 |
| Furl | full | -V | 0 | 0 | 9 | 0 | 112 | 0.811 | 126.521 |
| Furl | full | Scan | 0 | 0 | 0 | 0 | 7821 | 8.502 | 188.800 |
| Furl | library | -V | 0 | 0 | 0 | 0 | 92 | 0.290 | 33.486 |
| Furl | library | Scan | 0 | 0 | 0 | 0 | 1431 | 0.882 | 37.769 |

Gains and losses compare L with the named control. CPU columns in this table describe that control. The library runs exclude the test clients from the solver. They retain the same observed production targets for evaluation.

## What supported the new Joint pairs?

| Project | Family | Pairs | Already exported | Initializer | Owners | Matched spans | Client step | Production steps | Unmapped |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Arrow | No direct owner | 2 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |
| Arrow | RequestedRegisteredFieldInvocation | 8 | 8 | 0 | 8 | 8 | 8 | 0 | 0 |
| Furl | RequestedPhysicalPropertyInvocation | 9 | 9 | 0 | 14 | 14 | 14 | 0 | 0 |

Of the 19 Joint gains, 17 have a direct verifier owner. 17 have an owned proof with at least one client-side prerequisite and 0 have a proof whose recorded prerequisite statements are all in production. The overlap is 0. An owner can support several expressions for one pair. The table counts owners in its final five columns. Unmapped counts owners with at least one prerequisite lacking a source position.

A direct owner connects a current verified dispatch to its concrete statement and target. Matched spans further require the independent trace to agree on all four coordinates. The other gains are downstream changes without a direct terminal owner. They are credited in the native totals only. Recorded production steps do not establish that an input allocation exists in a library-only build. A change between builds may also reflect a change in reachability or inputs.

## Search and CPU

| Build | Arm | Stage 1 | Extension | Physical within extension | Registry | Direct | Checks | Owners | Property s | Registry s | Contract s | Solver s | Process s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| full | -V | 2557 | 0 | 0 | 0 | 32 | 2589 | 1 | 3.815 | 0.079 | 4.521 | 585.875 | 657.961 |
| full | L | 3625 | 405 | 399 | 468 | 34 | 4532 | 24 | 14.898 | 4.131 | 23.548 | 704.618 | 773.307 |
| full | Scan | 3625 | 3625 | 3619 | 63963 | 34 | 71247 | 24 | 22.817 | 6.576 | 30.911 | 671.209 | 727.687 |
| library | -V | 806 | 0 | 0 | 0 | 6 | 812 | 0 | 1.299 | 0.022 | 1.485 | 170.893 | 195.175 |
| library | L | 852 | 259 | 251 | 306 | 6 | 1423 | 0 | 2.925 | 0.186 | 4.554 | 201.146 | 222.485 |
| library | Scan | 852 | 852 | 844 | 10249 | 6 | 11959 | 0 | 3.737 | 0.730 | 5.741 | 185.474 | 206.430 |

Checks count outer property, registry and direct attempts. Stage 1 and Extension partition property attempts. The nested physical check can occur inside an earlier check and is shown separately. All times are process CPU seconds. The component timings overlap their parents. The number of visits can vary after a new proof. Each arm used the deterministic limit on each visit.

| Build | Checks saved by L | Fraction saved | Δ contract s | Δ solver s | Δ process s |
| --- | --- | --- | --- | --- | --- |
| full | 66715 | 93.64% | -7.363 | +33.408 | +45.620 |
| library | 10536 | 88.10% | -1.186 | +15.672 | +16.054 |

Each time difference is L minus Scan. These are single runs, with other analyses sharing the machine. A reduction in contract work alone cannot establish end-to-end acceleration.

## Safety and set identity

| Project | Build | Control | Exports | Joint | Exact | Closed coordinates | Type audit | Negative record |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Arrow | full | -V | changed | changed | changed | same | changed | changed |
| Arrow | full | Scan | same | same | same | same | same | same |
| Arrow | library | -V | same | same | same | same | same | same |
| Arrow | library | Scan | same | same | same | same | same | same |
| Lektor | full | -V | same | same | same | same | same | same |
| Lektor | full | Scan | same | same | same | same | same | same |
| Lektor | library | -V | same | same | same | same | same | same |
| Lektor | library | Scan | same | same | same | same | same | same |
| Furl | full | -V | same | changed | changed | same | changed | same |
| Furl | full | Scan | same | same | same | same | same | same |
| Furl | library | -V | same | same | same | same | same | same |
| Furl | library | Scan | same | same | same | same | same | same |

Comparisons in this table include unobserved production pairs. Negative record denotes the complete recorded exclusion structure. The false-silence count is checked separately. The full and library groups each have zero raw closed-type flags, residual violations, false silences and dead exits. Blind-48 remains sealed.

## Reproduction

[All cells](scale3_agile_contract_runs.csv) · [Aggregates](scale3_agile_contract_groups.csv) · [Native gains](scale3_agile_contract_gains.csv) · [Anonymized records](scale3_agile_contracts.json)

The public checks replay commitments, cost accounting and arithmetic. Fresh raw and expression joins require the original private solver inputs and receipts.

```sh
python -m scripts.s3.agile_contracts --check
python -m scripts.s3.report_agile_contracts --check
```
