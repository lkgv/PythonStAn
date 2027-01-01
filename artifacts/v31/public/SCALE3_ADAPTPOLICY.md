# Pyxis 3.1 · Track A · AdaptPolicy and provenance

[Registration](SCALE3_REGISTRATION.md) · [Independent controls](SCALE3_PRIMARY_REPORT.md) · [Operating points](scale3_curves.csv)

Three schedulers share L's seed choices, contract requests and baseline eligibility list within each project and build. **Uniform** uses the native order without role guidance. **−A** orders by static topology. **L** uses the decoded roles. The U baseline in the main table has different inputs. This comparison measures scheduling and the associated role policy together. The separate frame comparison below changes only provenance splitting.

There are 108 measured scheduler points, including the twelve matches already present in the primary matrix. Every cap in a scheduler uses a prefix of the next cap's order. K is per project, so K = 16 permits up to 48 scheduled descriptors across the three projects. No additional model calls enter the sweep. Oversized roots are excluded before taking a prefix.

A **critical** descriptor belongs to a builder or router under the specified policy. Both counts descriptors on which the two policies agree about criticality. Shared scopes counts their distinct source scopes. Either counts the union. These are scheduling hypotheses. There is no labeled oracle for importance.

| Project | Build | Eligible | Oversize | Static critical | Model critical | Both | Shared scopes | Either |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | full | 26,321 | 5,056 | 4,057 | 4,095 | 3,198 | 300 | 4,954 |
| Lektor | full | 13,827 | 3,754 | 4,034 | 4,118 | 3,303 | 345 | 4,849 |
| Celery | full | 60,844 | 12,085 | 8,753 | 9,728 | 7,148 | 764 | 11,333 |
| Supervisor | library | 7,757 | 3,266 | 4,100 | 4,128 | 3,233 | 300 | 4,995 |
| Lektor | library | 8,809 | 1,792 | 4,045 | 4,128 | 3,313 | 345 | 4,860 |
| Celery | library | 20,331 | 5,017 | 8,835 | 9,850 | 7,229 | 764 | 11,456 |

![Budget curves on the full build](scale3_sweep.svg)

The full-build production curves have the same 3,034 witnessed exports and 13,934 unwitnessed five-hop destinations at all 18 points. The entire shift in observed share comes from one additional export at three points. The largest separation in joint exact recovery is nine observed pairs at K = 64. Static and model schedules both reach that higher level.

## Reading the comparisons

- R is observed recall and W is the percentage of exported pairs with a witness. Joint counts observed pairs with line-coincident native and client exact support. D5 counts unwitnessed five-hop destinations at observed callers after removing self and witnessed direct neighbors. Lower D5 is better.
- Each point pools counts and solver process seconds. A rival dominates only if it spends no more solver CPU and does at least as well on both R and W, with one strict improvement. Frontier compares all 18 pooled operating points in that view. Same K compares the three policies at the same cap. Timing is a single observation under concurrent load. Treat small clock-only differences cautiously.
- Local ms sums the native budget timer, including work outside individual evaluations. Truncations and watchdog events can coincide. Visits identify descriptors, and evaluations include repeated calls. A consumer can be visited without direct evaluation. Shared seen and evaluated count distinct descriptors considered critical by both role definitions. Deferred here means shared descriptors still unseen, including those outside K. Untouched scopes have no visited shared descriptor.
- The tight-budget role table sums descriptor opportunities across K = 16, 32 and 64. It counts each solve independently. Joint, static-only, model-only and other partition the eligible population. Both counts evaluations with both cut and watchdog flags. Always flagged counts directly evaluated descriptors for which every evaluation had at least one flag.
- Marginal gains pool the new and lost witnessed pairs versus the preceding cap. Ratios are left blank when the measured denominator did not increase. An improvement at a larger K can include losses. The project tables give signed differences at a fixed K, with W in percentage points.

### What happened to each selected descriptor at K = 512?

K limits the selected prefix. The native router then keeps at most 250 producer groups. That second limit withheld 399 descriptors across the eighteen K = 512 treatments. The table separates those omissions from any issued descriptors left unvisited at the CPU cutoff. One visit can reuse a previous result.

The legacy field `deadline` in the frozen tables counts all selected but unvisited descriptors. Use [the reconciliation for all 268 local treatments](scale3_native_worklist.csv) to distinguish the two causes. The [accounting amendment](SCALE3_WORKLIST.md) records the first failed attempt and the recovery rule.

| Project | Build | Arm | Outside K | Selected | Withheld | Issued | Visited | CPU deferred |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | full | Uniform | 25809 | 512 | 54 | 458 | 458 | 0 |
| Supervisor | full | -A | 25809 | 512 | 0 | 512 | 512 | 0 |
| Supervisor | full | L | 25809 | 512 | 0 | 512 | 512 | 0 |
| Supervisor | library | Uniform | 7245 | 512 | 7 | 505 | 505 | 0 |
| Supervisor | library | -A | 7245 | 512 | 27 | 485 | 485 | 0 |
| Supervisor | library | L | 7245 | 512 | 40 | 472 | 472 | 0 |
| Lektor | full | Uniform | 13315 | 512 | 12 | 500 | 500 | 0 |
| Lektor | full | -A | 13315 | 512 | 55 | 457 | 457 | 0 |
| Lektor | full | L | 13315 | 512 | 14 | 498 | 498 | 0 |
| Lektor | library | Uniform | 8297 | 512 | 0 | 512 | 512 | 0 |
| Lektor | library | -A | 8297 | 512 | 72 | 440 | 440 | 0 |
| Lektor | library | L | 8297 | 512 | 20 | 492 | 492 | 0 |
| Celery | full | Uniform | 60332 | 512 | 29 | 483 | 483 | 0 |
| Celery | full | -A | 60332 | 512 | 8 | 504 | 504 | 0 |
| Celery | full | L | 60332 | 512 | 22 | 490 | 490 | 0 |
| Celery | library | Uniform | 19819 | 512 | 38 | 474 | 474 | 0 |
| Celery | library | -A | 19819 | 512 | 0 | 512 | 512 | 0 |
| Celery | library | L | 19819 | 512 | 1 | 511 | 511 | 0 |

## Full build · production

| Arm / K | Hits | R % | W % | Joint | D5 | CPU s | Hits / s | Frontier | Same K | Same-K wins over |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Uniform / 16 | 3,034 | 57.234 | 37.849 | 2,371 | 13,934 | 1,860.00 | 1.6312 | no | no | — |
| -A / 16 | 3,034 | 57.234 | 37.849 | 2,372 | 13,934 | 1,537.19 | 1.9737 | no | no | Uniform |
| L / 16 | 3,034 | 57.234 | 37.849 | 2,372 | 13,934 | 1,411.62 | 2.1493 | no | yes | Uniform, -A |
| Uniform / 32 | 3,034 | 57.234 | 37.849 | 2,371 | 13,934 | 1,689.76 | 1.7955 | no | no | — |
| -A / 32 | 3,034 | 57.234 | 37.849 | 2,372 | 13,934 | 1,312.64 | 2.3114 | no | no | Uniform |
| L / 32 | 3,034 | 57.234 | 37.849 | 2,372 | 13,934 | 1,251.18 | 2.4249 | no | yes | Uniform, -A |
| Uniform / 64 | 3,034 | 57.234 | 37.849 | 2,371 | 13,934 | 1,397.93 | 2.1704 | no | no | — |
| -A / 64 | 3,034 | 57.234 | 37.849 | 2,380 | 13,934 | 1,184.29 | 2.5619 | yes | yes | Uniform, L |
| L / 64 | 3,034 | 57.234 | 37.849 | 2,380 | 13,934 | 1,189.09 | 2.5515 | no | no | Uniform |
| Uniform / 128 | 3,034 | 57.234 | 37.849 | 2,380 | 13,934 | 1,522.53 | 1.9927 | no | no | — |
| -A / 128 | 3,034 | 57.234 | 37.849 | 2,380 | 13,934 | 1,357.88 | 2.2344 | no | yes | Uniform, L |
| L / 128 | 3,034 | 57.234 | 37.849 | 2,380 | 13,934 | 1,517.19 | 1.9997 | no | no | Uniform |
| Uniform / 200 | 3,034 | 57.234 | 37.849 | 2,380 | 13,934 | 2,153.53 | 1.4088 | no | no | — |
| -A / 200 | 3,034 | 57.234 | 37.845 | 2,380 | 13,934 | 1,444.64 | 2.1002 | no | yes | — |
| L / 200 | 3,034 | 57.234 | 37.849 | 2,380 | 13,934 | 1,873.56 | 1.6194 | no | yes | Uniform |
| Uniform / 512 | 3,034 | 57.234 | 37.845 | 2,380 | 13,934 | 1,676.18 | 1.8101 | no | no | — |
| -A / 512 | 3,034 | 57.234 | 37.845 | 2,380 | 13,934 | 1,549.41 | 1.9582 | no | yes | Uniform |
| L / 512 | 3,034 | 57.234 | 37.849 | 2,380 | 13,934 | 1,814.24 | 1.6723 | no | yes | — |

### Query work

| Arm / K | Visited / plan | Outside | Evals | Local ms | Cuts | Watchdog | Shared seen | Evaluated | Deferred | Untouched scopes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Uniform / 16 | 48 / 48 | 100,944 | 48 | 306,925.0 | 43 | 12 | 16 | 16 | 13,633 | 1,394 |
| -A / 16 | 48 / 48 | 100,944 | 48 | 8,241.0 | 47 | 14 | 33 | 33 | 13,616 | 1,381 |
| L / 16 | 48 / 48 | 100,944 | 48 | 7,492.0 | 47 | 9 | 34 | 34 | 13,615 | 1,381 |
| Uniform / 32 | 96 / 96 | 100,896 | 96 | 311,215.0 | 90 | 25 | 33 | 33 | 13,616 | 1,382 |
| -A / 32 | 96 / 96 | 100,896 | 96 | 15,249.0 | 94 | 24 | 68 | 68 | 13,581 | 1,355 |
| L / 32 | 96 / 96 | 100,896 | 96 | 16,394.0 | 95 | 13 | 67 | 67 | 13,582 | 1,358 |
| Uniform / 64 | 192 / 192 | 100,800 | 193 | 301,113.0 | 186 | 40 | 60 | 60 | 13,589 | 1,362 |
| -A / 64 | 192 / 192 | 100,800 | 192 | 89,924.0 | 190 | 37 | 154 | 154 | 13,495 | 1,308 |
| L / 64 | 192 / 192 | 100,800 | 192 | 73,658.0 | 191 | 32 | 149 | 149 | 13,500 | 1,308 |
| Uniform / 128 | 384 / 384 | 100,608 | 387 | 428,847.0 | 372 | 90 | 134 | 134 | 13,515 | 1,314 |
| -A / 128 | 384 / 384 | 100,608 | 384 | 98,226.0 | 382 | 64 | 302 | 302 | 13,347 | 1,234 |
| L / 128 | 384 / 384 | 100,608 | 384 | 175,066.0 | 383 | 61 | 295 | 295 | 13,354 | 1,237 |
| Uniform / 200 | 600 / 600 | 100,392 | 603 | 629,748.0 | 588 | 157 | 215 | 215 | 13,434 | 1,274 |
| -A / 200 | 600 / 600 | 100,392 | 600 | 193,868.0 | 598 | 98 | 457 | 457 | 13,192 | 1,167 |
| L / 200 | 600 / 600 | 100,392 | 600 | 266,418.0 | 599 | 121 | 442 | 442 | 13,207 | 1,174 |
| Uniform / 512 | 1,441 / 1,536 | 99,456 | 1,441 | 392,707.0 | 1,428 | 424 | 461 | 461 | 13,188 | 1,169 |
| -A / 512 | 1,473 / 1,536 | 99,456 | 1,473 | 335,101.0 | 1,425 | 250 | 1,193 | 1,193 | 12,456 | 944 |
| L / 512 | 1,500 / 1,536 | 99,456 | 1,500 | 395,098.0 | 1,435 | 271 | 1,157 | 1,157 | 12,492 | 964 |

### Role coverage at tight budgets

| Arm · K ≤ 64 | Roles | Planned | Visits | Direct | Evals | Repeats | Both | Always flagged | Local s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Uniform | joint | 109 | 109 | 109 | 109 | 0 | 31 | 109 | 18.0726 |
| Uniform | static_only | 44 | 44 | 44 | 44 | 0 | 21 | 44 | 10.7349 |
| Uniform | model_only | 40 | 40 | 40 | 40 | 0 | 3 | 37 | 6.2708 |
| Uniform | other | 143 | 143 | 143 | 144 | 1 | 20 | 131 | 20.2966 |
| -A | joint | 255 | 255 | 255 | 255 | 0 | 49 | 255 | 33.1764 |
| -A | static_only | 81 | 81 | 81 | 81 | 0 | 26 | 76 | 16.3289 |
| -A | model_only | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0000 |
| -A | other | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0000 |
| L | joint | 250 | 250 | 250 | 250 | 0 | 49 | 250 | 34.6840 |
| L | static_only | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0000 |
| L | model_only | 86 | 86 | 86 | 86 | 0 | 5 | 83 | 14.0155 |
| L | other | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0000 |

### Marginal gains

| Arm | Step | Extra visits | Gains | Losses | Δ hits | Δ joint | Δ CPU s | Δ hits / extra visit | Δ hits / extra s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Uniform | 16 → 32 | 48 | 0 | 0 | +0 | +0 | -170.24 | 0.0000 | — |
| Uniform | 32 → 64 | 96 | 0 | 0 | +0 | +0 | -291.83 | 0.0000 | — |
| Uniform | 64 → 128 | 192 | 0 | 0 | +0 | +9 | +124.60 | 0.0000 | 0.0000 |
| Uniform | 128 → 200 | 216 | 0 | 0 | +0 | +0 | +631.00 | 0.0000 | 0.0000 |
| Uniform | 200 → 512 | 841 | 0 | 0 | +0 | +0 | -477.35 | 0.0000 | — |
| -A | 16 → 32 | 48 | 0 | 0 | +0 | +0 | -224.55 | 0.0000 | — |
| -A | 32 → 64 | 96 | 0 | 0 | +0 | +8 | -128.35 | 0.0000 | — |
| -A | 64 → 128 | 192 | 0 | 0 | +0 | +0 | +173.59 | 0.0000 | 0.0000 |
| -A | 128 → 200 | 216 | 0 | 0 | +0 | +0 | +86.76 | 0.0000 | 0.0000 |
| -A | 200 → 512 | 873 | 0 | 0 | +0 | +0 | +104.77 | 0.0000 | 0.0000 |
| L | 16 → 32 | 48 | 0 | 0 | +0 | +0 | -160.44 | 0.0000 | — |
| L | 32 → 64 | 96 | 0 | 0 | +0 | +8 | -62.09 | 0.0000 | — |
| L | 64 → 128 | 192 | 0 | 0 | +0 | +0 | +328.11 | 0.0000 | 0.0000 |
| L | 128 → 200 | 216 | 0 | 0 | +0 | +0 | +356.37 | 0.0000 | 0.0000 |
| L | 200 → 512 | 900 | 0 | 0 | +0 | +0 | -59.31 | 0.0000 | — |

### L minus each control at identical K

| Project | K | Control | Δ hits | Δ joint | Δ D5 | Δ W pp | Δ CPU s | Δ shared seen | Δ shared deferred | Δ untouched scopes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 16 | Uniform | +0 | +0 | +0 | +0.000 | -92.43 | +6 | -6 | -5 |
| Supervisor | 16 | -A | +0 | +0 | +0 | +0.000 | -20.51 | +4 | -4 | -3 |
| Supervisor | 32 | Uniform | +0 | +0 | +0 | +0.000 | -154.22 | +12 | -12 | -8 |
| Supervisor | 32 | -A | +0 | +0 | +0 | +0.000 | -44.59 | +5 | -5 | -2 |
| Supervisor | 64 | Uniform | +0 | +8 | +0 | +0.000 | +30.77 | +28 | -28 | -20 |
| Supervisor | 64 | -A | +0 | +0 | +0 | +0.000 | +10.42 | +6 | -6 | -5 |
| Supervisor | 128 | Uniform | +0 | +0 | +0 | +0.000 | +43.74 | +46 | -46 | -21 |
| Supervisor | 128 | -A | +0 | +0 | +0 | +0.000 | +65.29 | +15 | -15 | -6 |
| Supervisor | 200 | Uniform | +0 | +0 | +0 | +0.000 | -55.72 | +68 | -68 | -29 |
| Supervisor | 200 | -A | +0 | +0 | +0 | +0.017 | +74.70 | +15 | -15 | -3 |
| Supervisor | 512 | Uniform | +0 | +0 | +0 | +0.017 | +109.06 | +271 | -271 | -97 |
| Supervisor | 512 | -A | +0 | +0 | +0 | +0.017 | +61.61 | +17 | -17 | -7 |
| Lektor | 16 | Uniform | +0 | +0 | +0 | +0.000 | -27.01 | +6 | -6 | -5 |
| Lektor | 16 | -A | +0 | +0 | +0 | +0.000 | -9.34 | -3 | +3 | +3 |
| Lektor | 32 | Uniform | +0 | +0 | +0 | +0.000 | -18.08 | +9 | -9 | -6 |
| Lektor | 32 | -A | +0 | +0 | +0 | +0.000 | +15.79 | -4 | +4 | +4 |
| Lektor | 64 | Uniform | +0 | +0 | +0 | +0.000 | -36.31 | +34 | -34 | -15 |
| Lektor | 64 | -A | +0 | +0 | +0 | +0.000 | -18.67 | -7 | +7 | +1 |
| Lektor | 128 | Uniform | +0 | +0 | +0 | +0.000 | -59.94 | +58 | -58 | -14 |
| Lektor | 128 | -A | +0 | +0 | +0 | +0.000 | +9.22 | -8 | +8 | +3 |
| Lektor | 200 | Uniform | +0 | +0 | +0 | +0.000 | +30.44 | +69 | -69 | -27 |
| Lektor | 200 | -A | +0 | +0 | +0 | +0.000 | +42.91 | -23 | +23 | +9 |
| Lektor | 512 | Uniform | +0 | +0 | +0 | +0.000 | -54.73 | +181 | -181 | -44 |
| Lektor | 512 | -A | +0 | +0 | +0 | +0.000 | -2.33 | -22 | +22 | +12 |
| Celery | 16 | Uniform | +0 | +1 | +0 | +0.000 | -328.93 | +6 | -6 | -3 |
| Celery | 16 | -A | +0 | +0 | +0 | +0.000 | -95.73 | +0 | +0 | +0 |
| Celery | 32 | Uniform | +0 | +1 | +0 | +0.000 | -266.29 | +13 | -13 | -10 |
| Celery | 32 | -A | +0 | +0 | +0 | +0.000 | -32.66 | -2 | +2 | +1 |
| Celery | 64 | Uniform | +0 | +1 | +0 | +0.000 | -203.31 | +27 | -27 | -19 |
| Celery | 64 | -A | +0 | +0 | +0 | +0.000 | +13.05 | -4 | +4 | +4 |
| Celery | 128 | Uniform | +0 | +0 | +0 | +0.000 | +10.85 | +57 | -57 | -42 |
| Celery | 128 | -A | +0 | +0 | +0 | +0.000 | +84.80 | -14 | +14 | +6 |
| Celery | 200 | Uniform | +0 | +0 | +0 | +0.000 | -254.69 | +90 | -90 | -44 |
| Celery | 200 | -A | +0 | +0 | +0 | +0.000 | +311.31 | -7 | +7 | +1 |
| Celery | 512 | Uniform | +0 | +0 | +0 | +0.000 | +83.73 | +244 | -244 | -64 |
| Celery | 512 | -A | +0 | +0 | +0 | +0.000 | +205.56 | -31 | +31 | +15 |

## Full build · all files

| Arm / K | Hits | R % | W % | Joint | D5 | CPU s | Hits / s | Frontier | Same K | Same-K wins over |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Uniform / 16 | 9,223 | 50.360 | 40.853 | 6,178 | 44,514 | 1,860.00 | 4.9586 | no | no | — |
| -A / 16 | 9,223 | 50.360 | 40.853 | 6,179 | 44,514 | 1,537.19 | 5.9999 | no | no | Uniform |
| L / 16 | 9,223 | 50.360 | 40.853 | 6,179 | 44,514 | 1,411.62 | 6.5336 | no | yes | Uniform, -A |
| Uniform / 32 | 9,223 | 50.360 | 40.853 | 6,178 | 44,514 | 1,689.76 | 5.4582 | no | no | — |
| -A / 32 | 9,223 | 50.360 | 40.853 | 6,179 | 44,514 | 1,312.64 | 7.0263 | no | no | Uniform |
| L / 32 | 9,223 | 50.360 | 40.853 | 6,179 | 44,514 | 1,251.18 | 7.3714 | no | yes | Uniform, -A |
| Uniform / 64 | 9,223 | 50.360 | 40.853 | 6,178 | 44,514 | 1,397.93 | 6.5976 | no | no | — |
| -A / 64 | 9,223 | 50.360 | 40.853 | 6,187 | 44,514 | 1,184.29 | 7.7878 | yes | yes | Uniform, L |
| L / 64 | 9,223 | 50.360 | 40.853 | 6,187 | 44,514 | 1,189.09 | 7.7564 | no | no | Uniform |
| Uniform / 128 | 9,225 | 50.371 | 40.857 | 6,187 | 44,527 | 1,522.53 | 6.0590 | yes | yes | — |
| -A / 128 | 9,223 | 50.360 | 40.853 | 6,187 | 44,514 | 1,357.88 | 6.7922 | no | yes | L |
| L / 128 | 9,223 | 50.360 | 40.853 | 6,187 | 44,514 | 1,517.19 | 6.0790 | no | no | — |
| Uniform / 200 | 9,225 | 50.371 | 40.857 | 6,187 | 44,527 | 2,153.53 | 4.2837 | no | yes | — |
| -A / 200 | 9,223 | 50.360 | 40.851 | 6,187 | 44,514 | 1,444.64 | 6.3843 | no | yes | — |
| L / 200 | 9,223 | 50.360 | 40.853 | 6,187 | 44,514 | 1,873.56 | 4.9227 | no | yes | — |
| Uniform / 512 | 9,223 | 50.360 | 40.851 | 6,187 | 44,514 | 1,676.18 | 5.5024 | no | no | — |
| -A / 512 | 9,223 | 50.360 | 40.851 | 6,187 | 44,514 | 1,549.41 | 5.9526 | no | yes | Uniform |
| L / 512 | 9,223 | 50.360 | 40.853 | 6,187 | 44,514 | 1,814.24 | 5.0837 | no | yes | — |

## Library build · production

| Arm / K | Hits | R % | W % | Joint | D5 | CPU s | Hits / s | Frontier | Same K | Same-K wins over |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Uniform / 16 | 2,802 | 52.858 | 37.405 | 2,192 | 11,417 | 487.03 | 5.7532 | no | no | — |
| -A / 16 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 413.10 | 6.8023 | no | yes | Uniform, L |
| L / 16 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 419.22 | 6.7029 | no | no | Uniform |
| Uniform / 32 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 470.94 | 5.9668 | no | no | — |
| -A / 32 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 420.06 | 6.6896 | no | yes | Uniform, L |
| L / 32 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 442.64 | 6.3483 | no | no | Uniform |
| Uniform / 64 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 493.28 | 5.6965 | no | no | — |
| -A / 64 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 421.55 | 6.6658 | no | no | Uniform |
| L / 64 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 372.21 | 7.5496 | no | yes | Uniform, -A |
| Uniform / 128 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 497.81 | 5.6447 | no | no | — |
| -A / 128 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 389.38 | 7.2166 | no | no | Uniform |
| L / 128 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 358.73 | 7.8332 | yes | yes | Uniform, -A |
| Uniform / 200 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 613.37 | 4.5813 | no | no | — |
| -A / 200 | 2,810 | 53.009 | 37.462 | 2,200 | 11,457 | 479.05 | 5.8658 | no | yes | — |
| L / 200 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 605.42 | 4.6414 | no | yes | Uniform |
| Uniform / 512 | 2,810 | 53.009 | 37.457 | 2,200 | 11,457 | 674.07 | 4.1687 | no | no | — |
| -A / 512 | 2,810 | 53.009 | 37.462 | 2,200 | 11,457 | 622.61 | 4.5132 | no | no | Uniform |
| L / 512 | 2,810 | 53.009 | 37.467 | 2,200 | 11,457 | 572.05 | 4.9122 | no | yes | Uniform, -A |

### Query work

| Arm / K | Visited / plan | Outside | Evals | Local ms | Cuts | Watchdog | Shared seen | Evaluated | Deferred | Untouched scopes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Uniform / 16 | 48 / 48 | 36,849 | 48 | 81,762.0 | 44 | 4 | 12 | 12 | 13,763 | 1,397 |
| -A / 16 | 48 / 48 | 36,849 | 48 | 23,272.0 | 48 | 5 | 37 | 37 | 13,738 | 1,376 |
| L / 16 | 48 / 48 | 36,849 | 48 | 24,374.0 | 48 | 5 | 39 | 39 | 13,736 | 1,375 |
| Uniform / 32 | 96 / 96 | 36,801 | 97 | 114,085.0 | 92 | 11 | 31 | 31 | 13,744 | 1,381 |
| -A / 32 | 96 / 96 | 36,801 | 96 | 39,257.0 | 96 | 10 | 82 | 82 | 13,693 | 1,342 |
| L / 32 | 96 / 96 | 36,801 | 96 | 50,715.0 | 96 | 13 | 77 | 77 | 13,698 | 1,346 |
| Uniform / 64 | 192 / 192 | 36,705 | 194 | 126,779.0 | 188 | 31 | 76 | 76 | 13,699 | 1,347 |
| -A / 64 | 192 / 192 | 36,705 | 192 | 58,365.0 | 192 | 21 | 151 | 151 | 13,624 | 1,311 |
| L / 64 | 192 / 192 | 36,705 | 192 | 54,456.0 | 192 | 25 | 151 | 151 | 13,624 | 1,309 |
| Uniform / 128 | 384 / 384 | 36,513 | 387 | 158,191.0 | 380 | 77 | 162 | 162 | 13,613 | 1,305 |
| -A / 128 | 384 / 384 | 36,513 | 384 | 74,956.0 | 384 | 46 | 287 | 287 | 13,488 | 1,268 |
| L / 128 | 384 / 384 | 36,513 | 384 | 77,509.0 | 384 | 44 | 302 | 302 | 13,473 | 1,257 |
| Uniform / 200 | 600 / 600 | 36,297 | 603 | 236,919.0 | 596 | 139 | 248 | 248 | 13,527 | 1,273 |
| -A / 200 | 600 / 600 | 36,297 | 600 | 111,184.0 | 598 | 97 | 459 | 459 | 13,316 | 1,198 |
| L / 200 | 600 / 600 | 36,297 | 600 | 145,976.0 | 597 | 98 | 460 | 460 | 13,315 | 1,195 |
| Uniform / 512 | 1,491 / 1,536 | 35,361 | 1,493 | 306,888.0 | 1,457 | 367 | 642 | 642 | 13,133 | 1,146 |
| -A / 512 | 1,437 / 1,536 | 35,361 | 1,437 | 228,103.0 | 1,343 | 285 | 1,186 | 1,186 | 12,589 | 992 |
| L / 512 | 1,475 / 1,536 | 35,361 | 1,475 | 218,518.0 | 1,344 | 264 | 1,171 | 1,171 | 12,604 | 992 |

### Role coverage at tight budgets

| Arm · K ≤ 64 | Roles | Planned | Visits | Direct | Evals | Repeats | Both | Always flagged | Local s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Uniform | joint | 119 | 119 | 119 | 119 | 0 | 23 | 119 | 15.7764 |
| Uniform | static_only | 29 | 29 | 29 | 29 | 0 | 6 | 29 | 4.7286 |
| Uniform | model_only | 33 | 33 | 33 | 33 | 0 | 4 | 33 | 4.8098 |
| Uniform | other | 155 | 155 | 155 | 158 | 3 | 13 | 143 | 17.2464 |
| -A | joint | 270 | 270 | 270 | 270 | 0 | 26 | 270 | 22.2890 |
| -A | static_only | 66 | 66 | 66 | 66 | 0 | 10 | 66 | 7.0844 |
| -A | model_only | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0000 |
| -A | other | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0000 |
| L | joint | 267 | 267 | 267 | 267 | 0 | 33 | 267 | 23.6489 |
| L | static_only | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0000 |
| L | model_only | 69 | 69 | 69 | 69 | 0 | 10 | 69 | 13.8383 |
| L | other | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0000 |

### Marginal gains

| Arm | Step | Extra visits | Gains | Losses | Δ hits | Δ joint | Δ CPU s | Δ hits / extra visit | Δ hits / extra s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Uniform | 16 → 32 | 48 | 8 | 0 | +8 | +8 | -16.09 | 0.1667 | — |
| Uniform | 32 → 64 | 96 | 0 | 0 | +0 | +0 | +22.35 | 0.0000 | 0.0000 |
| Uniform | 64 → 128 | 192 | 0 | 0 | +0 | +0 | +4.53 | 0.0000 | 0.0000 |
| Uniform | 128 → 200 | 216 | 0 | 0 | +0 | +0 | +115.56 | 0.0000 | 0.0000 |
| Uniform | 200 → 512 | 891 | 0 | 0 | +0 | +0 | +60.70 | 0.0000 | 0.0000 |
| -A | 16 → 32 | 48 | 0 | 0 | +0 | +0 | +6.96 | 0.0000 | 0.0000 |
| -A | 32 → 64 | 96 | 0 | 0 | +0 | +0 | +1.50 | 0.0000 | 0.0000 |
| -A | 64 → 128 | 192 | 0 | 0 | +0 | +0 | -32.17 | 0.0000 | — |
| -A | 128 → 200 | 216 | 0 | 0 | +0 | +0 | +89.67 | 0.0000 | 0.0000 |
| -A | 200 → 512 | 837 | 0 | 0 | +0 | +0 | +143.57 | 0.0000 | 0.0000 |
| L | 16 → 32 | 48 | 0 | 0 | +0 | +0 | +23.42 | 0.0000 | 0.0000 |
| L | 32 → 64 | 96 | 0 | 0 | +0 | +0 | -70.43 | 0.0000 | — |
| L | 64 → 128 | 192 | 0 | 0 | +0 | +0 | -13.48 | 0.0000 | — |
| L | 128 → 200 | 216 | 0 | 0 | +0 | +0 | +246.69 | 0.0000 | 0.0000 |
| L | 200 → 512 | 875 | 0 | 0 | +0 | +0 | -33.37 | 0.0000 | — |

### L minus each control at identical K

| Project | K | Control | Δ hits | Δ joint | Δ D5 | Δ W pp | Δ CPU s | Δ shared seen | Δ shared deferred | Δ untouched scopes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 16 | Uniform | +8 | +8 | +40 | +0.271 | +6.36 | +9 | -9 | -7 |
| Supervisor | 16 | -A | +0 | +0 | +0 | +0.000 | +6.02 | +2 | -2 | -1 |
| Supervisor | 32 | Uniform | +0 | +0 | +0 | +0.000 | -3.77 | +17 | -17 | -13 |
| Supervisor | 32 | -A | +0 | +0 | +0 | +0.000 | +6.19 | +0 | +0 | +0 |
| Supervisor | 64 | Uniform | +0 | +0 | +0 | +0.000 | -26.04 | +22 | -22 | -12 |
| Supervisor | 64 | -A | +0 | +0 | +0 | +0.000 | -7.84 | +7 | -7 | -5 |
| Supervisor | 128 | Uniform | +0 | +0 | +0 | +0.000 | -42.92 | +44 | -44 | -20 |
| Supervisor | 128 | -A | +0 | +0 | +0 | +0.000 | -15.40 | +20 | -20 | -11 |
| Supervisor | 200 | Uniform | +0 | +0 | +0 | +0.000 | +6.12 | +67 | -67 | -27 |
| Supervisor | 200 | -A | +0 | +0 | +0 | +0.019 | +19.44 | +23 | -23 | -6 |
| Supervisor | 512 | Uniform | +0 | +0 | +0 | +0.019 | -17.59 | +187 | -187 | -71 |
| Supervisor | 512 | -A | +0 | +0 | +0 | +0.019 | -3.79 | +29 | -29 | -12 |
| Lektor | 16 | Uniform | +0 | +0 | +0 | +0.000 | -2.57 | +7 | -7 | -5 |
| Lektor | 16 | -A | +0 | +0 | +0 | +0.000 | +5.49 | +0 | +0 | +0 |
| Lektor | 32 | Uniform | +0 | +0 | +0 | +0.000 | +5.40 | +15 | -15 | -11 |
| Lektor | 32 | -A | +0 | +0 | +0 | +0.000 | +1.05 | -4 | +4 | +3 |
| Lektor | 64 | Uniform | +0 | +0 | +0 | +0.000 | -16.19 | +28 | -28 | -12 |
| Lektor | 64 | -A | +0 | +0 | +0 | +0.000 | +1.13 | -6 | +6 | +3 |
| Lektor | 128 | Uniform | +0 | +0 | +0 | +0.000 | -50.55 | +48 | -48 | -12 |
| Lektor | 128 | -A | +0 | +0 | +0 | +0.000 | -16.90 | +0 | +0 | +0 |
| Lektor | 200 | Uniform | +0 | +0 | +0 | +0.000 | +4.79 | +51 | -51 | -25 |
| Lektor | 200 | -A | +0 | +0 | +0 | +0.000 | +40.03 | -30 | +30 | +8 |
| Lektor | 512 | Uniform | +0 | +0 | +0 | +0.000 | -33.57 | +134 | -134 | -47 |
| Lektor | 512 | -A | +0 | +0 | +0 | +0.000 | +19.47 | -26 | +26 | +9 |
| Celery | 16 | Uniform | +0 | +0 | +0 | +0.000 | -71.60 | +11 | -11 | -10 |
| Celery | 16 | -A | +0 | +0 | +0 | +0.000 | -5.39 | +0 | +0 | +0 |
| Celery | 32 | Uniform | +0 | +0 | +0 | +0.000 | -29.94 | +14 | -14 | -11 |
| Celery | 32 | -A | +0 | +0 | +0 | +0.000 | +15.34 | -1 | +1 | +1 |
| Celery | 64 | Uniform | +0 | +0 | +0 | +0.000 | -78.85 | +25 | -25 | -14 |
| Celery | 64 | -A | +0 | +0 | +0 | +0.000 | -42.64 | -1 | +1 | +0 |
| Celery | 128 | Uniform | +0 | +0 | +0 | +0.000 | -45.61 | +48 | -48 | -16 |
| Celery | 128 | -A | +0 | +0 | +0 | +0.000 | +1.64 | -5 | +5 | +0 |
| Celery | 200 | Uniform | +0 | +0 | +0 | +0.000 | -18.86 | +94 | -94 | -26 |
| Celery | 200 | -A | +0 | +0 | +0 | +0.000 | +66.90 | +8 | -8 | -5 |
| Celery | 512 | Uniform | +0 | +0 | +0 | +0.010 | -50.86 | +208 | -208 | -36 |
| Celery | 512 | -A | +0 | +0 | +0 | +0.000 | -66.25 | -18 | +18 | +3 |

### Local CPU accounting

The native local CPU timer starts after group construction, ordering and attribute preparation. It covers worklist processing, slicing, evaluation and release of pending backfills. It ends before closed-entry processing. The narrower evaluation timer covers calls to the selected descriptors' `_eval_slice`, including any repeated evaluations.

The difference is a residual across multiple operations. The local timer has millisecond resolution. Cold counts actual interpretations under the native evaluation policy. Rounds and facts are additive backfill counters. A dash indicates a missing event. None of these counters assigns the entire residual to a single operation.

[Per-run timers and native issuance](scale3_local_timing.csv) · [Native events](scale3_budget_events.json)

| Build | K | Arm | Local s | Evaluation s | Difference s | Evals | Cold | Rounds | Facts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| full | 16 | Uniform | 306.925 | 8.026 | 298.899 | 48 | 48 | 0 | 0 |
| full | 16 | -A | 8.241 | 8.170 | 0.071 | 48 | 48 | 0 | 0 |
| full | 16 | L | 7.492 | 7.395 | 0.097 | 48 | 48 | 0 | 0 |
| full | 32 | Uniform | 311.215 | 19.013 | 292.202 | 96 | 96 | 0 | 0 |
| full | 32 | -A | 15.249 | 15.062 | 0.187 | 96 | 96 | 0 | 0 |
| full | 32 | L | 16.394 | 15.653 | 0.741 | 96 | 96 | 0 | 0 |
| full | 64 | Uniform | 301.113 | 28.335 | 272.778 | 193 | 193 | 1 | 3 |
| full | 64 | -A | 89.924 | 26.273 | 63.651 | 192 | 192 | 2 | 5 |
| full | 64 | L | 73.658 | 25.652 | 48.006 | 192 | 192 | 2 | 3 |
| full | 128 | Uniform | 428.847 | 65.623 | 363.224 | 387 | 387 | 4 | 24 |
| full | 128 | -A | 98.226 | 51.429 | 46.797 | 384 | 384 | 2 | 14 |
| full | 128 | L | 175.066 | 56.031 | 119.035 | 384 | 384 | 3 | 14 |
| full | 200 | Uniform | 629.748 | 119.456 | 510.292 | 603 | 603 | 4 | 28 |
| full | 200 | -A | 193.868 | 84.800 | 109.068 | 600 | 600 | 3 | 21 |
| full | 200 | L | 266.418 | 122.466 | 143.952 | 600 | 600 | 3 | 26 |
| full | 512 | Uniform | 392.707 | 276.783 | 115.924 | 1441 | 1441 | 3 | 67 |
| full | 512 | -A | 335.101 | 208.484 | 126.617 | 1473 | 1473 | 3 | 61 |
| full | 512 | L | 395.098 | 249.868 | 145.230 | 1500 | 1500 | 3 | 59 |
| library | 16 | Uniform | 81.762 | 4.850 | 76.912 | 48 | 48 | 0 | 0 |
| library | 16 | -A | 23.272 | 4.104 | 19.168 | 48 | 48 | 1 | 1 |
| library | 16 | L | 24.374 | 5.840 | 18.534 | 48 | 48 | 1 | 1 |
| library | 32 | Uniform | 114.085 | 15.613 | 98.472 | 97 | 97 | 1 | 1 |
| library | 32 | -A | 39.257 | 9.968 | 29.289 | 96 | 96 | 2 | 2 |
| library | 32 | L | 50.715 | 10.980 | 39.735 | 96 | 96 | 2 | 3 |
| library | 64 | Uniform | 126.779 | 22.098 | 104.681 | 194 | 194 | 2 | 3 |
| library | 64 | -A | 58.365 | 15.302 | 43.063 | 192 | 192 | 3 | 8 |
| library | 64 | L | 54.456 | 20.667 | 33.789 | 192 | 192 | 3 | 11 |
| library | 128 | Uniform | 158.191 | 49.115 | 109.076 | 387 | 387 | 3 | 24 |
| library | 128 | -A | 74.956 | 34.714 | 40.242 | 384 | 384 | 3 | 27 |
| library | 128 | L | 77.509 | 43.153 | 34.356 | 384 | 384 | 3 | 28 |
| library | 200 | Uniform | 236.919 | 106.613 | 130.306 | 603 | 603 | 3 | 36 |
| library | 200 | -A | 111.184 | 65.822 | 45.362 | 600 | 600 | 3 | 30 |
| library | 200 | L | 145.976 | 93.555 | 52.421 | 600 | 600 | 3 | 35 |
| library | 512 | Uniform | 306.888 | 223.488 | 83.400 | 1493 | 1493 | 3 | 91 |
| library | 512 | -A | 228.103 | 180.845 | 47.258 | 1437 | 1437 | 3 | 53 |
| library | 512 | L | 218.518 | 167.522 | 50.996 | 1475 | 1475 | 3 | 52 |

## One-bit split control at K = 200

Read each pair as Shared → L. The common-plan check verifies identical schedules plus seed, role and verification inputs. Native admission counts are shown because changed downstream evidence may alter the accepted set. Mixed counts describe the solve and repeat across the two views of a full build. D1 and D5 count observed-caller destinations with no matching observed path at the relevant depth. A lack of witness is inconclusive about an individual edge.

| Project | View | Mixed | Admissions | Hits | Joint | D1 | D5 | D5 / origin | CPU s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | Production | 0 → 19 | 200 → 200 | 700 → 699 | 565 → 560 | 525 → 517 | 3,151 → 3,136 | 8.753 → 8.711 | 372.23 → 576.93 |
| Supervisor | All | 0 → 19 | 200 → 200 | 4,386 → 4,382 | 2,408 → 2,361 | 2,600 → 2,589 | 19,102 → 19,030 | 10.193 → 10.155 | 372.23 → 576.93 |
| Lektor | Production | 0 → 16 | 188 → 188 | 891 → 880 | 648 → 627 | 547 → 546 | 3,820 → 3,818 | 6.785 → 6.782 | 200.83 → 220.91 |
| Lektor | All | 0 → 16 | 188 → 188 | 1,382 → 1,227 | 1,109 → 959 | 778 → 765 | 5,939 → 5,356 | 6.455 → 5.822 | 200.83 → 220.91 |
| Celery | Production | 0 → 26 | 181 → 181 | 1,470 → 1,455 | 1,215 → 1,193 | 1,188 → 1,167 | 7,149 → 6,980 | 5.272 → 5.147 | 699.97 → 1,075.72 |
| Celery | All | 0 → 26 | 181 → 181 | 3,670 → 3,614 | 2,975 → 2,867 | 4,287 → 4,178 | 20,544 → 20,128 | 5.474 → 5.363 | 699.97 → 1,075.72 |
| Mezzanine | Production | 0 → 5 | 175 → 175 | 254 → 254 | 188 → 188 | 297 → 297 | 2,413 → 2,322 | 14.278 → 13.740 | 146.80 → 172.40 |
| Mezzanine | All | 0 → 5 | 175 → 175 | 338 → 335 | 255 → 248 | 351 → 351 | 3,145 → 2,993 | 12.631 → 12.020 | 146.80 → 172.40 |

## Reproduction data

- [Per-project scheduling deltas](scale3_scheduling_effects.csv), [pooled Pareto tests](scale3_pooled_schedule.csv) and [adjacent caps](scale3_schedule_steps.csv)
- [Descriptor evaluations and cutoffs](scale3_query_work.csv), [critical role strata](scale3_query_work_roles.csv) and [treatment clocks](scale3_clocks.csv)
- [Frame controls and fan-out](scale3_quarantine.csv), [safety and coverage at every point](scale3_views.csv)
