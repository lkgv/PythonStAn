"""Audit superseded Study D starts without treating a partial queue as a comparison."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import demand_plan, trial_matrix
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import read

FILE = PUB / "scale3_d_pause.json"


def extract(base):
    pause = read(base / "d_pause612.json")
    cells = []
    for entry in pause["workers"]:
        tag = entry["tag"]
        assert tag in trial_matrix.OFFLINE
        order = entry["order"]
        assert sorted(order) == sorted(trial_matrix.selected(tag))
        started, finished = {}, {}
        for line in entry["queue"]:
            status, name, value, *_ = line.split()
            assert status in ("start", "ok") and name in order
            if status == "start":
                assert name not in started
                started[name] = float(value)
            else:
                assert name in started and name not in finished
                finished[name] = float(value)
        logs = base / (tag + "_execution")
        assert {
            p.name.split(".")[0].replace("_", ":") for p in logs.glob("*.pid")
        } == started.keys()
        for name in order:
            state = (
                "held" if name not in started else ("complete" if name in finished else "finishing")
            )
            items = list(logs.glob(name.replace(":", "_") + ".*.pid"))
            if name in started:
                assert len(items) == 1 and started[name] < pause["when"]
                stamp = int(items[0].name.split(".")[1])
                assert abs(started[name] - stamp / 1e9) < 0.5
            else:
                assert not items
            cells.append(dict(tag=tag, label=name, start=started.get(name), state=state))
    return dict(when=pause["when"], design=digest(read(demand_plan.DESIGN)), cells=cells)


def check(doc):
    assert doc["design"] == digest(read(demand_plan.DESIGN))
    assert {r["tag"] for r in doc["cells"]} == set(trial_matrix.OFFLINE)
    for tag in trial_matrix.OFFLINE:
        cells = [r for r in doc["cells"] if r["tag"] == tag]
        assert sorted(r["label"] for r in cells) == sorted(trial_matrix.selected(tag))
        for row in cells:
            assert (row["start"] is None) == (row["state"] == "held")
            if row["start"] is not None:
                assert 0 < row["start"] < doc["when"]
        assert sum(r["state"] == "finishing" for r in cells) == (2 if tag == "s6d" else 1)
    counts = Counter(r["state"] for r in doc["cells"])
    assert counts == {"complete": 13, "finishing": 5, "held": 54}
    return counts


if __name__ == "__main__":
    if not __debug__ or not (
        len(sys.argv) == 1 or (len(sys.argv) == 3 and sys.argv[1] == "--build")
    ):
        raise ValueError("Use no arguments or --build STAGING")
    if len(sys.argv) == 3:
        doc = extract(Path(sys.argv[2]))
        check(doc)
        use(FILE, doc)
    print("Original Study D queue at suspension", check(read(FILE)))
