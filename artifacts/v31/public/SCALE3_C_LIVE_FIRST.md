# Study C · First-turn evidence and the 6,144-token ceiling

The original live treatment used DeepSeek Flash with high reasoning effort at all **1,070** frozen property expressions. The model returned 969 normal completions. **101** reached the output limit (9.44%). Of these, 101 used the entire completion on reasoning and returned no text. We counted every cutoff as an abstention and retained the original receipts.

The resulting choices match a witnessed method at **257/292 (88.01%)** expressions, compared with **268/292 (91.78%)** for the earlier S3 suggestions. Of the cutoffs, 23 had a recorded target and 19 had at least one such method in the offered list. That gives an upper bound of **19** extra expression matches from fixing only the truncated calls. Each additional dispatch still requires native proof and comparison with the graph without that proof.

## Why a small JSON object can run out of tokens

Input tokens and output tokens have separate roles. The output allowance covers internal reasoning as well as the final answer. A limit on the size of the requested JSON does not reserve space for it. The provider's finish field and token counters allow this check without collecting hidden reasoning. The cutoffs consumed 620,544 output tokens and $0.780655 in peak charges including input. This was 32.94% of the first-turn task cost.

| Condition | Calls | Stop | Length | Other | Text | Valid | Nominated | Output p50 / p95 / max | Seconds p50 / p95 | Peak USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| all | 1070 | 969 | 101 | 0 | 969 | 959 | 666 | 794 / 6,144 / 6,144 | 4.82 / 30.81 | $2.370088 |
| singleton | 443 | 435 | 8 | 0 | 435 | 425 | 334 | 560 / 3,467 / 6,144 | 3.69 / 17.99 | $0.594461 |
| ambiguous | 627 | 534 | 93 | 0 | 534 | 534 | 332 | 1,093 / 6,144 / 6,144 | 6.38 / 32.06 | $1.775628 |
| 2-4 | 372 | 350 | 22 | 0 | 350 | 350 | 248 | 809 / 6,144 / 6,144 | 4.85 / 28.80 | $0.748014 |
| 5-9 | 95 | 80 | 15 | 0 | 80 | 80 | 50 | 1,219 / 6,144 / 6,144 | 6.59 / 32.98 | $0.294695 |
| 10+ | 160 | 104 | 56 | 0 | 104 | 104 | 34 | 3,048 / 6,144 / 6,144 | 15.38 / 33.32 | $0.732919 |
| cut | 101 | 0 | 101 | 0 | 0 | 0 | 0 | 6,144 / 6,144 / 6,144 | 30.63 / 35.19 | $0.780655 |

Rows overlap. Valid means a parsed, in-grammar response and includes explicit abstentions. Nominated means that a nonempty list survived validation. Latencies are elapsed seconds per attempt, using nearest-rank percentiles. All counts in the table exclude the synthetic smoke check. The 6,144-token ceiling was a study choice. The [separate limit experiment](SCALE3_OUTPUT_LIMIT_AMENDMENT.md) fixes the retry population and message content, tests 32,768 output tokens and a direct-response control, and keeps these results intact.

## What the proposals recover

| Policy | Submitted | Names | Observed submissions | Matched / observed | Matched / submitted with evidence | Supported names / assessed | Top 1 / in menu |
|---|---:|---:|---:|---:|---:|---:|---:|
| S3 | 956 | 1063 | 288 | 268/292 (91.78%) | 268/288 (93.06%) | 280/333 (84.08%) | — |
| Menu1 | 1070 | 1070 | 292 | 146/292 (50.00%) | 146/292 (50.00%) | 146/292 (50.00%) | 146/279 (52.33%) |
| Bind1 | 1055 | 1055 | 292 | 219/292 (75.00%) | 219/292 (75.00%) | 219/292 (75.00%) | 219/279 (78.49%) |
| Bind4 | 1055 | 2235 | 292 | 269/292 (92.12%) | 269/292 (92.12%) | 285/690 (41.30%) | 219/279 (78.49%) |
| First | 666 | 798 | 265 | 257/292 (88.01%) | 257/265 (96.98%) | 274/343 (79.88%) | 250/279 (89.61%) |

* **S3** contains the original, unordered proposal sets. The new lists cover 279 of 292 observed expressions and 303 of 324 distinct expression–target observations. 166 prior proposed names fall outside the revised menus. S3 used a different prompt and candidate representation. A difference between S3 and First combines those effects and the new reasoning treatment.
* **Menu1** takes the first method from the fixed hash order. **Bind1** first removes incompatible ordinary calls, prefers compatible over unknown bindings, then favors directly mentioned constructors by frequency and breaks ties by menu order. **Bind4** takes up to four of these. None read an observation. **First** uses only the validated answer, in the returned order.
* A site matches if any submitted name occurs in the passing-phase observations at that exact expression. An unobserved alternative can still be legal. The observed fraction of proposed names is descriptive. The 778 expressions without a recorded method have no correctness label. The 13 observed sites with no offered match remain in the 292-site denominator.
* Top 1 includes abstentions as misses on the in-menu subset. Prior S3 member hashes have no contractual order. The full and library views use the same expression witnesses. We count each question once.

### Agreement and recovery

| Policy · multiple choices | Starts at index 0 | Agrees with Bind1 | Wrong #1 subset | Attempted | First hit / all hard cases | Any hit / all hard cases |
|---|---:|---:|---:|---:|---:|---:|
| Menu1 | 627/627 (100.00%) | 425/623 (68.22%) | 60 | 60 | 0/60 (0.00%) | 0/60 (0.00%) |
| Bind1 | 425/623 (68.22%) | 623/623 (100.00%) | 60 | 60 | 0/60 (0.00%) | 0/60 (0.00%) |
| First | 107/332 (32.23%) | 216/332 (65.06%) | 60 | 47 | 41/60 (68.33%) | 45/60 (75.00%) |

Only menus with at least two candidates enter this table. Agreement counts nonempty first choices when Bind1 also returned a candidate. The hard subset requires a Bind1 first choice that has no observed support and a witnessed alternative among the first 20 presented names. The order is fixed for each host and method. These descriptive counts cannot separate position bias from shared static evidence.

| Scope | Before → after | Changed sets | New | Withdrawn | Hits | Retained | Gained | Lost | Net | New / lost targets |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| all | S3 → First | 380 | 6 | 296 | 268 → 257 | 251 | 6 | 17 | -11 | 15 / 21 |
| all | Bind1 → First | 553 | 1 | 390 | 219 → 257 | 212 | 45 | 7 | +38 | 62 / 7 |
| ambiguous | Menu1 → First | 558 | 0 | 295 | 71 → 183 | 66 | 117 | 5 | +112 | 134 / 5 |
| ambiguous | S3 → First | 324 | 4 | 242 | 193 → 183 | 177 | 6 | 16 | -10 | 15 / 20 |
| cut | S3 → First | 94 | 0 | 94 | 15 → 0 | 0 | 0 | 15 | -15 | 0 / 18 |

New and withdrawn count transitions between empty and nonempty sets. Gains and losses count matched expressions. A multi-target expression can retain a match while gaining or losing individual targets.

### Development projects

| Project | Menus | Calls | Length | Cost | Observed | In list | S3 | Bind1 | Bind4 | First | Top 1 | Any hit / submitted with evidence |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 403 | 403 | 24 | $0.669506 | 35 | 35 | 33 | 26 | 31 | 30 | 30 | 30/32 (93.75%) |
| Lektor | 129 | 129 | 8 | $0.232594 | 62 | 62 | 61 | 52 | 62 | 59 | 59 | 59/59 (100.00%) |
| Celery | 372 | 372 | 68 | $1.231509 | 108 | 95 | 90 | 61 | 89 | 81 | 76 | 81/87 (93.10%) |
| PyJWT | 4 | 4 | 0 | $0.001953 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | — |
| DiskCache | 78 | 78 | 0 | $0.093681 | 44 | 44 | 42 | 40 | 44 | 44 | 44 | 44/44 (100.00%) |
| Arrow | 30 | 30 | 1 | $0.078336 | 8 | 8 | 8 | 7 | 8 | 8 | 8 | 8/8 (100.00%) |
| WTForms | 9 | 9 | 0 | $0.012335 | 8 | 8 | 7 | 6 | 8 | 8 | 6 | 8/8 (100.00%) |
| Furl | 43 | 43 | 0 | $0.045969 | 27 | 27 | 27 | 27 | 27 | 27 | 27 | 27/27 (100.00%) |
| Mezzanine | 2 | 2 | 0 | $0.004204 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | — |
| Dev-6 | 166 | 166 | 1 | $0.236478 | 87 | 87 | 84 | 80 | 87 | 87 | 85 | 87/87 (100.00%) |
| Scale-3 | 904 | 904 | 100 | $2.133610 | 205 | 192 | 184 | 139 | 182 | 170 | 165 | 170/178 (95.51%) |
| Combined | 1070 | 1070 | 101 | $2.370088 | 292 | 279 | 268 | 219 | 269 | 257 | 250 | 257/265 (96.98%) |

## Cost and preservation

The [journal](scale3_c_live_cost.csv) includes one synthetic smoke check. Across 1,071 calls there were 1,420,229 input tokens, 592,384 cache hits and 1,765,242 completion tokens, including 1,743,953 reasoning tokens. The estimated cost was USD 2.370198204 with a conservative peak bound of USD 2.370198204. Combining that bound with USD 32.327605866 for previous calls and reserve leaves **USD 165.302195930** of the USD 200 cap at this checkpoint. These figures use the [published token prices](https://api-docs.deepseek.com/quick_start/pricing). Provider billing may differ.

[Original live design](SCALE3_LIVE_EXTENSION.md) · [Ordered lists](scale3_c_live_proposals.json) · [Matching counts](scale3_c_live_choices.csv) · [Pairwise changes](scale3_c_live_changes.csv) · [Latency and cost](scale3_c_live_usage.csv) · [Accounting proof](scale3_c_live_accounting.json) · [Second-turn plan](scale3_c_review_plan.json)

This report ends at proposal quality. The same-engine solves measure which verified directions survive, reach export and supply a new observed target. All 48 remaining projects stay outside this evaluation.
