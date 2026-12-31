"""Observe the frozen native cluster limit without changing a solver decision.

The K-prefix is selected before root-producer grouping. At K=512 the native
250-cluster worklist can cover fewer descriptors. Keep the exact worklist
counter event alongside the selection-level counters used by S2R.
"""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from inspect import signature
from pathlib import Path
import sys
from unittest.mock import patch

from pythonstan.tcb_core.backfill import demand_producer_worklist as router
from scripts.s3 import launch
from scripts.v31 import s3_solve
from scripts.v31.fp_domain import digest
from scripts.v31.native_report import PUB
from scripts.v31.s3_design import manifest
from scripts.v31.s3_freeze import frozen
from scripts.v31.s3_schedule import Schedule

LIMIT = 250
NOTE = PUB / "scale3_cluster_accounting.json"


def ceiling():
    return signature(router.cluster_queries_by_root_producer).parameters["max_clusters"].default


def split(selected, visits, clusters, counts):
    offered = [q for group in clusters for q in group]
    assert len(clusters) <= LIMIT and all(clusters)
    assert len(selected) == len(set(selected))
    assert len(offered) == len(set(offered)) == counts["scheduled"]
    assert set(offered) <= set(selected)
    assert len(visits) == counts["visited"] and visits == offered[:len(visits)]
    timed = offered[len(visits):]
    assert len(timed) == counts["deferred"] == len(counts["deferred_stmt"])
    released = set(offered)
    outside = [q for q in selected if q not in released]
    assert not outside or len(clusters) == LIMIT
    return outside, timed


def account(receipt, row, groups, items):
    """Keep the original event intact. Derive the K-level tally after execution."""
    native = row["local_budget"]
    plan, visits = receipt["plan"], receipt["visits"]
    omitted, timed = split(plan, visits, groups, native)
    assert [items[i][1] for i in timed] == native["deferred_stmt"]
    assert receipt["deadline"] == len(timed) + len(omitted)
    events = [fields for name, fields in row["projection"]["telemetry"] if name == "refinement_budget"]
    fields, = events
    assert {k: v for k, v in fields if k != "deferred_stmt"} == {
        k: v for k, v in native.items() if k != "deferred_stmt"}
    assert [v for k, v in fields if k == "deferred_stmt"] == native["deferred_stmt"]
    if omitted:
        receipt["cluster_accounting"] = dict(native=native, clusters=groups, withheld=omitted, timed=timed,
                                               limit=LIMIT, event=digest(fields))
        all_deferred = native["deferred_stmt"] + [items[i][1] for i in omitted]
        row["local_budget"] = dict(native, scheduled=len(plan), deferred=len(all_deferred),
                                   deferred_stmt=all_deferred)
    return receipt


class Measured(Schedule):
    @contextmanager
    def bind(self):
        original = router.order_clusters_for_execution
        self.groups = None

        def observe(tasks):
            assert self.groups is None
            self.groups = original(tasks)
            return self.groups

        with super().bind(), patch.object(router, "order_clusters_for_execution", observe):
            yield

    def receipt(self, row):
        initial = super().receipt(row)
        groups = [[self.mapping[q] for q in (task.representative_query, *task.dependent_consumers)]
                  for task in self.groups]
        return account(initial, row, groups, self.roster["items"])


def notice():
    import json

    logged = json.loads(NOTE.read_bytes())
    assert logged["adapter"] == sha256(Path(__file__).read_bytes()).hexdigest()
    assert logged["native_ceiling"] == ceiling() == LIMIT
    assert logged["matrix"] == digest(manifest())
    assert logged["failed"]["status"] != 0 and logged["failed"]["sha256"] is None
    assert logged["failed"]["label"] in manifest() and logged["failed"]["label"].endswith(":512")
    print("K=512 accounting", logged["adapter"], "native cluster ceiling", LIMIT, flush=True)


def measured(base, tag, key):
    assert tag == "s2r" and key in manifest() and manifest()[key][3] == 512
    uid, mode, arm, k = manifest()[key]
    dest = s3_solve.filename(base, tag, mode, uid, arm, k)
    if dest.exists():
        raise FileExistsError(dest)
    frozen()
    notice()
    with patch.object(s3_solve, "Schedule", Measured):
        launch.launch(base, tag, key)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise ValueError("Use Python 3.12 with assertions")
    if len(sys.argv) == 1:
        notice()
    elif len(sys.argv) == 4:
        measured(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
    else:
        raise ValueError("Use STAGING s2r UID:MODE:SCHEDULER:512 or no arguments")
