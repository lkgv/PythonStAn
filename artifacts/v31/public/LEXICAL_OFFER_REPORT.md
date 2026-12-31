# M75 · Furl and WTForms after the receiver correction

31 December 2026 · [Question recorded before the run](LEXICAL_OFFER_PLAN.md) · [Measured proposals and outcomes](lexical_receipts.json) · [Why the owner fallback changed](RECEIVER_AUDIT.md)

**Both policies recover Furl's lost `omdict1D.set → _set` pair without inventing an exact receiver.** The additional choices help P0 more than L. All new calls in this experiment remain speculative in native storage and in the exported call graph. This development pilot supplies no new case for the exact-support gate.

## What changed

The M73 correction removed the ability of a lexical class name by itself to synthesize exact receiver support. The new, optional proposal pass uses that name only after regular proposals, including their fallback, and only within the original 200-atom limit. It skips reviewed spans, including abstentions, and ambiguous lines. It requires an ordinary method calling another ordinary method directly on an unmodified first argument. The symbol, signature and native admission checks run on the additional requests. A predicted receiver is never enough to close an open input.

Both arms reuse the same decisions as in the corrected control. The first part of each trial's decisions, received requests, solver attempts and admissions matches the corresponding control byte for byte after normalization. The offer digest is identical for P0 and L in each library. A stricter check for shadowing by imports, exception handlers, patterns or local definitions was added after the pilot. Comparing the complete source offers before and after the check gives the same ordered offers for all twelve library policies across the six development projects.

## Direct observations

All measurements below use standalone library trees. Each arrow compares the same policy with and without the additional offers, starting with the corrected control. The reference has 251 pairs in Furl and 282 in WTForms. Applied counts are native admissions. Hits count unique observed caller–callee pairs.

| Library | Arm | Eligible | Applied | Hits | Exports | Unwitnessed | Exact hits | Joint hits | CPU seconds |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Furl | P0 | 23 | 58 → 69 | 152 → 157 | 246 → 251 | 94 → 94 | 102 → 102 | 79 → 79 | 44.18 → 56.98 |
| Furl | L | 23 | 54 → 65 | 156 → 158 | 237 → 239 | 81 → 81 | 102 → 102 | 79 → 79 | 59.62 → 44.12 |
| WTForms | P0 | 0 | 115 → 115 | 116 → 116 | 355 → 355 | 239 → 239 | 40 → 40 | 24 → 24 | 48.82 → 50.36 |
| WTForms | L | 0 | 112 → 112 | 124 → 124 | 355 → 355 | 231 → 231 | 40 → 40 | 24 → 24 | 49.93 → 48.63 |

The eleven additional Furl proposals all reach a native statement and current export in each arm. Six were already present for P0 at the same line, and nine for L. The independent passing-phase observers also corroborate all of the new Furl pairs. There are no direct losses. The complete native and client exact line sets are unchanged, including unobserved edges. All eight solves completed 200 local visits. Each timing is a single CPU observation on shared hardware.

| New direct pair | Source line | P0 | L |
| :--- | ---: | :--- | :--- |
| `omdict1D.set → omdict1D._set` | 45 | Added | Added |
| `Path.normalize → Path.load` | 361 | Added | Added |
| `Query.add → Query._items` | 655 | Added | Already supported |
| `Query.remove → Query.load` | 680 | Added | Already supported |
| `Query.remove → Query._items` | 684 | Added | Already supported |

The full pilot narrows the two-library hit difference from 12 to nine. It also shows why static coverage is an important control for attributing gains to the model. WTForms' missing inherited dispatches remain outside this rule.

## Safety and indirect effects

Furl's fully covered positive type sites rise from 171 to 172 for P0 and from 163 to 164 for L. Closed-site totals remain 65 in Furl and 147 in WTForms. There are zero residual closed-type or exit violations across the two projects in each treatment. All reachability digests remain identical to the corresponding controls. This preserves Furl's zero false silences and leaves WTForms' three errors unresolved under the ordinary classifier.

| Five-hop Furl query | P0 control | P0 with extra choices | L control | L with extra choices |
| :--- | ---: | ---: | ---: | ---: |
| Predicted destinations | 1,334 | 1,371 | 996 | 1,023 |
| Destinations with a fully witnessed path | 473 | 490 | 502 | 514 |
| Unwitnessed destinations | 728 | 747 | 456 | 469 |

A direct edge corroborated in one invocation can connect to an unrelated caller in another context. Five-hop unmatched counts rise by 19 and 13 respectively. This is one reason to keep the additional policy optional while assessing broader costs.

## Replay

```bash
python -m scripts.v31.fp_lexical_receipts
python -m pytest -q tests/soundness/test_lexical_seed.py tests/soundness/test_open_seed_sets.py
```

The bundled verifier checks the prefix digests, the exact set digests, the retained receipt at every added statement, two graph references, the original safety checks and the query budget. To rebuild from private inputs, run `scripts.v31.fp_callable_trial` on P0 and L for 28 and 41 in library mode under `invocation_p73_original original` and `invocation_p75_lexical lexical`. Use the [same scoring procedure](DEV_PRIMARY_REPORT.md) for those two arms with output folders `corr73` and `lexical75` respectively. Then use `python -m scripts.v31.fp_lexical_receipts --build`. The experiment issues no new model requests.
