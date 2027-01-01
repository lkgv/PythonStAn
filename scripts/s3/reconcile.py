"""Cross-check all 286 S2R treatments in one process. No inference or re-solving."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch
import sys

from scripts.s3 import anchors, attribution, bridge, clocks, figures, locations, placement, query_costs, report_primary
from scripts.s3 import cluster_review, risks, routes, safety, scheduling, seed_paths, seeds
from scripts.v31 import s3_curves, s3_statistics, s3_tables
from scripts.v31.fp_domain import digest
from scripts.v31.s3_freeze import frozen


def curve_view(row, view, obj):
    # The fixed one_view filter omits a runtime field requested by schedule().
    # Recover exactly the stored count, checked against the actual descriptor IDs.
    metrics = s3_tables.one_view(row, view, obj)
    count = row["measures"]["interpreted"]
    ids = row["execution"]["schedule"]["interpreted"]
    # A descriptor can be interpreted again on a dependency change.
    assert count == len(ids)
    assert set(ids) <= set(row["execution"]["schedule"]["visits"])
    assert "interpreted" not in metrics or metrics["interpreted"] == count
    return dict(metrics, interpreted=count)


def release(*args):
    frozen()
    groups = s3_tables.collect(*args)
    anchors.compare_complete(groups)
    before = [digest(g) for g in groups]
    build = bool(args)
    s3_tables.tables(groups, build)
    with patch.object(s3_curves, "one_view", curve_view):
        s3_curves.compare(groups, build)
    s3_tables.emit("inference", s3_statistics.adjusted(groups), build)
    s3_tables.emit("selection", seeds.aggregate(seeds.load(*args)), build)
    for module in (placement, clocks, safety, query_costs):
        module.release(groups, *args)
    for module in (risks, routes, bridge, scheduling, attribution, locations, cluster_review):
        module.release(groups, build)
    assert before == [digest(g) for g in groups]
    seed_paths.release(build)
    figures.render(build)
    report_primary.render(build)
    print("Reconciled", sum(len(g["arms"]) for g in groups), "solves", digest(before))


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 4 or sys.argv[1] != "--build"
                                         or sys.argv[3] != "s2r")):
        raise ValueError("Use --build STAGING s2r or no arguments")
    release(*((Path(sys.argv[2]), sys.argv[3]) if sys.argv[1:] else ()))
