"""Replay structural alternatives, the full chain of caller obligations and runtime controls."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.v31.native_report import PUB
from scripts.v31.order_report import verify_file
from scripts.v31.replay_micro import read
from scripts.v31.runtime_checks import VERSIONS, seal
from scripts.v31.sentinel_jobs import NAME, check
from scripts.v31.sentinel_metrics import static
from scripts.v31.sentinel_validation import receipt, validate
from scripts.v31.trial_tables import store

PANEL = "sentinel_proofs"
DYNAMIC = "sentinel_observations"


def gather(folder):
    if not folder:
        return read(PANEL), read(DYNAMIC)
    a, b = [seal(folder / "sentinel-static" / (s + ".json")) for s in ("one", "two")]
    assert a == b
    return a, receipt(folder / "sentinel-runtime")


def selected(group, prod):
    return [r for r in group if r["production"] or not prod]


def call_counts(sites):
    return dict(
        candidate_sites=len({(r["project"], r["path"], r["line"], r["column"]) for r in sites}),
        positions=len(sites),
        **{
            key: sum(r[col] for r in sites)
            for key, col in [
                ("unpack", "unpack"),
                ("excluded", "excluded"),
                ("origins", "origin"),
                ("ablations", "ablations"),
            ]
        },
    )


def totals(inventory, proofs, links):
    for prod in (True, False):
        subjects = selected(inventory, prod)
        good = selected(proofs, prod)
        sites = selected(links, prod)
        counts = {
            k: sum(r[k] for r in subjects)
            for k in ("refusals", "attempts", "cheap_proved", "exhaustive_proved")
        }
        assert len(good) == counts["exhaustive_proved"]
        yield dict(
            view="Production" if prod else "All",
            bodies=len(subjects),
            **counts,
            admitted_bodies=len({r["label"] for r in good}),
            scheduled_proofs=sum(r["scheduled"] for r in good),
            **call_counts(sites),
        )


def run(folder=None):
    check(read(NAME))
    panel, dynamic = gather(folder)
    inventory, proofs, links = static(panel)
    cases = list(validate(dynamic, panel))
    combined = list(totals(inventory, proofs, links))
    if folder:
        store(PANEL, panel)
        store(DYNAMIC, dynamic)
    for stem, rows in [
        ("", combined),
        ("_bodies", inventory),
        ("_accepted", proofs),
        ("_calls", links),
        ("_observations", cases),
    ]:
        verify_file(PUB / ("sentinel" + stem + ".csv"), rows, bool(folder))
    for row in combined:
        print(row)
    for v in VERSIONS:
        rows = [r for r in cases if r["version"] == v]
        print(
            v,
            "under premises",
            dict(Counter(r["outcome"] for r in rows if r["premises"])),
            "violated premises",
            dict(Counter(r["outcome"] for r in rows if not r["premises"])),
        )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use assertions with optional experiment root")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
