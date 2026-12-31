"""Historical receipts only. No new nonlocal questions in the calibration."""
import sys
from pathlib import Path
from unittest.mock import patch

from scripts.v31 import fp_decisions, fp_prepare, s3_solve
from scripts.v31.native import DEV


def historical(base, uid, need):
    assert uid in DEV
    return fp_prepare.index()["projects"][str(uid)]["rows"], fp_decisions.load() if need else {}


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise SystemExit("CPython 3.12 with assertions required")
    with patch.object(s3_solve, "tasks", historical):
        s3_solve.run(Path(sys.argv[1]), "pilot", int(sys.argv[2]), "full", sys.argv[3], 200)
