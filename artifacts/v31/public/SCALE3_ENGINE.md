# Scale-3 solver and replay protocol · S2R

[Preflight evidence](SCALE3_S2R_PREFLIGHT.md) · [Registration](SCALE3_REGISTRATION.md) · [Calibration](SCALE3_CALIBRATION_REPORT.md) · [Observation rules](SCALE3_OBSERVER_PROTOCOL.md)

## Which engine runs the experiment?

Every treatment uses the same QA-corrected package at this commit, including Celery and the collapsed controls. The [manifest](scale3_source_manifest.json) lists each file and its SHA-256. The manifest covers 256 package modules and 357 experiment modules. It excludes the download and packaging utilities and two separate historical evidence jobs. The source verifier reconstructs the package directly from the versioned modules. The prior four-text rollback file and reconstruction branch have been removed.

| Object | Canonical SHA-256 |
|---|---|
| 256 package modules | `2fe318f94154604da068fafb88a483526108af6a2992cbb01dddb816388b0e77` |
| 613 sources | `88f19f56cc0c9b5c5b2c9a5981877eb8b66c603f57d9d19890bbd4a1c863b3c4` |
| [286 treatments](scale3_matrix_plan.json) | `ccfca077d376a9f12609e78a9976f20b6fc79425fe7d31e69aba67f0f46a4f19` |
| [Initial requests, strata and budgets](scale3_request_lock.json) | `0c5cbe61bd6ba532a5262bff98870f5426618ff1a788b19da4c91bd60c685668` |

The experiment hashes sorted compact JSON. Each file entry hashes the literal file bytes. A fresh Python 3.12 interpreter checks the locked files and the finite treatment map on every run. B supplies only structural query descriptions to later schedules. Values, hints, proof ownership and client verdicts are recomputed. Each library build uses its own production-only sources, B and statement identifiers.

## Evidence conditions

* **Decorator returns.** The prior regression involved two uses of one argument-preserving decorator. Pooled returns entered a different outer wrapper. The corrected transfer verifies the raw operand against the compiler slot and an untampered identity return. Later layers retain their own semantics. A two-hop decorated target additionally requires a signed, live chain of exact decorator applications. A replacement wrapper or unsupported effect cannot discharge that proof.
* **External roots.** Convention mode exposes exports, public APIs, protocols and escaped or dynamically discoverable bindings. Inclusive client evaluation opens all addressable named functions. Native library solves use the convention surface. Both post-solve evaluations classify the same graph. Negative coverage and false silences are scored separately per policy. A caller can independently request inclusive native roots through `include_private_library_callers`.
* **Value escape.** Nested declarations alone provide no escape evidence. A use, alias, protocol, decorator, or open access can still defeat a negative verdict. Module names, resolved imports and lexical bindings constrain read hazards. Evidence at a sibling file's unrelated local variable cannot determine a module-level function's verdict.
* **Property calls.** One exact constructor witness or a bounded set of live constructor alternatives is required. A conditional field store is insufficient. For an explicit conditional expression the proof covers every live leaf, with at most four receivers. All resolved implementations must bind this call. Receiver-specific MRO and write checks run for each implementation. Unknown, wildcard and same-family writes can block admission. A directed answer must cover the verified implementation set. The native transfer adds positive facts with dependencies. A proof visit, a surviving write, a closed singleton and a witnessed exported pair are four different observations.
* **Scan.** Only the six registered comparisons enable exhaustive property enumeration. They keep the matched L roster and its other contract inputs. P0 and −V retain deterministic Stage 1. NoV disables both stages. A shared result from deterministic analysis cannot be credited as incremental semantic evidence.
* **CPU.** Record process time for contract generation and checking, its property subset, commit work, propagation, the complete solver and export. Invocation counters include revisits across phases. Preserve shape failures, attempted, refused and admitted checks, distinct visited sites and surviving proof owners separately. Cache repeated client input scans only after timed graph and type extraction in a single unchanged publication. Always rerun root-specific classification.

## Replay

Run from a clean tree with assertions enabled. These public checks require neither model credentials nor project checkout data.

```sh
python -m scripts.v31.s3_freeze
python -m scripts.v31.s3_commitments
python -m scripts.v31.s3_negative
python -m scripts.v31.s3_micro_gate
python -m scripts.v31.cost_audit
python scripts/lint_tcb_boundary.py
bash scripts/replay_v3_1.sh
```

The optional command `python -m scripts.v31.s3_freeze --extract NEW_DIRECTORY` exports the verified 256 modules. Rebuilding treatments requires the masked sources, staging inventories and applicable signed decisions. Public replay checks the released commitments and measurements. Private prompts, responses, SQLite journals and keys are excluded.
