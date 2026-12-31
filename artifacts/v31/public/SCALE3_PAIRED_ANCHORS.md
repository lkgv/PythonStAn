# Pyxis 3.1 · S4a · The 36 protected runs

[Registration](SCALE3_S2R_PREFLIGHT.md) · [Reference coverage](SCALE3_CENSUS.md) · [API costs](SCALE3_INFERENCE.md) · [Data](scale3_anchor_results.csv)

**Across the nine development projects, guided analysis recovered 187 additional production call pairs with 33 fewer exports.** Recall increased from 57.21% to 59.99%. The witnessed share of exports increased from 35.10% to 36.92%. L gained 242 pairs and lost 55. Five-hop unwitnessed destinations fell from 22,673 to 19,006. Solver CPU rose from 2,942 to 2,968 seconds.

**The safety criterion fails on the registered engine.** P0 and L exclude observed runtime types at the same 15 production coordinates. Celery accounts for 13 and Lektor for two. The full all-files view includes 30 failures per arm. The library run has 13 residuals after four documented ancestry resolutions. Dev-6 has zero residuals in each scope. No witnessed normal exits were marked dead. Keep all 48 blind projects sealed.

### Where the gain comes from

| Result | Interpretation |
|---|---|
| Scale-3 contributed +136 production hits | Lektor contributed +111, Celery +20 and Supervisor +5. The pooled gain is sensitive to Lektor. |
| Scale-3 stayed at 2,380 joint hits | The two arms recovered exactly the same jointly supported pairs. None of the 123 witness-matching sites with a directed check yielded a verified result. |
| Dev-6 contributed +51 production hits and +10 joint hits | Nine of the new joint pairs have surviving support in Furl. The remaining joint gain is in Arrow. No joint pairs were lost in this scope. |
| Library hits increased by 182 | Joint hits stayed at 2,775, with one gain and one loss. Neither policy retains any negatives under P0 or L. |

### Reading the comparisons

P0 → L compares static selection and roles against the full guided treatment. Both use the protected solver and the same registered refinement limit K = 200. These are all 36 protected P0/L rows across the two builds, a fixed subset of the 286-run matrix. The remaining ablations are needed to isolate individual mechanisms. No additional model calls were required.

Each group pools caller–callee pairs within each project before computing ratios. The first two views use the same solves. The library view removes tests before solving. Do not sum these views. The primary reference is the passing-phase intersection of two CPython 3.12 observers. A missing witness leaves an export unassessed. Witnessed share is a precision proxy.

Joint requires exact native and client support at the same source line. Mono counts sites with one bound, closed exact target and no speculative alternative. D1 and D5 count unwitnessed destinations at observed callers at one and five hops. D5 removes self and direct witnessed neighbors. Residual denotes a closed prediction excluding an observed type after the permitted library ancestry check. Dead counts missed normal exits. Silent counts witnessed functions classified unreachable by the native policy.

## Production in full builds

| Group | Observed | Hits | Gained / lost | Recall % | Exports | Witnessed % | Joint | Mono |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 822 | 694 → 699 | 5 / 0 | 84.43 → 85.04 | 2,056 → 2,050 | 33.75 → 34.10 | 560 → 560 | 1,013 → 1,014 |
| Lektor | 1,365 | 769 → 880 | 128 / 17 | 56.34 → 64.47 | 1,914 → 2,030 | 40.18 → 43.35 | 627 → 627 | 1,043 → 1,043 |
| Celery | 3,114 | 1,435 → 1,455 | 51 / 31 | 46.08 → 46.72 | 4,017 → 3,936 | 35.72 → 36.97 | 1,193 → 1,193 | 2,467 → 2,471 |
| PyJWT | 104 | 84 → 84 | 0 / 0 | 80.77 → 80.77 | 214 → 213 | 39.25 → 39.44 | 81 → 81 | 167 → 168 |
| DiskCache | 303 | 217 → 241 | 25 / 1 | 71.62 → 79.54 | 440 → 427 | 49.32 → 56.44 | 199 → 199 | 108 → 108 |
| Arrow | 170 | 109 → 108 | 0 / 1 | 64.12 → 63.53 | 312 → 299 | 34.94 → 36.12 | 95 → 96 | 200 → 200 |
| WTForms | 248 | 98 → 106 | 10 / 2 | 39.52 → 42.74 | 366 → 366 | 26.78 → 28.96 | 34 → 34 | 169 → 169 |
| Furl | 251 | 190 → 202 | 12 / 0 | 75.70 → 80.48 | 289 → 288 | 65.74 → 70.14 | 123 → 132 | 174 → 174 |
| Mezzanine | 339 | 246 → 254 | 11 / 3 | 72.57 → 74.93 | 1,337 → 1,303 | 18.40 → 19.49 | 188 → 188 | 951 → 951 |
| Scale-3 | 5,301 | 2,898 → 3,034 | 184 / 48 | 54.67 → 57.23 | 7,987 → 8,016 | 36.28 → 37.85 | 2,380 → 2,380 | 4,523 → 4,528 |
| Dev-6 | 1,415 | 944 → 995 | 58 / 7 | 66.71 → 70.32 | 2,958 → 2,896 | 31.91 → 34.36 | 720 → 730 | 1,769 → 1,770 |
| All nine | 6,716 | 3,842 → 4,029 | 242 / 55 | 57.21 → 59.99 | 10,945 → 10,912 | 35.10 → 36.92 | 3,100 → 3,110 | 6,292 → 6,298 |

| Group | Closed | Raw flags | Residual | Tested exits | Dead | Silent | D1 | D5 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 694 → 692 | 0 → 0 | 0 → 0 | 713 | 0 → 0 | 0 → 0 | 546 → 517 | 3,244 → 3,136 |
| Lektor | 509 → 509 | 2 → 2 | 2 → 2 | 862 | 0 → 0 | 0 → 0 | 541 → 546 | 3,988 → 3,818 |
| Celery | 1,282 → 1,282 | 13 → 13 | 13 → 13 | 2,244 | 0 → 0 | 0 → 0 | 1,248 → 1,167 | 9,326 → 6,980 |
| PyJWT | 68 → 68 | 0 → 0 | 0 → 0 | 99 | 0 → 0 | 0 → 0 | 86 → 85 | 314 → 302 |
| DiskCache | 170 → 170 | 0 → 0 | 0 → 0 | 234 | 0 → 0 | 0 → 0 | 173 → 138 | 1,158 → 1,218 |
| Arrow | 65 → 65 | 0 → 0 | 0 → 0 | 159 | 0 → 0 | 0 → 0 | 121 → 113 | 557 → 371 |
| WTForms | 149 → 149 | 0 → 0 | 0 → 0 | 214 | 0 → 0 | 0 → 0 | 167 → 158 | 236 → 242 |
| Furl | 65 → 65 | 0 → 0 | 0 → 0 | 109 | 0 → 0 | 0 → 0 | 65 → 53 | 974 → 617 |
| Mezzanine | 204 → 204 | 0 → 0 | 0 → 0 | 278 | 0 → 0 | 0 → 0 | 316 → 297 | 2,876 → 2,322 |
| Scale-3 | 2,485 → 2,483 | 15 → 15 | 15 → 15 | 3,819 | 0 → 0 | 0 → 0 | 2,335 → 2,230 | 16,558 → 13,934 |
| Dev-6 | 721 → 721 | 0 → 0 | 0 → 0 | 1,093 | 0 → 0 | 0 → 0 | 928 → 844 | 6,115 → 5,072 |
| All nine | 3,206 → 3,204 | 15 → 15 | 15 → 15 | 4,912 | 0 → 0 | 0 → 0 | 3,263 → 3,074 | 22,673 → 19,006 |

## All files in full builds

| Group | Observed | Hits | Gained / lost | Recall % | Exports | Witnessed % | Joint | Mono |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 5,756 | 4,377 → 4,382 | 5 / 0 | 76.04 → 76.13 | 7,975 → 7,969 | 54.88 → 54.99 | 2,361 → 2,361 | 2,031 → 2,032 |
| Lektor | 2,247 | 1,116 → 1,227 | 128 / 17 | 49.67 → 54.61 | 2,692 → 2,812 | 41.46 → 43.63 | 959 → 959 | 1,485 → 1,485 |
| Celery | 10,311 | 3,594 → 3,614 | 51 / 31 | 34.86 → 35.05 | 11,876 → 11,795 | 30.26 → 30.64 | 2,867 → 2,867 | 4,827 → 4,831 |
| PyJWT | 675 | 647 → 647 | 0 / 0 | 95.85 → 95.85 | 1,105 → 1,104 | 58.55 → 58.61 | 643 → 643 | 564 → 565 |
| DiskCache | 950 | 660 → 684 | 25 / 1 | 69.47 → 72.00 | 1,468 → 1,455 | 44.96 → 47.01 | 589 → 589 | 870 → 870 |
| Arrow | 1,215 | 530 → 529 | 0 / 1 | 43.62 → 43.54 | 965 → 952 | 54.92 → 55.57 | 515 → 516 | 465 → 465 |
| WTForms | 1,035 | 420 → 428 | 11 / 3 | 40.58 → 41.35 | 1,313 → 1,315 | 31.99 → 32.55 | 223 → 223 | 370 → 370 |
| Furl | 651 | 471 → 483 | 12 / 0 | 72.35 → 74.19 | 744 → 743 | 63.31 → 65.01 | 299 → 308 | 419 → 419 |
| Mezzanine | 509 | 327 → 335 | 11 / 3 | 64.24 → 65.82 | 1,509 → 1,475 | 21.67 → 22.71 | 248 → 248 | 1,041 → 1,041 |
| Scale-3 | 18,314 | 9,087 → 9,223 | 184 / 48 | 49.62 → 50.36 | 22,543 → 22,576 | 40.31 → 40.85 | 6,187 → 6,187 | 8,343 → 8,348 |
| Dev-6 | 5,035 | 3,055 → 3,106 | 59 / 8 | 60.68 → 61.69 | 7,104 → 7,044 | 43.00 → 44.09 | 2,517 → 2,527 | 3,729 → 3,730 |
| All nine | 23,349 | 12,142 → 12,329 | 243 / 56 | 52.00 → 52.80 | 29,647 → 29,620 | 40.96 → 41.62 | 8,704 → 8,714 | 12,072 → 12,078 |

| Group | Closed | Raw flags | Residual | Tested exits | Dead | Silent | D1 | D5 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 3,617 → 3,615 | 0 → 0 | 0 → 0 | 2,551 | 0 → 0 | 0 → 0 | 2,626 → 2,589 | 20,281 → 19,030 |
| Lektor | 1,013 → 1,013 | 3 → 3 | 3 → 3 | 1,314 | 0 → 0 | 0 → 0 | 758 → 765 | 5,718 → 5,356 |
| Celery | 4,420 → 4,420 | 27 → 27 | 27 → 27 | 4,969 | 0 → 0 | 0 → 0 | 4,259 → 4,178 | 24,233 → 20,128 |
| PyJWT | 483 → 483 | 0 → 0 | 0 → 0 | 340 | 0 → 0 | 0 → 0 | 382 → 381 | 2,729 → 2,591 |
| DiskCache | 481 → 481 | 0 → 0 | 0 → 0 | 503 | 0 → 0 | 0 → 0 | 396 → 360 | 3,745 → 3,523 |
| Arrow | 786 → 786 | 0 → 0 | 0 → 0 | 803 | 0 → 0 | 0 → 0 | 327 → 319 | 3,445 → 2,839 |
| WTForms | 498 → 498 | 0 → 0 | 0 → 0 | 523 | 0 → 0 | 0 → 0 | 677 → 668 | 1,921 → 1,956 |
| Furl | 231 → 231 | 0 → 0 | 0 → 0 | 203 | 0 → 0 | 0 → 0 | 196 → 184 | 2,326 → 1,733 |
| Mezzanine | 347 → 347 | 0 → 0 | 0 → 0 | 376 | 0 → 0 | 0 → 0 | 370 → 351 | 3,699 → 2,993 |
| Scale-3 | 9,050 → 9,048 | 30 → 30 | 30 → 30 | 8,834 | 0 → 0 | 0 → 0 | 7,643 → 7,532 | 50,232 → 44,514 |
| Dev-6 | 2,826 → 2,826 | 0 → 0 | 0 → 0 | 2,748 | 0 → 0 | 0 → 0 | 2,348 → 2,263 | 17,865 → 15,635 |
| All nine | 11,876 → 11,874 | 30 → 30 | 30 → 30 | 11,582 | 0 → 0 | 0 → 0 | 9,991 → 9,795 | 68,097 → 60,149 |

## Production in library builds

| Group | Observed | Hits | Gained / lost | Recall % | Exports | Witnessed % | Joint | Mono |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 822 | 625 → 629 | 5 / 1 | 76.03 → 76.52 | 1,807 → 1,809 | 34.59 → 34.77 | 559 → 559 | 1,009 → 1,009 |
| Lektor | 1,365 | 767 → 875 | 125 / 17 | 56.19 → 64.10 | 1,904 → 2,017 | 40.28 → 43.38 | 624 → 624 | 1,038 → 1,038 |
| Celery | 3,114 | 1,290 → 1,306 | 59 / 43 | 41.43 → 41.94 | 3,760 → 3,674 | 34.31 → 35.55 | 1,017 → 1,017 | 2,305 → 2,305 |
| PyJWT | 104 | 84 → 84 | 0 / 0 | 80.77 → 80.77 | 207 → 206 | 40.58 → 40.78 | 81 → 81 | 167 → 168 |
| DiskCache | 303 | 168 → 197 | 34 / 5 | 55.45 → 65.02 | 352 → 344 | 47.73 → 57.27 | 120 → 120 | 108 → 108 |
| Arrow | 170 | 96 → 95 | 0 / 1 | 56.47 → 55.88 | 309 → 279 | 31.07 → 34.05 | 73 → 74 | 194 → 194 |
| WTForms | 248 | 94 → 102 | 10 / 2 | 37.90 → 41.13 | 363 → 363 | 25.90 → 28.10 | 28 → 28 | 170 → 170 |
| Furl | 251 | 166 → 173 | 21 / 14 | 66.14 → 68.92 | 262 → 256 | 63.36 → 67.58 | 84 → 84 | 182 → 182 |
| Mezzanine | 339 | 244 → 255 | 14 / 3 | 71.98 → 75.22 | 1,335 → 1,305 | 18.28 → 19.54 | 189 → 188 | 948 → 948 |
| Scale-3 | 5,301 | 2,682 → 2,810 | 189 / 61 | 50.59 → 53.01 | 7,471 → 7,500 | 35.90 → 37.47 | 2,200 → 2,200 | 4,352 → 4,352 |
| Dev-6 | 1,415 | 852 → 906 | 79 / 25 | 60.21 → 64.03 | 2,828 → 2,753 | 30.13 → 32.91 | 575 → 575 | 1,769 → 1,770 |
| All nine | 6,716 | 3,534 → 3,716 | 268 / 86 | 52.62 → 55.33 | 10,299 → 10,253 | 34.31 → 36.24 | 2,775 → 2,775 | 6,121 → 6,122 |

| Group | Closed | Raw flags | Residual | Tested exits | Dead | Silent | D1 | D5 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 694 → 692 | 0 → 0 | 0 → 0 | 713 | 0 → 0 | 0 → 0 | 446 → 414 | 2,354 → 2,265 |
| Lektor | 506 → 506 | 2 → 2 | 2 → 2 | 862 | 0 → 0 | 0 → 0 | 531 → 535 | 3,974 → 3,783 |
| Celery | 1,244 → 1,244 | 11 → 11 | 11 → 11 | 2,244 | 0 → 0 | 0 → 0 | 1,155 → 1,077 | 7,679 → 5,409 |
| PyJWT | 70 → 70 | 4 → 4 | 0 → 0 | 99 | 0 → 0 | 0 → 0 | 79 → 78 | 301 → 290 |
| DiskCache | 170 → 170 | 0 → 0 | 0 → 0 | 234 | 0 → 0 | 0 → 0 | 143 → 108 | 726 → 848 |
| Arrow | 66 → 66 | 0 → 0 | 0 → 0 | 159 | 0 → 0 | 0 → 0 | 114 → 106 | 555 → 366 |
| WTForms | 149 → 149 | 0 → 0 | 0 → 0 | 214 | 0 → 0 | 0 → 0 | 167 → 158 | 223 → 229 |
| Furl | 64 → 64 | 0 → 0 | 0 → 0 | 109 | 0 → 0 | 0 → 0 | 63 → 51 | 793 → 508 |
| Mezzanine | 203 → 203 | 0 → 0 | 0 → 0 | 278 | 0 → 0 | 0 → 0 | 320 → 300 | 2,963 → 2,423 |
| Scale-3 | 2,444 → 2,442 | 13 → 13 | 13 → 13 | 3,819 | 0 → 0 | 0 → 0 | 2,132 → 2,026 | 14,007 → 11,457 |
| Dev-6 | 722 → 722 | 4 → 4 | 0 → 0 | 1,093 | 0 → 0 | 0 → 0 | 886 → 801 | 5,561 → 4,664 |
| All nine | 3,166 → 3,164 | 17 → 17 | 13 → 13 | 4,912 | 0 → 0 | 0 → 0 | 3,018 → 2,827 | 19,568 → 16,121 |

## Retention under both library policies

Convention allows a private helper to remain outside the externally callable surface in a sealed module. Inclusive opens every addressable named function. Truly nested functions can still retain a negative under either policy. The controlled tests passed for all four dead fixtures. A zero real-world silence count with no retained negatives gives no evidence of useful dead-code detection.

| Project | Convention retained | Silent | Inclusive retained | Silent |
|---|---:|---:|---:|---:|
| Supervisor | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| Lektor | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| Celery | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| PyJWT | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| DiskCache | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| Arrow | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| WTForms | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| Furl | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| Mezzanine | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |

## Resource use and query budgets

Solver seconds measure process CPU during the native solver. The larger treatment timer also includes preparation, client extraction and measurement. It stops before final validation and persistence. Both include shared work. Outside K counts eligible descriptors excluded by the cap. Deferred counts scheduled descriptors not visited before the deadline. Every anchor finished its scheduled visits. The remaining eligible population is large enough to test scarcity. These are single observations under concurrent load.

| Group | Full solver s | Full treatment s | Outside K | Deferred | Library solver s | Library treatment s | Outside K | Deferred |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 639.97 → 576.93 | 826.91 → 787.64 | 26,121 → 26,121 | 0 → 0 | 176.07 → 174.56 | 244.58 → 255.83 | 7,557 → 7,557 | 0 → 0 |
| Lektor | 197.86 → 220.91 | 306.55 → 322.27 | 13,627 → 13,627 | 0 → 0 | 165.83 → 175.02 | 236.21 → 243.31 | 8,609 → 8,609 | 0 → 0 |
| Celery | 1,128.19 → 1,075.72 | 1,589.24 → 1,535.66 | 60,644 → 60,644 | 0 → 0 | 262.48 → 255.83 | 450.10 → 438.91 | 20,131 → 20,131 | 0 → 0 |
| PyJWT | 71.21 → 71.16 | 97.96 → 94.81 | 3,273 → 3,273 | 0 → 0 | 32.18 → 37.35 | 40.48 → 44.65 | 597 → 597 | 0 → 0 |
| DiskCache | 180.41 → 196.71 | 238.38 → 254.38 | 5,869 → 5,869 | 0 → 0 | 24.57 → 37.16 | 40.88 → 47.61 | 1,204 → 1,204 | 0 → 0 |
| Arrow | 329.64 → 327.21 | 437.49 → 431.00 | 7,325 → 7,325 | 0 → 0 | 57.04 → 61.78 | 75.11 → 80.73 | 983 → 983 | 0 → 0 |
| WTForms | 76.70 → 84.71 | 104.49 → 111.86 | 4,508 → 4,508 | 0 → 0 | 40.61 → 42.79 | 49.58 → 51.38 | 1,364 → 1,364 | 0 → 0 |
| Furl | 171.78 → 241.77 | 219.35 → 283.16 | 1,226 → 1,226 | 0 → 0 | 29.86 → 35.51 | 35.74 → 41.68 | 561 → 561 | 0 → 0 |
| Mezzanine | 146.38 → 172.40 | 209.01 → 244.88 | 8,307 → 8,307 | 0 → 0 | 127.74 → 136.53 | 182.51 → 185.03 | 6,602 → 6,602 | 0 → 0 |
| Scale-3 | 1,966.03 → 1,873.56 | 2,722.70 → 2,645.57 | 100,392 → 100,392 | 0 → 0 | 604.39 → 605.42 | 930.90 → 938.05 | 36,297 → 36,297 | 0 → 0 |
| Dev-6 | 976.12 → 1,093.96 | 1,306.69 → 1,420.09 | 30,508 → 30,508 | 0 → 0 | 312.01 → 351.12 | 424.29 → 451.08 | 11,311 → 11,311 | 0 → 0 |
| All nine | 2,942.15 → 2,967.51 | 4,029.39 → 4,065.66 | 130,900 → 130,900 | 0 → 0 | 916.39 → 956.54 | 1,355.20 → 1,389.13 | 47,608 → 47,608 | 0 → 0 |

## Comparing the same production graphs against the archive

The archived and passing-phase observations have different coverage. A gain in one reference need not have an equal gain in the other. The previous Dev-6 headline used the 1,412-pair archived denominator. The registered CPython reference has 1,415 production pairs in those six projects.

| Group | Archive | Hits | Recall % | Joint hits | CPython | CPython hits |
|---|---:|---:|---:|---:|---:|---:|
| Supervisor | 1,337 | 831 → 839 | 62.15 → 62.75 | 651 → 651 | 822 | 694 → 699 |
| Lektor | 1,813 | 845 → 957 | 46.61 → 52.79 | 700 → 700 | 1,365 | 769 → 880 |
| Celery | 4,428 | 1,607 → 1,630 | 36.29 → 36.81 | 1,351 → 1,351 | 3,114 | 1,435 → 1,455 |
| PyJWT | 103 | 85 → 85 | 82.52 → 82.52 | 82 → 82 | 104 | 84 → 84 |
| DiskCache | 267 | 201 → 206 | 75.28 → 77.15 | 193 → 193 | 303 | 217 → 241 |
| Arrow | 170 | 109 → 108 | 64.12 → 63.53 | 95 → 96 | 170 | 109 → 108 |
| WTForms | 282 | 124 → 132 | 43.97 → 46.81 | 34 → 34 | 248 | 98 → 106 |
| Furl | 251 | 190 → 202 | 75.70 → 80.48 | 123 → 132 | 251 | 190 → 202 |
| Mezzanine | 339 | 246 → 254 | 72.57 → 74.93 | 188 → 188 | 339 | 246 → 254 |
| Scale-3 | 7,578 | 3,283 → 3,426 | 43.32 → 45.21 | 2,702 → 2,702 | 5,301 | 2,898 → 3,034 |
| Dev-6 | 1,412 | 955 → 987 | 67.63 → 69.90 | 715 → 725 | 1,415 | 944 → 995 |
| All nine | 8,990 | 4,238 → 4,413 | 47.14 → 49.09 | 3,417 → 3,427 | 6,716 | 3,842 → 4,029 |

## First-choice agreement in the full build

The static selector chooses a single target and can break a score tie using inheritance. L may abstain or keep up to three alternatives. A seen site has an aligned runtime expression. A menu hit needs at least one matching target among up to 20 options. Same head divides first-choice agreement by nonempty replies. Static misses condition on the menu containing a witnessed option that the static choice misses. Lost counts witnessed static successes that L misses with every choice.

- On the 1,059 answered multi-option menus, L agreed with the static choice at 704 sites (66.48%). Its first choice matched the first displayed option 29.93% of the time. This does not identify a causal position effect.
- At 208 recoverable static misses, L's first selection matched at 143 (68.75%) and any selection matched at 154 (74.04%). Using the raw first rank before the tie-break changes the denominator to 220, with 154 first-choice and 165 any-choice matches.
- These are decision-level results. A correct nomination can still fail the verifier, lack a unique IR anchor or fall outside the seed budget. An existing edge can also cover the target independently.

| Group | Offers | Seen | Menu hits | Site % | Same head / replies | Same % | Static misses | First rescue | Any rescue | Lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 1,155 | 235 | 234 | 99.57 | 821 / 877 | 93.61 | 6 | 3 | 3 | 3 |
| Lektor | 725 | 327 | 327 | 100.00 | 449 / 480 | 93.54 | 23 | 14 | 16 | 6 |
| Celery | 2,057 | 649 | 635 | 97.84 | 1,110 / 1,282 | 86.58 | 92 | 64 | 67 | 10 |
| PyJWT | 4 | 3 | 3 | 100.00 | 0 / 2 | 0.00 | 3 | 2 | 2 | 0 |
| DiskCache | 103 | 82 | 82 | 100.00 | 45 / 88 | 51.14 | 34 | 34 | 34 | 4 |
| Arrow | 116 | 43 | 43 | 100.00 | 69 / 69 | 100.00 | 10 | 0 | 3 | 0 |
| WTForms | 97 | 73 | 73 | 100.00 | 79 / 88 | 89.77 | 10 | 4 | 5 | 4 |
| Furl | 47 | 38 | 36 | 94.74 | 15 / 38 | 39.47 | 21 | 21 | 21 | 0 |
| Mezzanine | 263 | 78 | 78 | 100.00 | 176 / 195 | 90.26 | 9 | 1 | 3 | 3 |
| Scale-3 | 3,937 | 1,211 | 1,196 | 98.76 | 2,380 / 2,639 | 90.19 | 121 | 81 | 86 | 19 |
| Dev-6 | 630 | 317 | 315 | 99.37 | 384 / 480 | 80.00 | 87 | 62 | 68 | 11 |
| All nine | 4,567 | 1,528 | 1,511 | 98.89 | 2,764 / 3,119 | 88.62 | 208 | 143 | 154 | 30 |

## Two-hop proposals and the native gate in the full build

Match requires a nomination overlapping at least one exact expression witness. Visited and verified restrict those matches to a logged directed visit and a successful check in any phase. Live requires a matching surviving dispatch at the same statement. A correct observed target does not establish the complete set or rule out mutation. Dev-6 has only its locked subset of expression observations.

For the three large projects, 184 of 205 witnessed questions had a matching proposal. Only 123 such questions reached a directed gate. In Supervisor, all 27 visited matches stopped at the same repository-wide check on names affecting method resolution order. These are site counts. Repeated visits are metered separately.

| Project | Questions | Nominations | Witnessed | Match | Visited | Verified | Live |
|---|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 403 | 370 | 35 | 33 | 27 | 0 | 0 |
| Lektor | 129 | 101 | 62 | 61 | 42 | 0 | 0 |
| Celery | 372 | 340 | 108 | 90 | 54 | 0 | 0 |
| PyJWT | 4 | 4 | 0 | 0 | 0 | 0 | 0 |
| DiskCache | 78 | 75 | 44 | 42 | 16 | 0 | 0 |
| Arrow | 30 | 13 | 8 | 8 | 8 | 0 | 0 |
| WTForms | 9 | 9 | 8 | 7 | 4 | 0 | 0 |
| Furl | 43 | 43 | 27 | 27 | 24 | 17 | 14 |
| Mezzanine | 2 | 1 | 0 | 0 | 0 | 0 | 0 |

## Reproduction

Run the [offline replay](../../../scripts/replay_v3_1.sh) with Python 3.12. It checks the source manifest, the request lock and published measurements, without calling a provider. The primary scores retain separate observed-pair indices for each project and each view.

- [Paired measurements](scale3_paired_anchors.json) and [pooled counts and denominators](scale3_anchor_results.csv)
- [Selection and retrieval](scale3_selection.csv) and [nomination counts](scale3_nomination_checks.csv)
- [Anonymous nomination comparisons](scale3_nominations.json) and [gate decisions on matching sites](scale3_nomination_verdicts.csv)
- [DynMicro gate](SCALE3_S2R_PREFLIGHT.md) and [research notebook](../../RESEARCH_NOTEBOOK.md)
