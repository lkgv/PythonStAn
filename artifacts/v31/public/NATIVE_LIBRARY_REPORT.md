# M82 · Native library entries, first four paired projects

On PyJWT, DiskCache, WTForms and Furl, modeling external callers removed four closed-type contradictions and eight false unreachability claims from **each** protected policy. The analyzer retained 439 closed observed coordinates and certified no negatives in the checked population. That last number limits the claim. We can demonstrate fewer errors here, with no evidence of useful negative coverage in this population.

This preflight covers 30 separate library solves, with all nine arms on PyJWT and both protected policies on the other three projects, before combining later changes. It uses the same source, token-free P0 or locked DeepSeek L choices and corrected receiver rule in each pair. The [registered plan](NATIVE_LIBRARY_PLAN.md) also calls for six complete pairs of nine arms. Those are a separate table. No provider query was needed.

## 1. Coverage, safety and precision

Production-only graphs after removing test code. Arrows compare the previous library boundary with a distinct external-caller input. Hits refer to project-qualified pairs. A joint hit has exact support on the same source line in native storage and the client. Unwitnessed exports can still be feasible.

| Project | Policy | Hits / exports before | After | Exact hits | Joint hits | Closed before → after | Contradictions | False silences |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | P0 | 85 / 207 | 85 / 207 | 85 | 82 | 70 → 59 | 4 → 0 | 3 → 0 |
| PyJWT | L | 85 / 206 | 85 / 206 | 85 | 82 | 71 → 59 | 4 → 0 | 3 → 0 |
| DiskCache | P0 | 145 / 341 | 150 / 352 | 111 | 110 | 167 → 167 | 0 → 0 | 2 → 0 |
| DiskCache | L | 154 / 333 | 159 / 344 | 111 | 110 | 167 → 167 | 0 → 0 | 2 → 0 |
| WTForms | P0 | 116 / 355 | 118 / 365 | 40 | 24 | 149 → 149 | 0 → 0 | 3 → 0 |
| WTForms | L | 124 / 355 | 126 / 364 | 40 | 24 | 149 → 149 | 0 → 0 | 3 → 0 |
| Furl | P0 | 157 / 266 | 166 / 276 | 107 | 84 | 65 → 64 | 0 → 0 | 0 → 0 |
| Furl | L | 161 / 257 | 173 / 270 | 107 | 84 | 65 → 64 | 0 → 0 | 0 → 0 |
| Total | P0 | 503 / 1,169 | 519 / 1,200 | 343 | 300 | 451 → 439 | 4 → 0 | 8 → 0 |
| Total | L | 524 / 1,151 | 543 / 1,184 | 343 | 300 | 452 → 439 | 4 → 0 | 8 → 0 |

Against the 903 observed pairs, recall moved from 55.70% to 57.48% for P0 and from 58.03% to 60.13% for L. Witnessed share moved from 43.03% to 43.25% for P0 and from 45.53% to 45.86% for L. Each protected arm kept all 653 witnessed exit checks free of dead-exit contradictions. Exact and joint totals stayed flat. The change in graph coverage is an ordinary recall result.

## 2. What changed inside the solver

The opt-in boundary conservatively covers all 668 nameable functions and methods, including private names and special methods. The solver leaves a dedicated external port on 1,672 of 1,672 formals, up from 1,494 open inputs. The port contains no class, target or positive reachability claim. Each split scope keeps external and internal inputs separate through recomputation. The release check recomputes potential reachability from the wider boundary before publishing a negative. Ordinary program presets remain unchanged.

* Each protected policy had 651 checked targets. The eight previously retained negatives were all false. Raw, unverified classification still has 60 and 56 false negatives for P0 and L respectively, so consumers must use the verified client.
* No extra type withdrawal was needed after the integrated repair. On PyJWT, C0 and CL still have 17 and 16 closed-type contradictions respectively, and 16 false silences each. Those comparators deliberately discard open provenance and release the raw verdict.
* The broader entry policy can lose real private negatives. The paired observation set has no labeled decoys. A distinct decoy or syntactically unreachable private-helper control is needed to measure retention. The 47 escaped parameters from the earlier full study remain allowed to be open.

## 3. Audit trail

[CSV](external_preflight.csv) · [Paired proof, movement, graph, type, timing and reference receipts](external_preflight.json) · [Experiment plan](NATIVE_LIBRARY_PLAN.md)

Run `python -m scripts.v31.fp_exposure_tables` from a clean checkout with project dependencies. This checks source and policy equality, candidate funnel counts, movement, native receipt totals, externally open formals, split scopes and the published CSV. The raw test observations and provider responses stay outside the release.
