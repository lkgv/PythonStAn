"""Join completed, immutable arms on one panel. No provider or solver execution."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import DEV
from scripts.v31.s3_extract import extract
from scripts.v31.s3_score import one
from scripts.v31.s3_solve import filename
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_type_scores import reference


def take(base, tag, path, b, obs, verify):
    row = json.loads(path.read_bytes())
    keys = tuple(row[k] for k in ("mode", "uid", "label", "k"))
    assert path == filename(base, tag, *keys)
    assert b["source_sha256"] == row["source_sha256"]
    if row["schedule"]:
        assert row["schedule"]["ordered"] == b["projection"]["universe"]["ordered"]
    dest = filename(base, tag + "_proof", *keys)
    if not verify and dest.is_file():
        prior = json.loads(dest.read_bytes())
        assert prior["receipt"] == digest(row)
        assert prior["coordinate_order"] == digest(sorted(obs["types"]))
        assert prior["label_order"] == digest(sorted(obs["trace"]["both"]))
        return
    score = one(base, tag, row, obs, b["projection"]["shape"])
    compact = extract(row, score, obs)
    use(dest, compact)


def panel(base, tag, folder, uid, mode, verify=False):
    assert uid in DEV + PANEL
    baseline = filename(base, tag, mode, uid, "B", 200)
    full = filename(base, tag, "full", uid, "B", 200)
    if not baseline.is_file() or not full.is_file():
        return
    b = json.loads(baseline.read_bytes())
    current = b if mode == "full" else json.loads(full.read_bytes())
    obs = reference(base, uid, mode, current["projection"]["shape"]["mro"], folder)
    for path in sorted(baseline.parent.glob("*.json")):
        take(base, tag, path, b, obs, verify)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 5:
        raise SystemExit("Use STAGING TAG TYPE_FOLDER UID... [--verify]")
    base, tag, folder = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    verify = sys.argv[-1] == "--verify"
    for project in sys.argv[4:-1] if verify else sys.argv[4:]:
        for mode in ("full", "library"):
            panel(base, tag, folder, int(project), mode, verify)
