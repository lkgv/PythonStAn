"""Recheck the Furl omission comparison and four constructor combinations."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.entry_contrast import MODES, indices_to_skip
from scripts.v31.entry_measure import CASES, COMPARISONS, PRODUCTION, gather
from scripts.v31.indirect import VIEWS
from scripts.v31.native import canonical, is_test
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.trial_tables import safe_counts, store, transitions

STEM = "entry_contrast"


def check_targets(data, prior):
    assert len(bytes.fromhex(data["schedule"])) == 32
    assert set(data["calls"]) == set(CASES)
    targets = data["targets"]
    expected = prior["restored"]["Production"]
    assert len(expected) == len(targets) == len(set(targets)) == 4
    assert sorted(fingerprint((PRODUCTION, t)) for t in targets) == expected
    assert data["caller"] == canonical(prior["plan"][3]["added"][0])
    assert is_test(data["caller"])


def tally(name, row, targets):
    members = set(row["observed_targets"])
    assert sorted(members) == row["observed_targets"]
    assert members == {q[0] for q in row["exported"]} <= set(targets)
    raw = set(row["direct_raw"])
    assert sorted(raw) == row["direct_raw"] and raw <= set(targets)
    n = len(indices_to_skip(name)) if name in MODES else 0
    assert name == "prior" or len(bytes.fromhex(row["seal"])) == 32
    return dict(
        case=name,
        forwarded=200 - n,
        old=int(name in ("prior", "10", "11")),
        new=int(name in ("changed", "01", "11")),
        raw_test_calls=len(row["invocations"]),
        test_lines=len(set(p for p, _ in row["invocations"])),
        production_tuples=len(row["exported"]),
        exact_tuples=sum(k == "Exact" for _, _, k in row["exported"]),
        raw_pairs=len(raw),
        observed_pairs=len(members),
        exported_without_raw=len(members - raw),
    )


def check_contrast(data, a, b, seen):
    effect = data["effects"][a + "." + b]
    each = data["calls"]
    assert effect["proof"] == each[b]["published"]
    assert len(set(effect["source"].values())) == 1
    for i, name in enumerate((a, b)):
        sig = effect["emissions"][i]
        assert sig["accepted"] == each[name]["accepted"]
        check = effect["checks"][i]
        taken = effect["applied"][i]
        assert effect["accepted"][i] == 200
        assert taken <= tally(name, each[name], data["targets"])["forwarded"]
        side = "after" if i else "before"
        version = tuple(effect["changes"][v][side] for v in VIEWS)
        state = sig, check, taken, version
        assert seen.setdefault(name, state) == state
    return effect


def evaluate(data, old):
    check_targets(data, old)
    original = old["trials"]["3"]["report"]
    assert data["effects"]["prior.changed"] == original
    assert set(data["effects"]) == {a + "." + b for a, b in COMPARISONS}
    counts = [tally(name, data["calls"][name], data["targets"]) for name in CASES]
    seen = {}
    checks = []
    changes = []
    for a, b in COMPARISONS:
        effect = check_contrast(data, a, b, seen)
        checks.append(safe_counts("Furl", a + "." + b, effect, "global"))
        changes.extend(transitions("Furl", a + "." + b, effect["changes"]))
    assert set(seen) == set(CASES)
    return dict(calls=counts, changes=changes, checks=checks)


def run(directory=None):
    data = gather(directory) if directory else json.loads((PUB / (STEM + ".json")).read_text())
    prior = json.loads((PUB / "test_proposals.json").read_text())["O2"]
    tables = evaluate(data, prior)
    if directory:
        store(STEM, data)
    for label, rows in tables.items():
        verify_file(PUB / f"{STEM}_{label}.csv", rows, directory is not None)
    for r in tables["calls"]:
        print(
            r["case"],
            r["observed_pairs"],
            "restored",
            r["raw_pairs"],
            "raw",
            r["test_lines"],
            "test lines",
        )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Optional input directory for Furl controls")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
