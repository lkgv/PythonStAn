"""Verify the archived Type4Py run or repeat it with the pinned, offline image."""

import argparse
import csv
import hashlib
import json
import subprocess
import tarfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from pythonstan.clients_and_eval.dypybench_runner import adapt_external_baseline_output
from pythonstan.frontend.ast_loader import discover_project_py_files
from pythonstan.frontend.symbol_index import module_qualname_from_path

ARTIFACTS = Path(__file__).resolve().parent
PROJECTS = (4, 22, 48)
DEFAULT_COHORT = Path("/mnt/data_big/DyPyBench-main/pythonstan_v2_inputs")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_inputs(cohort: Path, rows: list[dict[str, str]]) -> list[bytes]:
    manifest = json.loads((cohort / "manifest.json").read_bytes())
    roots = {
        item["project_id"]: cohort / item["source_root"]
        for item in manifest["projects"]
        if item["project_id"] in PROJECTS
    }
    expected = [
        (pid, Path(path).relative_to(roots[pid]).as_posix())
        for pid in PROJECTS
        for path in discover_project_py_files(str(roots[pid]))
    ]
    if expected != [(int(row["deployment_id"]), row["file"]) for row in rows]:
        raise ValueError("The staged project/file roster differs from the archived execution")
    inputs = []
    for row in rows:
        root = roots[int(row["deployment_id"])]
        path = root / row["file"]
        data = path.read_bytes()
        if digest(data) != row["source_sha256"]:
            raise ValueError(f"Staged bytes differ for {path}")
        if module_qualname_from_path(str(root), str(path)) != row["module"]:
            raise ValueError(f"Module coordinate differs for {path}")
        inputs.append(data)
    return inputs


def member_path(row: dict[str, str]) -> Path:
    return Path(f"project{row['deployment_id']}", row["file"]).with_suffix(".response.json")


def predictions(row: dict[str, str], raw: bytes, wrapper: Path) -> list[str]:
    data = json.loads(raw)
    if data["error"] is not None:
        return []
    wrapper.write_text(json.dumps({**data, "module": row["module"]}), encoding="utf-8")
    types, edges = adapt_external_baseline_output("type4py", str(wrapper))
    if edges:
        raise ValueError("The Type4Py adapter returned call edges")
    return [
        json.dumps(
            {"deployment_id": int(row["deployment_id"]), "file": row["file"], **asdict(slot)},
            sort_keys=True,
        )
        for slot in types
    ]


def verify(rows: list[dict[str, str]]) -> None:
    normalized: list[str] = []
    with (
        tarfile.open(ARTIFACTS / "raw_responses.tar.gz", "r:gz") as archive,
        TemporaryDirectory(prefix="type4py-verify-") as scratch,
    ):
        members = [member_path(row).as_posix() for row in rows]
        if archive.getnames() != members:
            raise ValueError("The archive member roster differs from the execution inventory")
        for row, member in zip(rows, members, strict=True):
            stream = archive.extractfile(member)
            if stream is None:
                raise ValueError(f"Missing raw response for {member}")
            with stream:
                raw = stream.read()
            if digest(raw) != row["response_sha256"]:
                raise ValueError(f"Raw response bytes differ for {member}")
            slots = predictions(row, raw, Path(scratch, "wrapped.json"))
            if len(slots) != int(row["predicted_slots"]):
                raise ValueError(f"Adapter prediction count differs for {member}")
            normalized.extend(slots)
    saved = (ARTIFACTS / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
    if normalized != saved:
        raise ValueError("Adapter predictions differ from the archive")
    print(f"Verified {len(rows)} staged files and {len(normalized)} archived predictions")


def wait_for_server(name: str) -> None:
    ping = "import socket; socket.create_connection(('127.0.0.1', 5010), 0.2).close()"
    for _ in range(20):
        result = subprocess.run(
            ["docker", "exec", name, "python", "-c", ping],
            capture_output=True,
            timeout=3,
            check=False,
        )
        if result.returncode == 0:
            return
        time.sleep(0.25)
    raise RuntimeError("The offline Type4Py server did not listen on container loopback")


def replay(rows: list[dict[str, str]], inputs: list[bytes], output: Path) -> None:
    commands = json.loads((ARTIFACTS / "commands.json").read_bytes())
    historical_name = "pythonstan_type4py_baseline"
    name = f"type4py-replay-{uuid.uuid4().hex[:12]}"
    server, request = (
        [name if arg == historical_name else arg for arg in commands[key]]
        for key in ("server_argv", "per_file_argv")
    )
    output.mkdir(parents=True, exist_ok=False)

    def run(task: tuple[dict[str, str], bytes]) -> list[str]:
        row, source = task
        result = subprocess.run(request, input=source, capture_output=True, timeout=30, check=False)
        raw_path = output / member_path(row)
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(result.stdout)
        if result.returncode:
            raw_path.with_suffix(".stderr.txt").write_bytes(result.stderr)
            raise RuntimeError(f"Type4Py request failed for {raw_path}: {result.returncode}")
        with TemporaryDirectory(prefix="type4py-replay-") as scratch:
            return predictions(row, result.stdout, Path(scratch, "wrapped.json"))

    try:
        subprocess.run(server, check=True, timeout=30)
        wait_for_server(name)
        with ThreadPoolExecutor(max_workers=commands["parallel_requests"]) as pool:
            batches = list(pool.map(run, zip(rows, inputs, strict=True)))
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=10, check=False)
    lines = [line for batch in batches for line in batch]
    (output / "predictions.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Replayed {len(rows)} staged files and produced {len(lines)} predictions")


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--cohort-root", type=Path, default=DEFAULT_COHORT)
    cli.add_argument("--replay-to", type=Path, help="Run the local model into a new directory")
    args = cli.parse_args()
    with (ARTIFACTS / "execution.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    inputs = check_inputs(args.cohort_root.resolve(), rows)
    verify(rows)
    if args.replay_to is not None:
        replay(rows, inputs, args.replay_to)


if __name__ == "__main__":
    main()
