"""Count interrupted launches outside the successful-cell denominator.

Only private receipts can distinguish a stopped worker from a committed
solve. No raw result, console text or process identifier is released here.
The incomplete work has unknown CPU time and can never replace a full run.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import checksum
from scripts.v31.s3_tables import read

FILE = PUB / "scale3_interruptions.json"


def summarize(directory):
    log = directory / "interrupted.json"
    records = []
    for tag, launches in read(log).items():
        for item in launches:
            for file, expected in item["files"].items():
                target = (directory / file).resolve()
                assert target.is_relative_to(directory.resolve()) and checksum(target) == expected
            outputs = [v for k, v in item["files"].items() if k.startswith(tag + "/")]
            assert len(outputs) <= 1
            records.append(
                dict(
                    tag=tag,
                    label=item["cell"],
                    start_ns=item["start_ns"],
                    artifacts=digest(item["files"]),
                    incomplete=next(iter(outputs), None),
                )
            )
    return dict(archive=checksum(log), launches=sorted(records, key=lambda r: r["start_ns"]))


def validate(records):
    known, checked = {}, set()
    counts = Counter()
    for batch in records:
        assert re.fullmatch("[a-f0-9]{64}", batch["archive"]) and batch["launches"]
        for entry in batch["launches"]:
            tag, name, start = entry["tag"], entry["label"], entry["start_ns"]
            assert tag in ("s6b", "s6c", "s6bx", "s6cl", "s6cr", "s6d", "s6dr", "s6dn", "s6df")
            if tag not in known:
                kind = "design" if tag in ("s6b", "s6c", "s6bx") else "trial"
                known[tag] = read(PUB / f"scale3_{tag}_{kind}.json")["treatments"]
            assert name in known[tag] and type(start) is int and start > 0
            assert (tag, name, start) not in checked
            checked.add((tag, name, start))
            for stamp in (entry["artifacts"], entry["incomplete"]):
                if stamp is not None:
                    assert re.fullmatch("[a-f0-9]{64}", stamp)
            counts[tag] += 1
    return dict(counts)


def reruns(records, base):
    for batch in records:
        for item in batch["launches"]:
            root = base / (item["tag"] + "_execution")
            prefix = item["label"].replace(":", "_") + "."
            done = [read(p) for p in root.glob(prefix + "*.json") if read(p)["status"] == 0]
            (job,) = done
            assert job["label"] == item["label"] and job["start"] > item["start_ns"] / 1e9
            assert item["incomplete"] is None or item["incomplete"] != job["sha256"]


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Run with assertions")
    args = sys.argv[1:]
    if args and args[0] == "--build":
        assert args[1:]
        data = [summarize(Path(root)) for root in args[1:]]
        validate(data)
        use(FILE, data)
    else:
        assert not args or (len(args) == 2 and args[0] == "--reruns")
    rows = read(FILE)
    print(validate(rows), digest(rows))
    if args and args[0] == "--reruns":
        reruns(rows, Path(args[1]))
