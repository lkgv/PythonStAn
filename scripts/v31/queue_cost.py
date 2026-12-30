"""Check the complete raw-edge journal and publish trace-free work receipts."""

from __future__ import annotations

import json
from collections import Counter

from scripts.v31.matched import LIMIT, check, digests
from scripts.v31.matched_eval import compare
from scripts.v31.native import pairs
from scripts.v31.native_report import fingerprint
from scripts.v31.queue_stage import BUDGETS
from scripts.v31.queue_trace import keys


def read(root, name):
    return json.loads((root / f"{name}.json").read_text())


def inventory(glob):
    menus = {}
    for n in BUDGETS:
        hashes = keys(glob["menu"][str(n)])
        assert len(hashes) == len(set(hashes)) == n
        menus[str(n)] = hashes
    return menus


def entry(q):
    return dict(key=fingerprint(q), source=fingerprint(q[:5]), kind=q[3], stmt=q[1])


def workrow(row):
    cut = row["slice"]
    modes = Counter(k for k, _ in row["changes"])
    return dict(
        query=fingerprint(row["query"]),
        accepted=row["accepted"],
        watchdog=row["watchdog"],
        truncated=cut["truncated"],
        upstream=cut["upstream"],
        statements=cut["statements"],
        modes=modes,
        adds=len(row["added"]),
        additions=sorted(fingerprint(v) for v in row["added"]),
        removals=sorted(fingerprint(v) for v in row["removed"]),
        tags=dict(Counter(v[3] for v in row["added"])),
        targets=sorted([kind, slot[0]] for kind, slot in row["changes"]),
        removes=len(row["removed"]),
        plus=sorted(map(fingerprint, pairs(row["added"]))),
        minus=sorted(map(fingerprint, pairs(row["removed"]))),
    )


def project(rows, events, last):
    """Reject a missing change, stale raw removal or duplicate raw addition."""
    graph = set(map(tuple, rows))
    assert len(graph) == len(rows)
    for row in events:
        plus = set(map(tuple, row["added"]))
        minus = set(map(tuple, row["removed"]))
        assert len(plus) == len(row["added"]) and len(minus) == len(row["removed"])
        assert minus <= graph and not (plus & graph)
        graph = (graph - minus) | plus
    assert graph == set(map(tuple, last))


def record(folder, menu, output, reference, global_only, expected=LIMIT):
    check(output)
    assert output["accepted"] == reference["accepted"] == global_only["accepted"]
    assert output["design"] == reference["design"] == global_only["design"]
    journal = read(folder, "journal")
    events = journal["visits"]
    assert [q[:5] for q in menu["natural"]] == global_only["menu"][str(LIMIT)]
    pool = len(menu["pool"])
    assert [q[:5] for q in menu["pool"]] == global_only["menu"][str(pool)]
    assert expected in (LIMIT, LIMIT - 1) and len(menu["selected"]) == expected
    assert len(events) <= output["local_budget"]["visited"] == expected
    assert not output["local_budget"]["deferred"]
    project(journal["before"], events, output["raw"])
    return dict(
        natural=keys(menu["natural"]),
        pool=list(map(entry, menu["pool"])),
        selected=keys(menu["selected"]),
        work=list(map(workrow, events)),
        cpu_s=output["cpu_s"],
        local=output["local_budget"],
        snapshots=digests(output),
        before=fingerprint(journal["before"]),
        source_global=fingerprint(global_only["raw"]),
        compared=compare(reference, output),
    )


def counts(name, record):
    events = record["work"]
    totals = Counter()
    for row in events:
        totals.update(row["modes"])
    return dict(
        arm=name,
        pool=len(record["pool"]),
        scheduled=record["local"]["scheduled"],
        visited=record["local"]["visited"],
        deferred=record["local"]["deferred"],
        direct_calls=len(events),
        other_visits=record["local"]["visited"] - len(events),
        accepted=sum(r["accepted"] for r in events),
        amendments=sum(totals.values()),
        upstream=sum(r["upstream"] for r in events),
        truncated=sum(r["truncated"] for r in events),
        watchdog=sum(r["watchdog"] for r in events),
        change_calls=sum(bool(r["adds"] + r["removes"]) for r in events),
        added_rows=sum(r["adds"] for r in events),
        removed_rows=sum(r["removes"] for r in events),
        local_ms=record["local"]["cpu_used_ms"],
        cpu_s=record["cpu_s"],
    )
