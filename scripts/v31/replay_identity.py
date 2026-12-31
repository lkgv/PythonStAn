"""Check class evidence without executing a benchmark or adjudicating open sites."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from scripts.v31.identity_audit import adjudicate, capture, predictions
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.replay_type_witness import expand
from scripts.v31.trial_tables import store
from scripts.v31.witness_checks import source_index, validate


def read_base():
    data = json.loads((PUB / "runtime_witness.json").read_text())
    (base,) = [item for item in data if item["uid"] == 46]
    validate(dict(base, errors=expand(base["errors"])), source_index(False))
    return base


def replay(folder=None, record=False):
    base = read_base()
    stem = "class_identity"
    if record:
        material = dict(
            reference=fingerprint(base),
            observers=capture(folder, base),
            snapshots=predictions(base),
        )
        assert list(adjudicate(material, base))
        store(stem, material)
    data = json.loads((PUB / (stem + ".json")).read_text())
    assert data["reference"] == fingerprint(base)
    results = list(adjudicate(data, base))
    verify_file(PUB / (stem + ".csv"), results, record)
    if folder and not record:
        fresh = dict(data, observers=capture(folder, base))
        checks = list(adjudicate(fresh, base))
        assert checks == results, "Changed class evidence"
        print(
            "New observations reproduce each original classification",
            "identical capture",
            fresh == data,
        )
    counts = Counter((r["phase"], r["interpretation"]) for r in results)
    print(
        "Mezzanine observations by treatment and scope",
        dict(counts),
        "raw flags preserved",
        len(results),
    )


def main(args):
    if not __debug__:
        raise SystemExit("Use Python assertions")
    if not args:
        replay()
    elif len(args) == 2 and args[0] in ("record", "--capture"):
        replay(Path(args[1]), args[0] == "record")
    else:
        raise SystemExit(
            "Use no arguments for offline verification or --capture folder to check an independent rerun"
        )


if __name__ == "__main__":
    main(sys.argv[1:])
