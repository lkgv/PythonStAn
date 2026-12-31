# M76 · What it takes to record both calls in the solver

31 December 2026 UTC · Development experiment · [Plan](GENERATOR_EVIDENCE_PLAN.md) · [Statement receipts](generator_evidence.json)

**The solver recovered both missing method dispatches.** The model, static and uniform arms tied. Each gained two observed pairs backed by native exact records and an exact current export at the same line. This experiment establishes a shared capability. It supplies **zero marginal DeepSeek hits**.

## A two-switch intervention

The program [fans out two asynchronous probes](../../../benchmark/pydysem/cases/D5_async_contextvars_and_eafp/d5_11_asyncio_gather_comprehension_fanout/main.py). A caller creates a tuple of receivers and passes a starred generator into a gather. The receiving coroutine uses `operator.methodcaller("check")` on its argument. The reference contains four caller–callee pairs, including two targeted methods, and one inactive decoy. We selected this case after reviewing the original errors.

| Intervention | Whole TP / FP / FN | F1 | Target TP / FP / FN | Exact hits at export | Raw exact hits | Joint exact hits | Final exact atoms | Open memberships |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| [M70](COUPLED_MICRO_REPORT.md) as published | 1 / 0 / 3 | 40.00% | 0 / 0 / 2 | 1 | — | — | — | — |
| Common frontend, both switches off | 1 / 1 / 3 | 33.33% | 0 / 0 / 2 | 1 | 1 | 1 | 68 | 73 |
| Literal methodcaller only | 1 / 1 / 3 | 33.33% | 0 / 0 / 2 | 1 | 1 | 1 | 68 | 73 |
| Starred tuple consumption only | 3 / 1 / 1 | 75.00% | 2 / 0 / 0 | 3 | 1 | 1 | 77 | 86 |
| Both switches on | 3 / 1 / 1 | 75.00% | 2 / 0 / 0 | 3 | 3 | 3 | 83 | 86 |

Every row describes the shared outcome of U, P0 and L. U has seven heuristic slot memberships, P0 and L have eight. Counts of atoms and open ports sum over slots at the end of the solve. One atom can participate in multiple slots. Joint support requires matching caller, callee and line before pair normalization. The last two rows have identical direct scores. Inspecting only exported scores would miss the change in proof origin.

The two solver switches default to off. All four new cells share the receiver correction and the extension that lowers a source-verified member call in a deferred generator. That frontend change can expose the helper to the existing client before any demand. Indeed the switches-off control has **one additional unmatched client pair** relative to M70. It has no corresponding raw support in this cell. The historical score is preserved.

## Evidence at source positions

* At `main.fanout` line 7, expanding a positional argument demands an iterator. The new path requires a source-linked, single-clause synchronous generator with no branch and an in-scope, fixed tuple layout under the slot cap. The original iteration remains open. The incidental call into the implicit generator frame is heuristic.
* The resumed body supplies `probes.run_probe` with two supported possibilities. The original storage and corresponding variable must have stable bindings. The test where a packed variable is later assigned another class rejects the transfer. The gate declines empty or uncertain input as a basis for new method targets.
* At `probes.run_probe` line 16, statement **66**, both `probes.DnsProbe.check` and `probes.TlsProbe.check` occur in native storage and the current export as exact when the two switches are on. They are possible positive targets. They do not exclude other calls. The rule checks the literal factory, direct method and receiver construction separately. Retraction tests remove the supporting input and check that the added dispatch disappears.
* No invocation-specific edit is used for those two hits. The remaining extra pair is `main.fanout → probes.run_probe` after normalizing the generator caller. The missing pair is `main.entry → probes.run_probe`. A suspended coroutine may first execute with a different active project ancestor. We leave this discrepancy in the primary result.

## Controls and cost

The 12 new solves use matching sources, role decisions, verification requests and selections within each arm. The seed attempts, admissions and received proposals match across switches. The pre-collapse solver inventory changes with the native rule and is recorded as an outcome. The 12 solves used 11.233 summed process CPU seconds and 38.233 summed solve-wall seconds under contention. None exhausted its budget. Each kept two closed type sites and the single decoy rejection. There were zero type violations, dead exits and false silences in the measured universe. These are repeated measurements of one program.

The fixes include real lower and upper settings for both new configuration probes. All 37 authority fields have a measured production differential. The two probes check actual exact call-site lines. The 40 transfer tests exercise field mutation, shadowed imports, mixed provenance, capacity, retraction and related controls. The full suite on the staged code finished with 5,113 passes and two skips. Both skips require separately staged DyPyBench PASS inputs. The first run had three configuration inventory failures that prompted the new differential probes. No new provider calls were made.

## Replay

Use CPython 3.12 with assertions enabled. Run `python -m scripts.v31.fp_generator_evidence` to verify the published receipts against the commitments in M70. Run `python -m pytest -q tests/soundness/test_starred_generators.py tests/unit/clients_and_eval/test_config_truth_and_two_sided_guard.py tests/unit/tcb_core/test_options_validation.py` for the native checks.

With private source-only inputs, locked normalized choices and original manifests, run each of U, P0 and L in a separate process with `python -m scripts.v31.fp_micro_interventions ARM RECIPE d5_11_asyncio_gather_comprehension_fanout`. Recipes are `corrected`, `operator`, `star` and `both`. Use `python -m scripts.v31.fp_generator_evidence --build` to reconstruct the receipt bundle after solving. The complete nine-arm study is scored separately.
