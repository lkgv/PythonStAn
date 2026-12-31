"""Check native conditional wrapper propagation on the archived source menu."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.fp_directory import WORK
from scripts.v31.fp_fallback_evidence import inclusion, read, score
from scripts.v31.fp_inclusion import audit, inventory, structure, tables
from scripts.v31.native import pairs, truth_for, write
from scripts.v31.native_report import PUB, fingerprint

FILE = PUB / "wrapper_replay.json"
UID = 41
KEY = ("furl.furl", "furl.__unicode__", "self")


def collect(folder):
    truth = truth_for(UID)[0]
    _, _, observed, proof = next(tables(folder, UID))
    result = []
    for mode in ("split", "split_ready"):
        trial = read("m64/" + mode, UID)
        previous = read("frame-controls/" + mode, UID)
        current = inventory(trial)
        checked = audit(structure(UID), observed, proof, current)
        site, = (r for r in checked if tuple(r["site"]) == KEY)
        destination = ".".join(KEY[:2])
        row = dict(
            mode=mode, before=score(previous, truth, previous), after=score(trial, truth, previous),
            inclusion=inclusion(folder, UID, trial), site=site, predictions=fingerprint(trial["types"]),
            previous=inventory(previous)[KEY],
            incoming={kind: [e for e in trial[kind] if e[1] == destination]
                      for kind in ("raw", "edges")},
            gained=sorted((pairs(trial["edges"]) - pairs(previous["edges"])) & truth),
            lost=sorted((pairs(previous["edges"]) - pairs(trial["edges"])) & truth),
        )
        result.append(row)
    return result


def verify(data):
    for row in data:
        before, after = row["before"], row["after"]
        assert before["hash"] == after["hash"]
        assert not row["previous"][0] and row["site"]["state"] == "open"
        assert row["site"]["predicted"] == row["site"]["seen"] and not row["site"]["missed"]
        assert row["incoming"]["edges"] == row["incoming"]["raw"]
        assert row["incoming"]["raw"] and all(e[3] == "HeuristicSeed" for e in row["incoming"]["raw"])
        for view in ("production", "all"):
            checks = row["inclusion"][view]
            assert not checks["closed_violations"] and not checks["dead"]
            print(row["mode"], view, before[view]["hits"], after[view], "closed", checks["closed"])
        print("same proposals", before["hash"] == after["hash"])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Use assertions")
    if len(sys.argv) == 3 and sys.argv[1] == "--record":
        obj = collect(Path(sys.argv[2]))
        verify(json.loads(json.dumps(obj)))
        write(FILE, obj)
    else:
        verify(json.loads(FILE.read_text()))
