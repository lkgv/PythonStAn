"""Separate projection precision from the common raw-argument lowering repair."""
from __future__ import annotations

import json
import sys

from scripts.v31.fp_lowering_library import ARMS, PUBLIC, recipes, run


def compare(record=False):
    variants = dict(recipes(), identity=("identity84", "invocation_p84_identity"))
    joins = (("legacy", "unified"), ("unified", "identity"), ("legacy", "identity"))
    result = run("identity_library", variants, joins, record)
    base = json.loads((PUBLIC / "lowering_library.json").read_text())
    for k, cells in base.items():
        assert all(result[k][label] == v for label, v in cells.items())
    for arm in ARMS:
        for name in ("legacy", "unified"):
            assert not result["receipts"][name][arm]["projections"]
        records = result["receipts"]["identity"][arm]["projections"]
        assert len({r["application"] for r in records}) == len(records)
        assert all(r["filtered"] >= 0 and r["line"] > 0 for r in records)
        print(arm, len(records), sum(r["filtered"] for r in records))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build to record matched transfers")
    compare(bool(sys.argv[1:]))
