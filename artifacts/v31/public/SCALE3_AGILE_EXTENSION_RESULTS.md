# Study D · Replication on remaining receiver operations

The [continuation protocol](SCALE3_AGILE_EXTENSION_PLAN.md) excluded all 360 groups from the pilot. A single allocation per project covers the entire remaining sample. The transport batches do not define separate comparisons. These nine projects were already available during development. This tests new operations on familiar code.

The main comparison excludes pairs already exported by Study C. Combined figures with the earlier pilot are shown separately because distinct receiver groups can share a caller and destination.

## Outside C-L

**DeepSeek nominated 183 observed pairs. Allocate nominated 91 at the same 665 checks. Static nominated 150 at the same sites and widths.** Across all choices, 210 observed pairs were available. Relative to Allocate, the model found 98 unique witnessed pairs and missed 6, a net difference of +92.

These are distinct caller and callee nominations on development projects. Expression alignment requires the recorded call at the same masked source coordinates. These observations establish neither solver admission nor a gain in Joint. The 48 blind projects remain sealed.

| Policy | Sites used | Checks | Pairs | Hits | Aligned | Witnessed share | Model only | Control only | Net |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DeepSeek | 545 | 665 | 654 | 183 | 178 | 27.98% | 0 | 0 | +0 |
| Allocate | 504 | 665 | 656 | 91 | 86 | 13.87% | 98 | 6 | +92 |
| Static | 545 | 665 | 653 | 150 | 145 | 22.97% | 36 | 3 | +33 |
| Original | 545 | 665 | 654 | 150 | 144 | 22.94% | 37 | 4 | +33 |
| Hash | 545 | 665 | 660 | 120 | 114 | 18.18% | 69 | 6 | +63 |
| Scatter | 595 | 665 | 662 | 8 | 8 | 1.21% | 177 | 2 | +175 |
| First | 3770 | 3770 | 3497 | 134 | 129 | 3.83% | 59 | 10 | +49 |
| Producer | 193 | 228 | 227 | 73 | 69 | 32.16% | 110 | 0 | +110 |
| All | 3770 | 15891 | 14481 | 210 | 202 | 1.45% | 0 | 27 | -27 |

Net is the model hit count minus the named control. Counts of sites and checks precede pair filtering. Witnessed share divides hits by unique nominated pairs after filtering. Unseen calls can be valid. An aligned pair has at least one nomination at a recorded expression.

Allocate ranks options within a project by static source evidence, permitting up to two at each site. Scatter distributes the same project total by hash. Static, Original and Hash retain the model's chosen sites and widths. First takes one static choice at every site. Producer retains the model's producer claims. All inspects every alternative. A producer claim is untrusted. Equal nominations can entail different solver work.

## Distribution by project

| Group | Sites | Checks | Pairs | Hits | Aligned | Allocate checks | Allocate hits | Net | Static hits | All hits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Supervisor | 601 | 92 | 90 | 4 | 4 | 92 | 3 | +1 | 3 | 4 |
| Lektor | 803 | 176 | 170 | 59 | 57 | 176 | 36 | +23 | 49 | 65 |
| Celery | 1914 | 360 | 357 | 109 | 107 | 360 | 50 | +59 | 89 | 128 |
| PyJWT | 16 | 0 | 0 | 0 | 0 | 0 | 0 | +0 | 0 | 0 |
| DiskCache | 71 | 11 | 11 | 2 | 2 | 11 | 0 | +2 | 2 | 2 |
| Arrow | 16 | 4 | 4 | 1 | 0 | 4 | 1 | +0 | 1 | 1 |
| WTForms | 52 | 4 | 4 | 2 | 2 | 4 | 1 | +1 | 2 | 2 |
| Furl | 12 | 0 | 0 | 0 | 0 | 0 | 0 | +0 | 0 | 0 |
| Mezzanine | 285 | 18 | 18 | 6 | 6 | 18 | 0 | +6 | 4 | 8 |
| Dev-6 | 452 | 37 | 37 | 11 | 10 | 37 | 2 | +9 | 9 | 13 |
| Scale-3 | 3318 | 628 | 617 | 172 | 168 | 628 | 89 | +83 | 141 | 197 |
| All nine | 3770 | 665 | 654 | 183 | 178 | 665 | 91 | +92 | 150 | 210 |

The largest contribution to request volume came from Celery with 1,914 operations. Removing that project leaves +33 observed pairs versus Allocate.

| Control | Wins | Ties | Losses | Net excluding any one project | Two-sided sign flips |
| --- | --- | --- | --- | --- | --- |
| Allocate | 6 | 3 | 0 | +33 to +92 | 2/64 (0.0312) |
| Static | 4 | 5 | 0 | +13 to +33 | 2/16 (0.1250) |
| Original | 4 | 5 | 0 | +12 to +33 | 2/16 (0.1250) |
| Hash | 3 | 6 | 0 | +25 to +63 | 2/8 (0.2500) |
| Scatter | 7 | 2 | 0 | +69 to +175 | 2/128 (0.0156) |

Each project contributes one paired difference. The descriptive sign-flip calculation enumerates both signs of each nonzero difference. Zero-opportunity projects count as ties. Concentration, prior development and related controls limit statistical interpretation.

## Operation and menu breakdown

| Group | Sites | Checks | Pairs | Hits | Aligned | Allocate checks | Allocate hits | Net | Static hits | All hits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| method | 1581 | 309 | 301 | 80 | 79 | 301 | 30 | +50 | 62 | 99 |
| attribute | 957 | 303 | 300 | 83 | 80 | 190 | 46 | +37 | 70 | 89 |
| subscript | 1232 | 53 | 53 | 20 | 19 | 174 | 15 | +5 | 18 | 22 |
| one | 1365 | 195 | 194 | 45 | 44 | 127 | 22 | +23 | 45 | 46 |
| multi | 2405 | 470 | 460 | 138 | 134 | 538 | 69 | +69 | 105 | 164 |

One and multi denote the number of options at a site. A pair may be offered in multiple strata. Static reallocation matches project totals, so the checks by stratum can differ.

## Sensitivity to prior coverage

### All eligible pairs including C-L

| Policy | Sites used | Checks | Pairs | Hits | Aligned | Witnessed share | Model only | Control only | Net |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DeepSeek | 545 | 665 | 654 | 183 | 178 | 27.98% | 0 | 0 | +0 |
| Allocate | 504 | 665 | 656 | 91 | 86 | 13.87% | 98 | 6 | +92 |
| Static | 545 | 665 | 653 | 150 | 145 | 22.97% | 36 | 3 | +33 |
| Original | 545 | 665 | 654 | 150 | 144 | 22.94% | 37 | 4 | +33 |
| Hash | 545 | 665 | 660 | 120 | 114 | 18.18% | 69 | 6 | +63 |
| Scatter | 595 | 665 | 662 | 8 | 8 | 1.21% | 177 | 2 | +175 |
| First | 3770 | 3770 | 3497 | 134 | 129 | 3.83% | 59 | 10 | +49 |
| Producer | 193 | 228 | 227 | 73 | 69 | 32.16% | 110 | 0 | +110 |
| All | 3770 | 15891 | 14481 | 210 | 202 | 1.45% | 0 | 27 | -27 |

### Outside C-L, initial receiver replay and exhaustive family replay

| Policy | Sites used | Checks | Pairs | Hits | Aligned | Witnessed share | Model only | Control only | Net |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DeepSeek | 545 | 665 | 654 | 183 | 178 | 27.98% | 0 | 0 | +0 |
| Allocate | 504 | 665 | 656 | 91 | 86 | 13.87% | 98 | 6 | +92 |
| Static | 545 | 665 | 653 | 150 | 145 | 22.97% | 36 | 3 | +33 |
| Original | 545 | 665 | 654 | 150 | 144 | 22.94% | 37 | 4 | +33 |
| Hash | 545 | 665 | 660 | 120 | 114 | 18.18% | 69 | 6 | +63 |
| Scatter | 595 | 665 | 662 | 8 | 8 | 1.21% | 177 | 2 | +175 |
| First | 3770 | 3770 | 3497 | 134 | 129 | 3.83% | 59 | 10 | +49 |
| Producer | 193 | 228 | 227 | 73 | 69 | 32.16% | 110 | 0 | +110 |
| All | 3770 | 15891 | 14481 | 210 | 202 | 1.45% | 0 | 27 | -27 |

## Relationship to the first pilot

| Policy | Pilot pairs | New pairs | Shared pairs | Union | Pilot hits | New hits | Shared hits | Union hits | Aligned union |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DeepSeek | 79 | 654 | 0 | 733 | 24 | 183 | 0 | 207 | 202 |
| Producer | 34 | 227 | 0 | 261 | 14 | 73 | 0 | 87 | 83 |
| Static | 78 | 653 | 0 | 731 | 21 | 150 | 0 | 171 | 166 |
| Original | 79 | 654 | 0 | 733 | 18 | 150 | 0 | 168 | 162 |
| Hash | 80 | 660 | 0 | 740 | 12 | 120 | 0 | 132 | 126 |
| Allocate | 81 | 656 | 2 | 735 | 11 | 91 | 0 | 102 | 97 |
| Scatter | 80 | 662 | 1 | 741 | 3 | 8 | 0 | 11 | 11 |
| First | 348 | 3497 | 25 | 3820 | 17 | 134 | 0 | 151 | 146 |
| All | 1143 | 14481 | 118 | 15506 | 31 | 210 | 0 | 241 | 233 |

Unions deduplicate within each arm and project. The two waves have independent allocation totals. Neither model rankings nor static allocation have been recomputed across the pilot boundary. The [batch register](scale3_agile_extension.json) and [union table](scale3_agile_extension_combined.csv) describe the comparison. The static eligibility work was shared with the first pilot.

## Inference accounting

Of 3,770 attempts, 3,770 decoded successfully, 3,225 were valid abstentions and 0 supplied no valid answer. 0 reached the generation limit. Invalid or truncated replies supplied zero choices. There were no retries.

| Metric | Total | Median | 95th percentile | Max |
| --- | --- | --- | --- | --- |
| input | 4,851,068 | 1,060.0 | 2,365 | 4,960 |
| hit | 1,219,584 | 256.0 | 640 | 1,920 |
| output | 3,811,271 | 268.0 | 4,975 | 27,398 |
| reasoning | 3,777,981 | 259.5 | 4,958 | 27,380 |
| latency | 23,184,560 | 2,527.0 | 26,099 | 147,336 |

Hit in this accounting table denotes input cache hits. Token counts are provider reported. Latency is in milliseconds. Summed request times overlap during concurrent dispatch.

Conservative charge for these attempts was $5.670287904. The recorded estimate was $2.835143952. These are components of the same cumulative budget. Count each attempt once.

## Reproduction

[Decisions and outcomes](scale3_agile_extension_record.json) · [All strata](scale3_agile_extension_totals.csv) · [Scorer](../../../scripts/s3/agile_routed_results.py) · [Public checks](../../../scripts/s3/report_agile_routed.py)

[carry00 costs](scale3_agile_carry00_cost.csv) · [carry01 costs](scale3_agile_carry01_cost.csv) · [carry02 costs](scale3_agile_carry02_cost.csv) · [carry03 costs](scale3_agile_carry03_cost.csv) · [carry04 costs](scale3_agile_carry04_cost.csv) · [carry05 costs](scale3_agile_carry05_cost.csv) · [carry06 costs](scale3_agile_carry06_cost.csv) · [carry07 costs](scale3_agile_carry07_cost.csv) · [carry08 costs](scale3_agile_carry08_cost.csv)

Run `python -m scripts.s3.report_agile_routed extension` to check commitments, decoded choices, budgets and aggregates in this report. Private sources, model responses and traces are required to repeat the original evidence join. No provider key is required for public checks.
