# Pyxis 2 · recovery branch

This is a runnable reconstruction for PythonStAn. The original local v2 commit and the 57-project run did not survive a workspace change. This branch starts with the verified December 26 S10 source, the three Offline Wave retrieval modules and a reconstructed analyzer-side OpenSeed router. Results here belong to this reconstruction only. See [the S10 README](README_S10.md) for upstream context.

## Run the paired control

Use CPython 3.12 in a clean virtual environment and run from this checkout.

```sh
python -m pip install PyYAML==6.0.3 pytest==8.4.2 hypothesis z3-solver==5.4.1.0
python -m pytest -q tests/unit/untrusted_llm/test_routed_seed_v2.py
PYTHONHASHSEED=0 python -m scripts.v2.recover --arm base --out runs/base.json
PYTHONHASHSEED=0 python -m scripts.v2.recover --arm routed --out runs/routed.json
```

Run a local project with `--project PATH`. Both arms use the native Target-1B configuration. The router considers the first dispatch-evidenced symbol at each eligible call. It requires a unique unversioned call-target slot, verifies the symbol against the session index and preserves the heuristic provenance. The solver independently checks the slot and atom. This is an additive candidate path. It cannot close the open boundary, revoke an exact atom or certify unreachability.

## Measured limits

On all 160 DynMicro cases, the routed control applied 103 seeds and produced the same aggregate target-hop score as the native comparator. Both had 145 TP, 25 FP, 37 FN and 82.3864% F1. Seven false silences under the native reachability client prevent a soundness claim. See [the complete routed output](artifacts/v2/routed.json) and [the paired summary](artifacts/v2/controls.json).

The research branches omit provider credentials, databases, private prompts and third-party project checkouts. No model call is needed to reproduce these controls. Varying host load can change bounded refinement results.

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
