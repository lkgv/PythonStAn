"""Replay the per-application identity experiment on a fixed common lowering."""
from __future__ import annotations

import sys

from scripts.v31.fp_lowering_tables import compare


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build to record five tables from paired receipts")
    compare("unified", "identity", bool(sys.argv[1:]))
