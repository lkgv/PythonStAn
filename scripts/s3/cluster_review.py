"""Reconcile the selected prefix with native admissions and actual local visits."""
from __future__ import annotations

from collections import Counter
import sys

from scripts.s3 import cluster_accounting as adapter
from scripts.s3.report_inference import NAMES, read, table
from scripts.v31.fp_domain import digest
from scripts.v31.s3_solve import SCHEDULERS
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import collect, emit


def totals(r):
    s = r["execution"]["schedule"]
    data = s.get("cluster_accounting")
    m = r["measures"]
    selected, seen = s["plan"], s["visits"]
    assert len(set(selected)) == len(selected) == m["scheduled"]
    assert len(set(seen)) == len(seen) == m["visited"]
    assert set(seen) <= set(selected)
    withheld = []
    timed = sorted(set(selected)-set(seen))
    if data:
        n = data["native"]
        assert r["k"] == 512 and data["limit"] == adapter.ceiling()
        withheld, timed = adapter.split(selected, seen, data["clusters"], n)
        assert withheld and withheld == data["withheld"] and timed == data["timed"]
        assert n["cpu_used_ms"] == m["local_ms"]
        event = [(k, n[k]) for k in ("cpu_limit_ms", "cpu_used_ms", "scheduled", "visited", "deferred")]
        event.extend(("deferred_stmt", stmt) for stmt in n["deferred_stmt"])
        assert data["event"] == digest(event)
    assert len(timed) + len(withheld) == m["deadline"]
    assert len(selected) == len(seen) + len(timed) + len(withheld)
    assert s["eligible"] == s["outside"] + len(selected)
    return dict(uid=r["uid"], mode=r["mode"], arm=r["label"], k=r["k"], eligible=s["eligible"],
                outside=s["outside"], selected=len(selected), withheld=len(withheld),
                issued=len(selected)-len(withheld), visited=len(seen), cpu_deferred=len(timed),
                selected_unvisited=m["deadline"], local_ms=m["local_ms"], receipt=r["receipt"])


def release(groups, build):
    data = [totals(r) for g in groups for r in g["arms"] if r["label"] != "B"]
    assert len(data) == 268
    emit("native_worklist", data, build)


def summary():
    data = read("scale3_native_worklist")
    rows = []
    for uid in PANEL:
        for mode in ("full", "library"):
            for arm in SCHEDULERS:
                [r] = [x for x in data if (x["uid"], x["mode"], x["arm"], x["k"]) == (str(uid), mode, arm, "512")]
                counts = ("outside", "selected", "withheld", "issued", "visited", "cpu_deferred")
                rows.append((NAMES[str(uid)], mode, arm, *(r[k] for k in counts)))
    totals_by_k = Counter()
    for r in data:
        totals_by_k[r["k"]] += int(r["withheld"])
    assert all(totals_by_k[k] == 0 for k in totals_by_k if k != "512")
    header = ("Project", "Build", "Arm", "Outside K", "Selected", "Withheld", "Issued", "Visited", "CPU deferred")
    return f"""### What happened to each selected descriptor at K = 512?

K limits the selected prefix. The native router then keeps at most 250 producer groups. That second limit withheld {totals_by_k["512"]:,} descriptors across the eighteen K = 512 treatments. The table separates those omissions from any issued descriptors left unvisited at the CPU cutoff. One visit can reuse a previous result.

The legacy field `deadline` in the frozen tables counts all selected but unvisited descriptors. Use [the reconciliation for all 268 local treatments](scale3_native_worklist.csv) to distinguish the two causes. The [accounting amendment](SCALE3_WORKLIST.md) records the first failed attempt and the recovery rule.

""" + table(header, rows)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build once, or no arguments for replay")
    release(collect(), bool(sys.argv[1:]))
