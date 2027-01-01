# Study C · Does more reasoning space help?

DeepSeek Flash stopped normally on **100/101 (99.01%)** of the identical-prompt 32,768-token reruns after the original 6,144-token cutoff. The direct JSON control stopped normally on **101/101 (100.00%)**. Among the 23 cutoffs with recorded targets, the long condition matched **18/23 (78.26%)** and the compact condition matched **15/23 (65.22%)**. Neither diagnostic replaced any prediction in the solver.

The distinct feedback experiment changed witnessed coverage from **257/292 (88.01%)** to **275/292 (94.18%)**. It revised 115 of 627 ordered lists. **0/627 (0.00%)** feedback completions reached the higher limit. These are nomination outcomes. Only the registered solver comparisons can establish marginal verified call support.

## 1 · Isolate truncation on the original questions

| Condition | Calls | Stop | Length | Other | Text | Valid | Nominated | Output p50 / p95 / max | Seconds p50 / p95 | Peak USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| First | 101 | 0 | 101 | 0 | 0 | 0 | 0 | 6,144 / 6,144 / 6,144 | 30.63 / 35.19 | $0.780655 |
| long | 101 | 100 | 1 | 0 | 100 | 99 | 53 | 8,342 / 16,039 / 32,768 | 44.15 / 88.71 | $1.061451 |
| compact | 101 | 101 | 0 | 0 | 101 | 99 | 94 | 40 / 62 / 71 | 0.88 / 1.84 | $0.042070 |

Each row covers the same 101 questions. Inputs, available method names, decoding and zero temperature were fixed. First and long both enabled high-effort reasoning. Compact disabled reasoning with a 512-token output allowance. Of the original cutoffs, 101 returned no answer after spending the entire limit on reasoning. The long run delivered 66 normal completions longer than the previous cap, out of 100 normal completions. Its remaining length failures number 1. Cold or cached inputs are billed at their respective rates.

| Policy | Submitted | Names | Observed submissions | Matched / observed | Matched / submitted with evidence | Supported names / assessed | Top 1 / in menu |
|---|---:|---:|---:|---:|---:|---:|---:|
| S3 | 94 | 139 | 21 | 15/23 (65.22%) | 15/21 (71.43%) | 18/32 (56.25%) | — |
| Menu1 | 101 | 101 | 23 | 6/23 (26.09%) | 6/23 (26.09%) | 6/23 (26.09%) | 6/19 (31.58%) |
| Bind1 | 101 | 101 | 23 | 7/23 (30.43%) | 7/23 (30.43%) | 7/23 (30.43%) | 7/19 (36.84%) |
| Bind4 | 101 | 351 | 23 | 16/23 (69.57%) | 16/23 (69.57%) | 19/69 (27.54%) | 7/19 (36.84%) |
| First | 0 | 0 | 0 | 0/23 (0.00%) | — | — | 0/19 (0.00%) |
| long | 53 | 132 | 21 | 18/23 (78.26%) | 18/21 (85.71%) | 24/41 (58.54%) | 18/19 (94.74%) |
| compact | 94 | 226 | 21 | 15/23 (65.22%) | 15/21 (71.43%) | 17/47 (36.17%) | 12/19 (63.16%) |

| Scope | Before → after | Changed sets | New | Withdrawn | Hits | Retained | Gained | Lost | Net | New / lost targets |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cut | First → long | 53 | 53 | 0 | 0 → 18 | 0 | 18 | 0 | +18 | 24 / 0 |
| cut | First → compact | 94 | 94 | 0 | 0 → 15 | 0 | 15 | 0 | +15 | 17 / 0 |
| cut | compact → long | 85 | 2 | 43 | 15 → 18 | 15 | 3 | 0 | +3 | 7 / 0 |

The cohort is deliberately selected on prior failure. A fresh sample may stop earlier even under the old limit. Completions that actually exceeded 6,144 tokens show that the extra room was used. The paired counts describe the hard subset only. At most 19 original failures could produce a witnessed match using the offered names. Empty and malformed answers count as abstentions. A returned list with no observable expression is unassessed.

### How much headroom did the reruns use?

| Output at most | Completed | Valid decisions | Observed first choices |
|---|---:|---:|---:|
| 6,144 | 34 | 33 | 12 |
| 8,192 | 49 | 48 | 13 |
| 16,384 | 96 | 95 | 18 |
| 24,576 | 99 | 98 | 18 |
| 32,768 | 100 | 99 | 18 |

These are cumulative counts of the observed long replies that fit each size. They do not predict the response to a new, lower limit. The compact control was cheaper and faster. Long used 25.2 times the peak cost and 50.2 times the median latency. A 32,768 ceiling provides room for the measured tail while charging only for billed tokens. For this experiment a length stop remains an abstention, without automatic retries.

### Which first choices changed?

| Population | Policy | Projects | Before | After | Both | Gains | Losses | Neither | Omit one project |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Cutoffs | compact → long | 3 | 12/19 (63.16%) | 18/19 (94.74%) | 12 | 6 | 0 | 1 | +25.0 to +60.0 pp |
| Cutoffs · hard | compact → long | 3 | 6/12 (50.00%) | 11/12 (91.67%) | 6 | 5 | 0 | 1 | +36.4 to +100.0 pp |
| Cutoffs | Bind1 → long | 3 | 7/19 (36.84%) | 18/19 (94.74%) | 7 | 11 | 0 | 1 | +40.0 to +62.5 pp |
| Cutoffs · hard | Bind1 → long | 3 | 0/12 (0.00%) | 11/12 (91.67%) | 0 | 11 | 0 | 1 | +90.9 to +100.0 pp |
| All menus | Bind1 → Dialogue | 7 | 219/279 (78.49%) | 266/279 (95.34%) | 216 | 50 | 3 | 10 | +10.3 to +19.1 pp |
| All menus · hard | Bind1 → Dialogue | 6 | 0/60 (0.00%) | 50/60 (83.33%) | 0 | 50 | 0 | 10 | +76.9 to +86.3 pp |
| All menus | First → Dialogue | 7 | 250/279 (89.61%) | 266/279 (95.34%) | 246 | 20 | 4 | 9 | +1.6 to +7.7 pp |
| All menus · hard | First → Dialogue | 6 | 41/60 (68.33%) | 50/60 (83.33%) | 37 | 13 | 4 | 6 | +0.0 to +19.6 pp |

The denominator includes every site with a recorded target in its menu, including abstentions. Hard cases have an unobserved Bind1 first choice and an observed alternative in the first 20. The last column shows how the change in percentage points varies when excluding each contributing project in turn. This is a sensitivity check. Sites may share callers, classes and test fixtures. The small selected cohort cannot establish generalization or a causal effect of thinking. Dialogue also changes the prompt, grammar, filtering and budget.

## 2 · One additional dialogue turn

The [feedback design](SCALE3_DIALOGUE.md) provided a normalized first answer and an index-based grammar. The static checker tested 4,590 method signatures. 3,510 matched ordinary binding, 914 contradicted it and 166 remained uncertain because of decorators or argument unpacking. It removed 0 proposed branches that contradicted ordinary binding. A bindable signature alone supplies no evidence of data flow.

| Condition | Calls | Stop | Length | Other | Text | Valid | Nominated | Output p50 / p95 / max | Seconds p50 / p95 | Peak USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| First, all | 1070 | 969 | 101 | 0 | 969 | 959 | 666 | 794 / 6,144 / 6,144 | 4.82 / 30.81 | $2.370088 |
| First, multiple | 627 | 534 | 93 | 0 | 534 | 534 | 332 | 1,093 / 6,144 / 6,144 | 6.38 / 32.06 | $1.775628 |
| Feedback, multiple | 627 | 627 | 0 | 0 | 627 | 627 | 417 | 585 / 7,517 / 18,527 | 4.17 / 40.57 | $1.554066 |
| Feedback, 2–4 | 372 | 372 | 0 | 0 | 372 | 372 | 288 | 435 / 3,996 / 13,882 | 3.20 / 22.42 | $0.575374 |
| Feedback, 5–9 | 95 | 95 | 0 | 0 | 95 | 95 | 64 | 619 / 7,300 / 11,487 | 4.50 / 41.01 | $0.259228 |
| Feedback, 10+ | 160 | 160 | 0 | 0 | 160 | 160 | 65 | 1,655 / 10,300 / 18,527 | 9.87 / 54.63 | $0.719465 |

There were **627** new feedback calls. The 443 one-choice sites retained their original decisions and cost nothing on this turn. The first answers could be empty. In that case the second question received an empty normalized hypothesis. The revised policy changes feedback, context, decoding grammar, budget and local filtering together. These effects cannot be separated by this comparison.

| Policy | Submitted | Names | Observed submissions | Matched / observed | Matched / submitted with evidence | Supported names / assessed | Top 1 / in menu |
|---|---:|---:|---:|---:|---:|---:|---:|
| S3 | 956 | 1063 | 288 | 268/292 (91.78%) | 268/288 (93.06%) | 280/333 (84.08%) | — |
| Menu1 | 1070 | 1070 | 292 | 146/292 (50.00%) | 146/292 (50.00%) | 146/292 (50.00%) | 146/279 (52.33%) |
| Bind1 | 1055 | 1055 | 292 | 219/292 (75.00%) | 219/292 (75.00%) | 219/292 (75.00%) | 219/279 (78.49%) |
| Bind4 | 1055 | 2235 | 292 | 269/292 (92.12%) | 269/292 (92.12%) | 285/690 (41.30%) | 219/279 (78.49%) |
| First | 666 | 798 | 265 | 257/292 (88.01%) | 257/265 (96.98%) | 274/343 (79.88%) | 250/279 (89.61%) |
| Dialogue | 751 | 995 | 283 | 275/292 (94.18%) | 275/283 (97.17%) | 297/388 (76.55%) | 266/279 (95.34%) |

| Policy · multiple choices | Starts at index 0 | Agrees with Bind1 | Wrong #1 subset | Attempted | First hit / all hard cases | Any hit / all hard cases |
|---|---:|---:|---:|---:|---:|---:|
| Menu1 | 627/627 (100.00%) | 425/623 (68.22%) | 60 | 60 | 0/60 (0.00%) | 0/60 (0.00%) |
| Bind1 | 425/623 (68.22%) | 623/623 (100.00%) | 60 | 60 | 0/60 (0.00%) | 0/60 (0.00%) |
| First | 107/332 (32.23%) | 216/332 (65.06%) | 60 | 47 | 41/60 (68.33%) | 45/60 (75.00%) |
| Dialogue | 133/417 (31.89%) | 259/417 (62.11%) | 60 | 59 | 50/60 (83.33%) | 57/60 (95.00%) |

See the [first-turn report](SCALE3_C_LIVE_FIRST.md) for the controls, ranking and denominators. Agreement uses nonempty ordered choices among multiple-candidate sites. The hard subset requires an observed alternative among the first 20 menu entries and a Bind1 first choice absent from the observations. A miss here does not establish semantic impossibility. There is no deployment claim based on the passing-phase trace.

### Paired changes

| Scope | Before → after | Changed sets | New | Withdrawn | Hits | Retained | Gained | Lost | Net | New / lost targets |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| all | First → Dialogue | 102 | 88 | 3 | 257 → 275 | 256 | 19 | 1 | +18 | 24 / 1 |
| ambiguous | S3 → Dialogue | 321 | 18 | 171 | 193 → 201 | 191 | 10 | 2 | +8 | 21 / 3 |
| ambiguous | Bind1 → Dialogue | 432 | 0 | 206 | 144 → 201 | 144 | 57 | 0 | +57 | 79 / 0 |
| ambiguous | Bind4 → Dialogue | 481 | 0 | 206 | 194 → 201 | 191 | 10 | 3 | +7 | 17 / 4 |
| cut | First → Dialogue | 54 | 54 | 0 | 0 → 18 | 0 | 18 | 0 | +18 | 23 / 0 |
| uncut | First → Dialogue | 48 | 34 | 3 | 257 → 257 | 256 | 1 | 1 | +0 | 1 / 1 |

Set changes ignore ordering. The 115 revised ordered lists include order-only changes. The feedback treatment made 88 empty lists nonempty and withdrew 3 lists.

### Project breakdown

| Project | Menus | Calls | Length | Cost | Observed | In list | First | Bind1 | Bind4 | Dialogue | Top 1 | Any hit / submitted with evidence |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 403 | 112 | 0 | $0.281323 | 35 | 35 | 30 | 26 | 31 | 33 | 32 | 33/35 (94.29%) |
| Lektor | 129 | 88 | 0 | $0.195831 | 62 | 62 | 59 | 52 | 62 | 62 | 62 | 62/62 (100.00%) |
| Celery | 372 | 296 | 0 | $0.940573 | 108 | 95 | 81 | 61 | 89 | 93 | 89 | 93/99 (93.94%) |
| PyJWT | 4 | 1 | 0 | $0.000735 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | — |
| DiskCache | 78 | 76 | 0 | $0.070306 | 44 | 44 | 44 | 40 | 44 | 44 | 42 | 44/44 (100.00%) |
| Arrow | 30 | 4 | 0 | $0.005392 | 8 | 8 | 8 | 7 | 8 | 8 | 8 | 8/8 (100.00%) |
| WTForms | 9 | 6 | 0 | $0.010206 | 8 | 8 | 8 | 6 | 8 | 8 | 6 | 8/8 (100.00%) |
| Furl | 43 | 42 | 0 | $0.045940 | 27 | 27 | 27 | 27 | 27 | 27 | 27 | 27/27 (100.00%) |
| Mezzanine | 2 | 2 | 0 | $0.003761 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | — |
| Dev-6 | 166 | 131 | 0 | $0.136339 | 87 | 87 | 87 | 80 | 87 | 87 | 83 | 87/87 (100.00%) |
| Scale-3 | 904 | 496 | 0 | $1.417727 | 205 | 192 | 170 | 139 | 182 | 188 | 183 | 188/196 (95.92%) |
| Combined | 1070 | 627 | 0 | $1.554066 | 292 | 279 | 257 | 219 | 269 | 275 | 266 | 275/283 (97.17%) |

The policy columns include all questions. The calls and charges cover only the second turn. The full and library builds use the same list. Each attempt is charged once.

### What changed in the comparison?

* **Length.** The original cutoff group accounts for +18 net matched expressions. On all other questions the second turn gained 1 and lost 1. A total of 41 feedback replies exceeded the original 6,144-token limit. There is no measured net gain in matched coverage from revising already complete answers.
* **Selection.** Against Bind4, Dialogue gained 10 and lost 4 expressions. The net differences were +0 on Dev-6 and +6 on Scale-3. Across both panels the model nominated 995 names versus 2,235 for Bind4, a reduction of 55.48%. Native candidate checks, proof work and total solver CPU remain separate measurements.
* **Remaining headroom.** Of the expressions without a match, 13 lacked any witnessed target in the menu and 4 had at least one. An observed method name is only a proposal. A valid proof still needs a receiver and a compatible, grounded call path.

## 3 · Inclusive budget and evidence

The cost of the larger-limit diagnostic was $1.061451, direct JSON was $0.042070 and feedback was $1.554066 at peak rates. The cumulative Study C supplement comprises 1,900 attempts including the synthetic smoke check, 3,209,086 input tokens and 3,666,777 completion tokens. Of the latter, 3,630,739 were reasoning tokens. The time-band estimate is USD 5.027785224 and the peak bound is USD 5.027785224. Including USD 32.327605866 for past use and the unresolved historical reserve gives **USD 37.355391090** against the single USD 200 ceiling. Available under that accounting is **USD 162.644608910**. This is an internal upper bound.

[Limit amendment](SCALE3_OUTPUT_LIMIT_AMENDMENT.md) · [Signed plan](scale3_c_review_plan.json) · [Request costs](scale3_c_review_cost.csv) · [Answer commitments](scale3_c_review_proposals.json) · [Account](scale3_c_review_accounting.json) · [Choices and denominators](scale3_c_dialogue_choices.csv) · [Paired changes](scale3_c_dialogue_changes.csv) · [Transport strata](scale3_c_dialogue_usage.csv)

All evaluation evidence comes from the previously authorized nine projects. No suggestion can override a native safety or promotion condition. The 48 blind projects remain sealed.
