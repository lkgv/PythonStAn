"""Versioned snapshots of the early native comparisons.

All S6D20 receipts and rows survive in the new snapshot. Recomputed
paired rows require both arms. Absent arms never enter either denominator.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.s3 import agile_crossuse_audit as audit, agile_crossuse_pairs as pairs

COLUMNS = ("experiment", "uid", "mode", "arm")
STABLE = (
    "seal_sha",
    "engine_sha",
    "input_sha",
    "labels_sha",
    "type_sha",
    "frame_sha",
    "receipt_sha",
    "labels",
    "exported",
    "exported_hits",
    "exact_hits",
    "joint_hits",
    "raw_hits",
)


def extend(previous, current, key, invariant):
    def index(data):
        rows = audit.parse(data)
        result = {tuple(r[k] for k in key): r for r in rows}
        assert len(result) == len(rows)
        return result

    prior, new = index(previous), index(current)
    assert prior.keys() <= new.keys()
    for k, r in prior.items():
        assert all(new[k][c] == r[c] for c in invariant or r), k
    print("Preserved", len(prior), "rows in", len(new), "for", current.name)


def coverage():
    h = pairs.headers()
    required = {
        (r["experiment"], u) for (u, key), r in h.items() if key == "Model" and (u, "Allocate") in h
    }
    actual = {
        (r["stage"], int(r["uid"]))
        for r in audit.parse(pairs.PAIRED)
        if r["stage"] != "historical_shared"
    }
    assert required == actual
    print("Matched fresh projects", len(actual))


def main(args):
    assert __debug__
    action, tag, *inputs = args
    assert tag.startswith("s6d") and tag[3:].isascii() and tag[3:].isdecimal()
    assert (action == "verify" and not inputs) or (action == "collect" and len(inputs) == 2)
    old_a, old_b = audit.NATIVE, pairs.PAIRED
    prefix = "scale3_agile_" + tag + "_crossuse_"
    pairs.NATIVE = audit.NATIVE = audit.PUBLIC / (prefix + "native.csv")
    pairs.PAIRED = audit.PUBLIC / (prefix + "pairs.csv")
    if action == "collect":
        assert not pairs.NATIVE.exists() and not pairs.PAIRED.exists()
        root, history = map(Path, inputs)
        audit.write(audit.NATIVE, audit.cells(root))
        audit.write(pairs.PAIRED, pairs.collect(root, history))
    audit.verify()
    pairs.check()
    coverage()
    extend(old_a, audit.NATIVE, COLUMNS, STABLE)
    extend(old_b, pairs.PAIRED, ("stage", "uid"), ())


if __name__ == "__main__":
    main(sys.argv[1:])
