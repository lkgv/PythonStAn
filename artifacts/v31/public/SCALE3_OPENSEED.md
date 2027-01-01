# Pyxis 3.1 · OpenSeed selection and capacity

[Primary comparison](SCALE3_PRIMARY_REPORT.md) · [Provider costs](SCALE3_INFERENCE.md) · [Source binding](SCALE3_ALIGNMENT.md)

The panel has 3,937 new seed offers and Dev-6 has 630 previously locked offers. P0 takes a single statically selected target per available offer. Production inheritance counts can break a top-score tie. L can abstain or return up to three targets. The unchanged production menus are bound separately to both builds. Each build reuses the same decisions.

## Denominators

- Retrieval requires an exact observed expression. A site matches if its menu contains any witnessed target. Target recall counts every witnessed target separately. All means divide selected symbols by all offers, including abstentions.
- The first static choice can differ from the raw first rank when a tie is resolved. Display order follows candidate tokens. Multi percentages restrict comparisons to nonempty answers with at least two options. Agreement is descriptive. Position bias would require a controlled change of order.
- The missed-site table conditions on having a correct option in the menu. Static misses use the actual static selector, and rank misses use the uncorrected first rank. First and any count successful recoveries in that subset. Lost counts correct static choices missed by L. Beyond counts correct guided selections when the initial menu lacked a witnessed option. This accounts for two Furl offers using historical decisions in each build. An empty denominator has no percentage.
- The gaps table counts offers at witnessed expressions. Matched requires an observed selected target with an export at the aligned statement and call line. Other means another witnessed target is exported without such a match. Miss means neither event happened. Gained and lost compare any such coverage against the opposite policy. Two expressions can support the same graph pair.
- The seven columns after Miss partition those misses. Check whether the selection matched any witness first. For an unmatched selection, record an absent menu option, an abstention or a different choice. For a match, record an unavailable placement, atom cap, absent admission or absent export after admission. Placement combines missing IR, source veto, anchor ambiguity and incomplete groups. The buckets describe the evidence and do not predict the effect of changing a budget.
- In the table of changes, read every gain toward L and every loss in reverse toward its comparator. Other means the covering arm exported only a different witnessed symbol. New match means only the covering arm chose a witnessed symbol and also exported it. The other three columns separate different choices where both arms matched, identical choices that moved from a cap refusal to placement, and other identical choices. The two policies act across the repository. A local decision can be identical while earlier choices change the remaining capacity.
- The placement limit of 200 atoms is separate from the local refinement cap K. Placed / picks counts symbols. The remaining counts are offers with a matching selected symbol. No anchor covers the absence of a unique open placement. Group identifies an incomplete native group.
- An offer can have a matching export without a corresponding admitted seed. Cap unexported is the subset of matching cap exclusions with no matching export. It bounds the observed opportunity at those sites. It cannot predict recovery under a larger cap. Both requires a placed offer with an observed admission and witnessed export. A multi-symbol offer can satisfy those tests with different symbols.
- Audit seconds cover the separate placement diagnostic. For capacity exclusions or incomplete groups it reconstructs the prefix up to the proposal boundary and checks it against the frozen decision and placement evidence. This diagnostic contributes no new score.
- The final comparison uses L minus −O in production. The seed selector changes while the contract and scheduling inputs remain fixed. D1 and D5 count unwitnessed destinations at one and five hops. W is witnessed share in percentage points. A full-tree L versus P0 comparison includes other changes.

## Full build

### Retrieval and selected seeds

| Group | Offers | IR-unique | Child | Seen sites | Site matches | Site % | Targets found / seen | Target % | Static picks | Guided picks | Static mean | Guided mean |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 1,155 | 1,155 | 3 | 235 | 234 | 99.57 | 243 / 246 | 98.78 | 1,155 | 910 | 1.000 | 0.788 |
| Lektor | 725 | 723 | 3 | 327 | 327 | 100.00 | 362 / 365 | 99.18 | 725 | 498 | 1.000 | 0.687 |
| Celery | 2,057 | 2,039 | 17 | 649 | 635 | 97.84 | 714 / 745 | 95.84 | 2,057 | 1,326 | 1.000 | 0.645 |
| PyJWT | 4 | 4 | 0 | 3 | 3 | 100.00 | 3 / 6 | 50.00 | 4 | 2 | 1.000 | 0.500 |
| DiskCache | 103 | 103 | 4 | 82 | 82 | 100.00 | 86 / 86 | 100.00 | 103 | 88 | 1.000 | 0.854 |
| Arrow | 116 | 116 | 0 | 43 | 43 | 100.00 | 52 / 52 | 100.00 | 116 | 77 | 1.000 | 0.664 |
| WTForms | 97 | 97 | 0 | 73 | 73 | 100.00 | 109 / 114 | 95.61 | 97 | 101 | 1.000 | 1.041 |
| Furl | 47 | 47 | 0 | 38 | 36 | 94.74 | 36 / 38 | 94.74 | 47 | 38 | 1.000 | 0.809 |
| Mezzanine | 263 | 263 | 0 | 78 | 78 | 100.00 | 85 / 85 | 100.00 | 263 | 210 | 1.000 | 0.798 |
| Scale-3 | 3,937 | 3,917 | 23 | 1,211 | 1,196 | 98.76 | 1,319 / 1,356 | 97.27 | 3,937 | 2,734 | 1.000 | 0.694 |
| Dev-6 | 630 | 630 | 4 | 317 | 315 | 99.37 | 371 / 381 | 97.38 | 630 | 516 | 1.000 | 0.819 |
| All nine | 4,567 | 4,547 | 27 | 1,528 | 1,511 | 98.89 | 1,690 / 1,737 | 97.29 | 4,567 | 3,250 | 1.000 | 0.712 |

### Top-1 agreement

| Group | Tie changes | Nonempty | Same head | % of all | % of answers | Multi answers | Multi static % | Multi rank % | Multi display % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 40 | 877 | 821 | 71.08 | 93.61 | 204 | 72.55 | 73.04 | 32.35 |
| Lektor | 8 | 480 | 449 | 61.93 | 93.54 | 108 | 71.30 | 70.37 | 24.07 |
| Celery | 132 | 1,282 | 1,110 | 53.96 | 86.58 | 533 | 67.73 | 65.85 | 32.27 |
| PyJWT | 0 | 2 | 0 | 0.00 | 0.00 | 2 | 0.00 | 0.00 | 100.00 |
| DiskCache | 0 | 88 | 45 | 43.69 | 51.14 | 55 | 21.82 | 21.82 | 36.36 |
| Arrow | 19 | 69 | 69 | 59.48 | 100.00 | 20 | 100.00 | 5.00 | 10.00 |
| WTForms | 0 | 88 | 79 | 81.44 | 89.77 | 47 | 80.85 | 80.85 | 12.77 |
| Furl | 0 | 38 | 15 | 31.91 | 39.47 | 32 | 28.12 | 28.12 | 25.00 |
| Mezzanine | 3 | 195 | 176 | 66.92 | 90.26 | 58 | 67.24 | 67.24 | 25.86 |
| Scale-3 | 180 | 2,639 | 2,380 | 60.45 | 90.19 | 845 | 69.35 | 68.17 | 31.24 |
| Dev-6 | 22 | 480 | 384 | 60.95 | 80.00 | 214 | 55.14 | 46.26 | 24.77 |
| All nine | 202 | 3,119 | 2,764 | 60.52 | 88.62 | 1,059 | 66.48 | 63.74 | 29.93 |

### Recovery on missed sites

| Group | Static hits | L first | L any | Static misses | First | Any | Lost | Beyond | Rank misses | First / misses | First % | Any % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 228 | 228 | 228 | 6 | 3 | 3 | 3 | 0 | 6 | 3 / 6 | 50.00 | 50.00 |
| Lektor | 304 | 311 | 314 | 23 | 14 | 16 | 6 | 0 | 24 | 15 / 24 | 62.50 | 70.83 |
| Celery | 543 | 597 | 600 | 92 | 64 | 67 | 10 | 0 | 95 | 66 / 95 | 69.47 | 72.63 |
| PyJWT | 0 | 2 | 2 | 3 | 2 | 2 | 0 | 0 | 3 | 2 / 3 | 66.67 | 66.67 |
| DiskCache | 48 | 78 | 78 | 34 | 34 | 34 | 4 | 0 | 34 | 34 / 34 | 100.00 | 100.00 |
| Arrow | 33 | 33 | 36 | 10 | 0 | 3 | 0 | 0 | 18 | 8 / 18 | 44.44 | 61.11 |
| WTForms | 63 | 63 | 64 | 10 | 4 | 5 | 4 | 0 | 10 | 4 / 10 | 40.00 | 50.00 |
| Furl | 15 | 38 | 38 | 21 | 21 | 21 | 0 | 2 | 21 | 21 / 21 | 100.00 | 100.00 |
| Mezzanine | 69 | 67 | 69 | 9 | 1 | 3 | 3 | 0 | 9 | 1 / 9 | 11.11 | 33.33 |
| Scale-3 | 1,075 | 1,136 | 1,142 | 121 | 81 | 86 | 19 | 0 | 125 | 84 / 125 | 67.20 | 71.20 |
| Dev-6 | 228 | 281 | 287 | 87 | 62 | 68 | 11 | 2 | 95 | 70 / 95 | 73.68 | 80.00 |
| All nine | 1,303 | 1,417 | 1,429 | 208 | 143 | 154 | 30 | 2 | 220 | 154 / 220 | 70.00 | 75.00 |

### Observed expressions and remaining gaps

| Group | Arm | Seen | Matched | Other | Miss | Menu | Abstain | Choice | Placement | Cap | Admission | Export | Gained | Lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | P0 | 235 | 142 | 1 | 92 | 0 | 0 | 6 | 20 | 66 | 0 | 0 | 0 | 3 |
| Supervisor | L | 235 | 144 | 2 | 89 | 0 | 5 | 0 | 18 | 66 | 0 | 0 | 3 | 0 |
| Lektor | P0 | 327 | 92 | 3 | 232 | 0 | 0 | 20 | 17 | 194 | 1 | 0 | 5 | 67 |
| Lektor | L | 327 | 154 | 3 | 170 | 0 | 7 | 3 | 16 | 139 | 5 | 0 | 67 | 5 |
| Celery | P0 | 649 | 98 | 2 | 549 | 13 | 0 | 91 | 146 | 291 | 8 | 0 | 5 | 51 |
| Celery | L | 649 | 145 | 1 | 503 | 13 | 17 | 18 | 148 | 296 | 11 | 0 | 51 | 5 |
| Scale-3 | P0 | 1,211 | 332 | 6 | 873 | 13 | 0 | 117 | 183 | 551 | 9 | 0 | 10 | 121 |
| Scale-3 | L | 1,211 | 443 | 6 | 762 | 13 | 29 | 21 | 182 | 501 | 16 | 0 | 121 | 10 |
| Dev-6 | P0 | 317 | 169 | 13 | 135 | 2 | 0 | 74 | 40 | 13 | 6 | 0 | 8 | 62 |
| Dev-6 | L | 317 | 233 | 3 | 81 | 0 | 11 | 16 | 41 | 0 | 13 | 0 | 62 | 8 |
| All nine | P0 | 1,528 | 501 | 19 | 1,008 | 15 | 0 | 191 | 223 | 564 | 15 | 0 | 18 | 183 |
| All nine | L | 1,528 | 676 | 9 | 843 | 13 | 40 | 37 | 223 | 501 | 29 | 0 | 183 | 18 |

### What changed at newly covered or lost expressions?

| Fixed comparison | Group | Direction | Changed | Other | New match | Both, changed | Same, cap → placed | Same, other |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| P0 → L | Scale-3 | gain | 121 | 3 | 18 | 2 | 86 | 12 |
| P0 → L | Scale-3 | loss | 10 | 0 | 3 | 2 | 0 | 5 |
| P0 → L | Dev-6 | gain | 62 | 0 | 49 | 0 | 12 | 1 |
| P0 → L | Dev-6 | loss | 8 | 0 | 6 | 2 | 0 | 0 |
| −O → L | Scale-3 | gain | 121 | 3 | 18 | 2 | 86 | 12 |
| −O → L | Scale-3 | loss | 10 | 0 | 3 | 2 | 0 | 5 |
| −O → L | Dev-6 | gain | 58 | 0 | 45 | 0 | 12 | 1 |
| −O → L | Dev-6 | loss | 8 | 0 | 6 | 2 | 0 | 0 |

### Placement of witness-matching choices

| Project | Arm | Placed / picks | Matches | No IR | No anchor | Veto | Cap | Cap unexported | Group | Admitted | Exported | Both | Audit s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | P0 | 200 / 1,155 | 228 | 0 | 20 | 0 | 164 | 66 | 0 | 44 | 142 | 44 | 398.582 |
| Supervisor | L | 200 / 910 | 228 | 0 | 18 | 0 | 164 | 66 | 0 | 46 | 144 | 46 | 402.942 |
| Lektor | P0 | 200 / 725 | 304 | 0 | 17 | 0 | 197 | 194 | 0 | 89 | 92 | 89 | 140.543 |
| Lektor | L | 200 / 498 | 314 | 0 | 18 | 0 | 145 | 139 | 0 | 145 | 154 | 145 | 132.227 |
| Celery | P0 | 200 / 2,057 | 543 | 0 | 148 | 0 | 300 | 291 | 0 | 81 | 98 | 81 | 741.073 |
| Celery | L | 200 / 1,326 | 600 | 0 | 151 | 0 | 309 | 296 | 0 | 125 | 145 | 125 | 720.988 |
| PyJWT | P0 | 2 / 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.000 |
| PyJWT | L | 0 / 2 | 2 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.000 |
| DiskCache | P0 | 94 / 103 | 48 | 0 | 5 | 0 | 0 | 0 | 0 | 43 | 43 | 43 | 0.002 |
| DiskCache | L | 80 / 88 | 78 | 0 | 5 | 0 | 0 | 0 | 0 | 72 | 73 | 72 | 0.001 |
| Arrow | P0 | 75 / 116 | 33 | 0 | 16 | 0 | 0 | 0 | 0 | 16 | 16 | 16 | 0.006 |
| Arrow | L | 59 / 77 | 36 | 0 | 16 | 0 | 0 | 0 | 0 | 15 | 15 | 15 | 0.001 |
| WTForms | P0 | 82 / 97 | 63 | 0 | 13 | 0 | 0 | 0 | 0 | 47 | 50 | 47 | 34.191 |
| WTForms | L | 81 / 101 | 64 | 0 | 13 | 0 | 0 | 0 | 0 | 47 | 52 | 47 | 38.664 |
| Furl | P0 | 37 / 47 | 15 | 0 | 4 | 0 | 0 | 0 | 0 | 11 | 12 | 11 | 0.001 |
| Furl | L | 22 / 38 | 38 | 0 | 16 | 0 | 0 | 0 | 0 | 22 | 35 | 22 | 0.002 |
| Mezzanine | P0 | 200 / 263 | 69 | 0 | 6 | 0 | 14 | 13 | 0 | 46 | 48 | 46 | 93.677 |
| Mezzanine | L | 182 / 210 | 69 | 0 | 5 | 0 | 0 | 0 | 0 | 56 | 58 | 56 | 99.031 |

### Guided minus static selection with the remaining components fixed

| Group | Δ hits | Δ exports | Δ W pp | Δ joint | Δ mono | Δ D1 | Δ D5 | Δ flags |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | +5 | -5 | +0.326 | +0 | +1 | -29 | -108 | +0 |
| Lektor | +111 | +116 | +3.172 | +0 | +0 | +5 | -170 | +0 |
| Celery | +20 | -81 | +1.243 | +0 | +4 | -81 | -2,346 | +0 |
| PyJWT | +0 | -1 | +0.184 | +0 | +1 | -1 | -12 | +0 |
| DiskCache | +24 | -13 | +7.122 | +0 | +0 | -35 | +60 | +0 |
| Arrow | -1 | -13 | +1.185 | +0 | +0 | -8 | -186 | +0 |
| WTForms | +8 | +0 | +2.186 | +0 | +0 | -9 | +6 | +0 |
| Furl | +9 | -2 | +3.587 | +4 | +0 | -10 | -357 | +0 |
| Mezzanine | +8 | -34 | +1.094 | +0 | +0 | -19 | -554 | +0 |
| Scale-3 | +136 | +30 | +1.561 | +0 | +5 | -105 | -2,624 | +0 |
| Dev-6 | +48 | -63 | +2.354 | +4 | +1 | -82 | -1,043 | +0 |
| All nine | +184 | -33 | +1.792 | +4 | +6 | -187 | -3,667 | +0 |

## Library build

### Retrieval and selected seeds

| Group | Offers | IR-unique | Child | Seen sites | Site matches | Site % | Targets found / seen | Target % | Static picks | Guided picks | Static mean | Guided mean |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 1,155 | 1,155 | 3 | 235 | 234 | 99.57 | 243 / 246 | 98.78 | 1,155 | 910 | 1.000 | 0.788 |
| Lektor | 725 | 723 | 3 | 327 | 327 | 100.00 | 362 / 365 | 99.18 | 725 | 498 | 1.000 | 0.687 |
| Celery | 2,057 | 2,039 | 17 | 649 | 635 | 97.84 | 714 / 745 | 95.84 | 2,057 | 1,326 | 1.000 | 0.645 |
| PyJWT | 4 | 4 | 0 | 3 | 3 | 100.00 | 3 / 6 | 50.00 | 4 | 2 | 1.000 | 0.500 |
| DiskCache | 103 | 103 | 4 | 82 | 82 | 100.00 | 86 / 86 | 100.00 | 103 | 88 | 1.000 | 0.854 |
| Arrow | 116 | 116 | 0 | 43 | 43 | 100.00 | 52 / 52 | 100.00 | 116 | 77 | 1.000 | 0.664 |
| WTForms | 97 | 97 | 0 | 73 | 73 | 100.00 | 109 / 114 | 95.61 | 96 | 100 | 0.990 | 1.031 |
| Furl | 47 | 47 | 0 | 38 | 36 | 94.74 | 36 / 38 | 94.74 | 43 | 38 | 0.915 | 0.809 |
| Mezzanine | 263 | 263 | 0 | 78 | 78 | 100.00 | 85 / 85 | 100.00 | 263 | 210 | 1.000 | 0.798 |
| Scale-3 | 3,937 | 3,917 | 23 | 1,211 | 1,196 | 98.76 | 1,319 / 1,356 | 97.27 | 3,937 | 2,734 | 1.000 | 0.694 |
| Dev-6 | 630 | 630 | 4 | 317 | 315 | 99.37 | 371 / 381 | 97.38 | 625 | 515 | 0.992 | 0.817 |
| All nine | 4,567 | 4,547 | 27 | 1,528 | 1,511 | 98.89 | 1,690 / 1,737 | 97.29 | 4,562 | 3,249 | 0.999 | 0.711 |

### Top-1 agreement

| Group | Tie changes | Nonempty | Same head | % of all | % of answers | Multi answers | Multi static % | Multi rank % | Multi display % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 40 | 877 | 821 | 71.08 | 93.61 | 204 | 72.55 | 73.04 | 32.35 |
| Lektor | 8 | 480 | 449 | 61.93 | 93.54 | 108 | 71.30 | 70.37 | 24.07 |
| Celery | 132 | 1,282 | 1,110 | 53.96 | 86.58 | 533 | 67.73 | 65.85 | 32.27 |
| PyJWT | 0 | 2 | 0 | 0.00 | 0.00 | 2 | 0.00 | 0.00 | 100.00 |
| DiskCache | 0 | 88 | 45 | 43.69 | 51.14 | 55 | 21.82 | 21.82 | 36.36 |
| Arrow | 19 | 69 | 69 | 59.48 | 100.00 | 20 | 100.00 | 5.00 | 10.00 |
| WTForms | 0 | 87 | 79 | 81.44 | 90.80 | 46 | 82.61 | 82.61 | 13.04 |
| Furl | 0 | 38 | 15 | 31.91 | 39.47 | 32 | 28.12 | 28.12 | 25.00 |
| Mezzanine | 3 | 195 | 176 | 66.92 | 90.26 | 58 | 67.24 | 67.24 | 25.86 |
| Scale-3 | 180 | 2,639 | 2,380 | 60.45 | 90.19 | 845 | 69.35 | 68.17 | 31.24 |
| Dev-6 | 22 | 479 | 384 | 60.95 | 80.17 | 213 | 55.40 | 46.48 | 24.88 |
| All nine | 202 | 3,118 | 2,764 | 60.52 | 88.65 | 1,058 | 66.54 | 63.80 | 29.96 |

### Recovery on missed sites

| Group | Static hits | L first | L any | Static misses | First | Any | Lost | Beyond | Rank misses | First / misses | First % | Any % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 228 | 228 | 228 | 6 | 3 | 3 | 3 | 0 | 6 | 3 / 6 | 50.00 | 50.00 |
| Lektor | 304 | 311 | 314 | 23 | 14 | 16 | 6 | 0 | 24 | 15 / 24 | 62.50 | 70.83 |
| Celery | 543 | 597 | 600 | 92 | 64 | 67 | 10 | 0 | 95 | 66 / 95 | 69.47 | 72.63 |
| PyJWT | 0 | 2 | 2 | 3 | 2 | 2 | 0 | 0 | 3 | 2 / 3 | 66.67 | 66.67 |
| DiskCache | 48 | 78 | 78 | 34 | 34 | 34 | 4 | 0 | 34 | 34 / 34 | 100.00 | 100.00 |
| Arrow | 33 | 33 | 36 | 10 | 0 | 3 | 0 | 0 | 18 | 8 / 18 | 44.44 | 61.11 |
| WTForms | 63 | 63 | 64 | 10 | 4 | 5 | 4 | 0 | 10 | 4 / 10 | 40.00 | 50.00 |
| Furl | 15 | 38 | 38 | 21 | 21 | 21 | 0 | 2 | 21 | 21 / 21 | 100.00 | 100.00 |
| Mezzanine | 69 | 67 | 69 | 9 | 1 | 3 | 3 | 0 | 9 | 1 / 9 | 11.11 | 33.33 |
| Scale-3 | 1,075 | 1,136 | 1,142 | 121 | 81 | 86 | 19 | 0 | 125 | 84 / 125 | 67.20 | 71.20 |
| Dev-6 | 228 | 281 | 287 | 87 | 62 | 68 | 11 | 2 | 95 | 70 / 95 | 73.68 | 80.00 |
| All nine | 1,303 | 1,417 | 1,429 | 208 | 143 | 154 | 30 | 2 | 220 | 154 / 220 | 70.00 | 75.00 |

### Observed expressions and remaining gaps

| Group | Arm | Seen | Matched | Other | Miss | Menu | Abstain | Choice | Placement | Cap | Admission | Export | Gained | Lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | P0 | 235 | 56 | 0 | 179 | 1 | 0 | 6 | 3 | 169 | 0 | 0 | 1 | 3 |
| Supervisor | L | 235 | 57 | 1 | 177 | 1 | 5 | 1 | 3 | 167 | 0 | 0 | 3 | 1 |
| Lektor | P0 | 327 | 93 | 3 | 231 | 0 | 0 | 20 | 7 | 203 | 1 | 0 | 5 | 66 |
| Lektor | L | 327 | 154 | 3 | 170 | 0 | 7 | 3 | 9 | 146 | 5 | 0 | 66 | 5 |
| Celery | P0 | 649 | 95 | 1 | 553 | 14 | 0 | 91 | 36 | 407 | 5 | 0 | 5 | 56 |
| Celery | L | 649 | 146 | 1 | 502 | 13 | 17 | 18 | 38 | 405 | 11 | 0 | 56 | 5 |
| Scale-3 | P0 | 1,211 | 244 | 4 | 963 | 15 | 0 | 117 | 46 | 779 | 6 | 0 | 11 | 125 |
| Scale-3 | L | 1,211 | 357 | 5 | 849 | 14 | 29 | 22 | 50 | 718 | 16 | 0 | 125 | 11 |
| Dev-6 | P0 | 317 | 179 | 3 | 135 | 2 | 0 | 84 | 20 | 16 | 13 | 0 | 11 | 74 |
| Dev-6 | L | 317 | 245 | 0 | 72 | 0 | 12 | 18 | 22 | 0 | 20 | 0 | 74 | 11 |
| All nine | P0 | 1,528 | 423 | 7 | 1,098 | 17 | 0 | 201 | 66 | 795 | 19 | 0 | 22 | 199 |
| All nine | L | 1,528 | 602 | 5 | 921 | 14 | 41 | 40 | 72 | 718 | 36 | 0 | 199 | 22 |

### What changed at newly covered or lost expressions?

| Fixed comparison | Group | Direction | Changed | Other | New match | Both, changed | Same, cap → placed | Same, other |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| P0 → L | Scale-3 | gain | 125 | 4 | 17 | 2 | 88 | 14 |
| P0 → L | Scale-3 | loss | 11 | 0 | 4 | 2 | 0 | 5 |
| P0 → L | Dev-6 | gain | 74 | 0 | 57 | 0 | 15 | 2 |
| P0 → L | Dev-6 | loss | 11 | 0 | 9 | 2 | 0 | 0 |
| −O → L | Scale-3 | gain | 125 | 4 | 17 | 2 | 88 | 14 |
| −O → L | Scale-3 | loss | 11 | 0 | 4 | 2 | 0 | 5 |
| −O → L | Dev-6 | gain | 74 | 0 | 57 | 0 | 15 | 2 |
| −O → L | Dev-6 | loss | 11 | 0 | 9 | 2 | 0 | 0 |

### Placement of witness-matching choices

| Project | Arm | Placed / picks | Matches | No IR | No anchor | Veto | Cap | Cap unexported | Group | Admitted | Exported | Both | Audit s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | P0 | 200 / 1,155 | 228 | 0 | 3 | 0 | 179 | 169 | 0 | 46 | 56 | 46 | 102.492 |
| Supervisor | L | 200 / 910 | 228 | 0 | 3 | 0 | 177 | 168 | 0 | 48 | 57 | 48 | 102.176 |
| Lektor | P0 | 200 / 725 | 304 | 0 | 7 | 0 | 206 | 203 | 0 | 90 | 93 | 90 | 86.477 |
| Lektor | L | 200 / 498 | 314 | 0 | 9 | 0 | 154 | 146 | 0 | 145 | 154 | 145 | 102.183 |
| Celery | P0 | 200 / 2,057 | 543 | 0 | 37 | 0 | 414 | 407 | 0 | 80 | 95 | 80 | 194.161 |
| Celery | L | 200 / 1,326 | 600 | 0 | 39 | 0 | 419 | 405 | 0 | 126 | 146 | 126 | 182.018 |
| PyJWT | P0 | 2 / 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.000 |
| PyJWT | L | 0 / 2 | 2 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.000 |
| DiskCache | P0 | 98 / 103 | 48 | 0 | 2 | 0 | 0 | 0 | 0 | 44 | 44 | 44 | 0.006 |
| DiskCache | L | 84 / 88 | 78 | 0 | 2 | 0 | 0 | 0 | 0 | 73 | 73 | 73 | 0.001 |
| Arrow | P0 | 110 / 116 | 33 | 0 | 6 | 0 | 0 | 0 | 0 | 20 | 22 | 20 | 0.001 |
| Arrow | L | 71 / 77 | 36 | 0 | 6 | 0 | 0 | 0 | 0 | 19 | 21 | 19 | 0.001 |
| WTForms | P0 | 85 / 96 | 63 | 0 | 9 | 0 | 0 | 0 | 0 | 51 | 54 | 51 | 0.002 |
| WTForms | L | 84 / 100 | 64 | 0 | 9 | 0 | 0 | 0 | 0 | 51 | 56 | 51 | 0.001 |
| Furl | P0 | 42 / 43 | 15 | 0 | 1 | 0 | 0 | 0 | 0 | 14 | 14 | 14 | 0.001 |
| Furl | L | 36 / 38 | 38 | 0 | 2 | 0 | 0 | 0 | 0 | 36 | 36 | 36 | 0.001 |
| Mezzanine | P0 | 200 / 263 | 69 | 0 | 5 | 0 | 17 | 16 | 0 | 44 | 45 | 44 | 77.576 |
| Mezzanine | L | 185 / 210 | 69 | 0 | 4 | 0 | 0 | 0 | 0 | 57 | 59 | 57 | 68.283 |

### Guided minus static selection with the remaining components fixed

| Group | Δ hits | Δ exports | Δ W pp | Δ joint | Δ mono | Δ D1 | Δ D5 | Δ flags |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | +4 | +3 | +0.164 | +0 | +0 | -32 | -89 | +0 |
| Lektor | +108 | +113 | +3.098 | +0 | +0 | +4 | -191 | +0 |
| Celery | +16 | -86 | +1.239 | +0 | +0 | -78 | -2,270 | +0 |
| PyJWT | +0 | -1 | +0.197 | +0 | +1 | -1 | -11 | +0 |
| DiskCache | +29 | -8 | +9.540 | +0 | +0 | -35 | +122 | +0 |
| Arrow | -1 | -30 | +2.982 | +0 | +0 | -8 | -189 | +0 |
| WTForms | +8 | +0 | +2.204 | +0 | +0 | -9 | +6 | +0 |
| Furl | +7 | -5 | +3.977 | +0 | +0 | -11 | -285 | +0 |
| Mezzanine | +11 | -29 | +1.249 | +0 | +0 | -19 | -540 | +0 |
| Scale-3 | +128 | +30 | +1.563 | +0 | +0 | -106 | -2,550 | +0 |
| Dev-6 | +54 | -73 | +2.761 | +0 | +1 | -83 | -897 | +0 |
| All nine | +182 | -43 | +1.919 | +0 | +1 | -189 | -3,447 | +0 |

## Checking the static-selector control

Each −O solve used the P0 seed plan and L's non-seed plans and scheduling prefix. We separately verified the −O placements on all 9,134 offers across both builds. Of these, 9,044 had both the same preceding atom count and the same placement outcome as P0. Admissions and exports were evaluated afresh. The placement checks used 1,423.627 CPU seconds, with 5,078 auxiliary candidate checks, 5,078 refusals and 19.220 seconds inside contract verification. The timing excludes the later join to observed expressions.

[Static-selector costs](scale3_seed_control_work.csv) · [Control coverage](scale3_seed_control_paths.csv) · [Control changes](scale3_seed_control_changes.csv) · [P0 versus L changes](scale3_seed_changes.csv)

[Exact denominators and top-1 rates](scale3_selection.csv) · [Placement reasons and audit CPU](scale3_placement.csv) · [Paired differences](scale3_paired.csv) · [All scored offers](scale3_placement.json) · [Expression outcomes](scale3_seed_paths.csv)
