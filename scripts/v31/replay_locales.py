"""Replay the Arrow locale dispatch matrix independently from the benchmark."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.locale_study import collect, matrix, observed, summary, validate
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.trial_tables import store


def run(path=None, record=False):
    items = observed()
    if path:
        rerun = collect(path)
        validate(rerun, items)
        if record:
            store("locale_matrix", rerun)
    data = json.loads((PUB / "locale_matrix.json").read_text())
    validate(data, items)
    if path:
        assert fingerprint(rerun) == fingerprint(data)
    rows = list(matrix(data, items))
    totals = list(summary(rows))
    verify_file(PUB / "locale_dispatch.csv", rows, record)
    verify_file(PUB / "locale_summary.csv", totals, record)
    for row in totals:
        if row["view"] == "class":
            print(
                row["arm"],
                row["selected_started"],
                "of",
                row["trials"],
                "entries",
                row["selected_normal"],
                "of",
                row["normal"],
                "returns",
                "additional locations",
                row["new_site"],
            )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Require assertions")
    if len(sys.argv) == 1:
        run()
    elif len(sys.argv) == 3 and sys.argv[1] in ("record", "--capture"):
        run(Path(sys.argv[2]), sys.argv[1] == "record")
    else:
        raise SystemExit("Use no args or --capture folder")
