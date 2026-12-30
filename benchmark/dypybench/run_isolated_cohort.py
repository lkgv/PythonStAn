"""Evaluate each DyPyBench project and preset in a separately limited Linux process."""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from time import perf_counter

from run_pass_cohort import COHORT_FIELDS
from staged_truth import iter_staged_truth

from pythonstan.clients_and_eval.config import AblationPreset


@dataclass(frozen=True, slots=True)
class _Case:
    project_id: int
    project_name: str
    preset: str
    observed_edges: int
    observed_types: int


@dataclass(frozen=True, slots=True)
class _Profile:
    workers: int
    wall_limit_seconds: int
    address_space_bytes_per_worker: int
    max_refinement_queries: int


@dataclass(frozen=True, slots=True)
class _Receipt:
    project_id: int
    preset: str
    returncode: int
    wall_seconds: float


def _read_worker_csv(path: Path, case: _Case) -> dict[str, str]:
    if path.is_file():
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            rows = list(reader)
        if reader.fieldnames != list(COHORT_FIELDS) or len(rows) != 1:
            raise ValueError(f"Unexpected worker CSV schema or row count in {path}")
        row = rows[0]
        expected = (str(case.project_id), case.preset, str(case.observed_edges))
        actual = (row["deployment_id"], row["preset"], row["observed_in_project_edges"])
        if actual != expected:
            raise ValueError(f"Unexpected worker CSV coordinates in {path}: {actual}")
        return row
    raise FileNotFoundError(path)


def _run_case(
    case: _Case, *, root: Path, logs: Path, profile: _Profile
) -> tuple[dict[str, str], _Receipt]:
    name = f"p{case.project_id}-{case.preset}"
    output = logs / f"{name}.csv"
    command = (
        "timeout",
        "--kill-after=3s",
        f"{profile.wall_limit_seconds}s",
        "prlimit",
        f"--as={profile.address_space_bytes_per_worker}",
        "--",
        sys.executable,
        str(Path(__file__).with_name("run_pass_cohort.py")),
        str(root),
        str(output),
        "--project-id",
        str(case.project_id),
        "--preset",
        case.preset,
        "--max-refinement-queries",
        str(profile.max_refinement_queries),
    )
    started = perf_counter()
    with (logs / f"{name}.log").open("w", encoding="utf-8") as stream:
        completed = subprocess.run(
            command,
            stdout=stream,
            stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONHASHSEED": "0"},
            check=False,
        )
    receipt = _Receipt(case.project_id, case.preset, completed.returncode, perf_counter() - started)
    if completed.returncode == 0:
        return _read_worker_csv(output, case), receipt
    status = "TIMEOUT" if completed.returncode in {124, 137} else "INCOMPATIBLE"
    row = dict.fromkeys(COHORT_FIELDS, "")
    row.update(
        deployment_id=str(case.project_id),
        project_name=case.project_name,
        preset=case.preset,
        observed_in_project_edges=str(case.observed_edges),
        runtime_type_observations=str(case.observed_types),
        status=status,
    )
    return row, receipt


def main(argv: Sequence[str] | None = None) -> int:
    """Write the full case table and a receipt for each limited child process."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("output_directory", type=Path)
    parser.add_argument("--project-id", type=int, action="append")
    parser.add_argument("--preset", action="append", choices=tuple(p.value for p in AblationPreset))
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--wall-limit-seconds", type=int, default=75)
    parser.add_argument("--address-space-gib", type=int, default=2)
    parser.add_argument("--max-refinement-queries", type=int, default=12)
    args = parser.parse_args(argv)
    if min(args.workers, args.wall_limit_seconds, args.address_space_gib) < 1:
        parser.error("worker count and resource limits must be positive")
    if args.max_refinement_queries < 0:
        parser.error("refinement query cap must be nonnegative")
    if any(shutil.which(command) is None for command in ("timeout", "prlimit")):
        parser.error("GNU timeout and Linux prlimit must be available")

    root = args.dataset_root.resolve()
    presets = tuple(dict.fromkeys(args.preset or (p.value for p in AblationPreset)))
    selected = frozenset(args.project_id) if args.project_id else None
    cases = tuple(
        _Case(
            project.project_id,
            project.truth.project_name,
            preset,
            len(project.truth.observed_edges),
            project.denominators.runtime_type_observation_count,
        )
        for project in iter_staged_truth(root, selected)
        for preset in presets
    )
    if not cases:
        parser.error("no selected projects in the staged dataset")
    output_dir = args.output_directory.resolve()
    logs = output_dir / "workers"
    logs.mkdir(parents=True, exist_ok=False)
    profile = _Profile(
        args.workers,
        args.wall_limit_seconds,
        args.address_space_gib * 2**30,
        args.max_refinement_queries,
    )
    run_case = partial(_run_case, root=root, logs=logs, profile=profile)
    statuses: Counter[str] = Counter()
    closed_bugs = 0
    receipts = []
    with (
        (output_dir / "cohort.csv").open("w", encoding="utf-8", newline="") as stream,
        ThreadPoolExecutor(max_workers=profile.workers) as pool,
    ):
        writer = csv.DictWriter(stream, fieldnames=COHORT_FIELDS)
        writer.writeheader()
        for row, receipt in pool.map(run_case, cases):
            writer.writerow(row)
            stream.flush()
            statuses[row["status"]] += 1
            closed_bugs += int(row["closed_fn_bugs"] or "0")
            receipts.append(asdict(receipt))
    report = {
        "profile": asdict(profile),
        "observed_statuses": dict(statuses),
        "closed_fn_bugs": closed_bugs,
        "workers": receipts,
    }
    (output_dir / "execution.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return 1 if closed_bugs else 0


if __name__ == "__main__":
    raise SystemExit(main())
