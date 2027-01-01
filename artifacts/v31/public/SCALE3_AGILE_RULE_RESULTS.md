# Which scheduling decisions benefit from model advice?

**Pyxis 3.1 · Study D · L05 · Nine development projects**

**The prespecified nomination check passed.** At 665 choices, adding local votes to the shared rule yielded **124 versus 74** distinct additional observed pairs (50 gained, 0 lost). Expression matches changed from 70 to 121. The observed share of distinct eligible predictions changed from 11.13% to 18.65%. The net effect after leaving out one project ranged from +16 to +50.

The [registered comparison](SCALE3_AGILE_RULE_PLAN.md) concerns a schedule of candidate checks. It cannot establish additional exported calls or new Joint proofs. Each project contributed only to the other eight projects' weights. Earlier tuning on these same projects limits generalization. All 48 blind projects stay sealed.

## Primary and competing policies

| Policy | Picks | Sites | Repeated | Eligible pairs | Hits | Span | Offer | Share | Gained | Lost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| allocate | 665 | 504 | 9 | 656 | 91 | 86 | 27 | 13.87% | 38 | 5 |
| semantic | 665 | 545 | 11 | 654 | 183 | 178 | 79 | 27.98% | 6 | 65 |
| fixed | 665 | 507 | 0 | 665 | 91 | 86 | 27 | 13.68% | 38 | 5 |
| shuffled | 665 | 596 | 0 | 665 | 8 | 8 | 3 | 1.20% | 118 | 2 |
| consensus_static | 665 | 616 | 0 | 665 | 74 | 70 | 23 | 11.13% | 50 | 0 |
| consensus | 665 | 607 | 0 | 665 | 124 | 121 | 49 | 18.65% | 0 | 0 |
| remove_votes | 665 | 616 | 0 | 665 | 74 | 70 | 23 | 11.13% | 50 | 0 |

Consensus combines structural information with two ranks and a producer-support bit. Remove_votes preserves the same structural weights and removes those three inputs. Consensus_static is a separately designed source-only alternative. Fixed orders the static candidates by established priority, preferring distinct pairs. Allocate uses the same priority without duplicate deferral. Semantic uses the individual decisions in their original menus. Shuffled follows candidate hashes. All policies inherit the same per-project quota from the semantic policy.

The source-only Fixed comparator found 91 eligible matches. Consensus_static found 74, and the original Semantic selector found 183. 6 of the other 30 policies matched or exceeded the consensus total. The complete curves appear below. Choosing the best of these after inspection would require a new comparison.

Eligible pairs exclude C-L and the previously covered receiver and family union. Share divides hits by distinct eligible pairs. Traces are incomplete. Span requires support at independent expression coordinates. Offer uses the narrower registered evaluation coordinates. Repeated counts duplicate endpoint nominations before the exclusions. Gained and lost are consensus relative to each row.

## Per-project changes

| Group | Picks | Pairs mixed | Pairs masked | Hits mixed | Hits masked | Net | Span mixed | Span masked | Share mixed | Share masked |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| All9 | 665 | 665 | 665 | 124 | 74 | +50 | 121 | 70 | 18.65% | 11.13% |
| Dev6 | 37 | 37 | 37 | 7 | 1 | +6 | 7 | 1 | 18.92% | 2.70% |
| Scale3 | 628 | 628 | 628 | 117 | 73 | +44 | 114 | 69 | 18.63% | 11.62% |
| Supervisor | 92 | 92 | 92 | 2 | 0 | +2 | 2 | 0 | 2.17% | 0.00% |
| Lektor | 176 | 176 | 176 | 43 | 35 | +8 | 43 | 35 | 24.43% | 19.89% |
| Celery | 360 | 360 | 360 | 72 | 38 | +34 | 69 | 34 | 20.00% | 10.56% |
| PyJWT | 0 | 0 | 0 | 0 | 0 | +0 | 0 | 0 | — | — |
| DiskCache | 11 | 11 | 11 | 2 | 0 | +2 | 2 | 0 | 18.18% | 0.00% |
| Arrow | 4 | 4 | 4 | 0 | 0 | +0 | 0 | 0 | 0.00% | 0.00% |
| WTForms | 4 | 4 | 4 | 1 | 1 | +0 | 1 | 1 | 25.00% | 25.00% |
| Furl | 0 | 0 | 0 | 0 | 0 | +0 | 0 | 0 | — | — |
| Mezzanine | 18 | 18 | 18 | 4 | 0 | +4 | 4 | 0 | 22.22% | 0.00% |

Nine projects are the units of sensitivity. The entries below give all nine net changes when each named project is excluded from the scoring total. This is separate from excluding the project's own design ballots when computing its weights.

| Excluded | Hits | Span | Offer |
| --- | --- | --- | --- |
| Supervisor | +48 | +49 | +24 |
| Lektor | +42 | +43 | +22 |
| Celery | +16 | +16 | +12 |
| PyJWT | +50 | +51 | +26 |
| DiskCache | +48 | +49 | +24 |
| Arrow | +50 | +51 | +26 |
| WTForms | +50 | +51 | +26 |
| Furl | +50 | +51 | +26 |
| Mezzanine | +46 | +47 | +22 |

## Sign and budget sensitivity

| Comparison | Metric | Net | Wins | Ties | Losses | Min excluded | Max excluded | Two-sided flips |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| allocate | hits | +33 | 4 | 3 | 2 | +11 | +34 | 10/64 |
| allocate | aligned | +35 | 4 | 4 | 1 | +12 | +36 | 4/32 |
| semantic | hits | -59 | 0 | 3 | 6 | -59 | -22 | 2/64 |
| semantic | aligned | -57 | 0 | 4 | 5 | -57 | -19 | 2/32 |
| fixed | hits | +33 | 4 | 3 | 2 | +11 | +34 | 10/64 |
| fixed | aligned | +35 | 4 | 4 | 1 | +12 | +36 | 4/32 |
| shuffled | hits | +116 | 6 | 3 | 0 | +47 | +116 | 2/64 |
| shuffled | aligned | +113 | 6 | 3 | 0 | +47 | +113 | 2/64 |
| consensus_static | hits | +50 | 5 | 4 | 0 | +16 | +50 | 2/32 |
| consensus_static | aligned | +51 | 5 | 4 | 0 | +16 | +51 | 2/32 |
| remove_votes | hits | +50 | 5 | 4 | 0 | +16 | +50 | 2/32 |
| remove_votes | aligned | +51 | 5 | 4 | 0 | +16 | +51 | 2/32 |

Each tail counts sign assignments with at least the observed absolute aggregate difference. Tied projects do not increase the denominator. Shared training inputs and prior comparisons limit interpretation. No per-edge tests were used.

| Budget | Picks | Mixed | Masked | Net | Span net | Mixed share | Masked share | Check |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 25% | 167 | 56 | 31 | +25 | +24 | 33.53% | 18.56% | pass |
| 50% | 333 | 90 | 51 | +39 | +41 | 27.03% | 15.32% | pass |
| 75% | 500 | 115 | 70 | +45 | +47 | 23.00% | 14.00% | pass |
| 100% | 665 | 124 | 74 | +50 | +51 | 18.65% | 11.13% | pass |

## All policies, without selecting a winner

| Policy | 25% | 50% | 75% | 100% | Span | Pairs | Share | Gained | Lost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| allocate | 49 | 73 | 81 | 91 | 86 | 656 | 13.87% | 38 | 5 |
| semantic | 46 | 99 | 142 | 183 | 178 | 654 | 27.98% | 6 | 65 |
| fixed | 49 | 73 | 82 | 91 | 86 | 665 | 13.68% | 38 | 5 |
| shuffled | 2 | 4 | 7 | 8 | 8 | 665 | 1.20% | 118 | 2 |
| consensus_static | 31 | 51 | 70 | 74 | 70 | 665 | 11.13% | 50 | 0 |
| consensus | 56 | 90 | 115 | 124 | 121 | 665 | 18.65% | 0 | 0 |
| remove_votes | 31 | 51 | 70 | 74 | 70 | 665 | 11.13% | 50 | 0 |
| A_structural | 10 | 17 | 28 | 31 | 30 | 665 | 4.66% | 93 | 0 |
| A_mixed | 20 | 37 | 58 | 66 | 66 | 665 | 9.92% | 58 | 0 |
| B_structural | 31 | 52 | 70 | 80 | 76 | 665 | 12.03% | 45 | 1 |
| B_mixed | 56 | 88 | 105 | 120 | 117 | 665 | 18.05% | 9 | 5 |
| D_structural | 29 | 45 | 60 | 72 | 69 | 665 | 10.83% | 53 | 1 |
| D_mixed | 53 | 86 | 109 | 132 | 129 | 665 | 19.85% | 12 | 20 |
| G_structural | 23 | 50 | 65 | 66 | 62 | 665 | 9.92% | 58 | 0 |
| G_mixed | 59 | 85 | 109 | 116 | 113 | 665 | 17.44% | 8 | 0 |
| I_structural | 26 | 53 | 60 | 70 | 66 | 665 | 10.53% | 54 | 0 |
| I_mixed | 59 | 93 | 113 | 125 | 122 | 665 | 18.80% | 4 | 5 |
| L_structural | 23 | 48 | 62 | 70 | 66 | 665 | 10.53% | 54 | 0 |
| L_mixed | 35 | 64 | 73 | 83 | 81 | 665 | 12.48% | 41 | 0 |
| M_structural | 21 | 43 | 57 | 68 | 63 | 665 | 10.23% | 57 | 1 |
| M_mixed | 56 | 96 | 118 | 140 | 136 | 665 | 21.05% | 1 | 17 |
| O_structural | 22 | 36 | 60 | 68 | 65 | 665 | 10.23% | 58 | 2 |
| O_mixed | 49 | 87 | 99 | 106 | 104 | 665 | 15.94% | 21 | 3 |
| P_structural | 15 | 23 | 30 | 33 | 32 | 665 | 4.96% | 91 | 0 |
| P_mixed | 34 | 47 | 68 | 82 | 81 | 665 | 12.33% | 42 | 0 |
| R_structural | 26 | 53 | 57 | 63 | 59 | 665 | 9.47% | 61 | 0 |
| R_mixed | 55 | 90 | 116 | 128 | 125 | 665 | 19.25% | 2 | 6 |
| S_structural | 20 | 44 | 60 | 64 | 60 | 665 | 9.62% | 60 | 0 |
| S_mixed | 56 | 89 | 111 | 119 | 116 | 665 | 17.89% | 6 | 1 |
| W_structural | 31 | 53 | 70 | 74 | 70 | 665 | 11.13% | 50 | 0 |
| W_mixed | 60 | 92 | 119 | 132 | 128 | 665 | 19.85% | 0 | 8 |

Budgets are rounded up per project. Curves count witnessed pairs, one credit per project, caller and target. The remaining columns use the full quota. Letter prefixes refer to the twelve [roadmap tracks](SCALE3_AGILE_RESEARCH_ROADMAP.md).

## Alternative exclusions

Before removing any earlier coverage, the same policies yield the following counts.

| Policy | Picks | Sites | Repeated | Eligible pairs | Hits | Span | Offer | Share | Gained | Lost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| allocate | 665 | 504 | 9 | 656 | 91 | 86 | 27 | 13.87% | 38 | 5 |
| semantic | 665 | 545 | 11 | 654 | 183 | 178 | 79 | 27.98% | 6 | 65 |
| fixed | 665 | 507 | 0 | 665 | 91 | 86 | 27 | 13.68% | 38 | 5 |
| shuffled | 665 | 596 | 0 | 665 | 8 | 8 | 3 | 1.20% | 118 | 2 |
| consensus_static | 665 | 616 | 0 | 665 | 74 | 70 | 23 | 11.13% | 50 | 0 |
| consensus | 665 | 607 | 0 | 665 | 124 | 121 | 49 | 18.65% | 0 | 0 |
| remove_votes | 665 | 616 | 0 | 665 | 74 | 70 | 23 | 11.13% | 50 | 0 |

Removing C-L alone gives the following counts.

| Policy | Picks | Sites | Repeated | Eligible pairs | Hits | Span | Offer | Share | Gained | Lost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| allocate | 665 | 504 | 9 | 656 | 91 | 86 | 27 | 13.87% | 38 | 5 |
| semantic | 665 | 545 | 11 | 654 | 183 | 178 | 79 | 27.98% | 6 | 65 |
| fixed | 665 | 507 | 0 | 665 | 91 | 86 | 27 | 13.68% | 38 | 5 |
| shuffled | 665 | 596 | 0 | 665 | 8 | 8 | 3 | 1.20% | 118 | 2 |
| consensus_static | 665 | 616 | 0 | 665 | 74 | 70 | 23 | 11.13% | 50 | 0 |
| consensus | 665 | 607 | 0 | 665 | 124 | 121 | 49 | 18.65% | 0 | 0 |
| remove_votes | 665 | 616 | 0 | 665 | 74 | 70 | 23 | 11.13% | 50 | 0 |

## Work and inference cost

| Jobs | Attempts | Valid | Length stops | Input tokens | Output tokens | Reasoning within output | Estimate USD | Upper USD |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Individual | 3770 | 3770 | 0 | 4,851,068 | 3,811,271 | 3,777,981 | 2.835143952 | 5.670287904 |
| Designs | 108 | 108 | 0 | 77,307 | 1,090,327 | 1,082,409 | 0.658397562 | 1.316795124 |

One structural request returns two bounded vectors. A missing or malformed answer contributes neither. There was no repair. All controls reuse the same nine nomination totals. Designing the structural rules incurred model cost, even when they receive no local advice. The fixed source rule uses no design ballots.

| Preparation | Process CPU s |
| --- | --- |
| designs | 0.360 |
| policies | 2.289 |
| profiles | 1.959 |
| receipts | 28.529 |

Across 4,843 Study D requests through this checkpoint the recorded estimate was USD 4.463525616 with an upper charge of USD 8.927051232. With the previous reserve and prior studies, the cumulative ceiling used was **USD 46.282442322 of 200**, leaving USD 153.717557678. Each request is counted once. These are conservative accounting bounds.

## Reproduction

[Precommitment](SCALE3_AGILE_RULE_PLAN.md) · [Individual nomination results](SCALE3_AGILE_EXTENSION_RESULTS.md) · [Frozen schedules and integer vectors](scale3_agile_designs_fixed.json) · [All 4,464 measurements](scale3_agile_designs_totals.csv) · [Sensitivity](scale3_agile_designs_sensitivity.csv) · [Design costs](scale3_agile_designs_cost.csv)

The public route commitment can be reproduced from the published features, local vote codes and integer design vectors. Run both checks at the repository root.

```sh
python -m scripts.s3.agile_rule_results --check
python -m scripts.s3.report_agile_rules --check
```
