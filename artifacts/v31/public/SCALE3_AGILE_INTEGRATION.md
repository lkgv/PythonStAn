# VerifyGate turns more nominations into exported calls on two projects

**Pyxis 3.1 · Study D · S6D14 · Development evidence, 1 January 2027**

Across PyJWT and WTForms, the guided solver matched **268 of 352** witnessed production pairs.
It gained **17 and lost 6** against matched static selection, while exporting four fewer pairs
overall. The strongest alternative, replacing only the final ranker with a source rule, matched
**266**. The narrow difference is consistent across both projects. **All six arms tied at 115
Joint hits.** The gain in coverage came from open evidence.

The independent Furl library experiment also recovered all 17 earlier missing hits. A run
without extra target advice recovered those same 17. This is a solver improvement shared by both
selectors.

## Full build with production-only scoring

| Arm | Hits | Exports | Recall | Witnessed share | Exact | Joint | CPU s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Study C | 190/352 | 579 | 53.98% | 32.82% | 137 | 115 | 110.08 |
| Earlier | 252/352 | 655 | 71.59% | 38.47% | 137 | 115 | 138.61 |
| Matched | 257/352 | 697 | 73.01% | 36.87% | 137 | 115 | 146.35 |
| Allocate | 260/352 | 696 | 73.86% | 37.36% | 137 | 115 | 139.78 |
| Source | 266/352 | 693 | 75.57% | 38.38% | 137 | 115 | 144.80 |
| Guided | 268/352 | 693 | 76.14% | 38.67% | 137 | 115 | 149.18 |

K stays at 200. Every treatment starts with Study C's guided selections, role decisions and
original questions. Matched replaces all three additional routing stages with deterministic
choices. Earlier keeps guided receiver and family decisions and omits the residual stage.
Allocate keeps those two guided decisions and redistributes the residual quota across the
project by source priority. Source uses the same residual sites and widths as Guided, then
chooses by source. Guided adds the model's residual decisions. The controls isolate a marginal
contribution within a shared system. They do not compare two end-to-end systems with and without
any model use.

The row order above gives PyJWT **84/86/86/88/88/89** hits and WTForms **106/166/171/172/178/179**. The
final guided ranker gained one net hit per project over Source. With two projects,
leave-one-project-out totals are both +1. The two-sided paired sign-flip tail is 2/4. This
exploratory result offers limited evidence about new projects.

### Exact paired changes

| From | To | Gained | Lost | Net | Span gained | Span lost | Joint gained | Joint lost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Study C | Guided | 78 | 0 | 78 | 78 | 0 | 0 | 0 |
| Earlier | Guided | 16 | 0 | 16 | 16 | 0 | 0 | 0 |
| Matched | Guided | 17 | 6 | 11 | 17 | 6 | 0 | 0 |
| Allocate | Guided | 10 | 2 | 8 | 10 | 2 | 0 | 0 |
| Source | Guided | 4 | 2 | 2 | 4 | 2 | 0 | 0 |

Hits count unique project, caller and target combinations present in the trace reference. The
span columns require an auxiliary witness at the original expression with its source line and
provenance also exported. They count a subset of the corresponding gained or lost endpoints. An
Exact hit has exact client support. Joint further requires the matching raw exact record on the
same line. A model suggestion cannot provide that proof. The fraction of exports witnessed in
the test corpus is a proxy for graph size and precision because the corpus is incomplete.

### Search cost

| Arm | Offered | Directed | Requested checks | Base checks | Access checks | Base bind failures | Events | Local CPU s | Limits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Earlier | 142 | 90 | 103 | 690 | 509 | 9 | 629 | 8.632 | 0 |
| Matched | 179 | 117 | 140 | 785 | 509 | 11 | 684 | 5.889 | 0 |
| Allocate | 179 | 117 | 140 | 789 | 509 | 11 | 687 | 6.109 | 0 |
| Source | 179 | 115 | 140 | 770 | 509 | 9 | 684 | 7.686 | 0 |
| Guided | 179 | 115 | 140 | 770 | 509 | 9 | 684 | 5.972 | 0 |

Offered counts target names across the three extra stages. Counters for the original transfer,
access stage and the retained event table differ after filtering, reuse and repeated visits.
Equal offers can yield different work. Local CPU covers the supplemental pass. Total process CPU
includes the solver. These are single shared-machine runs. The evidence does not support a
speedup claim. No fresh inference cost was incurred by replaying these directions. The
historical requests are costed in their own ledgers.

### Including client and test files

| Arm | Hits | Exports | Recall | Witnessed share | Exact | Joint | CPU s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Study C | 1075/1710 | 2419 | 62.87% | 44.44% | 957 | 866 | 110.08 |
| Earlier | 1153/1710 | 2512 | 67.43% | 45.90% | 973 | 940 | 138.61 |
| Matched | 1158/1710 | 2554 | 67.72% | 45.34% | 973 | 940 | 146.35 |
| Allocate | 1161/1710 | 2553 | 67.89% | 45.48% | 973 | 940 | 139.78 |
| Source | 1170/1710 | 2553 | 68.42% | 45.83% | 973 | 940 | 144.80 |
| Guided | 1172/1710 | 2553 | 68.54% | 45.91% | 973 | 940 | 149.18 |

## Independent library build

The first library pilot used the same three projects as the [full-build
pilot](SCALE3_AGILE_NATIVE_PILOT.md). Removing clients changes solver evidence and eligibility.
The full-build scores and library scores must be compared separately.

| Arm | Hits | Exports | Recall | Witnessed share | Exact | Joint | CPU s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Study C | 1132/1720 | 2479 | 65.81% | 45.66% | 822 | 789 | 178.52 |
| Matched | 1407/1720 | 2919 | 81.80% | 48.20% | 822 | 793 | 224.00 |
| Guided | 1410/1720 | 2883 | 81.98% | 48.91% | 822 | 793 | 205.86 |

Guided minus Matched was +2 in PyJWT, +18 in Lektor and -17 in Furl. The small net masks a large
project-specific loss. The Furl follow-up below compares additional passes in this same library
mode.

| Arm | Hits | Exports | Recall | Witnessed share | Exact | Joint | CPU s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Study C | 173/251 | 256 | 68.92% | 67.58% | 107 | 84 | 27.00 |
| Pilot matched | 201/251 | 300 | 80.08% | 67.00% | 107 | 88 | 31.64 |
| Pilot guided | 184/251 | 268 | 73.31% | 68.66% | 107 | 88 | 29.93 |
| Stack skip | 210/251 | 306 | 83.67% | 68.63% | 107 | 88 | 37.04 |
| Stack matched | 224/251 | 330 | 89.24% | 67.88% | 107 | 88 | 29.31 |
| Stack guided | 220/251 | 316 | 87.65% | 69.62% | 107 | 88 | 35.39 |
| Split skip | 225/251 | 322 | 89.64% | 69.88% | 107 | 88 | 33.64 |
| Split matched | 226/251 | 332 | 90.04% | 68.07% | 107 | 88 | 32.21 |
| Split guided | 226/251 | 323 | 90.04% | 69.97% | 107 | 88 | 35.89 |

The shared stack with guided targets restored 13 of the 17 missing pairs via lexical evidence.
Distinguishing getter and setter bodies restored the remaining four. All 17 had
original-expression support and a matching export. Of the last four, three have paths from both
accessor actions and one from the setter alone. Their pair identities are counted once. No
advice was needed to restore these 17. The split guided and matched runs recovered identical
witnessed endpoints, with **323 versus 332** exports. Skipping the extra targets produced 225
hits. The build still had 88 Joint hits under each supplemental policy.

## Soundness, scope and reproduction

All production comparisons retained the same closed type coordinates, closed call sites,
singleton flags and type audit as their Study C control. No new real type violation, dead exit,
budget exhaustion or false silence was found. In library mode each original pilot arm still has
four raw flags in PyJWT. The [type audit](SCALE3_TYPE_FORENSICS.md) distinguishes its external
subclass from mock replacement. These flags remain in the raw totals. No test replacements,
trace clues or outcome-based rankings were used in the solver.

The [variant record](scale3_agile_variants.json) restores four development engines over the
signed Study C and receiver snapshots, their collectors, tests and the resource locks for
**59 planned solves**. Here we report ten integrated runs, six accessor runs and
the separate six-run library pilot with their existing controls. Other plans remain
independently scored. No holdout project or microbenchmark was tuned.

- [Full-build data](scale3_agile_panel_integrated_totals.csv),
[differences](scale3_agile_panel_integrated_deltas.csv),
[costs](scale3_agile_panel_integrated_costs.csv)
- [Library pilot](scale3_agile_native_pilot_library_totals.csv), [paired accessor
results](scale3_agile_panel_accessors_totals.csv), [accessor
costs](scale3_agile_panel_accessors_costs.csv)
- [Research paths](SCALE3_AGILE_RESEARCH_ROADMAP.md), [scoring and reconstruction
code](../../../scripts/s3/agile_panel.py)

Run the following commands at the repository root. The public checks reconstruct code, verify
identities and reconcile the reported counts. End-to-end replay also needs the private inputs
and original receipts.

```sh
python -m scripts.s3.agile_variants --check
python -m scripts.s3.agile_library
python -m scripts.s3.agile_panel integrated
python -m scripts.s3.agile_panel accessors
python -m scripts.s3.report_agile_panel
```
