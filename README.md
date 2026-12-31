# Pyxis 3 · independent reconstruction

This branch builds on the recovered [Pyxis 2](https://github.com/lkgv/PythonStAn/tree/pyxis-2) implementation. The original local build e39fe192 and the locked 3,580-treatment run were unavailable. The controls here are new experiments. The reported arm names identify the design being tested in this reconstruction.

## What changed

* The base arm B uses the existing insensitive global solver without local refinement. U uses uniform partitioning. H keeps deterministic role scheduling, a literal-return sieve and the verified top-ranked dispatch route. H and U have the same 200-query ceiling.
* ScopeStrategySpec admits a bounded set of semantic roles. The native adapter applies the partition field. The extra axes are recorded for subsequent experiments. The unary sieve certifies only the result type of a direct literal return in an indexed body. It cannot resolve the callee or close an open heap.
* The experimental AVO path accepts recorded role and seed choices. Each missing choice falls back to the static selector. There is no synthetic model response. This runner has no paid inference mode.
* Dynamic validation caches filename normalization inside each immutable trigger subprocess. It retains the original profile events, expected answers and 15-second deadline.

## Recorded results

| DynMicro-160 control | TP | FP | FN | Target-hop F1 |
|---|---:|---:|---:|---:|
| B | 52 | 47 | 130 | 37.01% |
| U | 146 | 12 | 36 | 85.88% |
| H | 146 | 12 | 36 | 85.88% |

H and U tied. H admitted 103 routed seeds. These scores do not establish a gain from model-selected policies. [Case details](artifacts/v3/static_controls.json) include solver counters, elapsed time, proof candidates and exports. B here is a proxy for a minimal base and differs from the original v3 Tier-0 implementation.

A separate, paired DeepSeek isolation run over the original Offline Wave prompts yielded 11 versus 13 post-gate hits and no accepted loop certificates or local policy closures. The [pilot comparison](artifacts/v3/paired_control.json) retains the five truncated responses. Do not combine its selections with graph hits.

## Reproduce

Use Python 3.12 in a clean virtual environment.

```sh
python -m pip install PyYAML==6.0.3 pytest==8.4.2 hypothesis z3-solver==5.4.1.0
python -m pytest -q tests/unit/untrusted_llm/test_policy_v3.py tests/unit/untrusted_llm/test_routed_seed_v2.py
PYTHONHASHSEED=0 python -m scripts.v3.tournament
```

For a project, run `python -m scripts.v3.arms PATH --arm H --out runs/graph.json`. The tournament uses isolated workspaces with all ground truth excluded from the solver. Provider caches, private prompts and third-party projects are excluded from this branch.

## Reproducing the diagnostic tests

The packaging repair restores the reviewed Python standard-library stub for
`secrets` and adds a project-specific index for the 1,881 matched PyCG pairs.
The diagnostic uses the original archive when installed. A public checkout
validates the locked cohort and the index and can match supplied edge evidence
without the raw archive. Summary input alone provides no source locations.
This change preserves the original experiment tables and analysis policies.

```sh
python -m pytest -q tests/unit/scripts/test_pycg_index.py tests/unit/global_base/test_stdlib_summaries_and_stubs.py tests/unit/clients_and_eval/test_failure_taxonomy_and_exit_gates.py
```
