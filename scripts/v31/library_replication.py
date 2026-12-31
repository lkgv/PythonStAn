"""Check the typed library client on every project that lost an executed method."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from scripts.v31.anchor_trial import signature
from scripts.v31.isolate_trial import execute
from scripts.v31.isolated_source import verify
from scripts.v31.library_effect import read
from scripts.v31.library_trial import tables
from scripts.v31.native import NAMES, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.replay_receiver import receipts
from scripts.v31.trial_tables import store

from pythonstan.clients_and_eval.library_reachability_v31 import assess_library

REPEATS = (15, 28, 17)
STEM = "library_client_repeats"


def one(base, uid):
    old = base / "isolated" / str(uid)
    plan = json.loads((old / "treatments.json").read_text())
    source = old / "source"
    _, inventory = verify(source, uid)
    assert inventory["source"] == plan["choices"]["source"]
    raw, out = execute(source, plan["choices"], "H")
    result = assess_library(out)
    complete = tables(out, raw)
    assert complete["views"]["inclusive"] == {k: v.name for k, v in result.verdicts.items()}
    assert result.original_roots == frozenset(complete["surface"]["roots"])
    assert (
        result.additional_roots == frozenset(complete["surface"]["named"]) - result.original_roots
    )
    prior = read(base / "library" / str(uid), uid, plan, "H")
    assert complete == {k: prior[k] for k in ("views", "surface")}
    assert signature(raw) == prior["published"] and receipts(raw) == prior["signatures"]
    return dict(
        signatures=receipts(raw),
        publication=signature(raw),
        hashes={k: fingerprint(d) for k, d in complete["views"].items()},
        surface_hash=fingerprint(complete["surface"]),
        reasons=dict(result.withdrawn),
        extra=len(result.additional_roots),
    )


def repeat(base):
    for uid in REPEATS:
        target = base / "library-client" / f"{uid}.json"
        if target.exists():
            raise FileExistsError(target)
        result = one(base, uid)
        write(target, result)
        print(NAMES[uid], "identical, withdrawals", len(result["reasons"]), flush=True)


def check(row, prior):
    for key in ("publication", "signatures", "hashes", "surface_hash"):
        assert row[key] == prior[key]
    assert row["extra"] == prior["add_all"]
    removed = {k.replace(":", ".").removeprefix("src."): v for k, v in row["reasons"].items()}
    assert len(removed) == len(row["reasons"])
    expected = {"convention": "public", "inclusive": "named"}
    assert removed == {
        e["symbol"]: expected[e["withdrawal"]] for e in prior["events"] if e["withdrawal"] != "kept"
    }


def replay(directory=None):
    source = json.loads((PUB / "isolated_tree.json").read_text())
    prior = json.loads((PUB / "library_entry.json").read_text())
    seen = {k for k, v in source.items() if v["reports"]["H"]["negatives"]}
    assert seen == set(map(str, REPEATS))
    if directory:
        rows = {
            k: json.loads((directory / "library-client" / f"{k}.json").read_text())
            for k in sorted(seen)
        }
    else:
        rows = json.loads((PUB / (STEM + ".json")).read_text())
    assert set(rows) == seen
    for k in sorted(seen):
        check(rows[k], prior[k][source[k]["plan"]["design"]["H"]])
    if directory:
        store(STEM, rows)
    print("Client and experimental tables agree on", len(seen), "affected projects")


if __name__ == "__main__":
    if not __debug__ or os.getenv("PYTHONHASHSEED") != "0":
        raise SystemExit("Use hash seed 0 with assertions enabled")
    if len(sys.argv) == 3 and sys.argv[1] == "solve":
        repeat(Path(sys.argv[2]))
    elif len(sys.argv) <= 2:
        replay(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
    else:
        raise SystemExit("Use [solve] and the study directory or no arguments to replay")
