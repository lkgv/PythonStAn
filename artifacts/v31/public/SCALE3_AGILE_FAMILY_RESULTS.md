# Study D · Which receiver should the solver check?

DeepSeek proposed **90 distinct witnessed pairs** and the matched native ranker proposed **89** at 173 selections each. After subtracting coverage from the same cached pilot replay, the counts were **55 and 46**. Both figures describe proposed production pairs absent from Study C. This experiment grants no native export, Exact or Joint credit.

The apparent win in the first eight projects shrank when Celery entered. Results give no compelling evidence of general superiority. Three of nine projects supplied no eligible ambiguous site. The next test needs to rank the remaining uncovered targets and to verify the proposals independently.

## Locked selection results

Primary uses the original presentation. Native, source, original and hash take the same count at every site. Mirror reverses and relabels the menu. Agree intersects both answers. Exhaustive checks every option. The [plan](SCALE3_AGILE_FAMILY_PLAN.md) sets the rules for both waves.

| Policy | Picks | Distinct | Witnessed | Aligned | New | New hits | Primary only | Other only | New +/- |
|---|---|---|---|---|---|---|---|---|---|
| primary | 173 | 164 | 90 | 76 | 118 | 55 | 0 | 0 | 0/0 |
| native | 173 | 161 | 89 | 78 | 102 | 46 | 28 | 27 | 21/12 |
| source | 173 | 161 | 90 | 79 | 101 | 46 | 26 | 26 | 20/11 |
| original | 173 | 161 | 90 | 80 | 101 | 45 | 31 | 31 | 26/16 |
| hash | 173 | 167 | 81 | 67 | 125 | 51 | 38 | 29 | 24/20 |
| mirror | 172 | 165 | 91 | 75 | 119 | 58 | 11 | 12 | 3/6 |
| agree | 144 | 138 | 78 | 63 | 101 | 51 | 12 | 0 | 4/0 |
| exhaustive | 328 | 303 | 141 | 120 | 220 | 89 | 0 | 51 | 0/34 |

Each pair includes the project, caller and callee. Aligned also requires the recorded expression span. New removes any pair already delivered by the earlier guided pilot replay. The final three columns compare sets of witnessed pairs against the primary, including incremental gains and losses. A pair unseen in a trace may still be feasible.

The primary witnessed share was 54.88%. The native share was 55.28%. Among new proposals the corresponding shares were 46.61% and 45.10%. Uniform independent sampling of the same counts per site has an expected 76.41 witnessed pairs, accounting for duplicate destinations.

## First pick and order sensitivity

| Wave | Sites | Any hit available | Model hits | Native hits | Rescued / possible | Lost | Same as native | Stable sets | Stable first |
|---|---|---|---|---|---|---|---|---|---|
| Initial eight | 30 | 15 | 15 | 9 | 6/6 | 0 | 16 | 21 | 25 |
| Celery | 73 | 53 | 38 | 45 | 6/8 | 13 | 40 | 54 | 54 |
| Combined | 103 | 68 | 53 | 54 | 12/14 | 13 | 56 | 75 | 79 |

At a site, a hit means the proposed pair occurs somewhere in that caller. Rescued counts native misses where some menu member was observed. Model agreement with the native first choice was 54.37%. The first displayed choice was selected first in 43 primary and 52 reversed menus. 79 first choices survived reversal. No best-of-two selection is used.

The following table deduplicates those first picks within projects.

| Policy | Picks | Distinct | Witnessed | Aligned | New | New hits | Primary only | Other only | New +/- |
|---|---|---|---|---|---|---|---|---|---|
| primary | 103 | 99 | 52 | 49 | 57 | 21 | 0 | 0 | 0/0 |
| native | 103 | 98 | 54 | 52 | 41 | 13 | 19 | 21 | 13/5 |
| source | 103 | 98 | 54 | 52 | 43 | 14 | 17 | 19 | 12/5 |
| original | 103 | 98 | 57 | 55 | 41 | 15 | 18 | 23 | 13/7 |
| hash | 103 | 100 | 45 | 44 | 61 | 16 | 30 | 23 | 18/13 |
| mirror | 103 | 99 | 52 | 49 | 56 | 22 | 12 | 12 | 5/6 |
| agree | 86 | 83 | 44 | 41 | 49 | 20 | 8 | 0 | 1/0 |

## Project concentration and diagnostics

| Scope | Sites | Picks | Model | Native | Δ | New model | New native | Δ new | Δ aligned |
|---|---|---|---|---|---|---|---|---|---|
| pool | 103 | 173 | 90 | 89 | 1 | 55 | 46 | 9 | -2 |
| p6 | 14 | 16 | 5 | 4 | 1 | 5 | 4 | 1 | 1 |
| p15 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| p17 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| p23 | 4 | 19 | 12 | 11 | 1 | 12 | 11 | 1 | 0 |
| p28 | 2 | 8 | 8 | 8 | 0 | 8 | 8 | 0 | 0 |
| p39 | 5 | 20 | 13 | 9 | 4 | 12 | 9 | 3 | 2 |
| p40 | 73 | 100 | 49 | 55 | -6 | 16 | 12 | 4 | -6 |
| p41 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| p46 | 5 | 10 | 3 | 2 | 1 | 2 | 2 | 0 | 1 |
| binary | 72 | 72 | 35 | 42 | -7 | 6 | 5 | 1 | -7 |
| larger | 31 | 101 | 55 | 47 | 8 | 49 | 41 | 8 | 5 |

The observed-pair difference ranges from -3 to +7 when one project is removed. A descriptive two-sided sign-flip reference swaps the two methods together within each project and discards zero differences. 32/32 assignments were at least as extreme on total hits, 2/16 on incremental hits. Shared menus and site budgets make the comparison paired. The panels were chosen for development. These reference counts carry no generalization guarantee.

### Post-hoc saturation check

For each static control, rank options already present in the earlier guided replay last at the same width. This gives a static selector access to upstream model decisions and measures the value of removing redundancy. It is an exploratory diagnostic outside the locked comparison.

| Ranker | New pairs | Witnessed new pairs |
|---|---|---|
| native | 146 | 51 |
| source | 146 | 50 |
| original | 146 | 51 |
| hash | 152 | 54 |

## Search and cost

Across nine projects the static source enumerator visited 2,732 sites. Of 6,104 class checks, 1,343 failed. It made 4,762 binder checks with 1 rejection. Recorded CPU was 84.097 s loading inputs, 2.181 s enumerating and 3.022 s validating. The reduced menus contained 328 options, of which 243 were absent from the earlier guided replay. These are separate costs from Stage 1 and native solving.

Both displays used deepseek-flash with a 32,768 token output cap. 206/206 responses parsed successfully. 0 ended at the output limit. There were 232,120 input tokens (88,704 cached), 517,468 output tokens, including 514,991 reasoning tokens. The two waves together cost an estimated $0.332259312 with a conservative bound of $0.664518624. The cumulative upper estimate through attempt 302 including prior work and reserves is $38.176553346, leaving $161.823446654 under the $200 cap.

## Reproduction

Run `python -m scripts.s3.report_agile_family` from the project root. This verifies both sealed plans against the public decision records, recomputes the [combined table](scale3_agile_family_combined.csv) and the [project, leave-one-out and width breakdown](scale3_agile_family_detail.csv), and checks the report byte for byte. It uses no API or blind sample.

[First decisions](scale3_agile_family_record.json) · [First costs](scale3_agile_family_cost.csv) · [Celery decisions](scale3_agile_familytail_record.json) · [Celery costs](scale3_agile_familytail_cost.csv)
