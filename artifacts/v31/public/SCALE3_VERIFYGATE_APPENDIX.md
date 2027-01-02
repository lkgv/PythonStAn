# VerifyGate on All-9 · Statistical supplement

**Pyxis v3.1 · S6D23 · 2 January 2027 UTC**

This comparison covers nine previously used development projects. Each build has 12 arms and
108 cells. The release contains 216 scored solves and the hashes of 90 private lineage snapshots.
The registered matrix used cached proposals, made zero new model calls and kept all 48 blind projects sealed.

**Strict review failed.** The Library Joint criterion tied. The scorer also rejected
OpenScan isolation on Supervisor in both builds. Of 342 paired comparisons, 340 passed
individual matching checks. The other two are descriptive counts only. All pooled OpenScan
numbers include those two failures. Use coupled Scan to interpret the work gate.
See the [decision and incident report](SCALE3_VERIFYGATE_RESULTS.md) before interpreting the tables.

Full analyzes the source with its tests. Library uses external entry points without the test
tree. Both main views score production pairs. The final diagnostic includes test code in Full.
Never add the build totals together.

A hit is a distinct exported caller and target pair seen in the recorded executions. Recall
divides hits by observed pairs. Witnessed Share divides hits by all exports. Trace coverage
affects both measures. An unwitnessed export may still be feasible. Exact in the tables
denotes client Exact unless specified. Joint requires matching native and client Exact
provenance at the same caller, target and line before projection to pairs.

## Arms

| Arm | Role in the comparison |
| --- | --- |
| B | Unassisted native baseline and shared roster |
| P0 | Deterministic Pyxis-0 on the shared engine |
| NoV | Guided seeds and scheduling, verification disabled |
| -V | Guided seeds and scheduling, deterministic verification |
| Allocate | Independent mask-free static allocation at the same nominal family budgets as L |
| L | Guided allocation and verification using cached proposals |
| ProofScan | L with exhaustive registered property and module-alias proof search |
| OpenScan | L with an additional exhaustive open sweep. Isolation failed on Supervisor |
| Scan | Coupled exhaustive proof and open search under guided seeds and scheduling |
| StaticScan | Exhaustive control with Allocate seeds and scheduling |
| C0, CL | Single-layer safety controls matched to P0 and L |

All percentages use ratios of summed counts within a build unless specified. Differences in
rates use percentage points (pp). The dash indicates an undefined rate. Differences are
computed before rounding.

## Numerical decision criteria

Full 8 / 8 and Library 7 / 8 criteria met. Each check uses integer counts or exact cross-products. Strict improvement excludes ties. Empty denominators have no verdict. These are development results. Opening the 48 blind projects requires separate approval.

| Registered production criterion | Full | Library |
| --- | ---: | ---: |
| Zero real closed-type errors | 0 / 3,084 · Pass | 0 / 3,054 · Pass |
| Zero false silences | 0 / 5,179 · Pass | 0 / 5,179 · Pass |
| Positive Joint gain over -V | +1 · Pass | 0 · Miss |
| At least 20% work saved against Scan | 70.24% · Pass | 75.92% · Pass |
| Higher recall than P0 | +17.347 pp · Pass | +19.759 pp · Pass |
| Higher Witnessed Share than P0 | +0.737 pp · Pass | +1.558 pp · Pass |
| Higher recall than Allocate | +6.030 pp · Pass | +6.447 pp · Pass |
| Higher Witnessed Share than Allocate | +6.715 pp · Pass | +7.177 pp · Pass |

## Full production results

Each arm has 6,716 observed production pairs. The Exact and Joint columns count observed hits. Mono counts visible singleton sites.

| Arm | Hits | Exports | Recall | Share | Unwitnessed | Native Exact | Client Exact | Joint | Mono |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 3,233 | 9,451 | 48.14% | 34.21% | 6,218 | 3,043 | 3,206 | 3,043 | 6,417 |
| P0 | 5,065 | 12,836 | 75.42% | 39.46% | 7,771 | 3,226 | 3,425 | 3,226 | 6,273 |
| NoV | 4,029 | 10,903 | 59.99% | 36.95% | 6,874 | 3,093 | 3,273 | 3,092 | 6,292 |
| -V | 5,144 | 12,653 | 76.59% | 40.65% | 7,509 | 3,228 | 3,425 | 3,227 | 6,279 |
| Allocate | 5,825 | 17,398 | 86.73% | 33.48% | 11,573 | 3,226 | 3,425 | 3,226 | 6,245 |
| L | 6,230 | 15,499 | 92.76% | 40.20% | 9,269 | 3,229 | 3,426 | 3,228 | 6,226 |
| ProofScan | 6,230 | 15,499 | 92.76% | 40.20% | 9,269 | 3,229 | 3,426 | 3,228 | 6,226 |
| OpenScan | 6,309 | 39,229 | 93.94% | 16.08% | 32,920 | 3,229 | 3,426 | 3,228 | 5,865 |
| Scan | 6,309 | 39,226 | 93.94% | 16.08% | 32,917 | 3,229 | 3,426 | 3,228 | 5,865 |
| StaticScan | 6,309 | 39,278 | 93.94% | 16.06% | 32,969 | 3,227 | 3,426 | 3,227 | 5,867 |
| C0 | 4,767 | 12,420 | 70.98% | 38.38% | 7,653 | 3,336 | 3,576 | 3,336 | 9,256 |
| CL | 5,821 | 14,504 | 86.67% | 40.13% | 8,683 | 3,530 | 3,750 | 3,530 | 9,131 |

### L by project

| Project | Labels | Hits | Exports | Recall | Share | Exact | Joint | Mono | Work |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 822 | 794 | 2,760 | 96.59% | 28.77% | 587 | 560 | 1,008 | 3,973 |
| Lektor | 1,365 | 1,319 | 2,799 | 96.63% | 47.12% | 765 | 752 | 1,039 | 3,069 |
| Celery | 3,114 | 2,782 | 6,444 | 89.34% | 43.17% | 1,267 | 1,194 | 2,435 | 8,488 |
| PyJWT | 104 | 102 | 235 | 98.08% | 43.40% | 85 | 82 | 168 | 156 |
| DiskCache | 303 | 288 | 534 | 95.05% | 53.93% | 200 | 199 | 101 | 644 |
| Arrow | 170 | 162 | 398 | 95.29% | 40.70% | 97 | 96 | 199 | 1,272 |
| WTForms | 248 | 227 | 523 | 91.53% | 43.40% | 53 | 34 | 167 | 589 |
| Furl | 251 | 238 | 344 | 94.82% | 69.19% | 178 | 123 | 163 | 338 |
| Mezzanine | 339 | 318 | 1,462 | 93.81% | 21.75% | 194 | 188 | 946 | 1,384 |

### L compared with each control

All signed differences are L minus the control. A + / - column gives the counts gained and lost before subtraction. Export differences include pairs outside the traces.

| Control | Hits + / - | Δ hits | Δ exports | Δ recall pp | Δ share pp | Exact + / - | Joint + / - | Δ Joint | Δ Mono |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 3,000 / 3 | +2,997 | +6,048 | +44.62 | +5.99 | 239 / 19 | 219 / 34 | +185 | -191 |
| P0 | 1,172 / 7 | +1,165 | +2,663 | +17.35 | +0.74 | 1 / 0 | 2 / 0 | +2 | -47 |
| NoV | 2,201 / 0 | +2,201 | +4,596 | +32.77 | +3.24 | 153 / 0 | 136 / 0 | +136 | -66 |
| -V | 1,086 / 0 | +1,086 | +2,846 | +16.17 | -0.46 | 1 / 0 | 1 / 0 | +1 | -53 |
| Allocate | 423 / 18 | +405 | -1,899 | +6.03 | +6.72 | 1 / 0 | 2 / 0 | +2 | -19 |
| ProofScan | 0 / 0 | 0 | 0 | 0.00 | 0.00 | 0 / 0 | 0 / 0 | 0 | 0 |
| OpenScan | 0 / 79 | -79 | -23,730 | -1.18 | +24.11 | 0 / 0 | 0 / 0 | 0 | +361 |
| Scan | 0 / 79 | -79 | -23,727 | -1.18 | +24.11 | 0 / 0 | 0 / 0 | 0 | +361 |
| StaticScan | 1 / 80 | -79 | -23,779 | -1.18 | +24.13 | 0 / 0 | 1 / 0 | +1 | +359 |
| C0 | 1,470 / 7 | +1,463 | +3,079 | +21.78 | +1.81 | 311 / 461 | 335 / 443 | -108 | -3,030 |
| CL | 411 / 2 | +409 | +995 | +6.09 | +0.06 | 271 / 595 | 277 / 579 | -302 | -2,905 |

### L compared with -V by project

| Project | Hits + / - | Δ hits | Exports + / - | Δ recall pp | Δ share pp | Joint + / - | Δ Mono | Δ real closed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 42 / 0 | +42 | 605 / 0 | +5.11 | -6.13 | 0 / 0 | -6 | 0 |
| Lektor | 197 / 0 | +197 | 408 / 0 | +14.43 | +0.20 | 0 / 0 | -3 | 0 |
| Celery | 675 / 0 | +675 | 1,488 / 0 | +21.68 | +0.66 | 0 / 0 | -31 | 0 |
| PyJWT | 14 / 0 | +14 | 15 / 0 | +13.46 | +3.40 | 1 / 0 | 0 | 0 |
| DiskCache | 17 / 0 | +17 | 72 / 0 | +5.61 | -4.73 | 0 / 0 | -3 | 0 |
| Arrow | 31 / 0 | +31 | 63 / 0 | +18.24 | +1.60 | 0 / 0 | 0 | 0 |
| WTForms | 76 / 0 | +76 | 100 / 0 | +30.65 | +7.71 | 0 / 0 | -2 | 0 |
| Furl | 4 / 0 | +4 | 7 / 0 | +1.59 | -0.25 | 0 / 0 | -5 | 0 |
| Mezzanine | 30 / 0 | +30 | 88 / 0 | +8.85 | +0.79 | 0 / 0 | -3 | 0 |

### L compared with P0 by project

| Project | Hits + / - | Δ hits | Exports + / - | Δ recall pp | Δ share pp | Joint + / - | Δ Mono | Δ real closed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 47 / 0 | +47 | 648 / 59 | +5.72 | -5.64 | 0 / 0 | -5 | -2 |
| Lektor | 248 / 2 | +246 | 506 / 71 | +18.02 | +1.73 | 0 / 0 | -3 | 0 |
| Celery | 686 / 5 | +681 | 1,527 / 138 | +21.87 | +1.61 | 0 / 0 | -27 | 0 |
| PyJWT | 14 / 0 | +14 | 15 / 1 | +13.46 | +3.59 | 1 / 0 | +1 | 0 |
| DiskCache | 23 / 0 | +23 | 78 / 37 | +7.59 | +0.18 | 0 / 0 | -3 | 0 |
| Arrow | 30 / 0 | +30 | 59 / 9 | +17.65 | +2.77 | 1 / 0 | 0 | 0 |
| WTForms | 81 / 0 | +81 | 105 / 9 | +32.66 | +9.21 | 0 / 0 | -2 | 0 |
| Furl | 4 / 0 | +4 | 7 / 13 | +1.59 | +2.33 | 0 / 0 | -5 | 0 |
| Mezzanine | 39 / 0 | +39 | 113 / 58 | +11.50 | +1.92 | 0 / 0 | -3 | 0 |

### L compared with Allocate by project

| Project | Hits + / - | Δ hits | Exports + / - | Δ recall pp | Δ share pp | Joint + / - | Δ Mono | Δ real closed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 12 / 0 | +12 | 204 / 635 | +1.46 | +4.26 | 0 / 0 | -2 | -2 |
| Lektor | 98 / 5 | +93 | 206 / 528 | +6.81 | +7.84 | 0 / 0 | 0 | 0 |
| Celery | 222 / 9 | +213 | 626 / 1,531 | +6.84 | +8.21 | 0 / 0 | -16 | 0 |
| PyJWT | 5 / 0 | +5 | 5 / 1 | +4.81 | +1.41 | 1 / 0 | 0 | 0 |
| DiskCache | 13 / 0 | +13 | 57 / 116 | +4.29 | +7.56 | 0 / 0 | -2 | 0 |
| Arrow | 21 / 2 | +19 | 36 / 55 | +11.18 | +6.41 | 1 / 0 | 0 | 0 |
| WTForms | 28 / 1 | +27 | 37 / 94 | +10.89 | +8.92 | 0 / 0 | +1 | 0 |
| Furl | 2 / 1 | +1 | 2 / 22 | +0.40 | +4.08 | 0 / 0 | 0 | 0 |
| Mezzanine | 22 / 0 | +22 | 110 / 200 | +6.49 | +2.68 | 0 / 0 | 0 | 0 |

### Project influence

Rate differences are in percentage points. The mean weights each project equally. W / T / L gives project wins, ties and losses on defined rates. Each omission recomputes the pooled difference on the other eight projects.

| Control · rate | Pooled | Mean | Median | W / T / L | Omit one min | Omit one max | Omissions > 0 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| -V · recall | +16.170 | +13.290 | +13.462 | 9 / 0 / 0 | +11.410 | +17.713 | 9 |
| -V · share | -0.458 | +0.361 | +0.658 | 6 / 0 / 3 | -1.379 | +0.836 | 1 |
| P0 · recall | +17.347 | +14.452 | +13.462 | 9 / 0 / 0 | +13.437 | +18.968 | 9 |
| P0 · share | +0.737 | +1.967 | +1.922 | 8 / 0 / 1 | -0.014 | +2.185 | 8 |
| Allocate · recall | +6.030 | +5.907 | +6.490 | 9 / 0 / 0 | +5.330 | +6.668 | 9 |
| Allocate · share | +6.715 | +5.708 | +6.411 | 9 / 0 / 0 | +5.677 | +7.225 | 9 |

The midpoint decomposition separates changes in rates within a project from changes in each project's weight. Recall uses the same labels, so its mix term is zero. Share uses each arm's export count as the denominator.

| Control · rate | Within pp | Mix pp | Swap tail | Holm adjusted |
| --- | ---: | ---: | ---: | ---: |
| -V · recall | +16.170 | 0.000 | 2/512 (0.0039) | 24/512 (0.0469) |
| -V · share | -0.503 | +0.045 | 478/512 (0.9336) | 512/512 (1.0000) |
| P0 · recall | +17.347 | 0.000 | 2/512 (0.0039) | 24/512 (0.0469) |
| P0 · share | +0.689 | +0.048 | 344/512 (0.6719) | 512/512 (1.0000) |
| Allocate · recall | +6.030 | 0.000 | 2/512 (0.0039) | 24/512 (0.0469) |
| Allocate · share | +6.696 | +0.020 | 2/512 (0.0039) | 24/512 (0.0469) |

The swap tail counts the masks whose absolute pooled difference is at least as large as observed, including ties. All 512 whole-project row swaps include both numerators and denominators. Holm adjustment spans 12 contrasts across both builds. These reused projects had no random assignment. Treat these as sensitivity checks.

## Full proof evidence

A record is a statement-level proof with a signed identity and live dependencies. Matched records also have same-line native and client Exact support. Production and observed columns count distinct pairs per project after those checks. The final four columns show overlapping subsets of observed pairs.

| Arm | Records | Matched | Production | Observed | Instance | Class | Requested | Driver |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| P0 | 2 | 2 | 2 | 1 | 0 | 1 | 0 | 0 |
| NoV | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| -V | 2 | 2 | 2 | 1 | 0 | 1 | 0 | 0 |
| Allocate | 2 | 2 | 2 | 1 | 0 | 1 | 0 | 0 |
| L | 3 | 3 | 3 | 2 | 1 | 1 | 1 | 1 |
| ProofScan | 3 | 3 | 3 | 2 | 1 | 1 | 1 | 1 |
| OpenScan | 3 | 3 | 3 | 2 | 1 | 1 | 1 | 1 |
| Scan | 3 | 3 | 3 | 2 | 1 | 1 | 1 | 1 |
| StaticScan | 3 | 3 | 3 | 2 | 1 | 1 | 1 | 1 |
| C0 | 1 | 1 | 1 | 1 | 0 | 1 | 0 | 0 |
| CL | 1 | 1 | 1 | 1 | 0 | 1 | 0 | 0 |

### Evidence on added Joint hits over -V

Requested means a contract query proposed the route. A deterministic policy can also issue a query. These columns provide attribution to proof records, without proving that only a model could discover a route. Other gains have no matching statement receipt on their observed Joint pair.

| Project | Joint gained | Lost | Receipted | Instance | Class | Requested | Driver | Other gains |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Lektor | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Celery | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| PyJWT | 1 | 0 | 1 | 1 | 0 | 1 | 1 | 0 |
| DiskCache | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Arrow | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| WTForms | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Furl | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Mezzanine | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Total | 1 | 0 | 1 | 1 | 0 | 1 | 1 | 0 |

### Earlier allocations

The audit distinguishes entering a target initializer from finishing an earlier one. Recorded counts earlier statements in the proof's creation history. Located counts matching native sites. An Exact initializer edge confirms an invocation only. It cannot prove that the constructor returned normally.

| Arm | Events | Class targets | Earlier steps | Recorded | Located | With init | Unique init | Observed pairs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| P0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| -V | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Allocate | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| L | 1 | 0 | 2 | 2 | 2 | 2 | 2 | 1 |
| ProofScan | 1 | 0 | 2 | 2 | 2 | 2 | 2 | 1 |
| Scan | 1 | 0 | 2 | 2 | 2 | 2 | 2 | 1 |
| StaticScan | 1 | 0 | 2 | 2 | 2 | 2 | 2 | 1 |
| CL | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

### Sensitivity to stricter proof credit

Each row starts from the registered sets. Paired columns give L / -V. The line cut removes all matching witness lines before projecting to pairs. The pair cut removes entire affected pairs even when a separate line supports them. Both cuts can discard genuine independent support. Neither reruns propagation.

| Removed evidence | Events L / -V | Observed affected | After line cut | Δ Joint | After pair cut | Δ Joint |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Module-bound method | 1 / 0 | 1 / 0 | 3,227 / 3,227 | 0 | 3,227 / 3,227 | 0 |
| Driver class application | 0 / 0 | 0 / 0 | 3,228 / 3,227 | +1 | 3,228 / 3,227 | +1 |
| Self call | 0 / 0 | 0 / 0 | 3,228 / 3,227 | +1 | 3,228 / 3,227 | +1 |
| Any earlier allocation | 1 / 0 | 1 / 0 | 3,227 / 3,227 | 0 | 3,227 / 3,227 | 0 |
| Any driver | 1 / 0 | 1 / 0 | 3,227 / 3,227 | 0 | 3,227 / 3,227 | 0 |
| Any receipt | 3 / 2 | 2 / 1 | 3,226 / 3,226 | 0 | 3,226 / 3,226 | 0 |
| Any Exact witness event | 5 / 4 | 4 / 3 | 3,224 / 3,224 | 0 | 3,224 / 3,224 | 0 |

### Private-name screen

Counts cover the analyzed source build. The three event groups report flagged / total. The final columns are overlapping flags on statement receipts. A possible private binding, missing scope or ambiguous owner warrants inspection. A flag alone cannot identify a wrong edge.

| Arm | Files | Unparsed | Flagged functions | Receipts flagged / total | Other Exact | Weak | Formal | Missing | Ambiguous |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 866 | 0 | 80 | 0 / 0 | 0 / 0 | 0 / 0 | 0 | 0 | 0 |
| P0 | 866 | 0 | 80 | 2 / 2 | 0 / 2 | 775 / 8,593 | 0 | 1 | 0 |
| NoV | 866 | 0 | 80 | 0 / 0 | 0 / 0 | 0 / 0 | 0 | 0 | 0 |
| -V | 866 | 0 | 80 | 2 / 2 | 0 / 2 | 777 / 8,588 | 0 | 1 | 0 |
| Allocate | 866 | 0 | 80 | 2 / 2 | 0 / 2 | 998 / 15,419 | 0 | 1 | 0 |
| L | 866 | 0 | 80 | 2 / 3 | 0 / 2 | 951 / 12,821 | 0 | 1 | 0 |
| ProofScan | 866 | 0 | 80 | 2 / 3 | 0 / 2 | 951 / 12,821 | 0 | 1 | 0 |
| OpenScan | 866 | 0 | 80 | 2 / 3 | 0 / 2 | 2,507 / 48,555 | 0 | 1 | 0 |
| Scan | 866 | 0 | 80 | 2 / 3 | 0 / 2 | 2,507 / 48,545 | 0 | 1 | 0 |
| StaticScan | 866 | 0 | 80 | 2 / 3 | 0 / 2 | 2,507 / 48,612 | 0 | 1 | 0 |
| C0 | 866 | 0 | 80 | 1 / 1 | 0 / 2 | 310 / 4,985 | 0 | 0 | 0 |
| CL | 866 | 0 | 80 | 1 / 1 | 0 / 2 | 464 / 7,523 | 0 | 0 | 0 |

## Full search and work

### Enumeration comparisons

| Accounting basis | L | Control | Saved |
| --- | ---: | ---: | ---: |
| Property visits against ProofScan | 11,338 | 19,170 | 40.86% |
| Property plus alias against ProofScan | 11,363 | 19,208 | 40.84% |
| Open offers against standalone menu | 7,323 | 46,498 | 84.25% |
| Open offers against additive replay | 7,323 | 53,821 | 86.39% |
| Work against OpenScan | 19,913 | 66,411 | 70.02% |
| Work against coupled Scan | 19,913 | 66,920 | 70.24% |
| Extended work against coupled Scan | 20,534 | 68,341 | 69.95% |

ProofScan changes the property and alias search. OpenScan adds an exhaustive sweep. On Supervisor, it lost two unwitnessed client Exact exports. It preserved the native Exact and Joint sets in all nine projects. Its additive comparison increases the denominator by construction. The standalone comparison uses the two menu widths. The gate uses cumulative work against coupled Scan.

| Arms | Hits + / - | Retained | Hit ratio | Share pp | Joint hits + / - | All Joint + / - | Solver CPU saved |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| L vs ProofScan | 0 / 0 | 100.00% | 100.00% | 0.00 | 0 / 0 | 0 / 0 | 13.43% |
| L vs OpenScan | 0 / 79 | 98.75% | 98.75% | +24.11 | 0 / 0 | 0 / 0 | 25.62% |
| L vs Scan | 0 / 79 | 98.75% | 98.75% | +24.11 | 0 / 0 | 0 / 0 | 7.07% |
| L vs StaticScan | 1 / 80 | 98.73% | 98.75% | +24.13 | 1 / 0 | 1 / 1 | 5.36% |
| Allocate vs StaticScan | 0 / 484 | 92.33% | 92.33% | +17.42 | 0 / 1 | 0 / 1 | -4.85% |
| Scan vs StaticScan | 1 / 1 | 99.98% | 100.00% | +0.02 | 1 / 0 | 1 / 1 | -1.84% |

Retained divides common observed hits by control hits. Hit ratio divides all hits in the first arm by control hits. The latter can hide turnover. All Joint counts include unwitnessed pairs. Equal set size alone cannot show identical membership.

### Submitted and executed work

| Arm | Seeds in / kept | Property tried / refused | Alias | Init | Other legacy | Auxiliary | Work | Extended |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 0 / 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| P0 | 1,311 / 1,311 | 9,585 / 9,585 | 0 | 349 | 0 | 619 | 11,515 | 11,864 |
| NoV | 1,378 / 1,378 | 0 / 0 | 0 | 0 | 0 | 0 | 1,378 | 1,378 |
| -V | 1,252 / 1,252 | 9,585 / 9,585 | 0 | 350 | 0 | 619 | 11,456 | 11,806 |
| Allocate | 1,285 / 1,285 | 11,114 / 11,114 | 133 | 349 | 360 | 7,323 | 19,722 | 20,564 |
| L | 1,252 / 1,252 | 11,338 / 11,338 | 25 | 350 | 246 | 7,323 | 19,913 | 20,534 |
| ProofScan | 1,252 / 1,252 | 19,170 / 19,170 | 38 | 350 | 246 | 7,323 | 27,745 | 28,379 |
| OpenScan | 1,252 / 1,252 | 11,338 / 11,338 | 25 | 350 | 246 | 53,821 | 66,411 | 67,032 |
| Scan | 1,252 / 1,252 | 19,170 / 19,170 | 825 | 350 | 246 | 46,498 | 66,920 | 68,341 |
| StaticScan | 1,285 / 1,285 | 19,170 / 19,170 | 825 | 349 | 360 | 46,498 | 66,953 | 68,487 |
| C0 | 1,311 / 1,311 | 9,608 / 9,608 | 0 | 453 | 0 | 619 | 11,538 | 11,991 |
| CL | 1,252 / 1,252 | 11,358 / 11,358 | 8 | 451 | 246 | 7,323 | 19,933 | 20,638 |

Work counts submitted seeds, all property visits and one unit per charged auxiliary route or grouped member. Extended work also counts delivered other legacy requests, alias attempts and initializer checks. Kept seeds count boundary admissions. Acceptance does not imply an additional exported pair.

| Arm | Primary | Directed | Enumerated | Enum refused | Sites tried / admitted | Alias | Alias refused | Proof checks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| -V | 9,585 | 0 | 0 | 0 | 4,554 / 0 | 0 | 0 | 9,585 |
| Allocate | 9,585 | 1,529 | 0 | 0 | 4,554 / 0 | 133 | 133 | 11,247 |
| L | 9,585 | 1,753 | 0 | 0 | 4,554 / 0 | 25 | 24 | 11,363 |
| ProofScan | 9,585 | 0 | 9,585 | 9,585 | 4,554 / 0 | 38 | 37 | 19,208 |
| Scan | 9,585 | 0 | 9,585 | 9,585 | 4,554 / 0 | 825 | 824 | 19,995 |
| StaticScan | 9,585 | 0 | 9,585 | 9,585 | 4,554 / 0 | 825 | 824 | 19,995 |

Property counts include repeated checks. Distinct sites are deduplicated within a project and then summed. Proof checks add alias attempts to property visits.

| Arm | Seed quota | Legacy queries | Legacy members | Main offers | Sweep | Eligible | Visited | Outside | Deadline | Exhausted |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| P0 | 4,567 | 0 | 0 | 619 | 0 | 132,700 | 1,800 | 130,900 | 0 | 0 |
| -V | 3,250 | 0 | 0 | 619 | 0 | 132,700 | 1,800 | 130,900 | 0 | 0 |
| Allocate | 3,250 | 1,202 | 1,634 | 7,323 | 0 | 132,700 | 1,800 | 130,900 | 0 | 0 |
| L | 3,250 | 1,202 | 1,634 | 7,323 | 0 | 132,700 | 1,800 | 130,900 | 0 | 0 |
| ProofScan | 3,250 | 1,202 | 1,634 | 7,323 | 0 | 132,700 | 1,800 | 130,900 | 0 | 0 |
| OpenScan | 3,250 | 1,202 | 1,634 | 7,323 | 46,498 | 132,700 | 1,800 | 130,900 | 0 | 0 |
| Scan | 3,250 | 1,202 | 1,634 | 46,498 | 0 | 132,700 | 1,800 | 130,900 | 0 | 0 |
| StaticScan | 3,250 | 1,202 | 1,634 | 46,498 | 0 | 132,700 | 1,800 | 130,900 | 0 | 0 |

The first three columns after Arm are nominal reservations. L and Allocate share the family quotas. They can submit different sites and have different downstream costs. Outside counts eligible refinements beyond the roster. Deadline counts scheduled queries left unvisited. Solver exhaustion is reported separately.

### CPU seconds

| Arm | Solver | Through export | Process | Contracts | Property | Witness | Alias | Enumeration | Open sweep |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 461.85 | 567.43 | 1,084.98 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| P0 | 1,371.22 | 1,520.56 | 2,082.83 | 16.85 | 15.21 | 149.75 | 0.04 | 0.00 | 0.00 |
| NoV | 1,204.89 | 1,356.81 | 1,893.20 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| -V | 1,252.31 | 1,391.41 | 1,929.33 | 16.92 | 15.84 | 145.58 | 0.04 | 0.00 | 0.00 |
| Allocate | 1,473.85 | 1,632.55 | 2,229.59 | 61.01 | 13.53 | 220.41 | 0.27 | 0.00 | 0.00 |
| L | 1,330.37 | 1,476.02 | 2,048.87 | 67.48 | 16.89 | 209.15 | 0.26 | 0.00 | 0.00 |
| ProofScan | 1,536.68 | 1,684.52 | 2,210.72 | 79.78 | 23.91 | 237.43 | 0.29 | 10.22 | 0.00 |
| OpenScan | 1,788.61 | 1,955.31 | 2,501.26 | 66.42 | 13.91 | 479.54 | 0.25 | 0.00 | 235.26 |
| Scan | 1,431.54 | 1,582.23 | 2,111.06 | 73.34 | 26.38 | 236.52 | 0.52 | 10.35 | 0.00 |
| StaticScan | 1,405.65 | 1,561.06 | 2,071.96 | 70.96 | 25.44 | 223.73 | 0.55 | 11.06 | 0.00 |
| C0 | 1,580.98 | 1,721.34 | 2,245.46 | 21.51 | 19.50 | 180.87 | 0.05 | 0.00 | 0.00 |
| CL | 1,606.36 | 1,752.00 | 2,279.67 | 69.10 | 13.00 | 219.31 | 0.15 | 0.00 | 0.00 |

Times are sums over nine solves. Through export includes solver CPU. Process includes instrumentation, including lineage capture for B, P0, -V, Allocate and L. Alias includes both registry class-alias and module-alias timers. The diagnostic timers can overlap. Each arm has one run per project. No speed confidence interval is implied. The full work table also records binder and operator subchecks.

## Full production safety

| Arm | Sites | Covered | Raw flags | After identity | Ancestry resolved | Trace errors / closed | Patch resolved | Real errors / closed | Dead |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 23,412 | 10,023 | 0 | 0 | 0 | 0 / 2,937 | 0 | 0 / 2,937 | 0 |
| P0 | 23,412 | 11,548 | 0 | 0 | 0 | 0 / 3,086 | 0 | 0 / 3,086 | 0 |
| NoV | 23,412 | 11,320 | 0 | 0 | 0 | 0 / 2,977 | 0 | 0 / 2,977 | 0 |
| -V | 23,412 | 11,559 | 0 | 0 | 0 | 0 / 3,084 | 0 | 0 / 3,084 | 0 |
| Allocate | 23,412 | 11,600 | 0 | 0 | 0 | 0 / 3,086 | 0 | 0 / 3,086 | 0 |
| L | 23,412 | 11,559 | 0 | 0 | 0 | 0 / 3,084 | 0 | 0 / 3,084 | 0 |
| ProofScan | 23,412 | 11,559 | 0 | 0 | 0 | 0 / 3,084 | 0 | 0 / 3,084 | 0 |
| OpenScan | 23,412 | 11,559 | 0 | 0 | 0 | 0 / 3,084 | 0 | 0 / 3,084 | 0 |
| Scan | 23,412 | 11,559 | 0 | 0 | 0 | 0 / 3,084 | 0 | 0 / 3,084 | 0 |
| StaticScan | 23,412 | 11,600 | 0 | 0 | 0 | 0 / 3,086 | 0 | 0 / 3,086 | 0 |
| C0 | 23,412 | 10,544 | 397 | 401 | 0 | 401 / 4,377 | 0 | 401 / 4,377 | 0 |
| CL | 23,412 | 10,539 | 399 | 403 | 0 | 403 / 4,412 | 0 | 403 / 4,412 | 0 |

Trace includes documented test replacements after identity checks and external ancestry resolution using Full B. The real denominator excludes only patch-only sites. A site with mixed evidence remains. Patch resolved counts removed flags. It need not equal the number of excluded sites.

| Arm | Retained | False / checked | Omitted | Inclusive kept | Inclusive false / checked | Convention kept | Convention false / checked |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| P0 | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| NoV | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| -V | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| Allocate | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| L | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| ProofScan | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| OpenScan | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| Scan | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| StaticScan | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| C0 | 52 | 49 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| CL | 49 | 47 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |

Retained counts certified negatives. The false-silence denominator consists of checked observations. The last four columns show the inclusive and convention diagnostics with their own denominators. Dead exits are counted separately.

### Singleton sites and redundant support

| Arm | Callsites | Closed | Journal Mono | Visible Mono | Direct Mono | Duplicates | Changed | Closed mixed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 29,815 | 7,140 | 6,417 | 6,417 | 6,417 | 0 | 0 | 3 |
| P0 | 29,815 | 7,005 | 6,273 | 6,273 | 6,292 | 0 | 19 | 24 |
| NoV | 29,815 | 7,006 | 6,292 | 6,292 | 6,292 | 0 | 0 | 7 |
| -V | 29,815 | 7,012 | 6,279 | 6,279 | 6,298 | 0 | 19 | 25 |
| Allocate | 29,815 | 7,013 | 6,245 | 6,245 | 6,300 | 0 | 55 | 60 |
| L | 29,815 | 7,012 | 6,226 | 6,226 | 6,298 | 0 | 72 | 78 |
| ProofScan | 29,815 | 7,012 | 6,226 | 6,226 | 6,298 | 0 | 72 | 78 |
| OpenScan | 29,815 | 7,012 | 5,865 | 5,865 | 6,297 | 0 | 432 | 439 |
| Scan | 29,815 | 7,012 | 5,865 | 5,865 | 6,297 | 0 | 432 | 439 |
| StaticScan | 29,815 | 7,013 | 5,867 | 5,867 | 6,299 | 0 | 432 | 438 |
| C0 | 29,815 | 10,062 | 9,256 | 9,256 | 9,277 | 0 | 21 | 21 |
| CL | 29,815 | 9,983 | 9,131 | 9,131 | 9,191 | 0 | 60 | 60 |

Mono uses the visible all-calls projection. The journal preserves unfiltered support and the direct-target projection removes nested dispatch. A site with redundant speculative support may still be closed when every weak value already has independent Exact support and no unresolved alternative remains.

## Library production results

Each arm has 6,716 observed production pairs. The Exact and Joint columns count observed hits. Mono counts visible singleton sites.

| Arm | Hits | Exports | Recall | Share | Unwitnessed | Native Exact | Client Exact | Joint | Mono |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 2,956 | 8,905 | 44.01% | 33.19% | 5,949 | 2,785 | 2,925 | 2,785 | 6,248 |
| P0 | 4,891 | 12,477 | 72.83% | 39.20% | 7,586 | 2,776 | 2,916 | 2,776 | 6,119 |
| NoV | 3,716 | 10,242 | 55.33% | 36.28% | 6,526 | 2,775 | 2,914 | 2,775 | 6,136 |
| -V | 4,981 | 12,172 | 74.17% | 40.92% | 7,191 | 2,776 | 2,915 | 2,776 | 6,120 |
| Allocate | 5,785 | 17,227 | 86.14% | 33.58% | 11,442 | 2,776 | 2,916 | 2,776 | 6,083 |
| L | 6,218 | 15,256 | 92.58% | 40.76% | 9,038 | 2,776 | 2,915 | 2,776 | 6,065 |
| ProofScan | 6,218 | 15,256 | 92.58% | 40.76% | 9,038 | 2,776 | 2,915 | 2,776 | 6,065 |
| OpenScan | 6,298 | 38,969 | 93.78% | 16.16% | 32,671 | 2,776 | 2,915 | 2,776 | 5,705 |
| Scan | 6,298 | 38,969 | 93.78% | 16.16% | 32,671 | 2,776 | 2,915 | 2,776 | 5,705 |
| StaticScan | 6,297 | 39,036 | 93.76% | 16.13% | 32,739 | 2,776 | 2,916 | 2,776 | 5,705 |
| C0 | 4,689 | 12,126 | 69.82% | 38.67% | 7,437 | 3,169 | 3,390 | 3,169 | 9,490 |
| CL | 5,840 | 14,451 | 86.96% | 40.41% | 8,611 | 3,366 | 3,582 | 3,366 | 9,317 |

### L by project

| Project | Labels | Hits | Exports | Recall | Share | Exact | Joint | Mono | Work |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 822 | 789 | 2,613 | 95.99% | 30.20% | 586 | 559 | 1,007 | 3,119 |
| Lektor | 1,365 | 1,318 | 2,767 | 96.56% | 47.63% | 631 | 624 | 1,036 | 2,180 |
| Celery | 3,114 | 2,792 | 6,453 | 89.66% | 43.27% | 1,073 | 1,018 | 2,282 | 5,209 |
| PyJWT | 104 | 102 | 228 | 98.08% | 44.74% | 84 | 81 | 168 | 60 |
| DiskCache | 303 | 280 | 490 | 92.41% | 57.14% | 120 | 120 | 101 | 483 |
| Arrow | 170 | 157 | 384 | 92.35% | 40.89% | 75 | 74 | 193 | 290 |
| WTForms | 248 | 227 | 524 | 91.53% | 43.32% | 45 | 28 | 168 | 481 |
| Furl | 251 | 235 | 338 | 93.63% | 69.53% | 107 | 84 | 167 | 312 |
| Mezzanine | 339 | 318 | 1,459 | 93.81% | 21.80% | 194 | 188 | 943 | 994 |

### L compared with each control

All signed differences are L minus the control. A + / - column gives the counts gained and lost before subtraction. Export differences include pairs outside the traces.

| Control | Hits + / - | Δ hits | Δ exports | Δ recall pp | Δ share pp | Exact + / - | Joint + / - | Δ Joint | Δ Mono |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 3,262 / 0 | +3,262 | +6,351 | +48.57 | +7.56 | 16 / 26 | 16 / 25 | -9 | -183 |
| P0 | 1,333 / 6 | +1,327 | +2,779 | +19.76 | +1.56 | 0 / 1 | 1 / 1 | 0 | -54 |
| NoV | 2,502 / 0 | +2,502 | +5,014 | +37.25 | +4.48 | 1 / 0 | 1 / 0 | +1 | -71 |
| -V | 1,237 / 0 | +1,237 | +3,084 | +18.42 | -0.16 | 0 / 0 | 0 / 0 | 0 | -55 |
| Allocate | 449 / 16 | +433 | -1,971 | +6.45 | +7.18 | 0 / 1 | 1 / 1 | 0 | -18 |
| ProofScan | 0 / 0 | 0 | 0 | 0.00 | 0.00 | 0 / 0 | 0 / 0 | 0 | 0 |
| OpenScan | 0 / 80 | -80 | -23,713 | -1.19 | +24.60 | 0 / 0 | 0 / 0 | 0 | +360 |
| Scan | 0 / 80 | -80 | -23,713 | -1.19 | +24.60 | 0 / 0 | 0 / 0 | 0 | +360 |
| StaticScan | 1 / 80 | -79 | -23,780 | -1.18 | +24.63 | 0 / 1 | 1 / 1 | 0 | +360 |
| C0 | 1,539 / 10 | +1,529 | +3,130 | +22.77 | +2.09 | 98 / 573 | 132 / 525 | -393 | -3,425 |
| CL | 389 / 11 | +378 | +805 | +5.63 | +0.35 | 102 / 769 | 135 / 725 | -590 | -3,252 |

### L compared with -V by project

| Project | Hits + / - | Δ hits | Exports + / - | Δ recall pp | Δ share pp | Joint + / - | Δ Mono | Δ real closed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 48 / 0 | +48 | 626 / 0 | +5.84 | -7.10 | 0 / 0 | -6 | 0 |
| Lektor | 262 / 0 | +262 | 493 / 1 | +19.19 | +1.22 | 0 / 0 | -3 | 0 |
| Celery | 705 / 0 | +705 | 1,572 / 0 | +22.64 | +0.51 | 0 / 0 | -32 | 0 |
| PyJWT | 14 / 0 | +14 | 15 / 0 | +13.46 | +3.42 | 0 / 0 | 0 | 0 |
| DiskCache | 48 / 0 | +48 | 102 / 0 | +15.84 | -2.65 | 0 / 0 | -3 | 0 |
| Arrow | 46 / 0 | +46 | 79 / 0 | +27.06 | +4.49 | 0 / 0 | 0 | 0 |
| WTForms | 80 / 0 | +80 | 104 / 0 | +32.26 | +8.32 | 0 / 0 | -2 | 0 |
| Furl | 4 / 0 | +4 | 7 / 0 | +1.59 | -0.26 | 0 / 0 | -6 | 0 |
| Mezzanine | 30 / 0 | +30 | 87 / 0 | +8.85 | +0.80 | 0 / 0 | -3 | 0 |

### L compared with P0 by project

| Project | Hits + / - | Δ hits | Exports + / - | Δ recall pp | Δ share pp | Joint + / - | Δ Mono | Δ real closed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 53 / 1 | +52 | 682 / 69 | +6.33 | -6.65 | 0 / 0 | -6 | -2 |
| Lektor | 322 / 2 | +320 | 607 / 68 | +23.44 | +2.84 | 0 / 0 | -3 | 0 |
| Celery | 713 / 3 | +710 | 1,606 / 266 | +22.80 | +2.55 | 0 / 0 | -32 | 0 |
| PyJWT | 14 / 0 | +14 | 15 / 1 | +13.46 | +3.62 | 0 / 0 | +1 | 0 |
| DiskCache | 58 / 0 | +58 | 112 / 37 | +19.14 | +3.65 | 0 / 0 | -3 | 0 |
| Arrow | 45 / 0 | +45 | 75 / 26 | +26.47 | +7.45 | 1 / 0 | 0 | 0 |
| WTForms | 85 / 0 | +85 | 109 / 9 | +34.27 | +9.83 | 0 / 0 | -2 | 0 |
| Furl | 4 / 0 | +4 | 7 / 13 | +1.59 | +2.38 | 0 / 0 | -6 | 0 |
| Mezzanine | 39 / 0 | +39 | 113 / 58 | +11.50 | +1.92 | 0 / 1 | -3 | 0 |

### L compared with Allocate by project

| Project | Hits + / - | Δ hits | Exports + / - | Δ recall pp | Δ share pp | Joint + / - | Δ Mono | Δ real closed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 13 / 1 | +12 | 210 / 671 | +1.46 | +4.92 | 0 / 0 | -2 | -2 |
| Lektor | 102 / 5 | +97 | 215 / 515 | +7.11 | +7.82 | 0 / 0 | 0 | 0 |
| Celery | 227 / 8 | +219 | 650 / 1,627 | +7.03 | +8.64 | 0 / 0 | -15 | 0 |
| PyJWT | 5 / 0 | +5 | 5 / 3 | +4.81 | +1.82 | 0 / 0 | 0 | -1 |
| DiskCache | 29 / 0 | +29 | 60 / 109 | +9.57 | +10.58 | 0 / 0 | -2 | 0 |
| Arrow | 21 / 2 | +19 | 36 / 55 | +11.18 | +6.64 | 1 / 0 | 0 | 0 |
| WTForms | 29 / 0 | +29 | 38 / 93 | +11.69 | +9.12 | 0 / 0 | +1 | 0 |
| Furl | 1 / 0 | +1 | 1 / 20 | +0.40 | +3.98 | 0 / 0 | 0 | 0 |
| Mezzanine | 22 / 0 | +22 | 107 / 200 | +6.49 | +2.72 | 0 / 1 | 0 | 0 |

### Project influence

Rate differences are in percentage points. The mean weights each project equally. W / T / L gives project wins, ties and losses on defined rates. Each omission recomputes the pooled difference on the other eight projects.

| Control · rate | Pooled | Mean | Median | W / T / L | Omit one min | Omit one max | Omissions > 0 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| -V · recall | +18.419 | +16.304 | +15.842 | 9 / 0 / 0 | +14.770 | +20.173 | 9 |
| -V · share | -0.164 | +0.973 | +0.804 | 6 / 0 / 3 | -0.774 | +1.311 | 1 |
| P0 · recall | +19.759 | +17.668 | +19.142 | 9 / 0 / 0 | +17.129 | +21.632 | 9 |
| P0 · share | +1.558 | +3.064 | +2.839 | 8 / 0 / 1 | +0.774 | +3.292 | 9 |
| Allocate · recall | +6.447 | +6.637 | +7.033 | 9 / 0 / 0 | +5.941 | +7.143 | 9 |
| Allocate · share | +7.177 | +6.249 | +6.642 | 9 / 0 / 0 | +6.133 | +7.745 | 9 |

The midpoint decomposition separates changes in rates within a project from changes in each project's weight. Recall uses the same labels, so its mix term is zero. Share uses each arm's export count as the denominator.

| Control · rate | Within pp | Mix pp | Swap tail | Holm adjusted |
| --- | ---: | ---: | ---: | ---: |
| -V · recall | +18.419 | 0.000 | 2/512 (0.0039) | 24/512 (0.0469) |
| -V · share | -0.306 | +0.142 | 508/512 (0.9922) | 512/512 (1.0000) |
| P0 · recall | +19.759 | 0.000 | 2/512 (0.0039) | 24/512 (0.0469) |
| P0 · share | +1.435 | +0.123 | 238/512 (0.4648) | 512/512 (1.0000) |
| Allocate · recall | +6.447 | 0.000 | 2/512 (0.0039) | 24/512 (0.0469) |
| Allocate · share | +7.125 | +0.052 | 2/512 (0.0039) | 24/512 (0.0469) |

The swap tail counts the masks whose absolute pooled difference is at least as large as observed, including ties. All 512 whole-project row swaps include both numerators and denominators. Holm adjustment spans 12 contrasts across both builds. These reused projects had no random assignment. Treat these as sensitivity checks.

## Library proof evidence

A record is a statement-level proof with a signed identity and live dependencies. Matched records also have same-line native and client Exact support. Production and observed columns count distinct pairs per project after those checks. The final four columns show overlapping subsets of observed pairs.

| Arm | Records | Matched | Production | Observed | Instance | Class | Requested | Driver |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| P0 | 2 | 2 | 2 | 1 | 0 | 1 | 0 | 0 |
| NoV | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| -V | 2 | 2 | 2 | 1 | 0 | 1 | 0 | 0 |
| Allocate | 2 | 2 | 2 | 1 | 0 | 1 | 0 | 0 |
| L | 2 | 2 | 2 | 1 | 0 | 1 | 0 | 0 |
| ProofScan | 2 | 2 | 2 | 1 | 0 | 1 | 0 | 0 |
| OpenScan | 2 | 2 | 2 | 1 | 0 | 1 | 0 | 0 |
| Scan | 2 | 2 | 2 | 1 | 0 | 1 | 0 | 0 |
| StaticScan | 2 | 2 | 2 | 1 | 0 | 1 | 0 | 0 |
| C0 | 1 | 1 | 1 | 1 | 0 | 1 | 0 | 0 |
| CL | 1 | 1 | 1 | 1 | 0 | 1 | 0 | 0 |

### Evidence on added Joint hits over -V

Requested means a contract query proposed the route. A deterministic policy can also issue a query. These columns provide attribution to proof records, without proving that only a model could discover a route. Other gains have no matching statement receipt on their observed Joint pair.

| Project | Joint gained | Lost | Receipted | Instance | Class | Requested | Driver | Other gains |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Lektor | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Celery | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| PyJWT | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| DiskCache | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Arrow | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| WTForms | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Furl | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Mezzanine | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Total | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

### Earlier allocations

The audit distinguishes entering a target initializer from finishing an earlier one. Recorded counts earlier statements in the proof's creation history. Located counts matching native sites. An Exact initializer edge confirms an invocation only. It cannot prove that the constructor returned normally.

| Arm | Events | Class targets | Earlier steps | Recorded | Located | With init | Unique init | Observed pairs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| P0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| -V | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Allocate | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| L | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ProofScan | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Scan | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| StaticScan | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| CL | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

### Sensitivity to stricter proof credit

Each row starts from the registered sets. Paired columns give L / -V. The line cut removes all matching witness lines before projecting to pairs. The pair cut removes entire affected pairs even when a separate line supports them. Both cuts can discard genuine independent support. Neither reruns propagation.

| Removed evidence | Events L / -V | Observed affected | After line cut | Δ Joint | After pair cut | Δ Joint |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Module-bound method | 0 / 0 | 0 / 0 | 2,776 / 2,776 | 0 | 2,776 / 2,776 | 0 |
| Driver class application | 0 / 0 | 0 / 0 | 2,776 / 2,776 | 0 | 2,776 / 2,776 | 0 |
| Self call | 0 / 0 | 0 / 0 | 2,776 / 2,776 | 0 | 2,776 / 2,776 | 0 |
| Any earlier allocation | 0 / 0 | 0 / 0 | 2,776 / 2,776 | 0 | 2,776 / 2,776 | 0 |
| Any driver | 0 / 0 | 0 / 0 | 2,776 / 2,776 | 0 | 2,776 / 2,776 | 0 |
| Any receipt | 2 / 2 | 1 / 1 | 2,775 / 2,775 | 0 | 2,775 / 2,775 | 0 |
| Any Exact witness event | 4 / 4 | 3 / 3 | 2,773 / 2,773 | 0 | 2,773 / 2,773 | 0 |

### Private-name screen

Counts cover the analyzed source build. The three event groups report flagged / total. The final columns are overlapping flags on statement receipts. A possible private binding, missing scope or ambiguous owner warrants inspection. A flag alone cannot identify a wrong edge.

| Arm | Files | Unparsed | Flagged functions | Receipts flagged / total | Other Exact | Weak | Formal | Missing | Ambiguous |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 539 | 0 | 77 | 0 / 0 | 0 / 0 | 0 / 0 | 0 | 0 | 0 |
| P0 | 539 | 0 | 77 | 2 / 2 | 0 / 2 | 359 / 5,312 | 0 | 1 | 0 |
| NoV | 539 | 0 | 77 | 0 / 0 | 0 / 0 | 0 / 0 | 0 | 0 | 0 |
| -V | 539 | 0 | 77 | 2 / 2 | 0 / 2 | 359 / 5,092 | 0 | 1 | 0 |
| Allocate | 539 | 0 | 77 | 2 / 2 | 0 / 2 | 574 / 12,086 | 0 | 1 | 0 |
| L | 539 | 0 | 77 | 2 / 2 | 0 / 2 | 533 / 9,479 | 0 | 1 | 0 |
| ProofScan | 539 | 0 | 77 | 2 / 2 | 0 / 2 | 533 / 9,479 | 0 | 1 | 0 |
| OpenScan | 539 | 0 | 77 | 2 / 2 | 0 / 2 | 2,058 / 44,339 | 0 | 1 | 0 |
| Scan | 539 | 0 | 77 | 2 / 2 | 0 / 2 | 2,058 / 44,339 | 0 | 1 | 0 |
| StaticScan | 539 | 0 | 77 | 2 / 2 | 0 / 2 | 2,058 / 44,413 | 0 | 1 | 0 |
| C0 | 539 | 0 | 77 | 1 / 1 | 0 / 2 | 286 / 3,197 | 0 | 0 | 0 |
| CL | 539 | 0 | 77 | 1 / 1 | 0 / 2 | 438 / 5,996 | 0 | 0 | 0 |

## Library search and work

### Enumeration comparisons

| Accounting basis | L | Control | Saved |
| --- | ---: | ---: | ---: |
| Property visits against ProofScan | 4,758 | 6,976 | 31.79% |
| Property plus alias against ProofScan | 4,783 | 7,013 | 31.80% |
| Open offers against standalone menu | 7,323 | 46,498 | 84.25% |
| Open offers against additive replay | 7,323 | 53,821 | 86.39% |
| Work against OpenScan | 13,128 | 59,626 | 77.98% |
| Work against coupled Scan | 13,128 | 54,521 | 75.92% |
| Extended work against coupled Scan | 13,608 | 55,800 | 75.61% |

ProofScan changes the property and alias search. OpenScan adds an exhaustive sweep. On Supervisor, it lost two unwitnessed client Exact exports. It preserved the native Exact and Joint sets in all nine projects. Its additive comparison increases the denominator by construction. The standalone comparison uses the two menu widths. The gate uses cumulative work against coupled Scan.

| Arms | Hits + / - | Retained | Hit ratio | Share pp | Joint hits + / - | All Joint + / - | Solver CPU saved |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| L vs ProofScan | 0 / 0 | 100.00% | 100.00% | 0.00 | 0 / 0 | 0 / 0 | -4.58% |
| L vs OpenScan | 0 / 80 | 98.73% | 98.73% | +24.60 | 0 / 0 | 0 / 0 | 14.47% |
| L vs Scan | 0 / 80 | 98.73% | 98.73% | +24.60 | 0 / 0 | 0 / 0 | -3.17% |
| L vs StaticScan | 1 / 80 | 98.73% | 98.75% | +24.63 | 1 / 1 | 1 / 3 | -3.66% |
| Allocate vs StaticScan | 0 / 512 | 91.87% | 91.87% | +17.45 | 0 / 0 | 0 / 0 | -1.74% |
| Scan vs StaticScan | 1 / 0 | 100.00% | 100.02% | +0.03 | 1 / 1 | 1 / 3 | -0.48% |

Retained divides common observed hits by control hits. Hit ratio divides all hits in the first arm by control hits. The latter can hide turnover. All Joint counts include unwitnessed pairs. Equal set size alone cannot show identical membership.

### Submitted and executed work

| Arm | Seeds in / kept | Property tried / refused | Alias | Init | Other legacy | Auxiliary | Work | Extended |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 0 / 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| P0 | 1,135 / 1,135 | 3,488 / 3,488 | 0 | 208 | 0 | 619 | 5,242 | 5,450 |
| NoV | 1,047 / 1,047 | 0 / 0 | 0 | 0 | 0 | 0 | 1,047 | 1,047 |
| -V | 1,047 / 1,047 | 3,488 / 3,488 | 0 | 209 | 0 | 619 | 5,154 | 5,363 |
| Allocate | 1,087 / 1,087 | 4,578 / 4,578 | 133 | 208 | 360 | 7,323 | 12,988 | 13,689 |
| L | 1,047 / 1,047 | 4,758 / 4,758 | 25 | 209 | 246 | 7,323 | 13,128 | 13,608 |
| ProofScan | 1,047 / 1,047 | 6,976 / 6,976 | 37 | 209 | 246 | 7,323 | 15,346 | 15,838 |
| OpenScan | 1,047 / 1,047 | 4,758 / 4,758 | 25 | 209 | 246 | 53,821 | 59,626 | 60,106 |
| Scan | 1,047 / 1,047 | 6,976 / 6,976 | 824 | 209 | 246 | 46,498 | 54,521 | 55,800 |
| StaticScan | 1,087 / 1,087 | 6,976 / 6,976 | 824 | 208 | 360 | 46,498 | 54,561 | 55,953 |
| C0 | 1,135 / 1,135 | 3,935 / 3,935 | 0 | 266 | 0 | 619 | 5,689 | 5,955 |
| CL | 1,047 / 1,047 | 5,425 / 5,425 | 7 | 269 | 246 | 7,323 | 13,795 | 14,317 |

Work counts submitted seeds, all property visits and one unit per charged auxiliary route or grouped member. Extended work also counts delivered other legacy requests, alias attempts and initializer checks. Kept seeds count boundary admissions. Acceptance does not imply an additional exported pair.

| Arm | Primary | Directed | Enumerated | Enum refused | Sites tried / admitted | Alias | Alias refused | Proof checks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| -V | 3,488 | 0 | 0 | 0 | 1,744 / 0 | 0 | 0 | 3,488 |
| Allocate | 3,488 | 1,090 | 0 | 0 | 1,744 / 0 | 133 | 133 | 4,711 |
| L | 3,488 | 1,270 | 0 | 0 | 1,744 / 0 | 25 | 25 | 4,783 |
| ProofScan | 3,488 | 0 | 3,488 | 3,488 | 1,744 / 0 | 37 | 37 | 7,013 |
| Scan | 3,488 | 0 | 3,488 | 3,488 | 1,744 / 0 | 824 | 824 | 7,800 |
| StaticScan | 3,488 | 0 | 3,488 | 3,488 | 1,744 / 0 | 824 | 824 | 7,800 |

Property counts include repeated checks. Distinct sites are deduplicated within a project and then summed. Proof checks add alias attempts to property visits.

| Arm | Seed quota | Legacy queries | Legacy members | Main offers | Sweep | Eligible | Visited | Outside | Deadline | Exhausted |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| P0 | 4,562 | 0 | 0 | 619 | 0 | 49,408 | 1,800 | 47,608 | 0 | 0 |
| -V | 3,249 | 0 | 0 | 619 | 0 | 49,408 | 1,800 | 47,608 | 0 | 0 |
| Allocate | 3,249 | 1,202 | 1,634 | 7,323 | 0 | 49,408 | 1,800 | 47,608 | 0 | 0 |
| L | 3,249 | 1,202 | 1,634 | 7,323 | 0 | 49,408 | 1,800 | 47,608 | 0 | 0 |
| ProofScan | 3,249 | 1,202 | 1,634 | 7,323 | 0 | 49,408 | 1,800 | 47,608 | 0 | 0 |
| OpenScan | 3,249 | 1,202 | 1,634 | 7,323 | 46,498 | 49,408 | 1,800 | 47,608 | 0 | 0 |
| Scan | 3,249 | 1,202 | 1,634 | 46,498 | 0 | 49,408 | 1,800 | 47,608 | 0 | 0 |
| StaticScan | 3,249 | 1,202 | 1,634 | 46,498 | 0 | 49,408 | 1,800 | 47,608 | 0 | 0 |

The first three columns after Arm are nominal reservations. L and Allocate share the family quotas. They can submit different sites and have different downstream costs. Outside counts eligible refinements beyond the roster. Deadline counts scheduled queries left unvisited. Solver exhaustion is reported separately.

### CPU seconds

| Arm | Solver | Through export | Process | Contracts | Property | Witness | Alias | Enumeration | Open sweep |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 169.77 | 206.42 | 390.57 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| P0 | 449.26 | 507.79 | 739.54 | 6.25 | 5.92 | 77.87 | 0.10 | 0.00 | 0.00 |
| NoV | 365.04 | 415.79 | 630.51 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| -V | 494.54 | 555.04 | 805.17 | 6.91 | 6.52 | 76.53 | 0.07 | 0.00 | 0.00 |
| Allocate | 530.35 | 594.70 | 825.08 | 13.49 | 7.58 | 109.73 | 0.23 | 0.00 | 0.00 |
| L | 540.35 | 594.95 | 838.12 | 11.25 | 5.67 | 139.78 | 0.15 | 0.00 | 0.00 |
| ProofScan | 516.67 | 570.05 | 766.25 | 15.92 | 10.92 | 125.17 | 0.15 | 5.14 | 0.00 |
| OpenScan | 631.76 | 693.62 | 922.33 | 13.96 | 5.95 | 238.89 | 0.17 | 0.00 | 116.12 |
| Scan | 523.77 | 594.82 | 837.99 | 19.74 | 12.92 | 125.54 | 0.65 | 4.38 | 0.00 |
| StaticScan | 521.26 | 589.69 | 827.52 | 15.07 | 7.95 | 139.87 | 0.53 | 3.25 | 0.00 |
| C0 | 464.65 | 535.80 | 723.33 | 5.45 | 5.12 | 84.69 | 0.09 | 0.00 | 0.00 |
| CL | 551.04 | 605.13 | 798.70 | 12.73 | 7.45 | 120.00 | 0.11 | 0.00 | 0.00 |

Times are sums over nine solves. Through export includes solver CPU. Process includes instrumentation, including lineage capture for B, P0, -V, Allocate and L. Alias includes both registry class-alias and module-alias timers. The diagnostic timers can overlap. Each arm has one run per project. No speed confidence interval is implied. The full work table also records binder and operator subchecks.

## Library production safety

| Arm | Sites | Covered | Raw flags | After identity | Ancestry resolved | Trace errors / closed | Patch resolved | Real errors / closed | Dead |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 23,412 | 8,300 | 0 | 0 | 0 | 0 / 2,928 | 0 | 0 / 2,928 | 0 |
| P0 | 23,412 | 9,376 | 4 | 4 | 4 | 0 / 3,056 | 0 | 0 / 3,056 | 0 |
| NoV | 23,412 | 9,188 | 4 | 4 | 4 | 0 / 2,953 | 0 | 0 / 2,953 | 0 |
| -V | 23,412 | 9,383 | 4 | 4 | 4 | 0 / 3,054 | 0 | 0 / 3,054 | 0 |
| Allocate | 23,412 | 9,390 | 4 | 4 | 4 | 0 / 3,057 | 0 | 0 / 3,057 | 0 |
| L | 23,412 | 9,383 | 4 | 4 | 4 | 0 / 3,054 | 0 | 0 / 3,054 | 0 |
| ProofScan | 23,412 | 9,383 | 4 | 4 | 4 | 0 / 3,054 | 0 | 0 / 3,054 | 0 |
| OpenScan | 23,412 | 9,383 | 4 | 4 | 4 | 0 / 3,054 | 0 | 0 / 3,054 | 0 |
| Scan | 23,412 | 9,383 | 4 | 4 | 4 | 0 / 3,054 | 0 | 0 / 3,054 | 0 |
| StaticScan | 23,412 | 9,390 | 4 | 4 | 4 | 0 / 3,057 | 0 | 0 / 3,057 | 0 |
| C0 | 23,412 | 8,959 | 364 | 369 | 9 | 360 / 4,217 | 0 | 360 / 4,217 | 0 |
| CL | 23,412 | 8,991 | 356 | 361 | 9 | 352 / 4,258 | 0 | 352 / 4,258 | 0 |

Trace includes documented test replacements after identity checks and external ancestry resolution using Full B. The real denominator excludes only patch-only sites. A site with mixed evidence remains. Patch resolved counts removed flags. It need not equal the number of excluded sites.

| Arm | Retained | False / checked | Omitted | Inclusive kept | Inclusive false / checked | Convention kept | Convention false / checked |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| P0 | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| NoV | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| -V | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| Allocate | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| L | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| ProofScan | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| OpenScan | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| Scan | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| StaticScan | 0 | 0 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |
| C0 | 285 | 227 / 5,179 | 1,232 | 0 | 0 / 5,179 | 1 | 1 / 5,179 |
| CL | 225 | 179 / 5,179 | 1,232 | 0 | 0 / 5,179 | 0 | 0 / 5,179 |

Retained counts certified negatives. The false-silence denominator consists of checked observations. The last four columns show the inclusive and convention diagnostics with their own denominators. Dead exits are counted separately.

### Singleton sites and redundant support

| Arm | Callsites | Closed | Journal Mono | Visible Mono | Direct Mono | Duplicates | Changed | Closed mixed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 29,815 | 6,949 | 6,248 | 6,248 | 6,248 | 0 | 0 | 3 |
| P0 | 29,815 | 6,948 | 6,100 | 6,119 | 6,140 | 20 | 41 | 143 |
| NoV | 29,815 | 6,945 | 6,117 | 6,136 | 6,136 | 20 | 20 | 123 |
| -V | 29,815 | 6,950 | 6,101 | 6,120 | 6,141 | 20 | 41 | 144 |
| Allocate | 29,815 | 6,949 | 6,066 | 6,083 | 6,141 | 20 | 76 | 180 |
| L | 29,815 | 6,950 | 6,048 | 6,065 | 6,141 | 20 | 94 | 199 |
| ProofScan | 29,815 | 6,950 | 6,048 | 6,065 | 6,141 | 20 | 94 | 199 |
| OpenScan | 29,815 | 6,950 | 5,690 | 5,705 | 6,140 | 20 | 451 | 559 |
| Scan | 29,815 | 6,950 | 5,690 | 5,705 | 6,140 | 20 | 451 | 559 |
| StaticScan | 29,815 | 6,949 | 5,690 | 5,705 | 6,140 | 20 | 451 | 558 |
| C0 | 29,815 | 10,234 | 9,490 | 9,490 | 9,512 | 0 | 22 | 22 |
| CL | 29,815 | 10,125 | 9,317 | 9,317 | 9,391 | 0 | 74 | 74 |

Mono uses the visible all-calls projection. The journal preserves unfiltered support and the direct-target projection removes nested dispatch. A site with redundant speculative support may still be closed when every weak value already has independent Exact support and no unresolved alternative remains.

## Full including tests

This diagnostic uses 23,349 observed pairs. Test drivers may supply the path to a production pair. These counts do not replace the production denominators.

| Arm | Hits | Exports | Recall | Share | Unwitnessed | Native Exact | Client Exact | Joint | Mono |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 8,708 | 25,064 | 37.29% | 34.74% | 16,356 | 8,157 | 8,661 | 8,157 | 12,394 |
| P0 | 13,400 | 31,620 | 57.39% | 42.38% | 18,220 | 8,835 | 9,570 | 8,835 | 12,053 |
| NoV | 12,301 | 29,577 | 52.68% | 41.59% | 17,276 | 8,640 | 9,275 | 8,639 | 12,081 |
| -V | 13,479 | 31,443 | 57.73% | 42.87% | 17,964 | 8,837 | 9,570 | 8,836 | 12,059 |
| Allocate | 14,166 | 36,235 | 60.67% | 39.09% | 22,069 | 8,835 | 9,570 | 8,835 | 12,025 |
| L | 14,571 | 34,303 | 62.41% | 42.48% | 19,732 | 8,838 | 9,571 | 8,837 | 12,006 |
| ProofScan | 14,571 | 34,303 | 62.41% | 42.48% | 19,732 | 8,838 | 9,571 | 8,837 | 12,006 |
| OpenScan | 14,659 | 58,357 | 62.78% | 25.12% | 43,698 | 8,838 | 9,571 | 8,837 | 11,645 |
| Scan | 14,659 | 58,354 | 62.78% | 25.12% | 43,695 | 8,838 | 9,571 | 8,837 | 11,645 |
| StaticScan | 14,658 | 58,400 | 62.78% | 25.10% | 43,742 | 8,836 | 9,571 | 8,836 | 11,647 |
| C0 | 12,565 | 30,577 | 53.81% | 41.09% | 18,012 | 9,872 | 10,836 | 9,872 | 19,023 |
| CL | 13,632 | 32,694 | 58.38% | 41.70% | 19,062 | 10,066 | 11,010 | 10,066 | 18,896 |

| Arm | Sites | Covered | Raw flags | After identity | Ancestry resolved | Trace errors / closed | Patch resolved | Real errors / closed | Dead |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 53,409 | 22,477 | 0 | 0 | 0 | 0 / 10,733 | 0 | 0 / 10,733 | 0 |
| P0 | 53,409 | 27,907 | 3 | 0 | 0 | 0 / 10,928 | 0 | 0 / 10,928 | 0 |
| NoV | 53,409 | 27,596 | 3 | 0 | 0 | 0 / 10,783 | 0 | 0 / 10,783 | 0 |
| -V | 53,409 | 27,886 | 3 | 0 | 0 | 0 / 10,926 | 0 | 0 / 10,926 | 0 |
| Allocate | 53,409 | 27,926 | 3 | 0 | 0 | 0 / 10,928 | 0 | 0 / 10,928 | 0 |
| L | 53,409 | 27,886 | 3 | 0 | 0 | 0 / 10,926 | 0 | 0 / 10,926 | 0 |
| ProofScan | 53,409 | 27,886 | 3 | 0 | 0 | 0 / 10,926 | 0 | 0 / 10,926 | 0 |
| OpenScan | 53,409 | 27,886 | 3 | 0 | 0 | 0 / 10,926 | 0 | 0 / 10,926 | 0 |
| Scan | 53,409 | 27,886 | 3 | 0 | 0 | 0 / 10,926 | 0 | 0 / 10,926 | 0 |
| StaticScan | 53,409 | 27,926 | 3 | 0 | 0 | 0 / 10,928 | 0 | 0 / 10,928 | 0 |
| C0 | 53,409 | 25,946 | 745 | 742 | 0 | 742 / 14,815 | 0 | 742 / 14,815 | 0 |
| CL | 53,409 | 25,909 | 716 | 713 | 0 | 713 / 14,819 | 0 | 713 / 14,819 | 0 |

| Arm | Retained | False / checked | Omitted | Inclusive kept | Inclusive false / checked | Convention kept | Convention false / checked |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 0 | 0 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |
| P0 | 0 | 0 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |
| NoV | 0 | 0 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |
| -V | 0 | 0 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |
| Allocate | 0 | 0 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |
| L | 0 | 0 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |
| ProofScan | 0 | 0 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |
| OpenScan | 0 | 0 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |
| Scan | 0 | 0 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |
| StaticScan | 0 | 0 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |
| C0 | 52 | 49 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |
| CL | 49 | 47 / 5,195 | 8,321 | 0 | 0 / 5,195 | 0 | 0 / 5,195 |

## Verification and limitations

The frozen scorer wrote 216 individual scores. Sixteen complete comparison panels passed and
two were withheld. On each withheld panel, 18 of 19 comparisons passed the same individual
checks. No panel or digest was supplied for either failed comparison. Direct differences of
the frozen edge sets give the two descriptive OpenScan rows. All primary numerical criteria use
the original individual scores. The failed panels cannot qualify for an isolation claim.

The unmodified strict checker stops at the missing panel commitments. Separate checks
reconciled the paired counts, source and offer hashes, allocation evidence, work, safety and
sensitivity arithmetic. These tables were rendered from those counts using the existing
appendix formatter. The introductory text, isolation warning and verification note describe
the failure explicitly. The [manifest](scale3_s6d23/manifest.json) records the failed status.
The [isolation table](scale3_s6d23_isolation.csv) shows every project and build.

Matrix seal `505b1770b2472f31f9f7e33455c23eaa6c184ddebcbf635dfb9415579824365f`

Engine digest `2dfe509e0c7933e8c1ccb1bc8a8eb06c5cd7549841645b175ce84b12112096e5`

Manifest digest `6d74ef3636cadac5d68866f4ba6283e6f63c901b7b1377bc7a578814f6c08a4c`
