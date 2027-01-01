"""Cross-check the complete second pass of the signed S2R production scores."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import sys

from scripts.v31.s3_tables import UIDS, MODES, read, receipt
from scripts.v31.native_report import PUB
from scripts.v31.fp_prepare import use

TARGET = PUB / "scale3_rescore.json"
FIELDS = ("labels", "exported_hits", "exported", "exact_hits", "joint_hits", "singleton",
          "closed", "residual", "dead", "false_silences")


def expected(uid):
    for mode in MODES:
        group = read(receipt(uid, mode))
        assert (uid, mode) == (group["uid"], group["mode"])
        for row in sorted(group["arms"], key=lambda r: f'{r["label"]}_{r["k"]}.json'):
            values = row["views"]["Production"]["values"]
            yield [uid, mode, row["label"], row["k"], *(values[k] for k in FIELDS)]


def material(uid):
    rows = list(expected(uid))
    text = "".join(" ".join(map(str, row)) + "\n" for row in rows)
    return dict(uid=uid, lines=rows, log_sha256=sha256(text.encode()).hexdigest())


def check(paths):
    data = [material(uid) for uid in UIDS]
    assert sum(len(r["lines"]) for r in data) == 286
    obj = dict(fields=["uid", "mode", "arm", "k", *FIELDS], groups=data)
    if paths:
        hashes = [sha256(p.read_bytes()).hexdigest() for p in paths]
        assert sorted(hashes) == sorted(g["log_sha256"] for g in data)
        use(TARGET, obj)
    assert json.loads(TARGET.read_bytes()) == obj
    print("Reconciled nine verification logs with all 286 production rows")


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 11 or sys.argv[1] != "--build")):
        raise ValueError("Use --build LOG... with nine complete --verify logs or use no arguments")
    check(list(map(Path, sys.argv[2:])))
