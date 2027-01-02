"""Invoke the byte-pinned S6D23 scorer by import, with the original panel module.

The frozen evaluator's standalone CLI shadows its pairs import with argv.
Use its score() function unchanged. Paths and inputs are for local replay.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from scripts.s3.coupled_report import evaluate, pairs

STUDY = "s6d23a"
SEAL = "505b1770b2472f31f9f7e33455c23eaa6c184ddebcbf635dfb9415579824365f"
REPORTING = "5704b000a6982bc621d4a7fb1b7c8bd3bd172525b8303e9a95cea28e5057f330"


def verify_reporter():
    if not __debug__:
        raise RuntimeError("Enable assertions for verification")
    root = evaluate.U / "snapshots" / STUDY
    manifest = root / "reporting.sha256"
    assert evaluate.sha(manifest) == REPORTING
    table = {}
    for entry in manifest.read_text(encoding="utf-8").splitlines():
        digest, name = entry.split(maxsplit=1)
        path = (root / name).resolve()
        assert path.is_relative_to(root.resolve()) and path not in table
        assert evaluate.sha(path) == digest
        table[path] = digest
    assert evaluate.pairs is pairs
    for module in (evaluate, evaluate.meter, pairs):
        assert Path(module.__file__).resolve() in table
    assert evaluate.sha(root / "seal.json") == SEAL


def main(args):
    os.umask(0o077)
    verify_reporter()
    if args == ["--preflight"]:
        print("S6D23 scorer imports and digests verified")
        return
    requested = []
    for value in args:
        uid, mode = value.split(",")
        pair = int(uid), mode
        assert pair[0] in evaluate.IDS and mode in ("full", "library")
        assert pair not in requested
        requested.append(pair)
    assert requested
    # score() independently checks all 216 records exist before using any outcome.
    for uid, mode in requested:
        evaluate.score(STUDY, SEAL, mode, uid)


if __name__ == "__main__":
    main(sys.argv[1:])
