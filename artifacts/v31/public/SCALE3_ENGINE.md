# Scale-3 engineering checkpoint · registered S1 and the QA correction

31 December 2026 UTC · [Design and stopping conditions](SCALE3_REGISTRATION.md) · [Cost calibration](SCALE3_CALIBRATION_REPORT.md) · [Observation protocol](SCALE3_OBSERVER_PROTOCOL.md)

## What the measurements mean

S1 measures a fixed solver across nine development projects, two independent source builds and five scheduling budgets on the three large projects. The registered [matrix](scale3_matrix_plan.json) contains 223 treatments. Source, statement and slot identities are rebuilt for every run. No test outcomes or runtime witnesses enter solver decisions. The 48-project panel stays blind.

One QA failure affects precision in an existing stacked-decorator example. The working engine contains a correction. S1 retains its registered source so that every main comparison has the same treatment. Treat any reruns of the correction separately. This report records the source and checks. It does not assign results to unfinished treatments.

## Source identity

| Item | Receipt |
|---|---|
| S1 snapshot | [586 SHA-256 entries](scale3_source_manifest.json) |
| Canonical dictionary SHA-256 | `405a836f244073375ea915c753f434e6a9feb2fbe7ced4438662eeecc0603bc1` |
| Solver alone | 251 Python modules, canonical dictionary SHA-256 `951685da1057886d654a28b2dbbb1e6d5295aa38a5cc8cc01321455444ff7e20` |
| Four earlier module texts needed to recover S1 | [Source before the QA correction](scale3_engine_before_qa.json) |
| Treatment map SHA-256 | `e02027d0204c607337cdeee1a69aae75265236caaf6ae23771170827bb282890` |

The 586 entries cover the package and the two research script trees at registration. Analysis and accounting scripts continue to evolve. The reconstruction command below restores only the 251-module package. The two configuration probes and the two global-solver files are the four package differences at this checkpoint. The launch driver also supports a single-process entry point so a shell can launch a fresh interpreter per treatment. It never reuses analysis state across treatments. A result collector can reuse whole-project client scans within the same settled publication, source revision and tamper epoch, after the solver CPU clock stops.

## Mechanics and controls

| Mechanism | Native check or measurement | Evidence |
|---|---|---|
| Package binding | Restrict the package lookup to indexed initializer exports. Check declarations, input freshness, writes and receiver resolution. Keep source, MRO and immutable-map caches local to their session. | Furl, 161 retained allocation proofs, 155.834 seconds in the solver, 171.085 through graph and type export. The prior package treatment took 1,136.507 CPU seconds through export. The new treatment also changes the slice cap and query distribution. |
| Local work | Use the same B query universe for each arm at one project and source mode. Filter oversize roots first, take a stable prefix, then record the realized slices. Stage only additive deltas on a common publication. Release them and settle before a dependent read or destructive redirect. | On the Furl preflight, 1,426 eligible plus 2,904 oversized. All 200 scheduled queries were visited, with 193 truncated slices and 76 state watchdogs. A visit need not finish its slice. |
| Two-hop receiver | Resolve the base and an initialized member or independently verified descriptor, then require a compatible native method binding at the physical call. Preserve open alternatives. Withdraw stale certificates and downstream uses. | Count current owners, confirmed native uses, published client links, and joint observed pairs separately. A retained allocation is insufficient for credit. |
| Source coordinates | Descend into comprehension and generator child scopes only for a unique eligible statement. | [DiskCache](scale3_alignment.json) improves from 99/103 to 103/103 physical matches. All 99 previous matches survive. |
| Signature decoding | Resolve an exact unique non-truncated signature only within the actual displayed menu. Keep the native admission gate. | The [74 stored micro answers](scale3_alignment.json) reproduce 14 unique normalizations and 60 unchanged responses. There are no new provider charges for replay. |
| Library exposure | Public methods and rendering or truth protocols can receive external inputs. External callers are open. | [Six synthetic programs](scale3_negative_controls.json) test missing entries, reads, escapes and decoys. Four of seven surface functions lose an erroneous unreachable verdict. Neither policy certifies any of four truly dead nested functions. This limits the evidence for useful negative results. |

## Regression investigation

The initial full run produced 5,528 passes, two optional-input skips and four failures. Three failures concerned stale verification coverage. The authority inventory now has 41 fields. New probes independently measure exposed library scopes, an actual positive batch release, rejection of oversize root queries and the callee set at a decorated call. The dense star-import test counts visits at the extracted alias resolver and requires a positive count below its polynomial bound.

The fourth failure was a genuine extra exact target. Two applications of the same argument-preserving decorator pooled their return values. That polluted the input to a distinct outer wrapper. The correction checks the raw operand of the first application against the compiler's private slot and requires a unique, untampered identity return before filtering. It does not assume that later layers return the original function. Separate tests exercise replacement decorators in both orders, ordinary transfers, refinement and the fixpoint plan. This QA observation came from the existing unit suite, outside the 18 reserved inference transcripts.

A fresh full run passed 5,544 tests in 991.55 seconds. Two optional adapter checks skipped because the independent PASS inputs were absent from the isolated checkout. A small complexity refactor extracted the identity lookup without changing its predicate. The final 562 focused checks, including the original regressions, golden probes and algebraic laws, passed. The boundary audit passed across 624 files.

## Reproduce

Run from the branch root with Python 3.12. The source replay needs no model credentials or benchmark checkout. The optional extraction target must be a fresh path.

```sh
python -m scripts.v31.s3_freeze
python -m scripts.v31.s3_freeze --extract /tmp/pyxis-s1-solver
python -m scripts.v31.s3_alignment
python -m scripts.v31.s3_negative
bash scripts/replay_v3_1.sh
```

For a fresh analysis, put the extracted package first on the import path and use the registered [treatments](scale3_matrix_plan.json) with the source and observer protocols. The full release separates the compact public measurement receipts from masked trees, private model responses, caches and secrets. Re-executing analysis requires prepared sources and the corresponding decisions.
