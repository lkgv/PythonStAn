"""Check all 64 one-switch contrasts, type records and weight identities on Furl."""

from __future__ import annotations

import json
import sys
from collections import Counter
from math import factorial
from pathlib import Path

from scripts.v31.furl_bridge import ARMS
from scripts.v31.furl_effect import publications
from scripts.v31.furl_projection import FACTORS, select
from scripts.v31.indirect import VIEWS
from scripts.v31.native import write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.replay_projection import OUTCOMES, average

TYPE_FILE = PUB / "furl_record_changes.json"


def switches(block):
    """Identify one directed edge of the four-factor cube exactly once."""
    codes = {x["code"] for x in block}
    assert len(codes) == len(block) == 16
    for code in sorted(codes):
        for i, factor in enumerate(FACTORS):
            if code[i] == "1":
                continue
            after = code[:i] + "1" + code[i + 1 :]
            assert after in codes and code[i] == "0"
            k = code.count("1")
            yield factor, code, after, factorial(k) * factorial(3 - k)


def change(first, last):
    rows = [Counter(map(fingerprint, items)) for items in (first, last)]
    keys = {fingerprint(r): r for r in first + last}
    a, b = rows

    def values(d):
        return [keys[k] for k in sorted(d.elements())]

    return dict(removed=values(a - b), added=values(b - a))


def gather(data, directory):
    out = {}
    for arm in ARMS:
        base = publications(directory / "reversal", "global", arm)
        block = [r for r in data if r["arm"] == arm]
        snapshots = {}
        for item in block:
            c = item["code"]
            raw = select(directory, arm, c[:3], c[-1] == "1", base)
            assert fingerprint(raw["types"]) == item["receipts"]["types"]
            snapshots[c] = raw["types"]
        for _, x, y, _ in switches(block):
            if snapshots[x] != snapshots[y]:
                out[arm + "." + x + "." + y] = change(snapshots[x], snapshots[y])
    return out


def validate_types(contrast, first, last):
    changed = first["receipts"]["types"] != last["receipts"]["types"]
    assert changed == (contrast is not None)
    if not contrast:
        return dict(lost=0, gained=0, closed_lost=0, closed_gained=0)
    old, new = contrast["removed"], contrast["added"]
    assert old or new
    assert set(map(fingerprint, old)).isdisjoint(map(fingerprint, new))
    assert all(len(r) == 5 and type(r[4]) is bool for r in old + new)
    return dict(
        lost=len(old),
        gained=len(new),
        closed_lost=sum(bool(r[3]) and not r[4] for r in old),
        closed_gained=sum(bool(r[3]) and not r[4] for r in new),
    )


def table(data, records):
    used = set()
    for arm in ARMS:
        block = [r for r in data if r["arm"] == arm]
        by_code = {r["code"]: r for r in block}
        for factor, x, y, orders in switches(block):
            key = arm + "." + x + "." + y
            used.add(key)
            a, b = by_code[x], by_code[y]
            counts = validate_types(records.get(key), a, b)
            for view in VIEWS:
                old, new = (d["outcomes"][view] for d in (a, b))
                delta = {k: new[k] - old[k] for k in OUTCOMES}
                yield dict(
                    background=arm,
                    setting=factor,
                    view=view,
                    before="FPQT-" + x,
                    after="FPQT-" + y,
                    orders=orders,
                    **delta,
                    **{"all_types_" + k: v for k, v in counts.items()},
                )
    assert set(records) <= used


def group(row):
    return row["background"], row["setting"], row["view"]


def confirm(rows, averages):
    assert len(rows) == 2 * 4 * 8 * 2
    for r in averages:
        subset = [x for x in rows if group(x) == group(r)]
        assert len(subset) == 8 and sum(x["orders"] for x in subset) == r["orders"] == 24
        values = [x[r["metric"]] for x in subset]
        assert (min(values), max(values)) == (r["minimum"], r["maximum"])
        weights = [x["orders"] for x in subset]
        assert sum(a * b for a, b in zip(values, weights, strict=True)) == r["total"]
        assert sum(w for a, w in zip(values, weights, strict=True) if a == 0) == r["zeros"]


def run(directory=None):
    data = json.loads((PUB / "furl_projection.json").read_text())
    if directory:
        changes = gather(data, directory)
        if TYPE_FILE.exists() and json.loads(TYPE_FILE.read_text()) != changes:
            raise ValueError("Changed type records")
        write(TYPE_FILE, changes)
    records = json.loads(TYPE_FILE.read_text())
    rows = list(table(data, records))
    confirm(rows, average(data))
    verify_file(PUB / "furl_switches.csv", rows, directory is not None)
    print("Furl 64 switches on two views with", len(records), "type changes")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use optional complete trial directory")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
