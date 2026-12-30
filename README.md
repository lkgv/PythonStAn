# Pyxis 3.1 · research milestones

This branch continues [Pyxis 3](https://github.com/lkgv/PythonStAn/tree/pyxis-3) and [Pyxis 2](https://github.com/lkgv/PythonStAn/tree/pyxis-2). It starts from the December 26 source and the recovered Offline Wave. The original e39fe192 build, treatment lock and 30-site panel were missing after a workspace change. Every measurement below is a new result.

## Milestone 3 · Entry-sensitive dispatch

The strongest static and DeepSeek configurations tied at **98.38% target-hop F1** on DynMicro-160. Both found 182/182 target calls, added six false positives and reached 97.83% whole-case F1. The measured audit found zero false silences in 488 matched functions and zero normal-exit flags in 546 checks. The result exceeds 96.2% but the required advantage over the strongest static arm has not been shown. There is no authorization by these results to expand the study.

| Treatment | TP | FP | FN | Target F1 |
|---|---:|---:|---:|---:|
| Static, all eligible candidates | 182 | 28 | 0 | 92.86% |
| Static, configuration matches only | 178 | 5 | 4 | 97.53% |
| Static, construction evidence plus reachable caller | 182 | 6 | 0 | 98.38% |
| DeepSeek, narrow context without settings | 179 | 24 | 3 | 92.99% |
| DeepSeek, narrow context with settings | 182 | 17 | 0 | 95.54% |
| DeepSeek, complete entry context | 182 | 8 | 0 | 97.85% |
| DeepSeek, complete entry with reasoning enabled | 182 | 6 | 0 | 98.38% |

The source-only opportunity rule produced 33 sites in 30 cases. All other cases retained the common finite-transfer result. [First trial](artifacts/v31/public/dynamic_dispatch.json) and [entry-context trial](artifacts/v31/public/entry_dispatch.json) include per-case scores and normalized choices. The stronger static control was developed during the same study. All 160 cases are development data. None of these results is evidence of unseen generalization.

### Replay

With Python 3.12 and PyYAML installed, run `bash scripts/replay_v3_1.sh`. This command uses the published native graphs and normalized receipts. It rebuilds the finite proofs, checks the masked requests, checks the heuristic admission gates and reproduces all 13 sets of 160 scores without API access. It does not rerun the provider. The native solver can be run separately with `PYTHONHASHSEED=0 python -m scripts.v31.micro_base`.

## Milestone 2 · Finite dispatch

The source-only transfer checks an isolated no-argument invocation over a bounded subset of Python. It either specializes project function edges for the scopes it proved, or returns the full original graph on refusal. The entry-specific view is separate from whole-project reachability. It uses the same strong static control for every trial and no model calls.

| DynMicro-160 | Target TP / FP / FN | Target F1 | Whole-case TP / FP / FN | Whole-case F1 |
|---|---|---:|---|---:|
| Reconstructed static H | 146 / 12 / 36 | 85.88% | 458 / 20 / 46 | 93.28% |
| H with finite transfer | 158 / 5 / 24 | 91.59% | 471 / 13 / 33 | 95.34% |

In the 24 loop cases the score rose from 15/4/10 to 25/0/0. All 90 whole-case edges in that group matched. The transfer proved 39 complete entries. The other 121 retained their prior graphs. All 39 proved entries matched the recorded whole-case graph with no negative verdict contradicting an observed function. This is a deterministic improvement available to all arms. [Proof traces and refusals](artifacts/v31/public/finite_4096.json) include the invoked scopes, writes and per-case scores. Run `PYTHONHASHSEED=0 python -m scripts.v31.finite_trials 64 96 128 130 131 4096` to repeat the six caps.

## Milestone 1 · Guarding unreachable verdicts and testing OpenSeed

The safety change downgrades unsupported negative verdicts to unknown. It leaves positive verdicts intact. Each before/after comparison uses the same solver state. [Per-project and per-case results](artifacts/v31/public/guard.csv) include the number of trace-matched functions.

| Workload | Matched executed functions | False silences before → after | All negative verdicts before → after |
|---|---:|---:|---:|
| DynMicro-160 | 488 | 7 → 0 | 122 → 64 |
| Dev-6 | 995 | 30 → 0 | 31 → 0 |

The six-project guard withdrew every negative. This is a safety improvement with a substantial cost in utility. The measured zero refers only to trace-matched functions. It cannot certify global soundness. [The original 37 locations](artifacts/v31/public/native_failures.csv) include implicit protocol calls and loop-driven dispatch.

### Source-guided selection

We locked 366 non-test call expressions across six projects using static information. The model chose at most one target per expression. We counted an observed match when its caller–callee pair was present in the trace and absent from Target-1B. Multiple expressions can share a pair. The trace does not establish which expression executed.

| Selector | Matches | Choices | Matches per choice | First-ranked misses recovered |
|---|---:|---:|---:|---:|
| Static Top-1 | 122 | 366 | 33.33% | 0/70 |
| DeepSeek Flash | 180 | 285 | 63.16% | 59/70 |

DeepSeek agreed with static Top-1 on 174/366 requests, including 84/236 with multiple candidates. One static hit was lost. The separate diagnostic panel was enriched for prior misses after freezing the candidate universe. It yielded 19/30 static, 26/30 canonical, 27/30 forward, 26/30 reversed and 27/30 without source lookups. The lookup did not show a benefit here. These numbers cannot certify the historical 30-ticket gate.

### Additive call-graph client

This client preserves all original exports. It skips suggestions at a line with any exact-tagged export from that caller. Such a line shield can suppress legitimate nested calls. The client adds only heuristic targets with unresolved dispatch. It does not rerun the fixed point. Production excludes test endpoints at either end. Trace coverage is incomplete, so observed share is a precision proxy.

| Client | Production hits / 1,412 | Production exports | Observed share | Unwitnessed | All-files hits / 5,009 | All-files exports |
|---|---:|---:|---:|---:|---:|---:|
| Target-1B | 656 | 2,230 | 29.42% | 1,574 | 2,455 | 5,878 |
| Static Top-1 | 752 | 2,477 | 30.36% | 1,725 | 2,551 | 6,125 |
| DeepSeek Flash | 773 | 2,436 | 31.73% | 1,663 | 2,572 | 6,084 |
| Full source menu | 827 | 3,244 | 25.49% | 2,417 | 2,626 | 6,892 |

[Selector results](artifacts/v31/public/selector.csv) · [Client results](artifacts/v31/public/open_overlay.csv) · [Research notebook](artifacts/RESEARCH_NOTEBOOK.md) · [Trust boundary](artifacts/TCB_DECOUPLING_LEDGER.md)

## Local verification

Run the receipt and frozen-file checks with Python 3.12. The first command uses the standard library and requires no credentials.

```sh
python -ISB scripts/v31/check_public.py
python -m pip install PyYAML==6.0.3 pytest==8.4.2 hypothesis z3-solver==5.4.1.0
python -m pytest -q tests/unit/untrusted_llm/test_investigate_v31.py tests/unit/untrusted_llm/test_policy_v3.py tests/unit/untrusted_llm/test_routed_seed_v2.py
PYTHONHASHSEED=0 python -m scripts.v31.reach micro
```

The standalone checker verifies the published counts against normalized local receipts. It does not authenticate a provider or regenerate private observations. The full macro and historical relay runners additionally require pinned source trees, the original trace bundle and the isolated research harness. Their placement is described in [the notebook](artifacts/RESEARCH_NOTEBOOK.md). This branch deliberately omits paid inference credentials, opaque caches, raw completions, trace bundles and third-party project trees. The original implementation notes are available in [README_S10.md](README_S10.md).
