# External baseline runs

These runs read the verified DyPyBench PASS snapshots. The [staged manifest checksum](pycg_summary.json) identifies the input cohort. No project test suite was executed.

## PyCG on all 44 PASS projects

Historical PyCG 0.0.8 used all 4,180 Python files discovered by PythonStAn as entry points, with each staged project root as the package root. The isolated Conda Python 3.12.16 prefix used the published wheel, setuptools 69.5.1, a lowercase package symlink, and an `importlib.metadata` preload for the legacy import hook. The algorithm was unchanged. Six workers ran with a 60-second wall cap and 2 GiB address cap per project. The wrapper guarded against executing staged source files. [PyCG release](https://pypi.org/project/PyCG/0.0.8/), [execution receipt](pycg_receipt.json).

The first pass produced 26 graphs, 13 timeouts, one MemoryError, and four incompatibilities. Python 2 fixtures stopped p21 and p24, PyCG raised an argument-default IndexError on p26, and a Python 3.12 lazy `unicodedata` import stopped p10. A separate p10 retry preloaded that module, passed the initial failure, and timed out. [Per-project results](pycg_cohort.csv), [p10 retry](pycg_click_retry.csv).

On the 26 jointly completed projects, PyCG matched 1,881 of 4,998 archived project-local edges, with 37.64% micro and 47.05% macro observed recall. PythonStAn Target-0 and Target-Full each matched 811 of 4,998, with 16.23% micro and 15.14% macro recall. Both sides use the same normalized recorded edge denominator for each project, including files isolated by PythonStAn. PyCG native edges include external targets and tool-specific names. The record contains no corresponding native truth denominator or verified precision. Per-tool timeout and concurrency settings differ, so these timings do not establish relative speed. [Comparison scope and results](pycg_summary.json).

The [raw receipt archive](raw_run_receipts.tar.gz) contains native graphs, per-project argument vectors and entry points, stdout and stderr, aligned and matched pairs, the PythonStAn comparator CSV, and the PoTo pilot logs and command. The [raw digests](pycg_raw_digests.sha256) cover the per-project PyCG files. The [p48 receipt](pycg_p48/) provides a small example. Archive SHA-256 is `216216acc4b53f1e6b5afb81cfda8aa9e1c1dfe17be15536184db78516cf1077`.

Run from the PythonStAn checkout in its reconstruction Conda environment. Extract the receipt archive into a scratch directory to use the archived comparator CSV.

```bash
export PYCG_SCRATCH="$(mktemp -d)"
export PYTHONPATH="$PWD"
export PYTHONDONTWRITEBYTECODE=1
baseline=benchmark/dypybench/results/external_baselines
python -m pip install --no-deps --target "$PYCG_SCRATCH/pycg" PyCG==0.0.8 setuptools==69.5.1
ln -s PyCG "$PYCG_SCRATCH/pycg/pycg"
python "$baseline/run_pycg_cohort.py" pycg_cohort
tar -xOzf "$baseline/raw_run_receipts.tar.gz" pythonstan_accepted_cohort.csv > "$PYCG_SCRATCH/pythonstan_accepted_cohort.csv"
python "$baseline/score_pycg.py" "$PYCG_SCRATCH/pycg_cohort" "$PYCG_SCRATCH/pythonstan_accepted_cohort.csv"
PYCG_PRELOAD_UNICODEDATA=1 python "$baseline/run_pycg_cohort.py" pycg_click_retry 10
```

## PoToCG and PoTo+ library-only pilot

The upstream ECOOP artifact at `c9dab43c90cb6c8a3a5e1afa76e3be2bf9919b91` ran its native hybrid engine on the staged p48 `pickledb.py` file with the abstract `pickledb.load` entry point and module and class initialization. The engine concretely evaluates source-derived expressions. The pilot audited 347 dynamic execution events and zero attempts to execute the staged file as a Python module. The container had no network, a read-only filesystem, one CPU, 1 GiB memory, a 64 MiB scratch mount, dropped capabilities, and a 45-second cap. It mounted just the verified library source file and the PoTo engine and driver files. [PoTo paper and artifact](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.ECOOP.2025.27), [pinned upstream source](https://github.com/Ingkarat/PoTo/tree/c9dab43c90cb6c8a3a5e1afa76e3be2bf9919b91).

PoToCG produced 11 native edges and five project-local normalized edges. PoTo recorded 13 base type slots. PoTo+ returned 76 native slots, 72 with predictions and 64 after unambiguous coordinate normalization and deduplication. The archive contains no observed edges with both endpoints in this library-only file and no runtime type observations. This narrower pilot supplies execution evidence for both tools. [Native results](poto_p48/native_result.json), [normalization and scope](poto_p48/summary.json).

Replay with a clean checkout of the pinned PoTo revision and the local Docker image named in the replay script. The normalizer writes the adapter inputs and outputs into the scratch directory.

```bash
poto_output="$(mktemp -d)"
bash "$baseline/poto_p48/replay.sh" "$poto_output" /path/to/PoTo
python "$baseline/poto_p48/normalize_poto_p48.py" "$poto_output"
```
