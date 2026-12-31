"""Observe only the built-in scheduler probes using the unmodified synthetic profiler."""

from __future__ import annotations

import platform
import sys
import tempfile
from pathlib import Path

from benchmark.pydysem import evaluate_pydysem as dyn
from scripts.v31.loop_fixtures import panels
from scripts.v31.loop_native import materialize, save
from scripts.v31.profile_snapshot import digest, source_digest
from scripts.v31.runtime_checks import VERSIONS, seal


def synthetic(root, label):
    return dyn.PyDySemCase(
        schema_version="synthetic",
        case_id=label,
        category="asyncio",
        tier="probe",
        provenance_project="scheduler examples",
        category_dir="examples",
        case_dir=root,
        is_closed_world=False,
        entry_module="app",
        entry_func="start",
        expected_return=None,
        feasible_triggers=({"args": []},),
        target_dynamic_edges=(),
        auxiliary_edges=(),
        decoy_edges=(),
        types_sidecar=(),
    )


def profile(sources, label, prior):
    assert prior["inputs"] == digest(sources)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        checksum = materialize(root, sources)
        assert checksum == prior["source"]
        outputs, pairs, _types, errors = dyn.trace_case_execution(
            synthetic(root, label), timeout_sec=60
        )
        if errors:
            raise RuntimeError(f"Failed {label} {errors!r}")
        assert checksum == source_digest(root)
        assert len(outputs) == 1
    return dict(source=checksum, outputs=outputs, pairs=sorted(pairs))


def run(folder):
    version = platform.python_version()
    assert sys.implementation.name == "cpython" and version in VERSIONS
    path = folder / f"sample-{version}.json"
    if path.exists():
        raise FileExistsError(path)
    forecasts = seal(folder / "forecasts.json")
    before = digest(forecasts)
    assert set(forecasts["predictions"]) == set(forecasts["base"])
    rows = {}
    for name, src in panels():
        rows[name] = profile(src, name, forecasts["base"][name])
        if len(rows) % 10 == 0:
            print(version, len(rows), flush=True)
    assert len(rows) == 70 and set(rows) == set(forecasts["predictions"])
    assert before == digest(seal(folder / "forecasts.json"))
    save(
        path,
        dict(version=version, forecasts=before, profiler=digest(dyn._PROFILE_RUNNER), rows=rows),
    )


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "record" or not __debug__:
        raise SystemExit("Use record and the folder containing sealed forecasts")
    run(Path(sys.argv[2]))
