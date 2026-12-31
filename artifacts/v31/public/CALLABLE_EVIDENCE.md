# M72 · Can a callable field become a native call edge?

The WTForms replay answered yes. Both policies acquired the same exported production call. Only the model-nominated field produced the corresponding native call in the first comparison. A deterministic sweep found that native call as well. This is a compiler capability, with no demonstrated model advantage over exhaustive matching on this example.

[Pre-recorded plan](CALLABLE_EXPERIMENT_PLAN.md) · [Statement evidence and differences](callable_evidence.json)

## Five full-source solves

All five solves used the same pinned masked input and visited 200 local queries. Here P0 denotes Pyxis-0, L denotes the fixed DeepSeek policy, and each “requested” variant activates the common invocation transfer plus the field checks requested by that arm. The exhaustive P0 variant checks every eligible field. Both P0 variants use identical routing decisions, verification requests and seed choices. The reference has 282 observed production pairs and 1,161 all-files pairs.

| Arm | Certified uses | Production hit / exported | Exact export hits | Also exact natively | All hits | All exact export hits | Also exact natively |
|---|---:|---:|---:|---:|---:|---:|---:|
| Original P0 | 0 | 122 / 368 | 74 | 54 | 481 | 357 | 269 |
| Original L | 0 | 129 / 366 | 76 | 55 | 489 | 359 | 270 |
| Requested P0 | 57 | 117 / 353 | 76 | 55 | 508 | 375 | 331 |
| Requested L | 58 | 126 / 351 | 79 | 57 | 519 | 378 | 333 |
| Exhaustive P0 | 58 | 117 / 353 | 76 | 56 | 508 | 375 | 332 |

“Also exact natively” requires exact caller, callee and source line in both the native store and the current export, then deduplicates by pair. Multiple nested calls may share a line. For a certificate we also require the solver's specific statement receipt. The original Exact-Supported metric uses the current client. Either measure may include support from other transfers. Each use count is an IR statement count, and the witnessed hit columns count distinct pairs.

## How the extra edge arose

* All 57 ordinary uses originate outside production. The 58th, `URL.__call__` calling `HostnameValidation.__call__` via `validate_hostname`, is production code in `wtforms.validators` at line 405, IR statement 6618. The class, allocation site, matching field store, live field value, receiver and actual call all contribute to this certificate. The original arms have no such exported pair.
* In requested P0 the client exports this call with an exact label even though the pair is absent from native storage. In requested L and exhaustive P0 the certificate adds a corresponding native edge. The exhaustive and requested P0 exports have identical hashes. The incremental native advantage over that stronger P0 control on this call is zero.
* Every certified use reached the current export. The 58 receipts in requested L cover 46 distinct caller–callee pairs. All 46 have an archived pair witness. This does not establish that all 58 call expressions executed. The linked statement list and the changed pairs are separate evidence.
* Each requested arm recovers two previously missed production pairs. Both recover `SelectFieldBase.__iter__ → Field.__init__` alongside the validator pair. L loses five previously observed production pairs, including the translation methods called by three validators and two select-widget calls. P0 loses those five plus two more. The model arm gains 35 and loses five across all files. A new transfer can change subsequent query scheduling and speculative activation. The global losses preclude a claim of monotonic improvement.
* The candidate is opt-in. The original coupled evaluation and all provider decisions remain intact. This focused comparison cannot decide the safety or transfer gates. The complete original matrix and the separate callable ablations use distinct output directories.

## Replay and checks

Run `python -m scripts.v31.fp_invocation_witness` to verify the embedded counts, pair differences, input commitments and equivalence of the two field receipts offline. Run `python -m pytest -q tests/soundness/test_callable_use.py tests/soundness/test_verified_dispatch.py` to exercise the native solver. In particular the tests inject late speculative support and open dependencies, remove the certificate, and verify that the affected edge disappears.

To regenerate with the original research inputs and normalized decisions, use the M69 execution protocol at this milestone for the original full-source P0 and L arms of project 28. For each arm run `python -m scripts.v31.fp_callable_trial ARM 28 full invocation_p72_requested requested`. Then run `python -m scripts.v31.fp_callable_trial P0 28 full invocation_p72_exhaustive exhaustive` and `python -m scripts.v31.fp_invocation_witness --build`. The build uses the local trace after solving. The public replay needs neither traces nor credentials.
