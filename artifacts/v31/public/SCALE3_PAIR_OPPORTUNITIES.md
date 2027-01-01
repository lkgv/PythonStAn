# Which missing pairs did DeepSeek actually identify?

**Dialogue nominated a trace-supported target for 100/104 (96.15%) of the distinct missing exports available in the production menus.** The cached S3 suggestions covered 91 and Bind4 covered 92. Dialogue identified 8 more missing pairs than Bind4 with 55.48% fewer names. This is a property of the selector. The native verifier can still reject any of these paths.

The reference here is the **original S2R −V** run at K = 200. The analysis is retrospective, after sealing all new votes. A gap means that a recorded caller–callee pair is absent in that reference. The columns count opportunities for direct recovery. They give no credit for an emitted edge, a solver speedup or a closed prediction. The Study C and D evaluations have their own within-study controls.

## 1 · Production observations, full build

| Choice | Names | Expressions | Targets | Unique pairs | Export gaps | Known site | Joint gaps | Known site | Export gaps / 100 names |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Observed | 324 | 292 | 324 | 312 | 121 | 16 | 221 | 116 | — |
| Available | 4590 | 279 | 303 | 291 | 104 | 10 | 200 | 106 | — |
| Menu1 | 1070 | 146 | 146 | 142 | 45 | 5 | 99 | 59 | 4.21 |
| Bind1 | 1055 | 219 | 219 | 209 | 54 | 6 | 140 | 92 | 5.12 |
| Bind4 | 2235 | 269 | 285 | 273 | 92 | 9 | 187 | 104 | 4.12 |
| S3 | 1063 | 268 | 280 | 268 | 91 | 7 | 184 | 100 | 8.56 |
| First · #1 | 666 | 250 | 250 | 240 | 65 | 6 | 154 | 95 | 9.76 |
| First | 798 | 257 | 274 | 264 | 85 | 10 | 178 | 103 | 10.65 |
| Dialogue · #1 | 751 | 266 | 266 | 256 | 78 | 6 | 169 | 97 | 10.39 |
| Dialogue | 995 | 275 | 297 | 285 | 100 | 10 | 195 | 105 | 10.05 |

**Where the signal goes.** Dialogue named 995 targets across all inputs. The passing traces confirm at least one name at 275 expressions and confirm 297 individual expression–target associations. Deduplicating caller–callee pairs within each project leaves 285 pairs. Of those, 185 are already in the export and 100 are missing. Of the 100 missing pairs, only 10 have any exact or heuristic candidate at an aligned statement in −V. The other 90 need a producer or call target to be established. A known site may have an entirely unrelated candidate. Unknown sites are not necessarily unreachable.

Of the 21 missing observed pairs Dialogue did not identify, **17 had no target available in the new menus** and 4 were available. More reasoning on identical menus has limited remaining headroom. Missing source paths, candidate construction and native verification warrant separate measurements.

| Panel | Observed | Menu | Bind1 | Bind4 | S3 | First | Dialogue | vs S3 | vs Bind4 | Joint · Dialogue |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 9 | 9 | 7 | 8 | 9 | 9 | 9 | +0 / −0 | +1 / −0 | 11 |
| Lektor | 19 | 19 | 11 | 14 | 14 | 16 | 18 | +5 / −1 | +4 / −0 | 34 |
| Celery | 83 | 66 | 30 | 60 | 61 | 50 | 63 | +4 / −2 | +6 / −3 | 85 |
| PyJWT | 0 | 0 | 0 | 0 | 0 | 0 | 0 | +0 / −0 | +0 / −0 | 0 |
| DiskCache | 4 | 4 | 2 | 4 | 1 | 4 | 4 | +3 / −0 | +0 / −0 | 29 |
| Arrow | 1 | 1 | 0 | 1 | 1 | 1 | 1 | +0 / −0 | +0 / −0 | 8 |
| WTForms | 4 | 4 | 3 | 4 | 4 | 4 | 4 | +0 / −0 | +0 / −0 | 10 |
| Furl | 1 | 1 | 1 | 1 | 1 | 1 | 1 | +0 / −0 | +0 / −0 | 18 |
| Mezzanine | 0 | 0 | 0 | 0 | 0 | 0 | 0 | +0 / −0 | +0 / −0 | 0 |
| Scale-3 | 111 | 94 | 48 | 82 | 84 | 75 | 90 | +9 / −3 | +11 / −3 | 130 |
| Dev-6 | 10 | 10 | 6 | 10 | 7 | 10 | 10 | +3 / −0 | +0 / −0 | 65 |
| All-9 | 121 | 104 | 54 | 92 | 91 | 85 | 100 | +12 / −3 | +11 / −3 | 195 |

The two comparison columns give gross new and lost export opportunities relative to each named selector, recomputed at the level of pairs. An expression-level increase can revisit the same caller–callee pair. The final column uses a stricter target and overlaps the export gaps.

## 2 · Production observations, library build

| Choice | Names | Expressions | Targets | Unique pairs | Export gaps | Known site | Joint gaps | Known site | Export gaps / 100 names |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Observed | 324 | 292 | 324 | 312 | 129 | 16 | 242 | 129 | — |
| Available | 4590 | 279 | 303 | 291 | 112 | 10 | 221 | 119 | — |
| Menu1 | 1070 | 146 | 146 | 142 | 49 | 4 | 107 | 62 | 4.58 |
| Bind1 | 1055 | 219 | 219 | 209 | 60 | 6 | 156 | 102 | 5.69 |
| Bind4 | 2235 | 269 | 285 | 273 | 100 | 10 | 208 | 118 | 4.47 |
| S3 | 1063 | 268 | 280 | 268 | 99 | 7 | 203 | 111 | 9.31 |
| First · #1 | 666 | 250 | 250 | 240 | 72 | 6 | 175 | 109 | 10.81 |
| First | 798 | 257 | 274 | 264 | 92 | 9 | 199 | 116 | 11.53 |
| Dialogue · #1 | 751 | 266 | 266 | 256 | 85 | 7 | 187 | 109 | 11.32 |
| Dialogue | 995 | 275 | 297 | 285 | 107 | 9 | 216 | 118 | 10.75 |

| Panel | Observed | Menu | Bind1 | Bind4 | S3 | First | Dialogue | vs S3 | vs Bind4 | Joint · Dialogue |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 10 | 10 | 7 | 9 | 10 | 9 | 9 | +0 / −1 | +1 / −1 | 11 |
| Lektor | 20 | 20 | 12 | 15 | 15 | 17 | 19 | +5 / −1 | +4 / −0 | 34 |
| Celery | 85 | 68 | 32 | 62 | 63 | 52 | 65 | +4 / −2 | +6 / −3 | 85 |
| PyJWT | 0 | 0 | 0 | 0 | 0 | 0 | 0 | +0 / −0 | +0 / −0 | 0 |
| DiskCache | 10 | 10 | 7 | 10 | 7 | 10 | 10 | +3 / −0 | +0 / −0 | 47 |
| Arrow | 1 | 1 | 0 | 1 | 1 | 1 | 1 | +0 / −0 | +0 / −0 | 8 |
| WTForms | 3 | 3 | 2 | 3 | 3 | 3 | 3 | +0 / −0 | +0 / −0 | 10 |
| Furl | 0 | 0 | 0 | 0 | 0 | 0 | 0 | +0 / −0 | +0 / −0 | 21 |
| Mezzanine | 0 | 0 | 0 | 0 | 0 | 0 | 0 | +0 / −0 | +0 / −0 | 0 |
| Scale-3 | 115 | 98 | 51 | 86 | 88 | 78 | 93 | +9 / −4 | +11 / −4 | 130 |
| Dev-6 | 14 | 14 | 9 | 14 | 11 | 14 | 14 | +3 / −0 | +0 / −0 | 86 |
| All-9 | 129 | 112 | 60 | 100 | 99 | 92 | 107 | +12 / −4 | +11 / −4 | 216 |

The two builds reuse the same trace labels, menus, votes and pair order. Each has its own −V reference. Do not sum the builds or charge a second inference.

## 3 · Denominators and reproducibility

* **Observed** includes every witnessed expression–target association, even if the menu lacked that target. **Available** allows every menu option. Both are diagnostic bounds. They are not executable policies.
* **Bind1** selects the first entry after ordinary arity filtering. **Bind4** keeps up to four. S3 is an unordered set from an earlier vocabulary. Only the live policies have a scored model first choice. See the [paired study](SCALE3_C_DIALOGUE_RESULTS.md) for agreement, abstentions, costs and the 32,768-token results.
* **Expressions** requires at least one matching target. **Targets** counts all witnessed choices at those expressions. **Unique pairs** deduplicates by project and caller–callee identity, including repeats on different lines. Empty menus and abstentions cannot supply a positive. Unwitnessed targets are unassessed.
* **Export gaps** test absence from exported pairs. **Joint gaps** test absence from simultaneous support in native storage and exact export. A gap may count in both. Each **Known site** column counts pairs in the preceding gap column for which at least one matching statement already had a candidate.
* The [expression-to-pair mapping](scale3_expression_pairs.json) uses salted target commitments. It agrees with every pair in the [earlier S3 audit](scale3_demand_headroom.json). Pair ordinals always refer to the full observation order, including in a library build. The solver and inference client do not load this mapping.

[All denominators](scale3_live_opportunities.csv) · [Matched changes](scale3_live_opportunity_changes.csv) · [Property votes](scale3_c_review_proposals.json) · [Original method evidence](scale3_nominations.json)

Only the nine approved development projects are represented. The blind evaluation has not been opened.
