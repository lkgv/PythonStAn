"""Record fresh CPython observations only for the bundled public synthetic cases.

Run explicitly in a clean local account and a minimal environment. This module
is separate from the static solver and from the default offline reproduction.
"""

from __future__ import annotations

import hashlib
import json
import platform
import sys
from dataclasses import replace
from pathlib import Path

from benchmark.pydysem import evaluate_pydysem as dyn


def digest(obj):
    payload = json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def source_digest(directory):
    files = []
    for path in sorted(directory.rglob("*")):
        assert not path.is_symlink()
        if path.is_dir() or "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        if path.name not in ("ground_truth.json", "_spec.json"):
            files.append(
                [
                    path.relative_to(directory).as_posix(),
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                ]
            )
    return digest(files)


def row(case):
    with dyn.isolated_case_workspace(case) as project:
        assert (
            not (project / "ground_truth.json").exists() and not (project / "_spec.json").exists()
        )
        staged = replace(case, case_dir=project)
        checksum = source_digest(project)
        assert checksum == source_digest(case.case_dir)
        values, edges, types, errors = dyn.trace_case_execution(staged, timeout_sec=60)
        if errors:
            raise RuntimeError(f"Trace failed for {case.case_id} {errors!r}")
        assert source_digest(project) == checksum
    truth = case.sidecar_ground_truth
    return dict(
        source=checksum,
        returns=[digest(x) for x in values],
        pairs=sorted(edges),
        types=digest(sorted((*k, sorted(v)) for k, v in types.items())),
        sites=len(types),
        checked=len(truth),
        discrepancies=sorted(k for k, v in truth.items() if not v <= types.get(k, frozenset())),
    )


def run(folder):
    version = platform.python_version()
    assert sys.implementation.name == "cpython"
    path = folder / f"cpython-{version}.json"
    if path.exists():
        raise FileExistsError(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    for c in dyn.discover_pydysem_cases():
        assert c.case_id not in data
        data[c.case_id] = row(c)
        if len(data) % 10 == 0:
            print(version, len(data), c.case_id, flush=True)
    assert len(data) == 160
    result = dict(version=version, observations=data, profiler=digest(dyn._PROFILE_RUNNER))
    with path.open("x") as stream:
        json.dump(result, stream, sort_keys=True, separators=(",", ":"), allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3 or sys.argv[1] != "record":
        raise SystemExit("Requires record and a new private output directory")
    run(Path(sys.argv[2]))
