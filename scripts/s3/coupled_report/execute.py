"""Execute the cells of one immutable offline matrix. No observations enter scheduling."""

from __future__ import annotations

import os
import subprocess
import sys
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from time import monotonic

from scripts.s3.coupled9.inventory import IDS, PANEL, U, read, sha

MODES = ("full", "library")
# Start the largest sources first. Keep several pending transactions per
# worker available near the end of the run, irrespective of solver outcomes.
ORDERS = (40, 39, 6, 17, 46, 28, 41, 23, 15)
QUEUE = (
    "B",
    "L",
    "-V",
    "P0",
    "Allocate",
    "OpenScan",
    "ProofScan",
    "Scan",
    "StaticScan",
    "NoV",
    "C0",
    "CL",
)


def prepare(tag, stamp):
    assert sorted(ORDERS) == sorted(IDS) and sorted(PANEL) == sorted(QUEUE)
    engine = (U / "snapshots" / tag).resolve()
    assert tag.isalnum() and engine == Path(os.environ["ENGINE"]).resolve()
    assert engine == Path.cwd().resolve()
    lock = read(engine / "seal.json", stamp)
    want = {(u, m, a) for u in IDS for m in MODES for a in PANEL}
    assert (
        lock["purpose"] == "All-9 pre-blind convergence" and lock["calls"] == lock["holdout"] == 0
    )
    assert len(want) == len(lock["cells"]) == 216 and want == {tuple(x) for x in lock["cells"]}
    assert lock["registration"] == sha(engine / "scripts/s3/coupled9/PROTOCOL.md")
    return [(u, m, a) for u in ORDERS for a in QUEUE for m in MODES]


def solve(tag, stamp, cell):
    u, m, a = cell
    raw = U / "coupled-results" / tag / m / f"{u}.{a}.json"
    archive = U / "coupled-jobs" / tag / m
    archive.mkdir(mode=0o700, parents=True, exist_ok=True)
    start = monotonic()
    if raw.exists():
        assert read(raw)["seal"] == stamp
        return "kept", sha(raw), 0
    if a != "B":
        assert (raw.parent / f"{u}.B.json").exists()
    index = 1
    while (log := archive / f"{u}.{a}.{index}.log").exists():
        index += 1
    cmd = [sys.executable, "-Bum", "scripts.s3.coupled9.runner", str(u), m, a]
    with log.open("xb") as stream:
        result = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, check=False
        )
    if result.returncode or not raw.is_file():
        return "failed", str(result.returncode), monotonic() - start
    assert sha(Path("seal.json")) == stamp
    h = sha(raw)
    assert log.read_bytes().splitlines()[-1].endswith(h.encode())
    return "published", h, monotonic() - start


def next_cell(queue, done, running):
    for row in queue:
        u, m, a = row
        if a != "B" and (u, m, "B") not in done:
            continue
        if a != "B" and (u, m, "B") in done and done[u, m, "B"] == "failed":
            continue
        if sum(cell[:2] == row[:2] for cell in running.values()) >= 2:
            continue
        return row
    return None


def run(tag, stamp, workers):
    assert 1 <= workers <= 4 and __debug__
    os.umask(0o077)
    queue = prepare(tag, stamp)
    running = {}
    done = {}
    launch = monotonic()
    print("registered", tag, stamp, len(queue), workers, flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while queue or running:
            while len(running) < workers:
                cell = next_cell(queue, done, running)
                if cell is None:
                    break
                queue.remove(cell)
                print("launch", round(monotonic() - launch, 2), *cell, flush=True)
                running[pool.submit(solve, tag, stamp, cell)] = cell
            if not running:
                break
            finished, _ = wait(tuple(running), return_when=FIRST_COMPLETED)
            for job in finished:
                cell = running.pop(job)
                state, receipt, elapsed = job.result()
                done[cell] = state
                print(state, len(done), *cell, round(elapsed, 2), receipt, flush=True)
    counts = Counter(done.values())
    print(
        "terminal",
        dict(counts),
        "deferred",
        len(queue),
        "elapsed",
        round(monotonic() - launch, 2),
        flush=True,
    )
    if counts["failed"] or queue or len(done) != 216:
        raise SystemExit(1)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    run(sys.argv[1], sys.argv[2], int(sys.argv[3]))
