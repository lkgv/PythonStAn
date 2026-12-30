# Type4Py offline baseline

This run sent all 18 Python files discovered in three staged DyPyBench
PASS projects to the local pretrained Type4Py CPU service. PythonStAn's
`adapt_external_baseline_output` converted 15 successful responses into
497 type predictions.

| Deployment ID | Project | Files | Successful responses | Type records |
| --- | --- | ---: | ---: | ---: |
| 4 | schedule | 4 | 4 | 209 |
| 22 | python-decouple | 11 | 9 | 163 |
| 48 | pickledb | 3 | 2 | 125 |
| **Total** | | **18** | **15** | **497** |

Type4Py returned `Could not predict types for the given source file!` for
p22 `tests/__init__.py`, p22 `tests/autoconfig/ini/project/subdir/empty.py`,
and p48 `setup.py`. The raw outputs and execution inventory preserve
all three outcomes.

The run used `ghcr.io/saltudelft/type4py` for Linux amd64 at digest
`sha256:eedf93249cb7a621c664ec984fd1a327d406fd0d47088e65f2fdaacfa7e5edf4`.
The image ID was
`sha256:b8d50950432858d7bc06007a1e77fdb1150c549b5fb1e178a67da8daf48dc9b3`.
Its bundled environment has Python 3.9.12, Type4Py 0.1, ONNX Runtime 1.11.0,
libsa4py 0.3.0, Annoy 1.17.0, and scikit-learn 0.24.1. Docker used the
cached image, disabled external networking, and set limits of two CPUs,
4 GiB of memory, and 128 process IDs. The runner passed staged source bytes
over stdin to a request process inside the container. Each request posted
to container loopback at `/api/predict?tc=0` with a 25-second outer timeout.
Two requests ran concurrently. The service parsed the files as text.

- [commands.json](commands.json) records the original container and per-file
  request command lines.
- [execution.csv](execution.csv) records the exact file selection, module
  coordinates, request outcomes and times, and source and response SHA-256s.
- [raw_responses.tar.gz](raw_responses.tar.gz) contains the 18 unmodified
  response bodies, with paths grouped by deployment ID.
- [predictions.jsonl](predictions.jsonl) contains one adapter record per
  predicted location, with its deployment ID and project-relative file.
  The adapter emits open type evidence.
- [checksums.sha256](checksums.sha256) covers the archived result files.

## Verify or replay

From the repository root, with the reconstruction Conda environment active,
verify the artifact checksums, exact staged file roster and source bytes, all
18 response digests, and all 497 normalized adapter records.

```sh
(cd benchmark/dypybench/results/type4py && sha256sum -c checksums.sha256)
python benchmark/dypybench/results/type4py/replay.py
```

With the pinned Docker image cached locally, `--replay-to` sends those same
source bytes to a new local container and saves the fresh raw and normalized
outputs to a directory that does not yet exist. Supply `--cohort-root` if the
staged inputs are stored outside the default
`/mnt/data_big/DyPyBench-main/pythonstan_v2_inputs`. Raw successful
responses contain per-request session identifiers, so their hashes may
differ on a replay.

```sh
python benchmark/dypybench/results/type4py/replay.py --replay-to /tmp/type4py-replay
```

## Runtime type pilot

The isolated runtime pilot observed Python 3.12.16 execution of 38 tests for
schedule and 16 tests for pickledb. The type baseline uses all unique
observed `(module, lexical_scope, var_location, runtime_type)` tuples from
these runs, including those in the test modules. The comparison matches the
three-part lexical coordinates exactly and applies PythonStAn's existing
runtime type name canonicalizer. Coverage counts locations with at least one
nontrivial prediction. Common coverage uses locations covered by both
Type4Py and the PythonStAn Target-0 configuration.

| Project | Type4Py recall | Target-0 recall | Type4Py coverage | Target-0 coverage | Common locations | Type4Py recall on common locations | Target-0 recall on common locations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| schedule | 44/380 | 57/380 | 130/340 | 59/340 | 3 | 2/4 | 1/4 |
| pickledb | 53/132 | 35/132 | 71/131 | 35/131 | 15 | 13/16 | 15/16 |

The name canonicalizer compares runtime names and removes nested generic
parameters. Its matching leaves bare class names unqualified and does not
expand Type4Py's `Optional` or `Union` predictions into runtime alternatives.
The scores are specific to the two suites and this name matching. The
deployment archive itself supplies call-graph truth. Project 22 has
prediction outputs only.

[pilot_scores.json](pilot_scores.json) records the counts and SHA-256s of the
three score inputs. Regenerate and compare it from the repository root.

```sh
python benchmark/dypybench/results/type4py/score_pilot.py \
  benchmark/dypybench/results/runtime_type_pilot_truth.json \
  benchmark/dypybench/results/runtime_type_pilot_static_target0.json \
  | cmp - benchmark/dypybench/results/type4py/pilot_scores.json
```
