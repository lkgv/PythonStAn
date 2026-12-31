# M84 · Keeping decorator returns specific to one application

**The five recovered Furl calls survive without the 15 extra unmatched caller–callee pairs.** This is a shared compiler improvement. Static and DeepSeek policies receive the same five additional joint hits relative to M73 and tie at 84. No new model request contributed to this result.

## 1. Matched Furl library runs

Six fresh or previously recorded independent library solves use the same source and policy inputs. The CPython production reference contains 251 caller–callee pairs. The first three numeric columns give witnessed pairs over emitted pairs. Witnessed share measures coverage of exports by the observed execution. Absence from a trace cannot establish falsity. Five-hop columns count supported endpoints, unsupported endpoints and shortcut-only endpoints at the original 88 origins, with 1,978 reference endpoints.

| Compiler | Policy | Client | Exact | Joint | Client share | Recall | Supported at 5 | Unsupported at 5 | Shortcut only | Admissions | Solver CPU s |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| M73 | P0 | 152/246 | 102/182 | 79/155 | 61.79% | 60.56% | 473 | 728 | 133 | 58 | 36.17 |
| M80 | P0 | 157/266 | 107/202 | 84/175 | 59.02% | 62.55% | 534 | 831 | 179 | 53 | 36.50 |
| M84 | P0 | 157/251 | 107/187 | 84/160 | 62.55% | 62.55% | 534 | 732 | 136 | 54 | 52.14 |
| M73 | L | 156/237 | 102/182 | 79/155 | 65.82% | 62.15% | 502 | 456 | 38 | 54 | 49.82 |
| M80 | L | 161/257 | 107/202 | 84/175 | 62.65% | 64.14% | 578 | 557 | 66 | 49 | 43.33 |
| M84 | L | 161/242 | 107/187 | 84/160 | 66.53% | 64.14% | 578 | 457 | 38 | 50 | 47.83 |

The M80 to M84 change retains the supported endpoints while removing 99/831 and 100/557 unsupported endpoints. It also removes 43 and 28 shortcut-only matches. Counting every trace-matched endpoint indiscriminately would conceal this distinction. At five hops the exact supported count is 237 at M73 and 270 in both later versions for each policy. Admissions change by one per policy from M80. A single CPU measurement under contention cannot establish a speed benefit. All six runs close 65 measured production coordinates per arm with zero residual violations, dead exits or observed false silences.

## 2. What the compiler proved

The [plan](DECORATOR_RETURN_PLAN.md) addresses a correlation lost when multiple decorator applications share one return summary. A verified single-argument implementation returns the same parameter on every supported normal exit. The opt-in projection preserves the implementation call and side effects. It restricts a returned function to the argument of that particular application. Ambiguous or replaceable implementations, rebinding, cell capture, generators and unknown binding fall back to the general transfer. Five applications filter 20 cross-application alternatives per arm. At the caller–callee level those alternatives collapse to 15 unmatched pairs. The remaining additions relative to M73 concern path segments, query keys and values, hosts and schemes. None required a new model nomination.

## 3. DynMicro-160 control

Across 1,496 matched solves, the comparison against M80 reports zero changed pairs in each of 13 arm and decoding strata. One decorator-chain program changes its state digest in all 13 comparisons. The other audit fields are unchanged. The locked L direct native graph remains at 472 TP, 16 FP and 32 FN (F1 95.161%). The separate display-decoder sensitivity reaches 477/16/27 (95.687%). Exact and joint L hits stay at 459 and 326. Both L views have 153 closed coordinates, no residual violations, no dead exits in 546 checks and no false silences. The gain measured above applies to the single library development case. Full-source replication and independent transfer changes have separate receipts.

## 4. Reproduction

Run `python -m scripts.v31.fp_identity_library` and `python -m scripts.v31.fp_identity_tables` with assertions enabled. Public replay checks [library receipts](identity_library.json), [micro receipts](body_identity.json), [per-case changes](body_identity_audit.csv), [pair changes](body_identity_changes.csv), [paired inference](body_identity_inference.csv), [graph metrics](body_identity_graphs.csv) and [safety and cost](body_identity_safety.csv). Raw solver traces and model responses stay private. The implementation is in `decorator_returns_v31.py`, the matched driver in `fp_decorator_return_trial.py` and the focused tests in `test_decorator_returns.py`.
