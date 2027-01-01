# Receiver selection under an order reversal

**Decision. Keep studying selective search. This pilot provides no evidence of an advantage in choosing the owner at a fixed set of sites.** DeepSeek nominated a receiver on 22 of 48 questions. Those 22 choices named nine observed caller–callee pairs missing from Study C. The static ranker's first choice at exactly those sites named the same nine. Asking the static ranker at all 48 sites found one more and proposed twice as many previously absent pairs.

The [protocol](SCALE3_AGILE_ORIGINS.md) and [commitments](scale3_agile_origin.json) are frozen in [the registration](https://github.com/lkgv/PythonStAn/commit/ab9ae909600246b8c1c6b694213bcd4b805de9f7). These are questions about implicit calls on a development sample. The **48 sampled questions** come from Celery and Lektor. The **48 blind projects** remain uninspected. There was no change to the engine, microbenchmark or campaign thresholds for this comparison.

## Paired responses

All 96 requests to `deepseek-flash` produced complete, schema-valid JSON. Twelve groups came from Lektor and 36 from Celery. Identical assignments and method excerpts accompanied the two candidate orders. Identifiers changed with the order. The second presentation received no feedback or first response.

| Quantity | Result |
|---|---:|
| Primary decisions with a nomination | 22/48 (45.83%) |
| Reversed decisions with a nomination | 23/48 (47.92%) |
| Same decision including abstention | 47/48 (97.92%) |
| Same receiver when both chose | 22/22 |
| Both abstained | 25/48 |
| Decision changed between abstention and nomination | 1/48 |
| Same assignment pointer when primary supplied one | 15/15 |
| Chose first **displayed** candidate | Primary 4/22, reversed 8/23 |
| Agreed with first **static-ranked** candidate | Primary 21/22 (95.45%) |

This perturbation found no owner switches among the 22 joint nominations. Near-agreement with the hidden static order can coexist with stability under reversing the display. Two presentations cannot rule out other prompt or order effects. There were only 16 distinct project, receiver spelling and owner combinations among the 22 primary nominations.

## What the selected names cover

Each row deduplicates by project, caller and callee after expanding the selected owner's applicable access operations. An owner may explain several calls. The reference is the registered cached Study C full-build production export. “Absent” counts candidate pairs missing from that graph. “Observed” counts the subset present in both trace views. Their ratio measures trace support among the suggestions. Sparse tracing makes it an imperfect precision proxy.

| Selector | Owner choices | Absent | Observed | Unobserved | Observed share | Observed outside Joint |
|---|---:|---:|---:|---:|---:|---:|
| All menu alternatives | 207 | 204 | 12 | 192 | 5.88% | 16 |
| First displayed | 48 | 47 | 2 | 45 | 4.26% | 5 |
| First static-ranked | 48 | 52 | 10 | 42 | 19.23% | 14 |
| First static-ranked on primary's accepted groups | 22 | 26 | 9 | 17 | 34.62% | 13 |
| **DeepSeek primary** | **22** | **26** | **9** | **17** | **34.62%** | **13** |
| DeepSeek reversed | 23 | 26 | 9 | 17 | 34.62% | 13 |
| Require agreement | 22 | 26 | 9 | 17 | 34.62% | 13 |
| Primary reports a connected value origin | 15 | 19 | 8 | 11 | 42.11% | 11 |
| Primary cites context alone | 7 | 7 | 1 | 6 | 14.29% | 2 |

The primary set retained 9 of the static selector's 10 candidate hits, halved absent pairs from 52 to 26 and reduced unobserved suggestions by 25 of 42. Celery contributed 8 of the 9 primary hits. Lektor contributed 1, against 2 for static first choice. Requiring a proposed value origin lost another hit. Model confidence and route selection remain untrusted.

**Zero of the 211 distinct candidate pairs in the menus had a matching recorded expression span and target.** The reference covers explicit calls much better than implicit Python access events. A pair could have been recorded at a different occurrence. None of the numbers in this report counts a new native call or a Joint gain. A separate experiment must replay the selected branch in the engine, validate its premises and inspect the exported edge.

## Equal-count controls added during analysis

A matched-site selector gets the model's abstention decisions for free. To test whether a simple static allocation rule could approximate this filter, we also selected 22 groups without using those decisions. These controls were designed after the main comparison and are exploratory. Each takes the first static owner in each chosen group.

| How groups are selected | Absent | Observed | Model-only | Static-only |
|---|---:|---:|---:|---:|
| Highest first score | 26 | 8 | 1 | 0 |
| Assignment available, then first score | 26 | 7 | 2 | 0 |
| Largest first-to-second score difference | 22 | 2 | 7 | 0 |
| Uniform subset, analytic expectation | 23.83 | 4.58 | — | — |

For uniform selection, a pair available in *f* first-ranked groups has probability 1 − C(48 − *f*, 22) / C(48, 22) of being selected. Summing this over distinct pairs handles repeats. One more candidate hit than the highest-score rule on two projects is weak evidence. A future experiment should allocate checks to competing proof paths and measure whether a path survives in the solver.

## Cost and replication

| Meter | Value |
|---|---:|
| Input tokens, including 28,672 cached | 110,456 |
| Output tokens, including 108,432 reasoning tokens | 109,947 |
| Median / 95th percentile latency | 4.112 s / 20.901 s |
| Truncated, invalid, failed | 0 / 0 / 0 |
| Time-of-day estimate / conservative upper charge | $0.078321816 / $0.156643632 |
| Cumulative upper bound at this milestone | $37.512034722 |
| Remaining under the inclusive $200 limit | $162.487965278 |

The cost figures are calculated from provider usage, not a billing statement. The sum of maximum reservations across jobs was $4.026892200. Unused capacity was released as usage arrived. No request was repeated for a failure.

Run the following from the repository root with its analysis dependencies. Both checks recompute published summaries offline. Recreating the original input and provider audit also requires the private benchmark trees, response journal and original masked-source commitments.

```bash
python -m scripts.s3.agile_outcomes
python -m scripts.s3.agile_controls
```

The supporting files include [cost records](scale3_agile_origin_cost.csv), [finite decisions](scale3_agile_origin_decisions.csv), [aggregate accounting](scale3_agile_origin_record.json), [anonymized candidate labels](scale3_agile_origin_candidates.json), [paired outcomes](scale3_agile_origin_outcomes.csv), [static orderings](scale3_agile_origin_ranks.json) and [equal-count measurements](scale3_agile_origin_ranks.csv). These artifacts expose no code snippets, raw model answers, reasoning text or credentials.
