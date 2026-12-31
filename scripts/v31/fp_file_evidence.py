"""Replay the paired identity checks for test-local classes against fixed predictions.

Use --record with the before and after observer trees to regenerate the publication.
With no arguments replay the compact evidence using only the public snapshot.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pythonstan.clients_and_eval.runtime_identity import RuntimeIdentity
from scripts.v31.fp_inclusion import WORK
from scripts.v31.identity_audit import erase
from scripts.v31.native import DEV, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.runtime_witness import BACKENDS, captures_for, summary

OUT = PUB / "lexical_witness.json"
LABEL = "Native.O2"


def load(p):
    return json.loads(p.read_text())


def observed(folder, snap):
    raw = captures_for(folder, 41)
    rows = []
    for capture, mark in zip(raw, snap["captures"], strict=True):
        assert fingerprint(capture) == mark["trace"]
        assert summary(erase(capture))["digest"] == mark["digest"]
        # Preserve all passing type events with a file-backed class-object claim.
        rows.append(dict(
            kind=mark["kind"], trace=mark["trace"], digest=mark["digest"],
            old_digest=mark["old_digest"], events=[
                row for row in capture["types"]["passed"] if row[4][1] and row[4][-1]
            ],
        ))
    return rows


def collect(before_dir, after_dir):
    prior = load(WORK / "p57/analysis-identity-41.json")
    fresh = load(WORK / "p57-file/analysis-identity-41.json")
    assert prior["predictions"] == fresh["predictions"] and prior["structure"] == fresh["structure"]
    reports = []
    for snap, folder in ((prior, before_dir), (fresh, after_dir)):
        reports.append(dict(
            captures=observed(folder, snap), predictions=snap["predictions"][LABEL],
            sites=snap["failed"]["passed.both." + LABEL],
            counts=[
                r for r in snap["summary"] if r["phase"] == "passed" and r["observers"] == "both"
                and r["label"] == LABEL
            ],
        ))
    return reports


def _class_events(new, proof):
    seen = set()
    for module, scope, line, var, info, action in new["events"]:
        key = module, scope, var
        row = proof[key]
        assert line > 0 and action == "return" and not row["production"]
        assert row["raw"] == [info[0]] and row["state"] == "closed"
        claim, = row["predicted"]
        assert RuntimeIdentity(*info[1:]).match_class(claim)
        assert not RuntimeIdentity(*info[1:-1]).match_class(claim)
        seen.add(key)
    assert seen == proof.keys()


def verify(reports):
    prev, now = reports
    assert prev["predictions"] == now["predictions"]
    assert len(prev["sites"]) == len(now["sites"]) == 2
    proof = {tuple(r["site"]): r for r in now["sites"]}
    assert len(proof) == 2
    for kind, old, new in zip(BACKENDS, prev["captures"], now["captures"], strict=True):
        assert kind == old["kind"] == new["kind"]
        assert old["digest"] == new["digest"] == new["old_digest"] == old["old_digest"]
        assert old["trace"] != new["trace"] and not old["events"]
        _class_events(new, proof)
    for old in prev["sites"]:
        new = proof[tuple(old["site"])]
        assert old["missed"] and not new["missed"] and old["raw"] == old["missed"]
        assert dict(old, missed=[]) == new
    _pilot_counts(prev, now, proof)


def _pilot_counts(prev, now, proof):
    pilot = load(PUB / "fixpoint_m60.json")["audit"]
    fixed = []
    for row in pilot:
        if row["label"] != LABEL:
            continue
        if row["uid"] == 41:
            base = dict(row)
            del base["mode"]
            assert base in prev["counts"]
            changed = len(proof) if row["view"] == "All" else 0
            row = dict(base, closed_violations=row["closed_violations"] - changed,
                       hits=row["hits"] + changed)
            assert row in now["counts"]
        fixed.append(row)
    for view in ("Production", "All"):
        subset = [r for r in fixed if r["view"] == view]
        keys = ("covered", "hits", "closed", "raw_flags", "closed_violations", "exits", "dead")
        assert sorted(r["uid"] for r in subset) == list(DEV)
        totals = {k: sum(r[k] for r in subset) for k in keys}
        assert totals["closed_violations"] == totals["dead"] == 0
        print(view, totals)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Require assertions")
    if len(sys.argv) == 4 and sys.argv[1] == "--record":
        data = collect(Path(sys.argv[2]), Path(sys.argv[3]))
        verify(data)
        write(OUT, data)
    elif len(sys.argv) == 1:
        verify(load(OUT))
    else:
        raise SystemExit("Use --record BEFORE AFTER or no arguments for compact replay")
