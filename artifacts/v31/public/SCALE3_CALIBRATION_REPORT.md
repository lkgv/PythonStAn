# Scale-3 preflight · Furl cost, coverage and exact support

31 December 2026 UTC · Masked full build · Historical L decisions · No new inference

**The calibrated run interpreted all 200 selected queries and took 155.83 solver CPU seconds.** Including graph and type extraction, it took 171.08 CPU seconds, down 84.95% from 1,136.51. It retained all 118 previously witnessed joint pairs and added five. Five-hop unsupported destinations increased by 30. This calibration establishes the runtime threshold on one project. It leaves the model and generalization questions open.

## 1. Why the old run was slow

The M78 package run used 1,035.57 CPU seconds for local refinement, 91.12% of the measured solve and extraction cost. Profiling showed repeated visits to oversized roots. In the reduced four-scope pilot, a zero-scope, zero-statement cut still entered the interpreter and traversed the rejected control flow. Representative visits at the same root consumed 29.45, 26.87, 30.97 and 27.20 CPU seconds individually. Their elapsed time varies with concurrent work.

The repair indexes package declarations at the actual initializer and rechecks live writes and dependencies. It also shares immutable source and class-graph work, batches compatible positive backfills and refuses to interpret a slice that excluded its own root. A rejected query has no authority to narrow or replace the global result. In the final configuration, root size is checked before taking K from a common candidate universe. Downstream dependency boundaries remain open.

## 2. Six observations

The source, selection, role and contract hashes match across all six runs. The reference is the 251 production pairs observed by both CPython captures. The two paired controls at each size use identical compiler settings with the package rule toggled. The final eligible run additionally uses the current common transfers, stage isolation and K selection. The overall improvement bundles these changes. No individual optimization can claim the full decrease.

| Run | Scopes / IR statements | Package proofs | Seed admissions | Rejected after taking K | Local CPU s | CPU incl. clients s | Solver wall s |
|---|---:|---:|---:|---:|---:|---:|---:|
| M78 package | 15 / 2,500 | 161 | 61 | Unmeasured | 1,035.57 | 1,136.51 | 4,456.31 |
| Ordinary | 4 / 256 | 0 | 183 | 66 | 74.30 | 154.92 | 791.22 |
| Package | 4 / 256 | 161 | 56 | 51 | 132.11 | 224.73 | 320.29 |
| Ordinary | 2 / 128 | 0 | 183 | 110 | 26.46 | 99.89 | 231.73 |
| Package | 2 / 128 | 161 | 56 | 116 | 16.73 | 105.29 | 125.19 |
| Eligible package | 2 / 128 | 161 | 57 | 0 | 54.49 | 171.08 | 325.78 |

All six logs report 200 budget visits and zero deadline deferrals. Only the last row instruments actual interpreter entries independently. Its unassisted universe contained 4,330 queries. Of these, 2,904 exceeded the root size limit and 1,426 were eligible. Selection left 1,226 outside K. There were 200 interpreter entries, 193 dependency truncations and 76 state-watchdog events. The last two categories can overlap. Keeping a root within budget does not imply a full interprocedural proof. Including setup and supplemental audits, the last row took 213.84 process CPU seconds. Wall timing is affected by other processes. These are single-run calibration measurements.

## 3. Direct production edges

A numerator counts distinct observed caller–callee pairs. Its denominator counts all exported pairs of the stated kind. Joint requires native and client exact support at the same caller, callee and line. One line may contain more than one expression. Witnessed share is a trace-based precision proxy.

| Run | Client hits / exports | Recall | Witnessed share | Client exact | Native exact | Joint exact |
|---|---:|---:|---:|---:|---:|---:|
| M78 package | 196 / 281 | 78.09% | 69.75% | 173 / 254 | 118 / 204 | 118 / 195 |
| Ordinary, either budget | 202 / 302 | 80.48% | 66.89% | 151 / 247 | 114 / 215 | 114 / 206 |
| Package, either budget | 201 / 301 | 80.08% | 66.78% | 178 / 274 | 123 / 224 | 123 / 215 |
| Eligible package | 201 / 287 | 80.08% | 70.03% | 178 / 260 | 123 / 210 | 123 / 201 |

The package toggle by itself increases witnessed exact pairs by 27 and joint pairs by nine, while losing one observed pair in the broad client graph. Both size limits reproduce those changes with identical graph digests within each toggle. The corresponding type digests differ, so graph equality does not prove state equality. Package proofs concern constructor values. None of these historical runs has a direct certificate-to-dispatch link. The new nonlocal synthesis ladder has its own accounting.

From the 2/128 package control to the eligible policy, 15 client pairs disappear and one appears, with zero observed churn. Relative to M78, the final six added pairs include five reference matches and one unobserved pair. No prior pair disappears. The same six-pair change occurs in client exact and joint exact.

## 4. One- and five-hop fan-out

All runs use 88 observed origin functions. Remove the origin and its observed direct neighbors after five-hop traversal, yielding 1,978 reference endpoints. Supported paths use observed edges throughout. Shortcut-only means a reference endpoint was reached without a fully witnessed path in the predicted graph. An unobserved endpoint may still be real.

| Run | Unwitnessed direct at observed origins | Supported at 5 | Exact supported at 5 | Shortcut only | Unsupported at 5 |
|---|---:|---:|---:|---:|---:|
| M78 package | 52 | 648 | 408 | 49 | 587 |
| Ordinary, either budget | 67 | 730 | 388 | 83 | 697 |
| Package, either budget | 67 | 727 | 457 | 85 | 697 |
| Eligible package | 53 | 727 | 457 | 49 | 617 |

The final policy recovers 79 additional supported endpoints including 49 additional exact-supported endpoints relative to M78. The 30 extra unsupported endpoints are an adverse result. A split-only comparison on the larger development projects and Mezzanine is required before crediting provenance quarantine.

## 5. Receipts and limits

[CSV](body_scale_calibration.csv) · [Paired edge and timing receipts](scale3_calibration.json) · [Study registration](SCALE3_REGISTRATION.md) · [Earlier nomination study](NOMINATION_REPORT.md)

With Python 3.12 and assertions enabled, run `python -m scripts.v31.s3_calibration` from the branch root to recompute the table from released receipts. No network or API key is required. Historical runs are preserved separately. This result provides no evidence from the 48 blind projects.
