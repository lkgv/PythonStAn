"""Execute a finite set of approved study cells, one fresh interpreter per cell."""
from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import patch
from scripts.s3 import study_workers, sprint_matrix as matrix
import fcntl
from hashlib import sha256
import json
from pathlib import Path
import multiprocessing as mp
import resource
import traceback
from contextlib import redirect_stderr, redirect_stdout
import sys
import time

from scripts.v31.s3_solve import filename


def run_child(home, tag, name, path):
    with path.open("x") as log, redirect_stdout(log), redirect_stderr(log):
        try:
            matrix.start(home, tag, name)
        except BaseException:
            traceback.print_exc()
            raise
        finally:
            # Kernel counters through the last receipt, excluding child teardown.
            usage = resource.getrusage(resource.RUSAGE_SELF)
            values = usage.ru_utime, usage.ru_stime, usage.ru_maxrss
            path.with_suffix(".resources").write_text(json.dumps(values))


def meter(home, tag, name, trace, out):
    stamp = name.replace(":", "_")
    start = time.time()
    print("start", name, round(start, 3), flush=True)
    path = trace / f"{stamp}.{time.time_ns()}.log"
    proc = mp.get_context("spawn").Process(target=run_child, args=(home, tag, name, path))
    proc.start()
    path.with_suffix(".pid").write_text(str(proc.pid))
    proc.join()
    status = proc.exitcode
    proc.close()
    usage = path.with_suffix(".resources")
    user, system, peak = json.loads(usage.read_bytes()) if usage.exists() else (0, 0, 0)
    if not peak:
        status = status or 1
    end = time.time()
    raw = sha256(out.read_bytes()).hexdigest() if out.is_file() else None
    info = dict(label=name, start=start, finish=end, wall_s=end-start, user=user,
                system=system, max_rss_kb=peak, status=status, sha256=raw)
    with path.with_suffix(".json").open("x") as log:
        log.write(json.dumps(info, sort_keys=True) + "\n")
    print("ok" if raw and not status else "failed", name,
          round(info["user"]+info["system"], 2), round(end-start, 2), info["max_rss_kb"], flush=True)
    return bool(raw and not status)


def cell(home, tag, name, params):
    trace = home / (tag + "_execution")
    trace.mkdir(exist_ok=True)
    uid, mode, label, k = params
    out = filename(home, tag, mode, uid, label, k)
    with (trace / (name.replace(":", "_") + ".running")).open("a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        if out.exists():
            raise FileExistsError(out)
        return meter(home, tag, name, trace, out)


def main():
    if not __debug__ or len(sys.argv) < 5 or sys.version_info[:2] != (3, 12):
        raise SystemExit("Use STAGING STUDY WORKERS FINITE_CELL_LIST")
    matrix.scrub()
    root, study = Path(sys.argv[1]), sys.argv[2]
    plan = matrix.selected(study)
    available = {(u, m) for u, m, _, _ in plan.values() if filename(root, study, m, u, "B", 200).is_file()}
    if study == "s6bx":
        assert all((u, m) in available for u, m, _, _ in plan.values())
    with ExitStack() as stack:
        stack.enter_context(patch.object(study_workers, "selected", matrix.selected))
        stack.enter_context(patch.object(study_workers, "STUDIES", matrix.TAGS))
        stack.enter_context(patch.object(study_workers, "baselines", lambda *args: available.copy()))
        study_workers.execute(root, study, int(sys.argv[3]), sys.argv[4:], cell)


if __name__ == "__main__":
    main()
