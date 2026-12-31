"""Replay the compact PyCG evidence, optionally comparing with the original archive."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.diagnose_empirical_gaps import _cohort, _pairs, receipt_counts
from scripts.pycg_evidence import (
    BASE,
    COMPACT,
    RECEIPTS,
    encode,
    read_archive,
    verify,
)


def expected() -> dict[int, int]:
    _, rows = _cohort(BASE.parents[1] / "pass_cohort.json", RECEIPTS)
    counts = receipt_counts(rows)
    assert len(counts) == 26 and sum(counts.values()) == 1881
    return counts


def run(archive: Path | None = None) -> None:
    counts = expected()
    source = RECEIPTS.read_bytes()
    data = COMPACT.read_bytes()
    public = verify(data, source, counts)
    reference = _pairs(json.loads((BASE / "pycg_p48/matched_observed_pairs.json").read_bytes()))
    assert len(public[48]) == len(reference)
    assert public[48].resolve(reference) == reference
    if archive is not None:
        results = read_archive(archive, counts, _pairs)
        assert encode(results, source) == data
        assert all(public[k].resolve(items) == items for k, items in results.items())
        print("Reproduced every compact PyCG receipt from the full archive")
    print(
        "Checked",
        len(public),
        "PyCG projects with",
        sum(map(len, public.values())),
        "matched pairs",
    )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Enable assertions and optionally supply the original PyCG archive")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
