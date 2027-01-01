# Study D · Which calls deserve a check?

**DeepSeek nominated 24 of 31 observed production pairs.** A static allocation with the same 81 checks in total, matched per project, nominated 11. Static ranking at the same sites chosen by the model nominated 21.

The main difference comes from deciding where to spend checks. On the matched project budgets, DeepSeek gained 15 observed pairs and gave up 2. When the static ranker inherited the model's decisions about where to abstain and how many targets to inspect, the corresponding counts were 5 and 2.

These are **nominations** in a screened development sample. All options passed an isolated structural check. A fresh native run is needed to establish export gains. No admission here establishes a new Exact or Joint result. The experiment leaves the 48 blind projects untouched.

## Matched controls

| Policy | Sites used | Picks | Pairs | Hits | Aligned | Witnessed share | Model only | Other only | Net |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DeepSeek | 61 | 81 | 79 | 24 | 24 | 30.38% | 0 | 0 | +0 |
| Allocate | 64 | 81 | 81 | 11 | 11 | 13.58% | 15 | 2 | +13 |
| Static | 61 | 81 | 78 | 21 | 21 | 26.92% | 5 | 2 | +3 |
| Original | 61 | 81 | 79 | 18 | 18 | 22.78% | 7 | 1 | +6 |
| Hash | 61 | 81 | 80 | 12 | 12 | 15.00% | 14 | 2 | +12 |
| Scatter | 71 | 81 | 80 | 3 | 3 | 3.75% | 21 | 0 | +21 |
| First | 360 | 360 | 348 | 17 | 17 | 4.89% | 8 | 1 | +7 |
| Producer | 28 | 34 | 34 | 14 | 14 | 41.18% | 10 | 0 | +10 |
| All | 360 | 1183 | 1143 | 31 | 31 | 2.71% | 0 | 7 | -7 |

A pair is a distinct project, caller and destination. A hit requires an observed production pair outside the prior coverage. Aligned hits also have the selected expression in the original-position audit. The witnessed share is a lower bound on supported use in the available traces. A missing observation is not evidence that a call is impossible.

The [frozen protocol](SCALE3_AGILE_FRONTIER_PLAN.md) defines nine arms. Allocate and Scatter match the number of nominations per project and can move them between sites. Static, Original and Hash inherit the model's decision count at each site. First spends one check everywhere. The Producer subset uses only origins the model described as connected. All counts every eligible alternative.

## Project and operation breakdown

| Panel | Menus | Available hits | Model picks | Model hits | Aligned | Allocate picks | Allocate hits | Static hits | First hits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Dev6 | 190 | 24 | 49 | 18 | 18 | 49 | 9 | 16 | 12 |
| Scale3 | 170 | 7 | 32 | 6 | 6 | 32 | 2 | 5 | 5 |
| p6 | 31 | 0 | 5 | 0 | 0 | 5 | 0 | 0 | 0 |
| p39 | 69 | 2 | 14 | 2 | 2 | 14 | 2 | 2 | 2 |
| p40 | 70 | 5 | 13 | 4 | 4 | 13 | 0 | 3 | 3 |
| p15 | 12 | 3 | 3 | 3 | 3 | 3 | 2 | 2 | 2 |
| p17 | 35 | 2 | 3 | 2 | 2 | 3 | 1 | 2 | 2 |
| p23 | 31 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| p28 | 55 | 19 | 34 | 13 | 13 | 34 | 6 | 12 | 8 |
| p41 | 27 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| p46 | 30 | 0 | 9 | 0 | 0 | 9 | 0 | 0 | 0 |

| Panel | Menus | Available hits | Model picks | Model hits | Aligned | Allocate picks | Allocate hits | Static hits | First hits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| method | 200 | 20 | 36 | 13 | 13 | 36 | 5 | 10 | 6 |
| attribute | 120 | 11 | 44 | 11 | 11 | 44 | 6 | 11 | 11 |
| subscript | 40 | 0 | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| one | 142 | 5 | 15 | 5 | 5 | 16 | 2 | 5 | 5 |
| multi | 218 | 26 | 66 | 19 | 19 | 65 | 9 | 16 | 12 |

The last two rows divide sites into singleton and multi-option menus. Summing hits across operation or menu types can double count destinations. Project totals are disjoint.

## Concentration and sensitivity

| Control | Won | Tied | Lost | Net excluding one project | Two-sided fraction |
| --- | --- | --- | --- | --- | --- |
| Allocate | 4 | 5 | 0 | +6 to +13 | 2/16 (0.1250) |
| Static | 3 | 6 | 0 | +2 to +3 | 2/8 (0.2500) |
| Original | 3 | 6 | 0 | +2 to +6 | 2/8 (0.2500) |
| Hash | 4 | 5 | 0 | +5 to +12 | 2/16 (0.1250) |
| Scatter | 5 | 4 | 0 | +11 to +21 | 2/32 (0.0625) |
| First | 3 | 6 | 0 | +2 to +7 | 2/8 (0.2500) |

Each comparison uses paired project differences in hits. Wins and losses are from the model's perspective. The two-sided fraction enumerates every sign assignment on nonzero project differences and counts absolute sums at least as extreme as observed. The leave-one-out range removes each of the nine projects once. These descriptive checks cannot validate generalization. Several projects offer no observed residual choices, and these projects informed development.

## Coverage, cost and limitations

The full eligibility census made 29,796 isolated checks and confirmed 26,894 candidates before deduplication. This consumed 30.256 CPU seconds after 107.350 seconds of snapshot setup. It excludes upstream solves and earlier receiver replays. A claim of end-to-end speedup would also require those costs, prompt construction and fresh solver work.

The sample contained 1,183 choices across 360 operations. DeepSeek used 6.85% of the candidate checks and recovered 77.42% of the available observed pairs. 61 menus received at least one nomination.

| Requests | Complete | Valid | Abstained | Input tokens | Output tokens | Reasoning | Median output | Max output |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 360 | 360 | 360 | 299 | 426088 | 439900 | 436536 | 324.5 | 32449 |

The provider charge estimate was $0.313497. The conservative charge was $0.626993. The reviewed cumulative total including prior reservations was $38.803546530, leaving $161.196453470 under the $200 cap. Usage is from real DeepSeek replies. No output content or reasoning text appears here.

## Reproduction

The [request commitments](scale3_agile_frontier.json), [paired choices and outcomes](scale3_agile_frontier_record.json), [tables](scale3_agile_frontier_totals.csv), [per-call ledger](scale3_agile_frontier_cost.csv) and [cost review](scale3_agile_review_3.json) are sufficient to check these totals. Run `python -m scripts.s3.report_agile_frontier` in a clean checkout. Rebuilding source eligibility and auditing provider provenance also require the original private inputs.
