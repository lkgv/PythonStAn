"""Audit the historical Full checkpoint without opening the nine source trees.

Use the public receipt table, spending ledgers and protocol hashes only. The
paired differences were computed from the private native records before
export. This public audit tests consistency, not membership of those sets.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

PUBLIC = Path(__file__).resolve().parents[2] / "artifacts/v31/public"
IDS = frozenset({6, 15, 17, 23, 28, 39, 40, 41, 46})
FIELDS = ("exported_hits", "exported", "exact_hits", "joint_hits")


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def integer(row, columns):
    return tuple(int(row[k]) for k in columns)


def panel(path):
    grouped = defaultdict(dict)
    for r in rows(path):
        uid, tag = int(r["uid"]), r["arm"]
        assert uid in IDS and uid not in grouped[tag]
        assert len(bytes.fromhex(r["receipt"])) == 32
        hits, exported, exact, joint = integer(r, FIELDS)
        assert 0 <= joint <= exact <= hits <= min(exported, int(r["labels"]))
        assert int(r["scheduled"]) == int(r["visited"]) == 200
        assert int(r["deadline"]) == 0
        grouped[tag][uid] = r
    assert set(grouped) == {"s6c", "s6p", "s6xg", "s6xm"}
    guided = grouped["s6xg"]
    totals = {}
    for name, cells in grouped.items():
        assert set(cells) == (IDS - {40} if name == "s6xm" else IDS)
        results = Counter()
        for u, v in cells.items():
            current = guided[u]
            for field in (
                "input_digest",
                "label_digest",
                "coordinate_digest",
                "labels",
                "all_labels",
            ):
                assert current[field] == v[field]
            if name != "s6xg":
                for suffix, field in zip(
                    ("exports", "exact", "joint"),
                    ("exported_hits", "exact_hits", "joint_hits"),
                    strict=True,
                ):
                    gain, lost = integer(v, ["guided_gains_" + suffix, "guided_losses_" + suffix])
                    assert gain >= 0 and lost >= 0
                    assert gain - lost == int(current[field]) - int(v[field])
                    assert lost <= int(v[field]) and gain <= int(current[field])
            results.update({k: int(x) for k, x in v.items() if x.isdecimal()})
        totals[name] = results
    return totals


def invoices():
    ids = set()
    keys = set()
    totals = Counter()
    for tag, count in (("sketch01", 274), ("sketch02", 89)):
        base = PUBLIC / ("scale3_agile_" + tag)
        doc = json.loads(base.with_suffix(".json").read_bytes())
        assert checksum(PUBLIC / doc["protocol_file"]) == doc["protocol"]
        assert doc["limit"] == 32768 and doc["budget"] == 50000000000
        requests = {r["request"]: r for r in doc["requests"]}
        data = rows(PUBLIC / (base.name + "_cost.csv"))
        assert len(requests) == len(data) == count
        for r in data:
            idx, uid, cached, inp, out, charged, estimate, held = integer(
                r, ("attempt", "uid", "hit", "input", "output", "peak", "estimate", "held")
            )
            assert idx not in ids and r["request"] not in keys
            ids.add(idx)
            keys.add(r["request"])
            request = requests[r["request"]]
            assert uid in IDS and request["uid"] == uid and held == request["hold"]
            assert 0 <= cached <= inp and 0 <= int(r["reasoning"]) <= out <= doc["limit"]
            assert charged == 6 * cached + 300 * (inp - cached) + 1200 * out
            assert 0 <= estimate <= charged <= held
            assert r["status"] == "ok" and r["finish"] == "stop" and r["model"] == doc["model"]
            totals.update(
                attempts=1,
                inputs=inp,
                outputs=out,
                peak=charged,
                estimate=estimate,
                valid=int(r["valid"]),
            )
    assert ids == set(range(5244, 5607))
    return totals


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions to audit the receipts")
    path = PUBLIC / "scale3_agile_development_status.csv"
    assert checksum(path) == "4bf37dce82ccd8b2ad911604b30c8fea6bdecdf9ad670484fdbf572996030890"
    a = panel(path)
    g = a["s6xg"]
    assert integer(g, FIELDS) == (5725, 15006, 3486, 3333)
    assert integer(g, ("labels", "closed", "raw_flags", "negatives", "false_silences")) == (
        6716,
        3084,
        0,
        0,
        0,
    )
    assert integer(g, ("all_closed", "all_raw_flags", "all_closed_violations", "all_dead")) == (
        10926,
        3,
        0,
        0,
    )
    assert integer(
        a["s6xm"],
        (
            "guided_gains_exports",
            "guided_losses_exports",
            "guided_gains_joint",
            "guided_losses_joint",
        ),
    ) == (48, 14, 0, 0)
    bill = invoices()
    assert integer(bill, ("attempts", "peak", "estimate", "valid")) == (
        363,
        1566882372,
        783441186,
        342,
    )
    print("35 cells, 363 payments, aggregate checks passed")


if __name__ == "__main__":
    main()
