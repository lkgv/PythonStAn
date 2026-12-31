# Pyxis 3.1 · M73 receiver provenance audit

31 December 2026 · Dev-6 · Statistical checkpoint for the original paired arms and a separate correction

**The original DeepSeek policy finds 30 more witnessed production pairs with 64 fewer exports. The positive gain in exact native support does not survive scrutiny.** Of two additional exact exports, just one has a matching native exact label. It comes from the same receiver fallback implicated in four library-only gains. With that fallback removed, the two affected libraries tie on both exact measures. Keep the 57-project evaluation on hold.

[Study commitments](RECEIVER_EVIDENCE_PLAN.md) · [40 graph records](receiver_comparison.json) · [Four call-site interventions](receiver_provenance.json) · [Prior callable control](CALLABLE_EVIDENCE.md)

## 1. Reading the measurements

P0 is Pyxis-0. L is the coupled DeepSeek policy. Both use local refinement, VerifyGate, OpenSeed and AdaptPolicy. The full runs include test code. Filtering the resulting pairs to production leaves the solver's test callers in place. The library experiment removes the other files before solving and reuses the original policy panel. It is a deployment sensitivity using known projects.

Each hit is one distinct caller–callee pair in the archived reference. Recall is hits divided by reference pairs. Witnessed share is hits divided by exported pairs. Unobserved exports can still be real. The share estimates precision against incomplete observations, and F1 is its harmonic mean with recall. Tests, nested calls, local forms and name resolution can all affect the reference. Component counts here do not establish a new proof at the exact expression.

* **Exact** counts hits with at least one exact current-client export, following the original definition.
* **Joint** requires a native exact edge and a current exact export on the same source line before counting pairs. A line can contain more than one expression. The four interventions below additionally identify IR statements.
* **Dual** counts hits with exact and heuristic native support at a common line. This diagnostic can overlap the other columns. A separate proof can support the same pair as a speculative proposal.

## 2. Original paired results

| Cohort and arm | Hits / observed | Exports | Recall % | Witnessed share % | F1 % | Exact hits | Joint hits | Dual hits |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Full input, production, P0 | 948 / 1,412 | 2,955 | 67.14 | 32.08 | 43.42 | 795 | 721 | 88 |
| Full input, production, L | 978 / 1,412 | 2,891 | 69.26 | 33.83 | 45.46 | 797 | 722 | 100 |
| Full input, all files, P0 | 3,045 / 5,009 | 7,068 | 60.79 | 43.08 | 50.43 | 2,679 | 2,452 | 94 |
| Full input, all files, L | 3,076 / 5,009 | 7,006 | 61.41 | 43.91 | 51.20 | 2,681 | 2,453 | 106 |
| Library input, production, P0 | 843 / 1,412 | 2,779 | 59.70 | 30.33 | 40.23 | 673 | 607 | 85 |
| Library input, production, L | 869 / 1,412 | 2,710 | 61.54 | 32.07 | 42.16 | 677 | 611 | 98 |

In production with full inputs, 36 gained and six lost pairs yield the net gain of 30. The corresponding deployment comparison has 53 gains and 27 losses. Furl accounts for 17 of the 27 losses and 21 of the gains. The library net hides substantially more churn.

### Project differences

Each project row shows P0 → L. Gain and loss concern observed pairs. The last column counts hits with matching exact support in both stores in each arm.

#### Full input, production

| Project | Reference | Hits | Gain / loss | Exports | Recall Δ pp | Share Δ pp | Exact | Joint |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| PyJWT | 103 | 85 → 85 | +0 / −0 | 214 → 213 | +0.00 | +0.19 | 85 → 85 | 82 → 82 |
| DiskCache | 267 | 201 → 205 | +4 / −0 | 440 → 427 | +1.50 | +2.33 | 190 → 190 | 188 → 188 |
| Arrow | 170 | 109 → 108 | +0 / −1 | 312 → 299 | -0.59 | +1.18 | 99 → 99 | 97 → 97 |
| WTForms | 282 | 122 → 129 | +9 / −2 | 368 → 366 | +2.48 | +2.09 | 74 → 76 | 54 → 55 |
| Furl | 251 | 185 → 197 | +12 / −0 | 283 → 282 | +4.78 | +4.49 | 148 → 148 | 109 → 109 |
| Mezzanine | 339 | 246 → 254 | +11 / −3 | 1,338 → 1,304 | +2.36 | +1.09 | 199 → 199 | 191 → 191 |

#### Full input, all files

| Project | Reference | Hits | Gain / loss | Exports | Recall Δ pp | Share Δ pp | Exact | Joint |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| PyJWT | 627 | 601 → 601 | +0 / −0 | 1,105 → 1,104 | +0.00 | +0.05 | 601 → 601 | 597 → 597 |
| DiskCache | 844 | 668 → 672 | +4 / −0 | 1,468 → 1,455 | +0.47 | +0.68 | 648 → 648 | 602 → 602 |
| Arrow | 1,217 | 530 → 529 | +0 / −1 | 965 → 952 | -0.08 | +0.64 | 520 → 520 | 517 → 517 |
| WTForms | 1,161 | 481 → 489 | +11 / −3 | 1,317 → 1,317 | +0.69 | +0.61 | 357 → 359 | 269 → 270 |
| Furl | 651 | 438 → 450 | +12 / −0 | 703 → 702 | +1.84 | +1.80 | 284 → 284 | 216 → 216 |
| Mezzanine | 509 | 327 → 335 | +11 / −3 | 1,510 → 1,476 | +1.57 | +1.04 | 269 → 269 | 251 → 251 |

#### Library input, production

| Project | Reference | Hits | Gain / loss | Exports | Recall Δ pp | Share Δ pp | Exact | Joint |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| PyJWT | 103 | 85 → 85 | +0 / −0 | 207 → 206 | +0.00 | +0.20 | 85 → 85 | 82 → 82 |
| DiskCache | 267 | 145 → 154 | +13 / −4 | 342 → 333 | +3.37 | +3.85 | 123 → 123 | 118 → 118 |
| Arrow | 170 | 94 → 93 | +0 / −1 | 283 → 270 | -0.59 | +1.23 | 84 → 84 | 81 → 81 |
| WTForms | 282 | 120 → 126 | +8 / −2 | 365 → 362 | +2.13 | +1.93 | 70 → 71 | 50 → 51 |
| Furl | 251 | 153 → 157 | +21 / −17 | 247 → 238 | +1.59 | +4.02 | 111 → 114 | 85 → 88 |
| Mezzanine | 339 | 246 → 254 | +11 / −3 | 1,335 → 1,301 | +2.36 | +1.10 | 200 → 200 | 191 → 191 |

## 3. Paired sensitivity

The project is the unit. Each row enumerates all 46,656 ordered draws of six projects with replacement, grouped by their 462 multiplicity patterns. The pooled difference of ratios is recomputed for each draw. The interval gives the weighted 2.5th and 97.5th percentiles. The two-sided randomization measure enumerates all 64 within-project arm swaps, including the observed arrangement and ties. A small selected development sample and multiple comparisons limit inference. The randomization measure and bootstrap answer different questions. Read both as diagnostics.

All rate changes are percentage points. The project mean gives equal weight to each repository. The leave-one-out range removes one entire repository from both sides.

| Panel and metric | Pooled Δ | Project mean | 95% resampling range | Leave-one-out range | Higher / tied / lower | Swap p |
|---|---:|---:|---:|---:|---:|---:|
| Full input, production, recall | +2.125 | +1.755 | [+0.760, +3.345] | [+1.550, +2.496] | 4 / 1 / 1 | 0.12500 |
| Full input, production, witnessed share | +1.748 | +1.895 | [+1.113, +3.011] | [+1.379, +2.207] | 6 / 0 / 0 | 0.03125 |
| Full input, production, F1 | +2.040 | +1.951 | [+1.287, +3.130] | [+1.620, +2.243] | 6 / 0 / 0 | 0.03125 |
| Full input, production, joint hits | +1.000 | +0.167 | [+0.000, +3.000] | [+0.000, +1.000] | 1 / 5 / 0 | 1.00000 |
| Full input, all files, recall | +0.619 | +0.749 | [+0.160, +1.224] | [+0.436, +0.844] | 4 / 1 / 1 | 0.12500 |
| Full input, all files, witnessed share | +0.824 | +0.804 | [+0.439, +1.232] | [+0.664, +0.949] | 6 / 0 / 0 | 0.03125 |
| Full input, all files, F1 | +0.776 | +0.790 | [+0.346, +1.250] | [+0.610, +0.903] | 6 / 0 / 0 | 0.03125 |
| Full input, all files, joint hits | +1.000 | +0.167 | [+0.000, +3.000] | [+0.000, +1.000] | 1 / 5 / 0 | 1.00000 |
| Library input, production, recall | +1.841 | +1.477 | [+0.741, +2.610] | [+1.485, +2.174] | 4 / 1 / 1 | 0.12500 |
| Library input, production, witnessed share | +1.732 | +2.054 | [+1.130, +3.048] | [+1.438, +2.304] | 6 / 0 / 0 | 0.03125 |
| Library input, production, F1 | +1.935 | +1.842 | [+1.273, +2.793] | [+1.629, +2.119] | 6 / 0 / 0 | 0.03125 |
| Library input, production, joint hits | +4.000 | +0.667 | [+0.000, +10.000] | [+1.000, +4.000] | 2 / 4 / 0 | 0.50000 |

## 4. Forensics on the apparent exact gain

Full-source production has two incremental exact exports, both in WTForms. The export from `Field.ngettext` to `DummyTranslations.ngettext` lacks an incremental matching native exact edge. Only `Field.validate → Field.check_validators` survives the line match. That second pair is also one of the four below. The precise intervention was run on the library inputs, so the full-source comparison remains uncredited pending a corrected broad replay.

The diagnostic selected all newly exact native lines with a simultaneous heuristic label in these libraries. In each unmodified rerun the stored domain, current exports, raw edges, type records, parameters and phase counters matched the original. It then disabled only the declaration-based receiver contribution in the affected functions. No caller, driver or execution label was supplied to the solver.

| Caller → callee | Line | IR read → call | Self slot | Exact / heuristic / open ports | Synthetic site | After withdrawal |
|---|---:|---:|---:|---:|---:|---:|
| `Query.add → _items` | 655 | 2430 → 2431 | 2572 | 0 / 1 / 8 | -70 | Heuristic only |
| `Query.remove → load` | 680 | 2474 → 2477 | 2620 | 0 / 1 / 10 | -70 | Heuristic only |
| `Query.remove → _items` | 684 | 2489 → 2490 | 2620 | 0 / 1 / 10 | -70 | Heuristic only |
| `Field.validate → check_validators` | 179 | 1620 → 1621 | 1896 | 0 / 1 / 3 | -59 | Heuristic only |

The failure was in the deterministic demand backfill. The first parameter had zero exact receiver atoms in each case. Openness triggered construction of a receiver from its declaring class and a bounded subclass list. Attribute resolution then consumed that fresh instance as exact. The negative allocation number alone is inconclusive because checked external entry constraints can also use synthetic sites. Here the missing producer and the controlled withdrawal identify the unsupported contribution. Both the native store and the exporter retain all four heuristic calls.

## 5. Effect of the general fix

The correction removes that fallback throughout the analyzer. It also recognizes a straight-line, unshadowed `object.__new__(cls)` hook bound to an actual class call, while retaining unresolved effects. This avoids losing a genuine inherited method through an unmodeled constructor. The M72 callable rule stays off. Only these two libraries enter this comparison. All four policy pairs retain their proposal selections, verification requests and routing digests.

| Cohort and arm | Hits / observed | Exports | Recall % | Witnessed share % | F1 % | Exact hits | Joint hits | Dual hits |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Original, P0 | 273 / 533 | 612 | 51.22 | 44.61 | 47.69 | 181 | 135 | 37 |
| Original, L | 283 / 533 | 600 | 53.10 | 47.17 | 49.96 | 185 | 139 | 42 |
| Corrected, P0 | 268 / 533 | 601 | 50.28 | 44.59 | 47.27 | 142 | 103 | 6 |
| Corrected, L | 280 / 533 | 592 | 52.53 | 47.30 | 49.78 | 142 | 103 | 6 |

| Project, arm | Hits | Exact | Joint | Still exported, lost exact label | No longer exported |
|---|---:|---:|---:|---:|---:|
| WTForms, P0 | 120 → 116 | 70 → 40 | 50 → 24 | 26 | 4 |
| Furl, P0 | 153 → 152 | 111 → 102 | 85 → 79 | 8 | 1 |
| WTForms, L | 126 → 124 | 71 → 40 | 51 → 24 | 29 | 2 |
| Furl, L | 157 → 156 | 114 → 102 | 88 → 79 | 11 | 1 |

L loses three witnessed exports in this two-project retest and P0 loses five. In L the losses are `omdict1D.set → _set`, `SelectFieldBase.__iter__ → Field.__init__` and `Field.ngettext → DummyTranslations.ngettext`. P0 also loses the matching `Field.gettext` call and `SelectFieldBase.__iter__ → SelectField.iter_choices`. The JSON preserves all changed observed pairs. Any lexical recovery must use speculative admission and preserve active abstentions.

## 6. Decision and reproducibility

The engineering gain is a corrected provenance boundary. The two-project retest retains a 12-hit advantage and nine fewer exports for L. A tie on exact support, the prior [micro threshold miss](COUPLED_MICRO_REPORT.md), and false unreachable verdicts under ordinary library root discovery prevent transfer. Broader ablations, the separate library-entry analysis and the all-project correction remain separate experiments. No new model calls were needed.

Run these commands from the branch root with Python 3.12 and the repository dependencies.

```bash
python -m scripts.v31.fp_receiver_effect
python -m scripts.v31.fp_receiver_summary
python -m scripts.v31.fp_project_contrasts
python -m pytest -q tests/soundness/test_receiver_evidence.py tests/soundness/test_receiver_study.py
```

The public checks use the bundled data. For a historical intervention with the original local inputs, copy `scripts/v31/fp_receiver_effect.py` into the M72 checkout at `069e851019ffd0cd59af01c64204ce9197a019d7` and add `--historical`. The full rerun uses the original M69 matrix plus M73 `python -m scripts.v31.fp_callable_trial ARM UID library invocation_p73_original original` for P0 and L on 28 and 41. Rebuild the table with `python -m scripts.v31.fp_receiver_summary --build`. Private raw traces, environment settings, credentials and caches are excluded.

The isolated M73 checkout passed 5,019 tests with two skips in 995.63 seconds. Both skips require separately staged DyPyBench PASS inputs. The first run exposed one prior expectation that even a transparent allocator could never support a method. The revised test demands exact support at both boundaries for that original example, while a separate opaque allocator must still fail closed admission. This distinguishes the new proof from unconditional allocation.
