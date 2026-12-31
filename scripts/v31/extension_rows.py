"""Audit exact tuples and closed typed records over every decision combination."""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.v31.complete_effect import read_trial
from scripts.v31.indirect import VIEWS
from scripts.v31.method_rows import changes, closed, difference
from scripts.v31.native import DEV
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_complete import read
from scripts.v31.replay_receiver import receipts
from scripts.v31.supplement_grid import baseline, blends
from scripts.v31.trial_tables import store

STEM = "extension_closed_rows"


def collect(base, uid, table, experiment):
    lock = experiment["lock"]
    root = base / "complete"
    source = root / "treatments" / uid
    original = read_trial(source, table, "S2")["types"]
    states = {}
    for job in lock["jobs"]:
        arm, mask = job["arm"], job["mask"]
        label = arm + "." + mask
        folder = source if job["reuse"] else root / "grid" / uid / mask
        spec = blends(table, arm, lock["parts"], mask)
        raw = read_trial(folder, spec, arm)
        tags = sorted(r for r in raw["edges"] if r[-1] == "Exact")
        states[label] = dict(
            verifiers=receipts(raw),
            exact_rows=len(tags),
            exact_digest=fingerprint(tags),
            closed_digest=fingerprint(closed(raw["types"])),
            changes=difference(original, raw["types"]),
        )
    return states


def preserved(states, expected):
    assert states.keys() == expected.keys()
    assert len({(x["exact_rows"], x["exact_digest"]) for x in states.values()}) == 1
    for label, x in states.items():
        assert x["verifiers"] == expected[label]["report"]["emissions"]
        assert all(len(bytes.fromhex(x[k])) == 32 for k in ("exact_digest", "closed_digest"))
        assert x["exact_rows"] >= 0
        assert all(
            not any(s["exact_rows"].values()) for s in expected[label]["effect"]["shifts"].values()
        )


def check(states, experiment, complete):
    expected = experiment["rows"]
    preserved(states, expected)
    n = len(experiment["lock"]["parts"])
    first = states["S2." + baseline("S2", n)]
    assert not first["changes"]
    for label, item in states.items():
        diff = item["changes"]
        assert (item["closed_digest"] != first["closed_digest"]) == bool(diff)
        for view in VIEWS:
            a = complete["effects"]["S2.O2"]["changes"][view]["before"]
            b = expected[label]["effect"]["changes"][view]["after"]
            gained, lost = changes(diff, view)
            assert gained - lost == b["closed_typed"] - a["closed_typed"]
            assert a["exact_hits"] == b["exact_hits"]


def cross_check(data, earlier):
    assert set(data) == set(map(str, DEV))
    rows = [
        (k, name, r["changes"]) for k, v in data.items() for name, r in v.items() if r["changes"]
    ]
    prior = earlier["23"]["states"]["S2.coarse"]["changed"]
    assert len(prior) == 1
    reversed_row = [dict(r, old=r["new"], new=r["old"]) for r in prior]
    assert rows == [("23", "O2.", reversed_row)]
    assert sum(map(len, data.values())) == 48


def run(base=None):
    complete = read("complete_panel")
    experiments = read("extension_grid")
    if base is not None:
        data = {
            k: collect(base, k, complete[k]["plan"]["choices"], v) for k, v in experiments.items()
        }
    else:
        data = read(STEM)
    for uid, r in data.items():
        check(r, experiments[uid], complete[uid])
    cross_check(data, read("method_closed_rows"))
    if base is not None:
        store(STEM, data)
    print(
        "48 exact tuple inventories checked. One change to closed types matches Arrow's prior contrast."
    )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use assertions and an optional trial directory")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
