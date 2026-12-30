# Isolated runtime type pilot

This pilot captures new runtime observations for two verified PASS projects using their staged source manifests and the M47 tracer. The [archived cohort results](../README.md) use a separate DynaPyt call-graph denominator. These pilot observations apply only to the test commands, source snapshots, interpreter, and package versions listed here.

| Deployment | Project | Source commit | Tests | Call pairs | Type locations | Location/type pairs |
| ---: | --- | --- | ---: | ---: | ---: | ---: |
| 4 | schedule | `3eac646a8d2658929587d7454bd2c85696df254e` | 38 invoked, 1 skip | 371 | 340 | 380 |
| 48 | pickledb | `fd3776366dad7d0a3fc8854920894e1b29bd3c58` | 16 passed | 62 | 131 | 132 |

M47 captured project-local evidence with `sys.monitoring` on CPython 3.12.16. Schedule ran `python -m unittest -q test_schedule` with the existing pure-Python mock 4.0.3 package mounted read-only. PickleDB ran `python -m pytest -q -o addopts= -p no:cacheprovider tests.py` with the existing pytest 9.2.0 installation. Each command passed the manual sandbox check before tracing. No packages were installed. All staged source checksums and private copy checksums matched before and after the pilot, and the two captures of each project's normalized observations matched byte-for-byte.

The Linux sandbox used Bubblewrap with unshared user, mount, PID, and network namespaces, a cleared environment, read-only interpreter and analyzer mounts, a private writable project copy, and a temporary filesystem for the tracer hook. Preflight checks confirmed loopback-only network interfaces, failed external connection, and the absence of host home and dataset paths. A 30-second outer deadline, 12-second test deadline, 20-second CPU limit, and 1 GiB address-space limit bounded execution.

## Results on the captured test paths

All 16 project/preset combinations completed after analysis commit `7e587235f4f09044c6f8e5627d6b34826c85f74c`. Each preset used the deterministic fixture provider, the default 50,000-token cap, an in-memory cache, and at most 12 refinement queries. Peak RSS is the process high-water mark, and these pilot timings reflect the sandbox and sequential presets.

| Project | Target-0 call recall | Target-0 type recall | Target-1A type recall | Target-Full type recall | Post-fix closed alerts |
| --- | ---: | ---: | ---: | ---: | ---: |
| schedule | 22.37% | 15.00% | 11.84% | 15.00% | 0 |
| pickledb | 4.84% | 26.52% | 14.39% | 26.52% | 0 |

The remaining PickleDB type gaps explain the difference between the successful post-fix audit and incomplete recall. The preceding implementation reported one closed alert in each of Target-0, Target-1B, Target-2A, Target-2B, Target-2C, and Target-Full, and five in Target-1A. The solver had no known callers for `PickleDB.get` and no materialized receiver, attribute, or subscript value for its normal return. M45 had lost that uncertainty when it combined the normal return with a known exceptional return. Commit `7e58723` preserves the open return boundary for unmaterialized operands. All of the observations below still appear as open gaps, with identical inferred type alternatives and identical recall and coverage before and after the correction.

| Method and return coordinate | Source | Missing observed type | Earlier affected presets |
| --- | --- | --- | --- |
| `pickledb::PickleDB.get::<return>` | `pickledb.py:127`, `return self.db[key]` | `builtins.str` | All seven static presets |
| `pickledb::PickleDB.get::<return>` | `pickledb.py:129`, `return False` | `builtins.bool` | Target-1A |
| `pickledb::PickleDB.set::<return>` | `pickledb.py:120`, `return True` | `builtins.bool` | Target-1A |
| `pickledb::PickleDB.lcreate::<return>` | `pickledb.py:168`, `return True` | `builtins.bool` | Target-1A |
| `pickledb::PickleDB.dcreate::<return>` | `pickledb.py:236`, `return True` | `builtins.bool` | Target-1A |

[All sixteen metrics rows](runtime_type_pilot.csv) include the earlier closed-alert counts. [Normalized runtime truth](runtime_type_pilot_truth.json) includes source and trace digests, exact test arguments, call edges, and type-coordinate rows. [Target-0 static type exports](runtime_type_pilot_static_target0.json) preserve the M45 records used for paired baseline scoring. Pure-LLM used the same fixture provider throughout this pilot, so its metrics describe offline replay.

## Reproduce within the isolated working copy

Copy the selected source directory named by the staged manifest into a private scratch directory. Bind that copy as `/project` in a fresh Bubblewrap namespace, mount the Conda analyzer interpreter and source tree read-only, and mount the recorded mock package read-only for schedule. Use a fresh temporary filesystem for `/tmp`, disable inherited pytest plugins, and apply the limits above. Inside the sandbox, supply the corresponding test arguments listed above to the tracer. Compare the source checksums against the manifest before and after running.

```python
from dataclasses import replace

from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTruthTracer
from pythonstan.clients_and_eval.dypybench_runner import DyPyBenchBatchRunner
from pythonstan.untrusted_llm.budget_and_cache import DeterministicMockLLMClient

project = "pickledb"
command = ("-m", "pytest", "-q", "-o", "addopts=", "-p", "no:cacheprovider", "tests.py")
root = "/project"
truth = DynamicTruthTracer().collect_in_isolated_subprocess(root, command, timeout_sec=12)
truth = replace(truth, project_name=project)
provider = DeterministicMockLLMClient.from_fixture_file("/runner/mock_llm_responses.json")
runner = DyPyBenchBatchRunner(max_refinement_queries=12)
for preset in AblationPreset:
    print(runner.run_single_project(root, build_preset_config(preset), provider, truth))
```
