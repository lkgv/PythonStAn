# PythonStAn

PythonStAn v2 reconstructs the Python static analyzer around a conservative global
analysis, demand-driven refinement, and deterministic verification gates for
external proposals. The reconstruction is tracked by
[the task manifest](05_Task_DAG_and_Review_Audit_Manifest.json). The previous
implementation, tests, and usage guide are available in
[legacy_archive](legacy_archive/README.md) and on the `dev-cocktail-analysis`
branch.

## Development environment

The reconstruction uses a fresh Conda environment with Python 3.12. Python 3.11
is the minimum version supported by the package.

```sh
conda create -n pythonstan-reconstruction python=3.12 pip
conda activate pythonstan-reconstruction
python -m pip install -e '.[dev,accel,smt]'
```

Run the offline test suite and static checks from the repository root.

```sh
python -m pytest -q
python scripts/lint_tcb_boundary.py
python -m ruff check pythonstan scripts tests benchmark/dypybench
python -m mypy --strict
```

The task verifier checks the write allowlist, static analysis, and per-module
line and branch coverage. Run it before committing a task in its dedicated
Git worktree.

```sh
python scripts/verify_task.py --task-id TASK-01
```

## Analyze a checkout

```python
from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from pythonstan.tcb_core.orchestrator import run_demand_driven_session

session = run_demand_driven_session("/path/to/project")
edges = CallGraphClient().extract_call_graph(session)
types = TypeInferenceClient().extract_project_types(session)
```

The session records skipped files and stage timings in `telemetry_events`.
The clients retain open boundaries for evidence that could not be resolved.

## DyPyBench

The benchmark input inventory pins the 44 recorded PASS projects found in the
50-project local registry. It includes source commits, call graph hashes, and
where each source checkout and graph came from.
[DyPyBench provenance](benchmark/dypybench/README.md) ·
[Reconstruction audit](docs/development/reconstruction.md) ·
[Cohort results](benchmark/dypybench/results/README.md)
