"""Run isolated historical PyCG with every discovered Python entry point."""

import csv
import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
from typing import cast

from benchmark.dypybench.staged_truth import _Manifest, _ProjectRow

from pythonstan.frontend.ast_loader import discover_project_py_files

COHORT = Path("/mnt/data_big/DyPyBench-main/pythonstan_v2_inputs")
SCRIPTS = Path(__file__).resolve().parent
SCRATCH = Path(os.environ["PYCG_SCRATCH"]).resolve()
ROWS = cast(_Manifest, json.loads((COHORT / "manifest.json").read_text()))["projects"]
PYCG_ENV = {
    **os.environ,
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONHASHSEED": "0",
    "PYTHONPATH": str(SCRATCH / "pycg"),
}
WALL_LIMIT = 60
ADDRESS_LIMIT = 2 * 1024**3


def run(row: _ProjectRow, out: Path) -> dict[str, str | int | float]:
    pid = row["project_id"]
    name = row["project_name"]
    root = str(COHORT / row["source_root"])
    entry_points = discover_project_py_files(root)
    dest = out / f"project{pid}"
    dest.mkdir(parents=True, exist_ok=True)
    raw = dest / "adjacency.json"
    paths = [str(Path(p).relative_to(root)) for p in entry_points]
    (dest / "entry_points.json").write_text(json.dumps(paths, indent=2) + "\n")
    resources = dest / "resources.txt"
    resources.unlink(missing_ok=True)
    raw.unlink(missing_ok=True)
    cmd = [
        "timeout",
        "-k",
        "3",
        str(WALL_LIMIT),
        "prlimit",
        f"--as={ADDRESS_LIMIT}",
        "--",
        sys.executable,
        str(SCRIPTS / "pycg_guard.py"),
        root,
        "--package",
        root,
        "--output",
        str(raw),
        *entry_points,
    ]
    env_overrides = {
        k: PYCG_ENV[k] for k in ("PYTHONDONTWRITEBYTECODE", "PYTHONHASHSEED", "PYTHONPATH")
    }
    if key := PYCG_ENV.get("PYCG_PRELOAD_UNICODEDATA"):
        env_overrides["PYCG_PRELOAD_UNICODEDATA"] = key
    command = {"argv": cmd, "cwd": str(dest), "env_overrides": env_overrides}
    (dest / "command.json").write_text(json.dumps(command, indent=2) + "\n")
    start = perf_counter()
    with (dest / "stdout.txt").open("wb") as stdout, (dest / "stderr.txt").open("wb") as stderr:
        result = subprocess.run(cmd, env=PYCG_ENV, cwd=dest, stdout=stdout, stderr=stderr)
    sec = perf_counter() - start
    rss = resources.read_text().strip() if resources.is_file() else ""
    byte_hash = ""
    if result.returncode == 0 and raw.is_file():
        status = "OK"
        byte_hash = hashlib.sha256(raw.read_bytes()).hexdigest()
        if not isinstance(json.loads(raw.read_bytes()), dict):
            status = "INVALID_OUTPUT"
    elif result.returncode in (124, 137):
        status = "TIMEOUT"
    else:
        status = "INCOMPATIBLE"
    print(pid, name, status, f"{sec:.3f}s", flush=True)
    return {
        "deployment_id": pid,
        "project_name": name,
        "python_files": len(paths),
        "status": status,
        "exit_code": result.returncode,
        "wall_time_sec": sec,
        "peak_rss_kib": rss,
        "adjacency_sha256": byte_hash,
    }


def main() -> None:
    out = SCRATCH / sys.argv[1]
    ids = frozenset(map(int, sys.argv[2:]))
    rows = sorted(
        (r for r in ROWS if not ids or r["project_id"] in ids), key=lambda r: r["project_id"]
    )
    out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        reports = list(pool.map(lambda r: run(r, out), rows))
    with (out / "execution.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(reports[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(reports)


if __name__ == "__main__":
    main()
