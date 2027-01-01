# Pyxis 3.1 · Track B · VerifyGate

[Registration](SCALE3_REGISTRATION.md) · [Treatment scores](SCALE3_PRIMARY_REPORT.md) · [Three levels and Scan](scale3_ladder.csv)

**NoV → −V → L** holds the project, build, seed selection, ordered eligibility list, semantic roles and scheduling prefix fixed at K = 200. NoV disables both verification stages. −V enables the deterministic Stage 1 rules. L adds the directed proposals. The last step measures all added contract families together. Ownership of each new call is a separate check. P0 also uses Stage 1, with its own static selection and roles.

## Reading the proof counts

- Writes count active proof assignments, including class and non-call facts. Published counts surviving proof-owned dispatches with a native statement and matching exact client line. The two-hop column restricts publication to field, property and cached-property invocations.
- Span hits require a matching physical caller, expression coordinates and target. Linked pairs count distinct observed caller–callee pairs with a published proof, and joint counts all observed pairs with a common exact native and client source line. Multiple expressions can support the same pair. The large projects use aligned passing-phase spans. Dev-6 span coverage uses its locked offer subset.
- Mono counts singleton sites with closed, correctly bound callee evidence. A positive target can be supported while the site remains open. Closed counts type coordinates and flags count residual exclusions.
- Pruned counts branch prunings attributed to SMT. The denominator is the recorded branch checks. These counts describe the solve, so the full and production views of that solve share them.
- At each comparison, joint gains and losses use pair membership. Backed gains intersect new joint hits with surviving proof support. Mono gains with proof require a new certified singleton at a current two-hop proof site. Closed narrow requires a strict, nonempty target subset with a closed final site.

## Full build · production

| Project | Arm | Writes | Published | 2-hop | Span hits | Linked pairs | Joint | Mono / calls | Mono % | Pruned / checked | Closed | Flags |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | NoV | 0 | 0 | 0 | 0 | 0 | 560 | 1,014 / 4,543 | 22.32 | 0 / 1,686 | 676 | 0 |
| Supervisor | -V | 0 | 0 | 0 | 0 | 0 | 560 | 1,014 / 4,543 | 22.32 | 0 / 1,678 | 692 | 0 |
| Supervisor | L | 0 | 0 | 0 | 0 | 0 | 560 | 1,014 / 4,543 | 22.32 | 0 / 1,678 | 692 | 0 |
| Lektor | NoV | 0 | 0 | 0 | 0 | 0 | 627 | 1,041 / 4,721 | 22.05 | 0 / 1,769 | 499 | 2 |
| Lektor | -V | 0 | 0 | 0 | 0 | 0 | 627 | 1,043 / 4,721 | 22.09 | 0 / 1,777 | 509 | 2 |
| Lektor | L | 0 | 0 | 0 | 0 | 0 | 627 | 1,043 / 4,721 | 22.09 | 0 / 1,777 | 509 | 2 |
| Celery | NoV | 0 | 0 | 0 | 0 | 0 | 1,193 | 2,471 / 12,069 | 20.47 | 0 / 1,737 | 1,241 | 12 |
| Celery | -V | 1 | 0 | 0 | 0 | 0 | 1,193 | 2,471 / 12,069 | 20.47 | 0 / 1,893 | 1,282 | 13 |
| Celery | L | 1 | 0 | 0 | 0 | 0 | 1,193 | 2,471 / 12,069 | 20.47 | 0 / 1,893 | 1,282 | 13 |
| PyJWT | NoV | 0 | 0 | 0 | 0 | 0 | 81 | 168 / 653 | 25.73 | 0 / 1,400 | 60 | 0 |
| PyJWT | -V | 0 | 0 | 0 | 0 | 0 | 81 | 168 / 653 | 25.73 | 0 / 1,454 | 68 | 0 |
| PyJWT | L | 0 | 0 | 0 | 0 | 0 | 81 | 168 / 653 | 25.73 | 0 / 1,454 | 68 | 0 |
| DiskCache | NoV | 0 | 0 | 0 | 0 | 0 | 199 | 108 / 900 | 12.00 | 24 / 838 | 165 | 0 |
| DiskCache | -V | 0 | 0 | 0 | 0 | 0 | 199 | 108 / 900 | 12.00 | 24 / 838 | 170 | 0 |
| DiskCache | L | 0 | 0 | 0 | 0 | 0 | 199 | 108 / 900 | 12.00 | 24 / 838 | 170 | 0 |
| Arrow | NoV | 0 | 0 | 0 | 0 | 0 | 96 | 200 / 1,088 | 18.38 | 0 / 1,166 | 59 | 0 |
| Arrow | -V | 0 | 0 | 0 | 0 | 0 | 96 | 200 / 1,088 | 18.38 | 0 / 1,138 | 65 | 0 |
| Arrow | L | 0 | 0 | 0 | 0 | 0 | 96 | 200 / 1,088 | 18.38 | 0 / 1,138 | 65 | 0 |
| WTForms | NoV | 0 | 0 | 0 | 0 | 0 | 34 | 168 / 787 | 21.35 | 0 / 2,594 | 146 | 0 |
| WTForms | -V | 0 | 0 | 0 | 0 | 0 | 34 | 169 / 787 | 21.47 | 0 / 2,622 | 149 | 0 |
| WTForms | L | 0 | 0 | 0 | 0 | 0 | 34 | 169 / 787 | 21.47 | 0 / 2,622 | 149 | 0 |
| Furl | NoV | 0 | 0 | 0 | 0 | 0 | 114 | 173 / 504 | 34.33 | 0 / 3,494 | 58 | 0 |
| Furl | -V | 161 | 0 | 0 | 0 | 0 | 123 | 174 / 504 | 34.52 | 0 / 3,586 | 65 | 0 |
| Furl | L | 175 | 14 | 14 | 14 | 9 | 132 | 174 / 504 | 34.52 | 0 / 3,586 | 65 | 0 |
| Mezzanine | NoV | 0 | 0 | 0 | 0 | 0 | 188 | 949 / 4,550 | 20.86 | 0 / 2,499 | 196 | 0 |
| Mezzanine | -V | 0 | 0 | 0 | 0 | 0 | 188 | 951 / 4,550 | 20.90 | 0 / 2,509 | 204 | 0 |
| Mezzanine | L | 0 | 0 | 0 | 0 | 0 | 188 | 951 / 4,550 | 20.90 | 0 / 2,509 | 204 | 0 |

### Increment at each verification step

| Project | Comparison | Δ writes | Δ 2-hop | Joint + / − | Backed + | Δ mono | Mono + with proof | Closed narrow | Δ pruned | Δ types |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 16 |
| Supervisor | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Lektor | NoV → -V | 0 | 0 | 0 / 0 | 0 | 2 | 0 | 0 | 0 | 10 |
| Lektor | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Celery | NoV → -V | 1 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 41 |
| Celery | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| PyJWT | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 8 |
| PyJWT | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| DiskCache | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 5 |
| DiskCache | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Arrow | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 6 |
| Arrow | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| WTForms | NoV → -V | 0 | 0 | 0 / 0 | 0 | 1 | 0 | 0 | 0 | 3 |
| WTForms | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Furl | NoV → -V | 161 | 0 | 9 / 0 | 0 | 1 | 0 | 0 | 0 | 7 |
| Furl | -V → L | 14 | 14 | 9 / 0 | 9 | 0 | 0 | 0 | 0 | 0 |
| Mezzanine | NoV → -V | 0 | 0 | 0 / 0 | 0 | 2 | 0 | 0 | 0 | 8 |
| Mezzanine | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Full build · all files

| Project | Arm | Writes | Published | 2-hop | Span hits | Linked pairs | Joint | Mono / calls | Mono % | Pruned / checked | Closed | Flags |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | NoV | 0 | 0 | 0 | 0 | 0 | 2,361 | 2,032 / 15,522 | 13.09 | 0 / 1,686 | 3,597 | 0 |
| Supervisor | -V | 0 | 0 | 0 | 0 | 0 | 2,361 | 2,032 / 15,522 | 13.09 | 0 / 1,678 | 3,615 | 0 |
| Supervisor | L | 0 | 0 | 0 | 0 | 0 | 2,361 | 2,032 / 15,522 | 13.09 | 0 / 1,678 | 3,615 | 0 |
| Lektor | NoV | 0 | 0 | 0 | 0 | 0 | 959 | 1,483 / 8,588 | 17.27 | 0 / 1,769 | 1,000 | 3 |
| Lektor | -V | 0 | 0 | 0 | 0 | 0 | 959 | 1,485 / 8,588 | 17.29 | 0 / 1,777 | 1,013 | 3 |
| Lektor | L | 0 | 0 | 0 | 0 | 0 | 959 | 1,485 / 8,588 | 17.29 | 0 / 1,777 | 1,013 | 3 |
| Celery | NoV | 0 | 0 | 0 | 0 | 0 | 2,879 | 4,829 / 35,205 | 13.72 | 0 / 1,737 | 4,370 | 26 |
| Celery | -V | 1 | 0 | 0 | 0 | 0 | 2,867 | 4,831 / 35,205 | 13.72 | 0 / 1,893 | 4,420 | 27 |
| Celery | L | 1 | 0 | 0 | 0 | 0 | 2,867 | 4,831 / 35,205 | 13.72 | 0 / 1,893 | 4,420 | 27 |
| PyJWT | NoV | 0 | 0 | 0 | 0 | 0 | 643 | 565 / 2,309 | 24.47 | 0 / 1,400 | 475 | 0 |
| PyJWT | -V | 0 | 0 | 0 | 0 | 0 | 643 | 565 / 2,309 | 24.47 | 0 / 1,454 | 483 | 0 |
| PyJWT | L | 0 | 0 | 0 | 0 | 0 | 643 | 565 / 2,309 | 24.47 | 0 / 1,454 | 483 | 0 |
| DiskCache | NoV | 0 | 0 | 0 | 0 | 0 | 589 | 870 / 4,667 | 18.64 | 24 / 838 | 471 | 0 |
| DiskCache | -V | 0 | 0 | 0 | 0 | 0 | 589 | 870 / 4,667 | 18.64 | 24 / 838 | 481 | 0 |
| DiskCache | L | 0 | 0 | 0 | 0 | 0 | 589 | 870 / 4,667 | 18.64 | 24 / 838 | 481 | 0 |
| Arrow | NoV | 0 | 0 | 0 | 0 | 0 | 516 | 465 / 9,044 | 5.14 | 0 / 1,166 | 768 | 0 |
| Arrow | -V | 0 | 0 | 0 | 0 | 0 | 516 | 465 / 9,044 | 5.14 | 0 / 1,138 | 786 | 0 |
| Arrow | L | 0 | 0 | 0 | 0 | 0 | 516 | 465 / 9,044 | 5.14 | 0 / 1,138 | 786 | 0 |
| WTForms | NoV | 0 | 0 | 0 | 0 | 0 | 223 | 369 / 2,986 | 12.36 | 0 / 2,594 | 495 | 0 |
| WTForms | -V | 0 | 0 | 0 | 0 | 0 | 223 | 370 / 2,986 | 12.39 | 0 / 2,622 | 498 | 0 |
| WTForms | L | 0 | 0 | 0 | 0 | 0 | 223 | 370 / 2,986 | 12.39 | 0 / 2,622 | 498 | 0 |
| Furl | NoV | 0 | 0 | 0 | 0 | 0 | 221 | 429 / 2,611 | 16.43 | 0 / 3,494 | 224 | 0 |
| Furl | -V | 161 | 0 | 0 | 0 | 0 | 299 | 419 / 2,611 | 16.05 | 0 / 3,586 | 231 | 0 |
| Furl | L | 175 | 14 | 14 | 14 | 9 | 308 | 419 / 2,611 | 16.05 | 0 / 3,586 | 231 | 0 |
| Mezzanine | NoV | 0 | 0 | 0 | 0 | 0 | 248 | 1,039 / 5,624 | 18.47 | 0 / 2,499 | 334 | 0 |
| Mezzanine | -V | 0 | 0 | 0 | 0 | 0 | 248 | 1,041 / 5,624 | 18.51 | 0 / 2,509 | 347 | 0 |
| Mezzanine | L | 0 | 0 | 0 | 0 | 0 | 248 | 1,041 / 5,624 | 18.51 | 0 / 2,509 | 347 | 0 |

### Increment at each verification step

| Project | Comparison | Δ writes | Δ 2-hop | Joint + / − | Backed + | Δ mono | Mono + with proof | Closed narrow | Δ pruned | Δ types |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 18 |
| Supervisor | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Lektor | NoV → -V | 0 | 0 | 0 / 0 | 0 | 2 | 0 | 0 | 0 | 13 |
| Lektor | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Celery | NoV → -V | 1 | 0 | 0 / 12 | 0 | 2 | 0 | 0 | 0 | 50 |
| Celery | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| PyJWT | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 8 |
| PyJWT | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| DiskCache | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 10 |
| DiskCache | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Arrow | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 18 |
| Arrow | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| WTForms | NoV → -V | 0 | 0 | 0 / 0 | 0 | 1 | 0 | 0 | 0 | 3 |
| WTForms | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Furl | NoV → -V | 161 | 0 | 78 / 0 | 0 | -10 | 0 | 0 | 0 | 7 |
| Furl | -V → L | 14 | 14 | 9 / 0 | 9 | 0 | 0 | 0 | 0 | 0 |
| Mezzanine | NoV → -V | 0 | 0 | 0 / 0 | 0 | 2 | 0 | 0 | 0 | 13 |
| Mezzanine | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Library build · production

| Project | Arm | Writes | Published | 2-hop | Span hits | Linked pairs | Joint | Mono / calls | Mono % | Pruned / checked | Closed | Flags |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | NoV | 0 | 0 | 0 | 0 | 0 | 559 | 1,009 / 4,543 | 22.21 | 0 / 1,520 | 676 | 0 |
| Supervisor | -V | 0 | 0 | 0 | 0 | 0 | 559 | 1,009 / 4,543 | 22.21 | 0 / 1,522 | 692 | 0 |
| Supervisor | L | 0 | 0 | 0 | 0 | 0 | 559 | 1,009 / 4,543 | 22.21 | 0 / 1,522 | 692 | 0 |
| Lektor | NoV | 0 | 0 | 0 | 0 | 0 | 624 | 1,036 / 4,721 | 21.94 | 0 / 1,752 | 497 | 2 |
| Lektor | -V | 0 | 0 | 0 | 0 | 0 | 624 | 1,038 / 4,721 | 21.99 | 0 / 1,756 | 506 | 2 |
| Lektor | L | 0 | 0 | 0 | 0 | 0 | 624 | 1,038 / 4,721 | 21.99 | 0 / 1,756 | 506 | 2 |
| Celery | NoV | 0 | 0 | 0 | 0 | 0 | 1,017 | 2,305 / 12,069 | 19.10 | 0 / 2,258 | 1,207 | 10 |
| Celery | -V | 0 | 0 | 0 | 0 | 0 | 1,017 | 2,305 / 12,069 | 19.10 | 0 / 2,292 | 1,244 | 11 |
| Celery | L | 0 | 0 | 0 | 0 | 0 | 1,017 | 2,305 / 12,069 | 19.10 | 0 / 2,292 | 1,244 | 11 |
| PyJWT | NoV | 0 | 0 | 0 | 0 | 0 | 81 | 168 / 653 | 25.73 | 0 / 1,932 | 63 | 0 |
| PyJWT | -V | 0 | 0 | 0 | 0 | 0 | 81 | 168 / 653 | 25.73 | 0 / 2,138 | 70 | 0 |
| PyJWT | L | 0 | 0 | 0 | 0 | 0 | 81 | 168 / 653 | 25.73 | 0 / 2,138 | 70 | 0 |
| DiskCache | NoV | 0 | 0 | 0 | 0 | 0 | 120 | 108 / 900 | 12.00 | 27 / 470 | 165 | 0 |
| DiskCache | -V | 0 | 0 | 0 | 0 | 0 | 120 | 108 / 900 | 12.00 | 27 / 470 | 170 | 0 |
| DiskCache | L | 0 | 0 | 0 | 0 | 0 | 120 | 108 / 900 | 12.00 | 27 / 470 | 170 | 0 |
| Arrow | NoV | 0 | 0 | 0 | 0 | 0 | 74 | 194 / 1,088 | 17.83 | 0 / 1,376 | 60 | 0 |
| Arrow | -V | 0 | 0 | 0 | 0 | 0 | 74 | 194 / 1,088 | 17.83 | 0 / 1,372 | 66 | 0 |
| Arrow | L | 0 | 0 | 0 | 0 | 0 | 74 | 194 / 1,088 | 17.83 | 0 / 1,372 | 66 | 0 |
| WTForms | NoV | 0 | 0 | 0 | 0 | 0 | 28 | 169 / 787 | 21.47 | 0 / 2,632 | 146 | 0 |
| WTForms | -V | 0 | 0 | 0 | 0 | 0 | 28 | 170 / 787 | 21.60 | 0 / 2,684 | 149 | 0 |
| WTForms | L | 0 | 0 | 0 | 0 | 0 | 28 | 170 / 787 | 21.60 | 0 / 2,684 | 149 | 0 |
| Furl | NoV | 0 | 0 | 0 | 0 | 0 | 84 | 182 / 504 | 36.11 | 0 / 3,146 | 57 | 0 |
| Furl | -V | 0 | 0 | 0 | 0 | 0 | 84 | 182 / 504 | 36.11 | 0 / 3,102 | 64 | 0 |
| Furl | L | 0 | 0 | 0 | 0 | 0 | 84 | 182 / 504 | 36.11 | 0 / 3,102 | 64 | 0 |
| Mezzanine | NoV | 0 | 0 | 0 | 0 | 0 | 188 | 946 / 4,550 | 20.79 | 0 / 3,123 | 195 | 0 |
| Mezzanine | -V | 0 | 0 | 0 | 0 | 0 | 188 | 948 / 4,550 | 20.84 | 0 / 3,133 | 203 | 0 |
| Mezzanine | L | 0 | 0 | 0 | 0 | 0 | 188 | 948 / 4,550 | 20.84 | 0 / 3,133 | 203 | 0 |

### Increment at each verification step

| Project | Comparison | Δ writes | Δ 2-hop | Joint + / − | Backed + | Δ mono | Mono + with proof | Closed narrow | Δ pruned | Δ types |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 16 |
| Supervisor | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Lektor | NoV → -V | 0 | 0 | 0 / 0 | 0 | 2 | 0 | 0 | 0 | 9 |
| Lektor | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Celery | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 37 |
| Celery | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| PyJWT | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 7 |
| PyJWT | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| DiskCache | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 5 |
| DiskCache | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Arrow | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 6 |
| Arrow | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| WTForms | NoV → -V | 0 | 0 | 0 / 0 | 0 | 1 | 0 | 0 | 0 | 3 |
| WTForms | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Furl | NoV → -V | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 7 |
| Furl | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Mezzanine | NoV → -V | 0 | 0 | 0 / 0 | 0 | 2 | 0 | 0 | 0 | 8 |
| Mezzanine | -V → L | 0 | 0 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## From a plausible proposal to a verified dispatch

Each build reuses the same 1,070 property questions. Witnessed requires a matching caller and exact expression coordinates. Answered restricts those witnessed questions to nonempty contract nominations. Matched requires at least one nominated target to agree with a witness. A match cannot establish all possible targets, rule out mutation or discharge a verifier obligation. Unwitnessed expressions receive no accuracy judgment.

The next four columns partition matches. No site means no direct lexical IR coordinate. Skipped means the direct site exists but no directed decision was logged. Refused means all logged checks failed. Verified includes transient successes. A live match requires a nominated and witnessed target on a surviving proof-linked dispatch at that site. Separate builds share the questions and must never be summed. Dev-6 uses only the historical expression subset.

[All counts and coverage](scale3_nomination_checks.csv) · [Matched visits by gate](scale3_nomination_verdicts.csv) · [Anonymous name intersections and statement IDs](scale3_nominations.json)

### Full build nominations

| Project | Asked | Proposed | Witnessed | Answered | Matched | No site | Skipped | Refused | Verified | Live match |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 403 | 370 | 35 | 35 | 33 | 0 | 6 | 27 | 0 | 0 |
| Lektor | 129 | 101 | 62 | 62 | 61 | 0 | 19 | 42 | 0 | 0 |
| Celery | 372 | 340 | 108 | 106 | 90 | 0 | 36 | 54 | 0 | 0 |
| PyJWT | 4 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| DiskCache | 78 | 75 | 44 | 42 | 42 | 0 | 26 | 16 | 0 | 0 |
| Arrow | 30 | 13 | 8 | 8 | 8 | 0 | 0 | 8 | 0 | 0 |
| WTForms | 9 | 9 | 8 | 8 | 7 | 0 | 3 | 4 | 0 | 0 |
| Furl | 43 | 43 | 27 | 27 | 27 | 0 | 3 | 7 | 17 | 14 |
| Mezzanine | 2 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

### Library build nominations

| Project | Asked | Proposed | Witnessed | Answered | Matched | No site | Skipped | Refused | Verified | Live match |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 403 | 370 | 35 | 35 | 33 | 0 | 6 | 27 | 0 | 0 |
| Lektor | 129 | 101 | 62 | 62 | 61 | 0 | 19 | 42 | 0 | 0 |
| Celery | 372 | 340 | 108 | 106 | 90 | 0 | 36 | 54 | 0 | 0 |
| PyJWT | 4 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| DiskCache | 78 | 75 | 44 | 42 | 42 | 0 | 26 | 16 | 0 | 0 |
| Arrow | 30 | 13 | 8 | 8 | 8 | 0 | 0 | 8 | 0 | 0 |
| WTForms | 9 | 9 | 8 | 8 | 7 | 0 | 3 | 4 | 0 | 0 |
| Furl | 43 | 43 | 27 | 27 | 27 | 0 | 3 | 23 | 1 | 0 |
| Mezzanine | 2 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Directed checks and exhaustive enumeration

Scan preserves L's seeds, scheduler and non-property directions. It substitutes exhaustive static property enumeration for directed property requests. It has no additional provider charge. Its CPU remains part of the measured treatment. A comparison with −V also includes differences in the non-property directions.

Examined counts call visits before the shape filter. Attempts count candidate checks after it. Each attempt ends in admission or refusal. Distinct counts physical candidate statements across phases, including deterministic Stage 1 sites. Directed sites counts just the subset with a matching request. Admission can be followed by retraction or fail to reach final publication.

Property time is inside contract time. The latter excludes timed commits. The solver includes propagation, verification, commit and local work. The clocks overlap and should never be added. Differences are signed Scan minus control. An individual negative time difference can reflect normal run variation.

### Do the actual outputs agree?

In **6 of 6** L/Scan comparisons the native edge, exported edge, type, seed attempt and admission signatures all agree, as do the complete scored views. The role and seed plans and the scheduled descriptors match in every pair. The [signature comparisons](scale3_scan_equality.csv) use one for equal and zero for different.

Even Stage 1 visits sites that match the shape filter. Enumeration broadens the set of proof paths it can try at a site. It can change cost while leaving the candidate count unchanged. An attempt can stop before final method lookup.

| Build | Arm | Attempts | Refused | Distinct | Directed refusals | Admitted | Property s | Contract s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| full | L | 6144 | 6144 | 3072 | 1078 | 0 | 9.8473 | 30.3212 |
| full | Scan | 6144 | 6144 | 3072 | 0 | 0 | 11.1125 | 32.0770 |
| library | L | 2728 | 2728 | 1364 | 1078 | 0 | 4.1048 | 9.8056 |
| library | Scan | 2728 | 2728 | 1364 | 0 | 0 | 4.8972 | 9.9319 |

### Full build

| Project | Arm | Examined | Shape rejects | Attempts | Refused | Admitted | Distinct | Directed sites | 2-hop writes | Property s | Contract s | Solver s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | P0 | 25,416 | 24,004 | 1,412 | 1,412 | 0 | 706 | 0 | 0 | 1.86568 | 2.34881 | 639.97 |
| Supervisor | NoV | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 520.36 |
| Supervisor | -V | 25,416 | 24,004 | 1,412 | 1,412 | 0 | 706 | 0 | 0 | 1.96241 | 2.65145 | 536.48 |
| Supervisor | L | 25,416 | 24,004 | 1,412 | 1,412 | 0 | 706 | 282 | 0 | 1.91516 | 6.33599 | 576.93 |
| Supervisor | Scan | 25,416 | 24,004 | 1,412 | 1,412 | 0 | 706 | 0 | 0 | 1.45528 | 5.55902 | 568.88 |
| Lektor | P0 | 13,012 | 12,228 | 784 | 784 | 0 | 392 | 0 | 0 | 1.30792 | 1.58685 | 197.86 |
| Lektor | NoV | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 201.06 |
| Lektor | -V | 13,012 | 12,228 | 784 | 784 | 0 | 392 | 0 | 0 | 1.14717 | 1.28652 | 200.23 |
| Lektor | L | 13,012 | 12,228 | 784 | 784 | 0 | 392 | 64 | 0 | 1.71438 | 4.87210 | 220.91 |
| Lektor | Scan | 13,012 | 12,228 | 784 | 784 | 0 | 392 | 0 | 0 | 1.35234 | 4.97455 | 197.42 |
| Celery | P0 | 56,478 | 52,530 | 3,948 | 3,948 | 0 | 1,974 | 0 | 0 | 5.13669 | 7.12992 | 1,128.19 |
| Celery | NoV | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 851.97 |
| Celery | -V | 56,478 | 52,530 | 3,948 | 3,948 | 0 | 1,974 | 0 | 0 | 5.94201 | 7.18310 | 949.79 |
| Celery | L | 56,478 | 52,530 | 3,948 | 3,948 | 0 | 1,974 | 193 | 0 | 6.21775 | 19.11313 | 1,075.72 |
| Celery | Scan | 56,478 | 52,530 | 3,948 | 3,948 | 0 | 1,974 | 0 | 0 | 8.30489 | 21.54338 | 1,064.62 |

### Library build

| Project | Arm | Examined | Shape rejects | Attempts | Refused | Admitted | Distinct | Directed sites | 2-hop writes | Property s | Contract s | Solver s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | P0 | 7,536 | 6,562 | 974 | 974 | 0 | 487 | 0 | 0 | 0.81710 | 0.88232 | 176.07 |
| Supervisor | NoV | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 166.14 |
| Supervisor | -V | 7,536 | 6,562 | 974 | 974 | 0 | 487 | 0 | 0 | 0.96208 | 1.04683 | 173.95 |
| Supervisor | L | 7,536 | 6,562 | 974 | 974 | 0 | 487 | 282 | 0 | 1.22992 | 2.32177 | 174.56 |
| Supervisor | Scan | 7,536 | 6,562 | 974 | 974 | 0 | 487 | 0 | 0 | 1.74666 | 3.36783 | 164.90 |
| Lektor | P0 | 6,860 | 6,200 | 660 | 660 | 0 | 330 | 0 | 0 | 1.12535 | 1.29347 | 165.83 |
| Lektor | NoV | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 157.96 |
| Lektor | -V | 6,860 | 6,200 | 660 | 660 | 0 | 330 | 0 | 0 | 0.89220 | 1.02352 | 163.28 |
| Lektor | L | 6,860 | 6,200 | 660 | 660 | 0 | 330 | 64 | 0 | 1.34435 | 2.56112 | 175.02 |
| Lektor | Scan | 6,860 | 6,200 | 660 | 660 | 0 | 330 | 0 | 0 | 0.83884 | 1.75577 | 146.82 |
| Celery | P0 | 15,948 | 14,854 | 1,094 | 1,094 | 0 | 547 | 0 | 0 | 1.76854 | 2.23164 | 262.48 |
| Celery | NoV | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.00000 | 0.00000 | 181.06 |
| Celery | -V | 15,948 | 14,854 | 1,094 | 1,094 | 0 | 547 | 0 | 0 | 1.93297 | 2.61235 | 216.84 |
| Celery | L | 15,948 | 14,854 | 1,094 | 1,094 | 0 | 547 | 193 | 0 | 1.53055 | 4.92272 | 255.83 |
| Celery | Scan | 15,948 | 14,854 | 1,094 | 1,094 | 0 | 547 | 0 | 0 | 2.31170 | 4.80828 | 229.85 |

### Scan minus each control

| Project | Build | Control | Δ attempts | Δ refused | Δ admitted | Δ writes | Δ joint | Δ mono | Δ property s | Δ contract s | Δ solver s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | full | -V | 0 | 0 | 0 | 0 | 0 | 0 | -0.50714 | 2.90757 | 32.40 |
| Supervisor | full | L | 0 | 0 | 0 | 0 | 0 | 0 | -0.45988 | -0.77697 | -8.05 |
| Supervisor | library | -V | 0 | 0 | 0 | 0 | 0 | 0 | 0.78458 | 2.32100 | -9.04 |
| Supervisor | library | L | 0 | 0 | 0 | 0 | 0 | 0 | 0.51673 | 1.04606 | -9.66 |
| Lektor | full | -V | 0 | 0 | 0 | 0 | 0 | 0 | 0.20518 | 3.68803 | -2.81 |
| Lektor | full | L | 0 | 0 | 0 | 0 | 0 | 0 | -0.36204 | 0.10246 | -23.49 |
| Lektor | library | -V | 0 | 0 | 0 | 0 | 0 | 0 | -0.05336 | 0.73225 | -16.46 |
| Lektor | library | L | 0 | 0 | 0 | 0 | 0 | 0 | -0.50551 | -0.80535 | -28.20 |
| Celery | full | -V | 0 | 0 | 0 | 0 | 0 | 0 | 2.36289 | 14.36027 | 114.84 |
| Celery | full | L | 0 | 0 | 0 | 0 | 0 | 0 | 2.08714 | 2.43025 | -11.10 |
| Celery | library | -V | 0 | 0 | 0 | 0 | 0 | 0 | 0.37873 | 2.19593 | 13.01 |
| Celery | library | L | 0 | 0 | 0 | 0 | 0 | 0 | 0.78114 | -0.11444 | -25.99 |

## Directed verification decisions

These are visits across all phases including revisits. Locations identify the rejecting check in the frozen source. They describe where the attempted verification ended. An alternative proof path can have failed earlier. A proof surviving the last phase still needs an export and a matching observation for credit.

| Project | Build | Verified visits | Refused visits | Most frequent final refusal locations |
|---|---:|---:|---:|---:|
| Supervisor | full | 0 | 564 | order@107 (556), _self@59 (8) |
| Supervisor | library | 0 | 564 | order@107 (556), _self@59 (8) |
| Lektor | full | 0 | 128 | validate@123 (46), _writes@49 (34), _standard@17 (16) |
| Lektor | library | 0 | 128 | validate@123 (46), _writes@49 (32), _standard@17 (16) |
| Celery | full | 0 | 386 | order@111 (84), _writes@49 (74), _cached@45 (68) |
| Celery | library | 0 | 386 | order@111 (84), _cached@45 (68), _writes@49 (62) |
| PyJWT | full | 0 | 6 | _writes@49 (6) |
| PyJWT | library | 0 | 6 | _writes@49 (6) |
| DiskCache | full | 0 | 82 | validate@123 (46), _writes@49 (20), _parents@96 (12) |
| DiskCache | library | 0 | 82 | validate@123 (46), _writes@49 (20), _parents@96 (12) |
| Arrow | full | 0 | 20 | _writes@49 (16), _alternatives@23 (2), _unmodified@74 (2) |
| Arrow | library | 0 | 20 | _writes@49 (16), _alternatives@23 (2), _unmodified@74 (2) |
| WTForms | full | 0 | 10 | _unmodified@74 (6), _parents@96 (2), validate@123 (2) |
| WTForms | library | 0 | 10 | _unmodified@74 (6), _parents@96 (2), validate@123 (2) |
| Furl | full | 56 | 55 | _standard@17 (27), _branch@77 (12), _writes@49 (7) |
| Furl | library | 8 | 103 | _writes@49 (55), _standard@27 (27), _branch@77 (12) |
| Mezzanine | full | 0 | 0 | — |
| Mezzanine | library | 0 | 0 | — |

### Repository-wide MRO hook check

The order check considers writes to a set of names that can affect class lookup. This is a distinct check from the family-scoped final method test. Stores count direct syntactic assignments and deletions to these spellings in the masked sources, including unreachable code. They give possible explanations for a veto. Establishing receiver identity and actual impacts requires a separate test.

[File and line index with ambiguous matches preserved](scale3_gate_locations.csv) · [Incidence](scale3_order_incidence.csv) · [Store coordinates](scale3_order_stores.json)

| Project | Build | Directed checks | Guard refusals | Sites | Stores | Names |
|---|---:|---:|---:|---:|---:|---:|
| Supervisor | full | 564 | 556 | 278 | 1 | object |
| Supervisor | library | 564 | 556 | 278 | 1 | object |
| Lektor | full | 128 | 0 | 0 | 0 | — |
| Lektor | library | 128 | 0 | 0 | 0 | — |
| Celery | full | 386 | 0 | 0 | 0 | — |
| Celery | library | 386 | 0 | 0 | 0 | — |

## Guided dispatch ledger

Each row below has a current proof owner, an exact native statement target and a matching exact client export on the same line at K = 200. The lines are in the annotation-stripped analysis source. Each build has its own statement numbering. An observed pair may have run at another site, so the expression match is shown independently. The separate tables include other arms, all spans, known alternatives, admission history and newly supported pair indices.

| Project | Build | Owner | Statement | Line | Caller → target | Observed pair | Span match | Closed | Mono |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Furl | full | RequestedPropertyInvocation | 3265 | 929 | `furl.furl.Fragment.set → furl.furl.Query.load` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 3741 | 1059 | `furl.furl.furl.load → furl.furl.Query.load` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 3745 | 1060 | `furl.furl.furl.load → furl.furl.Fragment.load` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 4783 | 1231 | `furl.furl.furl.add → furl.furl.Query.add` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 4793 | 1233 | `furl.furl.furl.add → furl.furl.Query.add` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 4830 | 1235 | `furl.furl.furl.add → furl.furl.Fragment.add` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 5079 | 1332 | `furl.furl.furl.set → furl.furl.Query.load` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 5089 | 1334 | `furl.furl.furl.set → furl.furl.Query.load` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 5099 | 1336 | `furl.furl.furl.set → furl.furl.Query.load` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 5109 | 1338 | `furl.furl.furl.set → furl.furl.Fragment.load` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 5291 | 1396 | `furl.furl.furl.remove → furl.furl.Query.remove` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 5301 | 1398 | `furl.furl.furl.remove → furl.furl.Query.remove` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 5311 | 1400 | `furl.furl.furl.remove → furl.furl.Query.remove` | yes | True | False | False |
| Furl | full | RequestedPropertyInvocation | 5321 | 1402 | `furl.furl.furl.remove → furl.furl.Fragment.remove` | yes | True | False | False |

## Reproduction data

- [All candidate and CPU meters](scale3_property_costs.csv), [verification contrasts](scale3_property_contrasts.csv) and [final refusal counts](scale3_property_verdicts.csv)
- [Dispatch records](scale3_dispatch_sites.csv), [site and pair changes](scale3_dispatch_deltas.csv), [matched site changes](scale3_paired.csv) and [proof cancellations](scale3_runtime.csv)
- [Coverage and safety](scale3_views.csv) and [identity-checked exceptions](scale3_flags.json)
