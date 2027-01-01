# How much of the gain comes from guidance?

**Study D · S6D18 · Evidence through the first nine-project comparison · 1 January 2027**

The [nine-project full build](SCALE3_AGILE_NATIVE_NINE.md) adds 981 observed production exports over Study C. The static replacement adds 929 over the same baseline. Swapping its ordering for model guidance adds 52 net hits while removing 76 total exports. The improvements in independently supported calls are shared.

| Comparison | Guided | Control | Paired gains | Paired losses | Difference |
|---|---|---|---|---|---|
| Observed exports vs matched | 5,009 | 4,957 | 79 | 27 | +52 |
| Exported pairs | 13,264 | 13,340 | | | −76 |
| Recall on 6,716 labels | 74.58% | 73.81% | | | +0.77 pp |
| Witnessed share | 37.76% | 37.16% | | | +0.60 pp |
| Exact hits | 3,314 | 3,314 | 0 | 0 | 0 |
| Joint hits | 3,160 | 3,160 | 0 | 0 | 0 |

Celery and Lektor account for 50 of the 52 net gains. Five projects gained, two tied, and two lost one hit each. Omitting Celery leaves +20. Omitting both leaves +2. The full pilot keeps the earlier Study C inputs, including its model advice. Its static comparison inherits the sites and the per-site widths. A model-free baseline and a fresh project-wide allocator are necessary to judge the advantage of the combined system. Witnessed share is the fraction of exports observed in two agreeing traces. An unwitnessed export may still be correct.

### What supports the extra calls?

The shared solver changes add 59 Joint pairs over Study C. Only 21 have a retained production allocation, and only 19 have a retained path entirely in production code. This distinction helps explain why a library-only result can differ. It does not establish causation. The paired treatment changes no Joint membership.

In the [separate 18-cell verification study](SCALE3_AGILE_CONTRACT_RESULTS.md), guided verification and exhaustive enumeration agreed on every witnessed production endpoint across three projects and both builds. Both gained 19 Joint pairs over the control in full builds, and zero in library builds. The two studies overlap and must not be added together.

| Build | Directed checks | Scan checks | Saved | Contract CPU saved | Solver CPU change |
|---|---|---|---|---|---|
| Full | 4,532 | 71,247 | 93.64% | 7.363 s | +33.408 s |
| Library | 1,423 | 11,959 | 88.10% | 1.186 s | +15.672 s |

The solver CPU differences went in the opposite direction from contract CPU. These are shared-machine, single-run observations. Treat the reduction in checks as a search result.

### Safety and precision audit

All three nine-project arms retained the same 3,084 closed production type coordinates, 49 open escaped inputs, zero production type flags, zero false silences and zero dead exits. The all-files view retained three previously investigated raw flags and zero residual violations. The production measurements recorded no certified negatives. They cannot establish negative retention.

On nine Celery sites both new arms emitted a second heuristic record for an existing exact target on the same statement. Each lost its single-target flag. Auditing required equal closed-site identities, equal old and new exact targets, and an identical singleton heuristic set. The original results and [site commitments](scale3_agile_native_nine.json) retain that loss. The experimental fix filters these redundant publications after all transfers.

### Paused order study and inference account

The [paired order plan](SCALE3_AGILE_PAIRED_PLAN.md) stopped after the initial 400 requests. Of those, 339 qualified under its decoder. The other 61 comprised 17 invalid JSON answers and 44 answers outside the schema. All 400 ended with a stop signal. The remaining 11,298 requests were cancelled. These data cannot support a balanced order-effect conclusion and no policy was selected from them or the 1,116 exploratory schedules.

The [batch ledger](scale3_agile_duo00_cost.csv) and [cumulative review](scale3_agile_review_6.json) include the 400 attempts once. The batch peak was $1.424543760. Inclusive spend through this checkpoint was bounded by **$47.706986082** of $200, including the prior reserve. The next exploration allowance is at most $50 within the cumulative ceiling. Every new batch must reserve its possible cost before sending requests.

### Next experiments

1. Search backwards for a producer before selecting a downstream target. A model chooses a bounded path. The verifier must reconstruct each link, the current entry and the signature. Store provenance and open inputs remain independent of the proposal.
2. Compare conditional and exact outcomes separately. Measure duplicate targets and contradictory closed receivers. Keep the ordinary deterministic budget in all controls and measure enumeration cost separately.
3. Test the strongest mechanisms in fresh native pilots. Only after convergence, consolidate and compare all eight policies on both full and library builds. No access to Blind-48 or further DynMicro tuning.

### Verification commands

```sh
python -m scripts.s3.report_agile_native nine
python -m scripts.s3.agile_contracts --check
python -m scripts.s3.report_agile_contracts --check
python -m scripts.s3.agile_spending 6
python -m pytest -q tests/soundness/test_agile_development.py
```

The public checks use anonymized data and signed inputs. Rebuilding raw traces, inspecting source sites, or running the native solves needs the private research workspace.
