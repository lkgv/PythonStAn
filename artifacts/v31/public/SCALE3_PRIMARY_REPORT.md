# Pyxis 3.1 · Scale-3 primary comparisons

[Registration](SCALE3_S2R_PREFLIGHT.md) · [Reference coverage](SCALE3_CENSUS.md) · [Inference](SCALE3_INFERENCE.md) · [AdaptPolicy](SCALE3_ADAPTPOLICY.md) · [VerifyGate](SCALE3_VERIFYGATE.md) · [OpenSeed](SCALE3_OPENSEED.md) · [Per-project matrix](scale3_primary.csv) · [All treatments](scale3_views.csv)

**Guided selection improved observed recovery on the nine development projects.** At K = 200, L recovered 4,029 of 6,716 production pairs, up 187 from P0. It added 242 and lost 55 while exporting 33 fewer pairs. The share of exports with witnesses improved in all nine projects. Joint exact recovery rose by ten pairs, all on Dev-6. L and P0 retained the same 15 Scale-3 production type violations. These results keep the 48 remaining projects blind.

![Changes in production recall and witnessed share](scale3_recovery.svg)

Read the [18 inspected decisions](SCALE3_CASES.md) with the [two follow-up studies](SCALE3_FOLLOWUP_PROTOCOL.md). Their development findings remain separate from the registered matrix. The [score verification](scale3_rescore.json) preserves the ten counters logged for each recomputed production score. The curve adapter restores the omitted interpretation count from the measured evaluations, including repeated descriptor IDs. It verifies that each ID was visited.

The nine main policies at K = 200 account for 162 independent solves. They yield 243 scores because each full build has two views. The additional NoV control brings these totals to 180 solves and 270 scores. Scheduling sweeps, the frame control and Scan account for the remaining 106 solves. The full and library builds are independent. The two scores for any full build share the same solver run and must never be summed.

## How to read the tables

Each project row gives static P0 → guided L. Gains and losses count changed witnessed caller–callee pairs in the two sets, even when their total sizes tie. A cohort row pools raw counts before division. The two development cohorts are shown separately and also pooled as all nine. Percentages use the available passing-phase traces.

| Column | Interpretation |
|---|---|
| R | Observed production or all-file pairs recovered, divided by observed pairs in that view |
| W | Observed pairs recovered, divided by all exported project pairs. Dynamic observations are incomplete, so this is a precision proxy |
| Joint | Observed pairs receiving both native exact and client support at a common source line. Expression-span and proof-ownership checks are separate |
| Mono | Physical call sites with one closed exact target, admissible binding and no heuristic alternative |
| Closed | Witnessed type coordinates given a closed prediction |
| Flags | Residual identity-checked type violations, including inherited failures. Library ancestry resolutions appear separately |
| Dead | Witnessed normal exits classified dead |
| Silent | Witnessed functions receiving the measured native negative verdict |
| D1 / D5 | Unwitnessed direct and five-hop destinations at observed callers. D5 removes self and witnessed direct neighbors. Smaller is better |
| CPU | Process seconds in the solver. The timing table separates later work and elapsed time |

B is the global baseline. U adds unguided local refinement. P0 uses static selection, deterministic contracts and topology roles. L uses the guided choices. C0 and CL collapse provenance on their respective inputs. −A restores topology scheduling, −V keeps deterministic verification, and −O restores the single static choice at each eligible seed menu. NoV removes both verification stages. Uniform is a separate scheduling control with L's seed and verification inputs.

See [paired changes](scale3_paired.csv), [integer denominators](scale3_summary.csv) and [operator costs](scale3_runtime.csv).

## Full build · production

### P0 → L by project

| Project | Seen | Hits | Gains / losses | Exports | R % | W % | Joint | Mono | Closed | Flags | D5 | CPU s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 822 | 694 → 699 | 5 / 0 | 2,056 → 2,050 | 84.43 → 85.04 | 33.75 → 34.10 | 560 → 560 | 1,013 → 1,014 | 694 → 692 | 0 → 0 | 3,244 → 3,136 | 640.0 → 576.9 |
| Lektor | 1,365 | 769 → 880 | 128 / 17 | 1,914 → 2,030 | 56.34 → 64.47 | 40.18 → 43.35 | 627 → 627 | 1,043 → 1,043 | 509 → 509 | 2 → 2 | 3,988 → 3,818 | 197.9 → 220.9 |
| Celery | 3,114 | 1,435 → 1,455 | 51 / 31 | 4,017 → 3,936 | 46.08 → 46.72 | 35.72 → 36.97 | 1,193 → 1,193 | 2,467 → 2,471 | 1,282 → 1,282 | 13 → 13 | 9,326 → 6,980 | 1,128.2 → 1,075.7 |
| PyJWT | 104 | 84 → 84 | 0 / 0 | 214 → 213 | 80.77 → 80.77 | 39.25 → 39.44 | 81 → 81 | 167 → 168 | 68 → 68 | 0 → 0 | 314 → 302 | 71.2 → 71.2 |
| DiskCache | 303 | 217 → 241 | 25 / 1 | 440 → 427 | 71.62 → 79.54 | 49.32 → 56.44 | 199 → 199 | 108 → 108 | 170 → 170 | 0 → 0 | 1,158 → 1,218 | 180.4 → 196.7 |
| Arrow | 170 | 109 → 108 | 0 / 1 | 312 → 299 | 64.12 → 63.53 | 34.94 → 36.12 | 95 → 96 | 200 → 200 | 65 → 65 | 0 → 0 | 557 → 371 | 329.6 → 327.2 |
| WTForms | 248 | 98 → 106 | 10 / 2 | 366 → 366 | 39.52 → 42.74 | 26.78 → 28.96 | 34 → 34 | 169 → 169 | 149 → 149 | 0 → 0 | 236 → 242 | 76.7 → 84.7 |
| Furl | 251 | 190 → 202 | 12 / 0 | 289 → 288 | 75.70 → 80.48 | 65.74 → 70.14 | 123 → 132 | 174 → 174 | 65 → 65 | 0 → 0 | 974 → 617 | 171.8 → 241.8 |
| Mezzanine | 339 | 246 → 254 | 11 / 3 | 1,337 → 1,303 | 72.57 → 74.93 | 18.40 → 19.49 | 188 → 188 | 951 → 951 | 204 → 204 | 0 → 0 | 2,876 → 2,322 | 146.4 → 172.4 |

### Policy totals

| Cohort / arm | Exports | Hits / seen | R % | W % | Joint | Mono | Closed | Flags | Dead | Silent | D1 | D5 | CPU s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| All nine · B | 9,451 | 3,233 / 6,716 | 48.14 | 34.21 | 3,043 | 6,417 | 3,062 | 14 | 0 | 0 | 2,776 | 12,059 | 1,169.2 |
| All nine · U | 9,825 | 3,424 / 6,716 | 50.98 | 34.85 | 3,132 | 6,416 | 3,062 | 14 | 0 | 0 | 2,894 | 13,540 | 2,188.5 |
| All nine · P0 | 10,945 | 3,842 / 6,716 | 57.21 | 35.10 | 3,100 | 6,292 | 3,206 | 15 | 0 | 0 | 3,263 | 22,673 | 2,942.1 |
| All nine · L | 10,912 | 4,029 / 6,716 | 59.99 | 36.92 | 3,110 | 6,298 | 3,204 | 15 | 0 | 0 | 3,074 | 19,006 | 2,967.5 |
| All nine · C0 | 10,564 | 3,606 / 6,716 | 53.69 | 34.13 | 3,339 | 9,275 | 4,954 | 638 | 0 | 53 | 3,186 | 20,732 | 2,836.4 |
| All nine · CL | 10,551 | 3,769 / 6,716 | 56.12 | 35.72 | 3,525 | 9,181 | 4,962 | 621 | 0 | 51 | 3,027 | 17,804 | 2,630.4 |
| All nine · -A | 10,913 | 4,029 / 6,716 | 59.99 | 36.92 | 3,109 | 6,298 | 3,206 | 15 | 0 | 0 | 3,074 | 19,006 | 2,214.7 |
| All nine · -V | 10,911 | 4,028 / 6,716 | 59.98 | 36.92 | 3,101 | 6,298 | 3,204 | 15 | 0 | 0 | 3,074 | 19,006 | 2,576.4 |
| All nine · -O | 10,945 | 3,845 / 6,716 | 57.25 | 35.13 | 3,106 | 6,292 | 3,204 | 15 | 0 | 0 | 3,261 | 22,673 | 2,418.1 |
| All nine · NoV | 10,903 | 4,029 / 6,716 | 59.99 | 36.95 | 3,092 | 6,292 | 3,100 | 14 | 0 | 0 | 3,068 | 18,819 | 2,408.6 |
| Scale-3 · B | 7,087 | 2,518 / 5,301 | 47.50 | 35.53 | 2,402 | 4,631 | 2,387 | 14 | 0 | 0 | 1,997 | 9,218 | 859.7 |
| Scale-3 · U | 7,381 | 2,641 / 5,301 | 49.82 | 35.78 | 2,428 | 4,630 | 2,387 | 14 | 0 | 0 | 2,103 | 10,062 | 1,577.9 |
| Scale-3 · P0 | 7,987 | 2,898 / 5,301 | 54.67 | 36.28 | 2,380 | 4,523 | 2,485 | 15 | 0 | 0 | 2,335 | 16,558 | 1,966.0 |
| Scale-3 · L | 8,016 | 3,034 / 5,301 | 57.23 | 37.85 | 2,380 | 4,528 | 2,483 | 15 | 0 | 0 | 2,230 | 13,934 | 1,873.6 |
| Scale-3 · C0 | 7,754 | 2,769 / 5,301 | 52.24 | 35.71 | 2,591 | 6,673 | 3,742 | 466 | 0 | 0 | 2,283 | 15,361 | 1,978.8 |
| Scale-3 · CL | 7,811 | 2,899 / 5,301 | 54.69 | 37.11 | 2,723 | 6,644 | 3,740 | 454 | 0 | 0 | 2,200 | 13,199 | 1,759.1 |
| Scale-3 · -A | 8,017 | 3,034 / 5,301 | 57.23 | 37.84 | 2,380 | 4,528 | 2,485 | 15 | 0 | 0 | 2,230 | 13,934 | 1,444.6 |
| Scale-3 · -V | 8,016 | 3,034 / 5,301 | 57.23 | 37.85 | 2,380 | 4,528 | 2,483 | 15 | 0 | 0 | 2,230 | 13,934 | 1,686.5 |
| Scale-3 · -O | 7,986 | 2,898 / 5,301 | 54.67 | 36.29 | 2,380 | 4,523 | 2,483 | 15 | 0 | 0 | 2,335 | 16,558 | 1,659.8 |
| Scale-3 · NoV | 8,018 | 3,034 / 5,301 | 57.23 | 37.84 | 2,380 | 4,526 | 2,416 | 14 | 0 | 0 | 2,232 | 13,934 | 1,573.4 |
| Dev-6 · B | 2,364 | 715 / 1,415 | 50.53 | 30.25 | 641 | 1,786 | 675 | 0 | 0 | 0 | 779 | 2,841 | 309.5 |
| Dev-6 · U | 2,444 | 783 / 1,415 | 55.34 | 32.04 | 704 | 1,786 | 675 | 0 | 0 | 0 | 791 | 3,478 | 610.6 |
| Dev-6 · P0 | 2,958 | 944 / 1,415 | 66.71 | 31.91 | 720 | 1,769 | 721 | 0 | 0 | 0 | 928 | 6,115 | 976.1 |
| Dev-6 · L | 2,896 | 995 / 1,415 | 70.32 | 34.36 | 730 | 1,770 | 721 | 0 | 0 | 0 | 844 | 5,072 | 1,094.0 |
| Dev-6 · C0 | 2,810 | 837 / 1,415 | 59.15 | 29.79 | 748 | 2,602 | 1,212 | 172 | 0 | 53 | 903 | 5,371 | 857.6 |
| Dev-6 · CL | 2,740 | 870 / 1,415 | 61.48 | 31.75 | 802 | 2,537 | 1,222 | 167 | 0 | 51 | 827 | 4,605 | 871.3 |
| Dev-6 · -A | 2,896 | 995 / 1,415 | 70.32 | 34.36 | 729 | 1,770 | 721 | 0 | 0 | 0 | 844 | 5,072 | 770.1 |
| Dev-6 · -V | 2,895 | 994 / 1,415 | 70.25 | 34.34 | 721 | 1,770 | 721 | 0 | 0 | 0 | 844 | 5,072 | 889.9 |
| Dev-6 · -O | 2,959 | 947 / 1,415 | 66.93 | 32.00 | 726 | 1,769 | 721 | 0 | 0 | 0 | 926 | 6,115 | 758.4 |
| Dev-6 · NoV | 2,885 | 995 / 1,415 | 70.32 | 34.49 | 712 | 1,766 | 684 | 0 | 0 | 0 | 836 | 4,885 | 835.3 |

## Full build · all files

### P0 → L by project

| Project | Seen | Hits | Gains / losses | Exports | R % | W % | Joint | Mono | Closed | Flags | D5 | CPU s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 5,756 | 4,377 → 4,382 | 5 / 0 | 7,975 → 7,969 | 76.04 → 76.13 | 54.88 → 54.99 | 2,361 → 2,361 | 2,031 → 2,032 | 3,617 → 3,615 | 0 → 0 | 20,281 → 19,030 | 640.0 → 576.9 |
| Lektor | 2,247 | 1,116 → 1,227 | 128 / 17 | 2,692 → 2,812 | 49.67 → 54.61 | 41.46 → 43.63 | 959 → 959 | 1,485 → 1,485 | 1,013 → 1,013 | 3 → 3 | 5,718 → 5,356 | 197.9 → 220.9 |
| Celery | 10,311 | 3,594 → 3,614 | 51 / 31 | 11,876 → 11,795 | 34.86 → 35.05 | 30.26 → 30.64 | 2,867 → 2,867 | 4,827 → 4,831 | 4,420 → 4,420 | 27 → 27 | 24,233 → 20,128 | 1,128.2 → 1,075.7 |
| PyJWT | 675 | 647 → 647 | 0 / 0 | 1,105 → 1,104 | 95.85 → 95.85 | 58.55 → 58.61 | 643 → 643 | 564 → 565 | 483 → 483 | 0 → 0 | 2,729 → 2,591 | 71.2 → 71.2 |
| DiskCache | 950 | 660 → 684 | 25 / 1 | 1,468 → 1,455 | 69.47 → 72.00 | 44.96 → 47.01 | 589 → 589 | 870 → 870 | 481 → 481 | 0 → 0 | 3,745 → 3,523 | 180.4 → 196.7 |
| Arrow | 1,215 | 530 → 529 | 0 / 1 | 965 → 952 | 43.62 → 43.54 | 54.92 → 55.57 | 515 → 516 | 465 → 465 | 786 → 786 | 0 → 0 | 3,445 → 2,839 | 329.6 → 327.2 |
| WTForms | 1,035 | 420 → 428 | 11 / 3 | 1,313 → 1,315 | 40.58 → 41.35 | 31.99 → 32.55 | 223 → 223 | 370 → 370 | 498 → 498 | 0 → 0 | 1,921 → 1,956 | 76.7 → 84.7 |
| Furl | 651 | 471 → 483 | 12 / 0 | 744 → 743 | 72.35 → 74.19 | 63.31 → 65.01 | 299 → 308 | 419 → 419 | 231 → 231 | 0 → 0 | 2,326 → 1,733 | 171.8 → 241.8 |
| Mezzanine | 509 | 327 → 335 | 11 / 3 | 1,509 → 1,475 | 64.24 → 65.82 | 21.67 → 22.71 | 248 → 248 | 1,041 → 1,041 | 347 → 347 | 0 → 0 | 3,699 → 2,993 | 146.4 → 172.4 |

### Policy totals

| Cohort / arm | Exports | Hits / seen | R % | W % | Joint | Mono | Closed | Flags | Dead | Silent | D1 | D5 | CPU s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| All nine · B | 25,064 | 8,708 / 23,349 | 37.29 | 34.74 | 8,157 | 12,394 | 11,686 | 29 | 0 | 0 | 9,334 | 37,095 | 1,169.2 |
| All nine · U | 28,214 | 11,527 / 23,349 | 49.37 | 40.86 | 8,934 | 12,381 | 11,688 | 29 | 0 | 0 | 9,595 | 51,598 | 2,188.5 |
| All nine · P0 | 29,647 | 12,142 / 23,349 | 52.00 | 40.96 | 8,704 | 12,072 | 11,876 | 30 | 0 | 0 | 9,991 | 68,097 | 2,942.1 |
| All nine · L | 29,620 | 12,329 / 23,349 | 52.80 | 41.62 | 8,714 | 12,078 | 11,874 | 30 | 0 | 0 | 9,795 | 60,149 | 2,967.5 |
| All nine · C0 | 28,673 | 11,402 / 23,349 | 48.83 | 39.77 | 9,875 | 19,042 | 16,935 | 1,027 | 0 | 53 | 9,855 | 62,317 | 2,836.4 |
| All nine · CL | 28,668 | 11,565 / 23,349 | 49.53 | 40.34 | 10,061 | 18,946 | 16,912 | 979 | 0 | 51 | 9,690 | 56,047 | 2,630.4 |
| All nine · -A | 29,621 | 12,329 / 23,349 | 52.80 | 41.62 | 8,713 | 12,078 | 11,876 | 30 | 0 | 0 | 9,795 | 60,149 | 2,214.7 |
| All nine · -V | 29,619 | 12,328 / 23,349 | 52.80 | 41.62 | 8,705 | 12,078 | 11,874 | 30 | 0 | 0 | 9,795 | 60,149 | 2,576.4 |
| All nine · -O | 29,647 | 12,145 / 23,349 | 52.02 | 40.97 | 8,710 | 12,072 | 11,874 | 30 | 0 | 0 | 9,989 | 68,097 | 2,418.1 |
| All nine · NoV | 29,577 | 12,301 / 23,349 | 52.68 | 41.59 | 8,639 | 12,081 | 11,734 | 29 | 0 | 0 | 9,784 | 59,872 | 2,408.6 |
| Scale-3 · B | 19,415 | 6,658 / 18,314 | 36.35 | 34.29 | 6,284 | 8,553 | 8,932 | 29 | 0 | 0 | 7,151 | 28,338 | 859.7 |
| Scale-3 · U | 21,988 | 8,841 / 18,314 | 48.27 | 40.21 | 6,492 | 8,544 | 8,934 | 29 | 0 | 0 | 7,472 | 38,822 | 1,577.9 |
| Scale-3 · P0 | 22,543 | 9,087 / 18,314 | 49.62 | 40.31 | 6,187 | 8,343 | 9,050 | 30 | 0 | 0 | 7,643 | 50,232 | 1,966.0 |
| Scale-3 · L | 22,576 | 9,223 / 18,314 | 50.36 | 40.85 | 6,187 | 8,348 | 9,048 | 30 | 0 | 0 | 7,532 | 44,514 | 1,873.6 |
| Scale-3 · C0 | 21,772 | 8,548 / 18,314 | 46.67 | 39.26 | 7,539 | 13,212 | 13,043 | 752 | 0 | 0 | 7,491 | 45,987 | 1,978.8 |
| Scale-3 · CL | 21,835 | 8,678 / 18,314 | 47.38 | 39.74 | 7,671 | 13,181 | 13,041 | 740 | 0 | 0 | 7,403 | 41,462 | 1,759.1 |
| Scale-3 · -A | 22,577 | 9,223 / 18,314 | 50.36 | 40.85 | 6,187 | 8,348 | 9,050 | 30 | 0 | 0 | 7,532 | 44,514 | 1,444.6 |
| Scale-3 · -V | 22,576 | 9,223 / 18,314 | 50.36 | 40.85 | 6,187 | 8,348 | 9,048 | 30 | 0 | 0 | 7,532 | 44,514 | 1,686.5 |
| Scale-3 · -O | 22,542 | 9,087 / 18,314 | 49.62 | 40.31 | 6,187 | 8,343 | 9,048 | 30 | 0 | 0 | 7,643 | 50,232 | 1,659.8 |
| Scale-3 · NoV | 22,579 | 9,223 / 18,314 | 50.36 | 40.85 | 6,199 | 8,344 | 8,967 | 29 | 0 | 0 | 7,535 | 44,518 | 1,573.4 |
| Dev-6 · B | 5,649 | 2,050 / 5,035 | 40.71 | 36.29 | 1,873 | 3,841 | 2,754 | 0 | 0 | 0 | 2,183 | 8,757 | 309.5 |
| Dev-6 · U | 6,226 | 2,686 / 5,035 | 53.35 | 43.14 | 2,442 | 3,837 | 2,754 | 0 | 0 | 0 | 2,123 | 12,776 | 610.6 |
| Dev-6 · P0 | 7,104 | 3,055 / 5,035 | 60.68 | 43.00 | 2,517 | 3,729 | 2,826 | 0 | 0 | 0 | 2,348 | 17,865 | 976.1 |
| Dev-6 · L | 7,044 | 3,106 / 5,035 | 61.69 | 44.09 | 2,527 | 3,730 | 2,826 | 0 | 0 | 0 | 2,263 | 15,635 | 1,094.0 |
| Dev-6 · C0 | 6,901 | 2,854 / 5,035 | 56.68 | 41.36 | 2,336 | 5,830 | 3,892 | 275 | 0 | 53 | 2,364 | 16,330 | 857.6 |
| Dev-6 · CL | 6,833 | 2,887 / 5,035 | 57.34 | 42.25 | 2,390 | 5,765 | 3,871 | 239 | 0 | 51 | 2,287 | 14,585 | 871.3 |
| Dev-6 · -A | 7,044 | 3,106 / 5,035 | 61.69 | 44.09 | 2,526 | 3,730 | 2,826 | 0 | 0 | 0 | 2,263 | 15,635 | 770.1 |
| Dev-6 · -V | 7,043 | 3,105 / 5,035 | 61.67 | 44.09 | 2,518 | 3,730 | 2,826 | 0 | 0 | 0 | 2,263 | 15,635 | 889.9 |
| Dev-6 · -O | 7,105 | 3,058 / 5,035 | 60.73 | 43.04 | 2,523 | 3,729 | 2,826 | 0 | 0 | 0 | 2,346 | 17,865 | 758.4 |
| Dev-6 · NoV | 6,998 | 3,078 / 5,035 | 61.13 | 43.98 | 2,440 | 3,737 | 2,767 | 0 | 0 | 0 | 2,249 | 15,354 | 835.3 |

## Library build · production

### P0 → L by project

| Project | Seen | Hits | Gains / losses | Exports | R % | W % | Joint | Mono | Closed | Flags | D5 | CPU s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 822 | 625 → 629 | 5 / 1 | 1,807 → 1,809 | 76.03 → 76.52 | 34.59 → 34.77 | 559 → 559 | 1,009 → 1,009 | 694 → 692 | 0 → 0 | 2,354 → 2,265 | 176.1 → 174.6 |
| Lektor | 1,365 | 767 → 875 | 125 / 17 | 1,904 → 2,017 | 56.19 → 64.10 | 40.28 → 43.38 | 624 → 624 | 1,038 → 1,038 | 506 → 506 | 2 → 2 | 3,974 → 3,783 | 165.8 → 175.0 |
| Celery | 3,114 | 1,290 → 1,306 | 59 / 43 | 3,760 → 3,674 | 41.43 → 41.94 | 34.31 → 35.55 | 1,017 → 1,017 | 2,305 → 2,305 | 1,244 → 1,244 | 11 → 11 | 7,679 → 5,409 | 262.5 → 255.8 |
| PyJWT | 104 | 84 → 84 | 0 / 0 | 207 → 206 | 80.77 → 80.77 | 40.58 → 40.78 | 81 → 81 | 167 → 168 | 70 → 70 | 0 → 0 | 301 → 290 | 32.2 → 37.4 |
| DiskCache | 303 | 168 → 197 | 34 / 5 | 352 → 344 | 55.45 → 65.02 | 47.73 → 57.27 | 120 → 120 | 108 → 108 | 170 → 170 | 0 → 0 | 726 → 848 | 24.6 → 37.2 |
| Arrow | 170 | 96 → 95 | 0 / 1 | 309 → 279 | 56.47 → 55.88 | 31.07 → 34.05 | 73 → 74 | 194 → 194 | 66 → 66 | 0 → 0 | 555 → 366 | 57.0 → 61.8 |
| WTForms | 248 | 94 → 102 | 10 / 2 | 363 → 363 | 37.90 → 41.13 | 25.90 → 28.10 | 28 → 28 | 170 → 170 | 149 → 149 | 0 → 0 | 223 → 229 | 40.6 → 42.8 |
| Furl | 251 | 166 → 173 | 21 / 14 | 262 → 256 | 66.14 → 68.92 | 63.36 → 67.58 | 84 → 84 | 182 → 182 | 64 → 64 | 0 → 0 | 793 → 508 | 29.9 → 35.5 |
| Mezzanine | 339 | 244 → 255 | 14 / 3 | 1,335 → 1,305 | 71.98 → 75.22 | 18.28 → 19.54 | 189 → 188 | 948 → 948 | 203 → 203 | 0 → 0 | 2,963 → 2,423 | 127.7 → 136.5 |

### Policy totals

| Cohort / arm | Exports | Hits / seen | R % | W % | Joint | Mono | Closed | Flags | Dead | Silent | D1 | D5 | CPU s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| All nine · B | 8,905 | 2,956 / 6,716 | 44.01 | 33.19 | 2,785 | 6,248 | 3,041 | 12 | 0 | 0 | 2,604 | 10,040 | 402.6 |
| All nine · U | 8,864 | 2,964 / 6,716 | 44.13 | 33.44 | 2,798 | 6,253 | 3,041 | 12 | 0 | 0 | 2,587 | 10,077 | 775.0 |
| All nine · P0 | 10,299 | 3,534 / 6,716 | 52.62 | 34.31 | 2,775 | 6,121 | 3,166 | 13 | 0 | 0 | 3,018 | 19,568 | 916.4 |
| All nine · L | 10,253 | 3,716 / 6,716 | 55.33 | 36.24 | 2,775 | 6,122 | 3,164 | 13 | 0 | 0 | 2,827 | 16,121 | 956.5 |
| All nine · C0 | 10,114 | 3,414 / 6,716 | 50.83 | 33.76 | 3,168 | 9,512 | 4,688 | 563 | 0 | 231 | 2,974 | 18,085 | 901.9 |
| All nine · CL | 10,092 | 3,605 / 6,716 | 53.68 | 35.72 | 3,364 | 9,390 | 4,716 | 546 | 0 | 206 | 2,800 | 15,189 | 826.4 |
| All nine · -A | 10,255 | 3,716 / 6,716 | 55.33 | 36.24 | 2,775 | 6,122 | 3,167 | 13 | 0 | 0 | 2,828 | 16,121 | 717.7 |
| All nine · -V | 10,253 | 3,716 / 6,716 | 55.33 | 36.24 | 2,775 | 6,122 | 3,164 | 13 | 0 | 0 | 2,827 | 16,121 | 873.6 |
| All nine · -O | 10,296 | 3,534 / 6,716 | 52.62 | 34.32 | 2,775 | 6,121 | 3,163 | 13 | 0 | 0 | 3,016 | 19,568 | 739.1 |
| All nine · NoV | 10,242 | 3,716 / 6,716 | 55.33 | 36.28 | 2,775 | 6,117 | 3,066 | 12 | 0 | 0 | 2,819 | 15,899 | 826.5 |
| Scale-3 · B | 6,684 | 2,329 / 5,301 | 43.94 | 34.84 | 2,215 | 4,460 | 2,369 | 12 | 0 | 0 | 1,860 | 7,593 | 287.4 |
| Scale-3 · U | 6,656 | 2,337 / 5,301 | 44.09 | 35.11 | 2,224 | 4,464 | 2,369 | 12 | 0 | 0 | 1,854 | 7,621 | 522.2 |
| Scale-3 · P0 | 7,471 | 2,682 / 5,301 | 50.59 | 35.90 | 2,200 | 4,352 | 2,444 | 13 | 0 | 0 | 2,132 | 14,007 | 604.4 |
| Scale-3 · L | 7,500 | 2,810 / 5,301 | 53.01 | 37.47 | 2,200 | 4,352 | 2,442 | 13 | 0 | 0 | 2,026 | 11,457 | 605.4 |
| Scale-3 · C0 | 7,374 | 2,629 / 5,301 | 49.59 | 35.65 | 2,474 | 6,772 | 3,557 | 420 | 0 | 121 | 2,101 | 13,230 | 666.3 |
| Scale-3 · CL | 7,412 | 2,753 / 5,301 | 51.93 | 37.14 | 2,596 | 6,734 | 3,556 | 407 | 0 | 118 | 2,011 | 11,053 | 541.0 |
| Scale-3 · -A | 7,501 | 2,810 / 5,301 | 53.01 | 37.46 | 2,200 | 4,352 | 2,444 | 13 | 0 | 0 | 2,026 | 11,457 | 479.0 |
| Scale-3 · -V | 7,500 | 2,810 / 5,301 | 53.01 | 37.47 | 2,200 | 4,352 | 2,442 | 13 | 0 | 0 | 2,026 | 11,457 | 554.1 |
| Scale-3 · -O | 7,470 | 2,682 / 5,301 | 50.59 | 35.90 | 2,200 | 4,352 | 2,442 | 13 | 0 | 0 | 2,132 | 14,007 | 497.2 |
| Scale-3 · NoV | 7,500 | 2,810 / 5,301 | 53.01 | 37.47 | 2,200 | 4,350 | 2,380 | 12 | 0 | 0 | 2,026 | 11,457 | 505.2 |
| Dev-6 · B | 2,221 | 627 / 1,415 | 44.31 | 28.23 | 570 | 1,788 | 672 | 0 | 0 | 0 | 744 | 2,447 | 115.1 |
| Dev-6 · U | 2,208 | 627 / 1,415 | 44.31 | 28.40 | 574 | 1,789 | 672 | 0 | 0 | 0 | 733 | 2,456 | 252.8 |
| Dev-6 · P0 | 2,828 | 852 / 1,415 | 60.21 | 30.13 | 575 | 1,769 | 722 | 0 | 0 | 0 | 886 | 5,561 | 312.0 |
| Dev-6 · L | 2,753 | 906 / 1,415 | 64.03 | 32.91 | 575 | 1,770 | 722 | 0 | 0 | 0 | 801 | 4,664 | 351.1 |
| Dev-6 · C0 | 2,740 | 785 / 1,415 | 55.48 | 28.65 | 694 | 2,740 | 1,131 | 143 | 0 | 110 | 873 | 4,855 | 235.7 |
| Dev-6 · CL | 2,680 | 852 / 1,415 | 60.21 | 31.79 | 768 | 2,656 | 1,160 | 139 | 0 | 88 | 789 | 4,136 | 285.4 |
| Dev-6 · -A | 2,754 | 906 / 1,415 | 64.03 | 32.90 | 575 | 1,770 | 723 | 0 | 0 | 0 | 802 | 4,664 | 238.7 |
| Dev-6 · -V | 2,753 | 906 / 1,415 | 64.03 | 32.91 | 575 | 1,770 | 722 | 0 | 0 | 0 | 801 | 4,664 | 319.5 |
| Dev-6 · -O | 2,826 | 852 / 1,415 | 60.21 | 30.15 | 575 | 1,769 | 721 | 0 | 0 | 0 | 884 | 5,561 | 241.9 |
| Dev-6 · NoV | 2,742 | 906 / 1,415 | 64.03 | 33.04 | 575 | 1,767 | 686 | 0 | 0 | 0 | 793 | 4,442 | 321.4 |

## Which ablations change the same observed pairs?

A gain is a pair L recovers and P0 misses on production code in the full build. A loss is the reverse. Letters mark removals that erase a gain or restore a loss. A changes the roles, V removes the added contracts and O restores static seed choices. The five buckets from None to Several partition each row. Proof counts pairs with a live proof-linked hit in L. It overlaps the other columns.

Ablations apply across each project. Changing several inputs independently can affect the same pair. These are membership tests and cannot assign sole credit to a particular prompt. See [all overlaps](scale3_contrast_overlap.csv) and [all marginal differences](scale3_contrast_margins.csv).

| Project | Change | Pairs | None | A only | V only | O only | Several | Proof |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | gain | 5 | 0 | 0 | 0 | 5 | 0 | 0 |
| Supervisor | loss | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Lektor | gain | 128 | 0 | 0 | 0 | 128 | 0 | 0 |
| Lektor | loss | 17 | 0 | 0 | 0 | 17 | 0 | 0 |
| Celery | gain | 51 | 0 | 0 | 0 | 51 | 0 | 0 |
| Celery | loss | 31 | 0 | 0 | 0 | 31 | 0 | 0 |
| PyJWT | gain | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| PyJWT | loss | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| DiskCache | gain | 25 | 0 | 0 | 0 | 25 | 0 | 0 |
| DiskCache | loss | 1 | 0 | 0 | 0 | 1 | 0 | 0 |
| Arrow | gain | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Arrow | loss | 1 | 0 | 0 | 0 | 1 | 0 | 0 |
| WTForms | gain | 10 | 0 | 0 | 0 | 10 | 0 | 0 |
| WTForms | loss | 2 | 0 | 0 | 0 | 2 | 0 | 0 |
| Furl | gain | 12 | 3 | 0 | 0 | 8 | 1 | 7 |
| Furl | loss | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Mezzanine | gain | 11 | 0 | 0 | 0 | 11 | 0 | 0 |
| Mezzanine | loss | 3 | 0 | 0 | 0 | 3 | 0 | 0 |

## Safety and coverage

Each flag concerns a coordinate with an observation outside a closed prediction. A zero count means no detected counterexample on this evidence. An open or absent prediction earns no closure credit. The final three columns cover the previously registered escaped coordinates only. The ancestry adjustment is confined to the library build. Raw violations precede that adjustment.

[Safety and repeatability](SCALE3_SAFETY.md) · [Coordinate ledger](scale3_flags.json) · [Paired introductions and resolutions](scale3_risk_deltas.csv) · [Failures outside collapsed controls](scale3_protected_incidents.csv)

| View | Arm | Covered / sites | Closed % | Raw violations | Resolved | Residual | Dead / exits | Silent / checked | Open escapes | Closed escapes | Absent escapes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Full build · production | B | 9,810 / 23,412 | 13.08 | 14 | 0 | 14 | 0 / 4,912 | 0 / 5,179 | 54 | 1 | 5 |
| Full build · production | U | 10,584 / 23,412 | 13.08 | 14 | 0 | 14 | 0 / 4,912 | 0 / 5,179 | 56 | 1 | 3 |
| Full build · production | P0 | 11,212 / 23,412 | 13.69 | 15 | 0 | 15 | 0 / 4,912 | 0 / 5,179 | 48 | 10 | 2 |
| Full build · production | L | 11,262 / 23,412 | 13.69 | 15 | 0 | 15 | 0 / 4,912 | 0 / 5,179 | 49 | 10 | 1 |
| Full build · production | C0 | 10,338 / 23,412 | 21.16 | 638 | 0 | 638 | 0 / 4,912 | 53 / 5,179 | 43 | 11 | 6 |
| Full build · production | CL | 10,351 / 23,412 | 21.19 | 621 | 0 | 621 | 0 / 4,912 | 51 / 5,179 | 44 | 11 | 5 |
| Full build · all files | B | 21,957 / 53,409 | 21.88 | 29 | 0 | 29 | 0 / 11,582 | 0 / 5,195 | 54 | 1 | 5 |
| Full build · all files | U | 26,754 / 53,409 | 21.88 | 29 | 0 | 29 | 0 / 11,582 | 0 / 5,195 | 56 | 1 | 3 |
| Full build · all files | P0 | 27,244 / 53,409 | 22.24 | 30 | 0 | 30 | 0 / 11,582 | 0 / 5,195 | 48 | 10 | 2 |
| Full build · all files | L | 27,262 / 53,409 | 22.23 | 30 | 0 | 30 | 0 / 11,582 | 0 / 5,195 | 49 | 10 | 1 |
| Full build · all files | C0 | 25,427 / 53,409 | 31.71 | 1,027 | 0 | 1,027 | 0 / 11,582 | 53 / 5,195 | 43 | 11 | 6 |
| Full build · all files | CL | 25,408 / 53,409 | 31.67 | 979 | 0 | 979 | 0 / 11,582 | 51 / 5,195 | 44 | 11 | 5 |
| Library build · production | B | 8,150 / 23,412 | 12.99 | 12 | 0 | 12 | 0 / 4,912 | 0 / 5,179 | 50 | 0 | 10 |
| Library build · production | U | 8,200 / 23,412 | 12.99 | 12 | 0 | 12 | 0 / 4,912 | 0 / 5,179 | 50 | 0 | 10 |
| Library build · production | P0 | 9,211 / 23,412 | 13.52 | 17 | 4 | 13 | 0 / 4,912 | 0 / 5,179 | 40 | 13 | 7 |
| Library build · production | L | 9,223 / 23,412 | 13.51 | 17 | 4 | 13 | 0 / 4,912 | 0 / 5,179 | 40 | 14 | 6 |
| Library build · production | C0 | 8,805 / 23,412 | 20.02 | 572 | 9 | 563 | 0 / 4,912 | 231 / 5,179 | 35 | 14 | 11 |
| Library build · production | CL | 8,844 / 23,412 | 20.14 | 555 | 9 | 546 | 0 / 4,912 | 206 / 5,179 | 34 | 16 | 10 |

### Library negatives under two public API assumptions

Inclusive opens all addressable named surfaces. Convention allows uncalled private helpers to remain negative only under its stated public API assumption. Both views evaluate the same solved library graph. External ports and private omissions describe its construction and therefore repeat in the two rows. Read them separately from retained negatives. Strictly nested functions take precedence over the private-name bucket. An empty retained set provides no evidence of useful negative detection.

[All policies and arms](scale3_library_retention.csv) · [Withdrawals](scale3_library_withdrawals.csv) · [Names and reason counts](scale3_library_negative_names.json)

| Library · L | Roots | Externally open | Private omitted | Retained | Nested | Private | Other | False / checked |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | inclusive | 1,050 | 0 | 0 | 0 | 0 | 0 | 0 / 808 |
| Supervisor | convention | 1,050 | 0 | 0 | 0 | 0 | 0 | 0 / 808 |
| Lektor | inclusive | 1,049 | 39 | 0 | 0 | 0 | 0 | 0 / 901 |
| Lektor | convention | 1,049 | 39 | 0 | 0 | 0 | 0 | 0 / 901 |
| Celery | inclusive | 2,702 | 91 | 0 | 0 | 0 | 0 | 0 / 2,384 |
| Celery | convention | 2,702 | 91 | 0 | 0 | 0 | 0 | 0 / 2,384 |
| PyJWT | inclusive | 93 | 13 | 0 | 0 | 0 | 0 | 0 / 102 |
| PyJWT | convention | 93 | 13 | 0 | 0 | 0 | 0 | 0 / 102 |
| DiskCache | inclusive | 214 | 2 | 0 | 0 | 0 | 0 | 0 / 230 |
| DiskCache | convention | 214 | 2 | 0 | 0 | 0 | 0 | 0 / 230 |
| Arrow | inclusive | 172 | 2 | 0 | 0 | 0 | 0 | 0 / 159 |
| Arrow | convention | 172 | 2 | 0 | 0 | 0 | 0 | 0 / 159 |
| WTForms | inclusive | 210 | 8 | 0 | 0 | 0 | 0 | 0 / 211 |
| WTForms | convention | 210 | 8 | 0 | 0 | 0 | 0 | 0 / 211 |
| Furl | inclusive | 126 | 2 | 0 | 0 | 0 | 0 | 0 / 108 |
| Furl | convention | 126 | 2 | 0 | 0 | 0 | 0 | 0 / 108 |
| Mezzanine | inclusive | 522 | 1 | 0 | 0 | 0 | 0 | 0 / 276 |
| Mezzanine | convention | 522 | 1 | 0 | 0 | 0 | 0 | 0 / 276 |

### Named nested functions in the guided library build

Each row partitions the native search into reached, open and initially negative definitions. The five withdrawal columns show the recorded reason when an initial negative becomes unknown. Method means a referenced alternative receiver and predecessor means possible reachability from another withdrawn definition. The recorded reason can cover a case where several hazards apply.

Names include methods of function-local classes. Synthetic child scopes are separated in the [complete inventory](scale3_negative_segments.csv). An initial negative supplies no independent evidence of dead code. The public convention and inclusive columns above are later safety checks on the same published graph.

| Project | Definitions | Reached | Open | Initial | Read | Method | Protocol | External | Predecessor | Retained |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 27 | 0 | 12 | 15 | 15 | 0 | 0 | 0 | 0 | 0 |
| Lektor | 44 | 29 | 15 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Celery | 129 | 16 | 112 | 1 | 0 | 1 | 0 | 0 | 0 | 0 |
| PyJWT | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| DiskCache | 18 | 1 | 17 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Arrow | 1 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| WTForms | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Furl | 3 | 2 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Mezzanine | 26 | 3 | 23 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Project sensitivity

These are signed L minus P0 differences. A negative value for D1 or D5 favors L. The range drops each project once and recomputes the pooled difference. The two-sided paired test swaps both arms within each project in all possible combinations. The last column adjusts across all 207 tests in the [complete family](scale3_inference.csv). Only eight assignments exist on Scale-3. These are development projects selected for their behavior, so the results do not establish generalization.

| Cohort · full production | Measure | Pooled Δ | Project + / = / − | Leave-one range | Extreme / swaps | p | Holm p |
|---|---:|---:|---:|---:|---:|---:|---:|
| All nine | Recall pp | 2.784 | 7 / 1 / 1 | 1.420 to 4.636 | 8 / 512 | 0.0156 | 1.0000 |
| All nine | Witnessed pp | 1.820 | 9 / 0 / 0 | 1.426 to 2.162 | 2 / 512 | 0.0039 | 0.8086 |
| All nine | Joint | 10.000 | 2 / 7 / 0 | 1.000 to 10.000 | 256 / 512 | 0.5000 | 1.0000 |
| All nine | D1 | -189.000 | 1 / 0 / 8 | -194.000 to -108.000 | 6 / 512 | 0.0117 | 1.0000 |
| All nine | D5 | -3,667.000 | 2 / 0 / 7 | -3,727.000 to -1,321.000 | 12 / 512 | 0.0234 | 1.0000 |
| Scale-3 | Recall pp | 2.566 | 3 / 0 / 0 | 0.635 to 5.304 | 2 / 8 | 0.2500 | 1.0000 |
| Scale-3 | Witnessed pp | 1.565 | 3 / 0 / 0 | 0.927 to 1.978 | 2 / 8 | 0.2500 | 1.0000 |
| Scale-3 | Joint | 0.000 | 0 / 3 / 0 | 0.000 to 0.000 | 8 / 8 | 1.0000 | 1.0000 |
| Scale-3 | D1 | -105.000 | 1 / 0 / 2 | -110.000 to -24.000 | 4 / 8 | 0.5000 | 1.0000 |
| Scale-3 | D5 | -2,624.000 | 0 / 0 / 3 | -2,516.000 to -278.000 | 2 / 8 | 0.2500 | 1.0000 |
| Dev-6 | Recall pp | 3.604 | 4 / 1 / 1 | 2.428 to 4.177 | 8 / 64 | 0.1250 | 1.0000 |
| Dev-6 | Witnessed pp | 2.444 | 6 / 0 / 0 | 1.667 to 3.456 | 2 / 64 | 0.0312 | 1.0000 |
| Dev-6 | Joint | 10.000 | 2 / 4 / 0 | 1.000 to 10.000 | 32 / 64 | 0.5000 | 1.0000 |
| Dev-6 | D1 | -84.000 | 0 / 0 / 6 | -83.000 to -49.000 | 2 / 64 | 0.0312 | 1.0000 |
| Dev-6 | D5 | -1,043.000 | 2 / 0 / 4 | -1,103.000 to -489.000 | 12 / 64 | 0.1875 | 1.0000 |

## Resource use

All 286 solves have native process clocks. The treatment timer includes input preparation and downstream measurement. It ends before final validation and saving. The client clock includes the solver. Each column is cumulative and the columns should never be added. The solver wall clock includes runner setup. OS wall time additionally spans interpreter startup, validation, persistence and teardown. Concurrent workloads make elapsed seconds sensitive to scheduling. Deferred counts on K = 200 anchors refer to CPU cutoffs. At K = 512 use the [native worklist reconciliation](scale3_native_worklist.csv) to distinguish the producer ceiling from a CPU cutoff.

The separate OS meter covered 265 of 286 successful launches. Its 5 failed launches used 3716.360 CPU seconds and produced no scores. OS coverage excludes the earlier pre-score input staging errors and the retired pilot. See [launch history](SCALE3_ALIGNMENT.md), [time breakdown](scale3_clocks.csv) and [OS records](scale3_clocks.json).

| Project · full | IR | B CPU s | P0 CPU s | L CPU s | L + export s | L treatment s | L solver wall s | L OS wall s | L peak MiB | L deferred |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 87,399 | 148.49 | 639.97 | 576.93 | 647.97 | 787.64 | 2,178.50 | 3,042.81 | 717.1 | 0 |
| Lektor | 63,940 | 122.39 | 197.86 | 220.91 | 248.31 | 322.27 | 859.02 | 1,296.22 | 386.6 | 0 |
| Celery | 218,902 | 588.78 | 1,128.19 | 1,075.72 | 1,202.01 | 1,535.66 | 4,858.05 | 7,383.88 | 1,337.6 | 0 |
| PyJWT | 13,429 | 14.53 | 71.21 | 71.16 | 78.17 | 94.81 | 259.91 | 367.18 | 119.3 | 0 |
| DiskCache | 28,825 | 57.37 | 180.41 | 196.71 | 223.65 | 254.38 | 905.87 | 1,185.98 | 204.6 | 0 |
| Arrow | 70,785 | 91.71 | 329.64 | 327.21 | 359.08 | 431.00 | 1,573.17 | 2,141.89 | 367.0 | 0 |
| WTForms | 19,516 | 37.85 | 76.70 | 84.71 | 94.13 | 111.86 | 353.98 | 463.98 | 145.6 | 0 |
| Furl | 20,262 | 34.70 | 171.78 | 241.77 | 259.38 | 283.16 | 912.61 | 1,092.62 | 156.1 | 0 |
| Mezzanine | 38,296 | 73.38 | 146.38 | 172.40 | 192.10 | 244.88 | 777.56 | 1,139.91 | 257.8 | 0 |
