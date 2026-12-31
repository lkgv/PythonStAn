"""Reconcile matched, complete and fixed offers on physically stripped trees."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.indirect import VIEWS
from scripts.v31.isolate_measure import CONTRASTS, gather
from scripts.v31.isolate_reasons import channels
from scripts.v31.isolate_receipts import audit_reports, opportunity
from scripts.v31.native import DEV, NAMES, is_test
from scripts.v31.native_report import PUB, pooled, ratio
from scripts.v31.order_report import verify_file
from scripts.v31.trial_tables import safe_counts, store, tables, transitions

STEM = "isolated_tree"


def negative_report(cases):
    assert len(cases) == len({r["symbol"] for r in cases})
    for r in cases:
        assert r["test_module"] == is_test(r["symbol"])
        counts = [
            r["incoming_retained"],
            r["incoming_test"],
            r["outgoing_production"],
            r["outgoing_test"],
        ]
        assert all(type(x) is int and x >= 0 for x in counts) and any(counts)
    return dict(
        retained_in=sum(bool(x["incoming_retained"]) for x in cases),
        test_in_only=sum(not x["incoming_retained"] and bool(x["incoming_test"]) for x in cases),
        caller_only=sum(not x["incoming_retained"] and not x["incoming_test"] for x in cases),
        production_out=sum(bool(x["outgoing_production"]) for x in cases),
    )


def arm_summary(item, index):
    name = ("before", "after")[index]
    return dict(
        views={v: item["changes"][v][name] for v in VIEWS},
        safety=item["checks"][index],
        timing=item["timing"][index],
        source=item["source"][name],
        fallback=item["fallback"][name],
        applied=item["applied"][index],
        accepted=item["accepted"][index],
    )


def reconcile(records, effects):
    assert set(effects) == {a + "." + b for a, b in CONTRASTS}
    common = {}
    for left, right in CONTRASTS:
        item = effects[left + "." + right]
        assert item["proof"] == records[right]["published"]
        for i, name in enumerate((left, right)):
            assert item["emissions"][i] == records[name]["emissions"]
            one = arm_summary(item, i)
            assert one["safety"]["false_silences"] == len(records[name]["negatives"])
            assert common.setdefault(name, one) == one
    assert set(common) == records.keys()


def check(uid, project, original):
    x = opportunity(uid, project["inputs"], project["plan"])
    records = project["reports"]
    audit_reports(project["plan"], records, original)
    effects = project["effects"]
    reconcile(records, effects)
    checks = []
    rows = []
    for a, b in CONTRASTS:
        name = a + "." + b
        item = effects[name]
        rows.extend(transitions(NAMES[uid], name, item["changes"]))
        counts = safe_counts(NAMES[uid], name, item, "global")
        checks.append(dict(**counts, **negative_report(records[b]["negatives"])))
    return rows, checks, x


def fractions(r):
    assert r["available"] + r["changed_request"] + r["new_only"] == r["new"]
    return dict(coverage_pct=ratio(r["available"], r["new"], 100))


def run(base=None):
    record = base is not None
    data = gather(base) if record else json.loads((PUB / (STEM + ".json")).read_text())
    assert set(data) == set(map(str, DEV))
    original = json.loads((PUB / "anchor_global.json").read_text())
    shifts = []
    safety = []
    inventory = []
    for uid in DEV:
        rows, checks, info = check(uid, data[str(uid)], original[str(uid)])
        shifts.extend(rows)
        safety.extend(checks)
        inventory.append(info)
    if record:
        store(STEM, data)
    tables(STEM, shifts, safety, record)
    channels(data, record)
    use = pooled(inventory, (), fractions)
    assert use[-1]["old"] == 366
    verify_file(PUB / (STEM + "_inventory.csv"), use, record)
    print(
        "Matched",
        use[-1]["available"],
        "of",
        use[-1]["new"],
        "with",
        use[-1]["solves"],
        "distinct solves",
    )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Enable assertions and provide an optional trial directory")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
