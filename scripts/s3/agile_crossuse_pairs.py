"""Derive private paired membership statistics using the frozen production view.

For S6D20's signed subset use collect with the same set of completed
cells as listed in scale3_agile_crossuse_native.csv. Retain the historical
pilot's signed L receipts for both arms. Its comparison shares masks.
"""

from __future__ import annotations

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

PUBLIC = Path(__file__).resolve().parents[2] / "artifacts/v31/public"
NATIVE = PUBLIC / "scale3_agile_crossuse_native.csv"
PAIRED = PUBLIC / "scale3_agile_crossuse_pairs.csv"
PROJECTS = (6, 15, 17, 23, 28, 39, 40, 41, 46)
OLD = ("s6xg", "s6xm")


def read(path):
    return json.loads(path.read_bytes())


def parsed(path):
    with path.open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream))


def headers():
    records = {}
    for row in parsed(NATIVE):
        if row["experiment"].startswith("cross") and row["mode"] == "full":
            records[int(row["uid"]), row["arm"]] = row
    return records


def arm(root, history, tag, u, key):
    from scripts.v31.s3_graph import panels

    if tag in OLD:
        assert key == "L"
        path = history / tag / "full" / str(u) / "L_200.json"
        ground = read(history / (tag + "_proof") / "full" / str(u) / "L_200.json")["views"][
            "Production"
        ]["values"]
    else:
        path = root / "probes" / tag / "full" / f"{u}.{key}.json"
        ground = headers()[u, key]
    source = path.read_bytes()
    code = sha256(source).hexdigest()
    if tag not in OLD:
        assert code == ground["receipt_sha"]
    a = json.loads(source)
    assert a["settled"] and not a["exhausted"]
    return panels(a, u, "Production"), code, ground


def compare(u, left, right, gold):
    def active(z):
        views, code, expected = z
        graph = views["exported"]
        assert len(graph) == int(expected["exported"]) and len(gold) == int(expected["labels"])
        hits = graph & gold
        assert len(hits) == int(expected["exported_hits"])
        for k in ("exact", "joint"):
            assert len(views[k] & gold) == int(expected[k + "_hits"])
        return graph, hits, code

    a, x, sa = active(left)
    b, y, sb = active(right)
    return dict(
        uid=u,
        labels=len(gold),
        model_exports=len(a),
        allocate_exports=len(b),
        model_hits=len(x),
        allocate_hits=len(y),
        added=len(a - b),
        removed=len(b - a),
        gain=len(x - y),
        lost=len(y - x),
        both=len(x & y),
        exact_changed=len(left[0]["exact"] ^ right[0]["exact"]),
        joint_changed=len(left[0]["joint"] ^ right[0]["joint"]),
        joint_hits_model=len(left[0]["joint"] & gold),
        joint_hits_allocate=len(right[0]["joint"] & gold),
        exact_hits_model=len(left[0]["exact"] & gold),
        exact_hits_allocate=len(right[0]["exact"] & gold),
        model_sha=sa,
        allocate_sha=sb,
    )


def collect(root, history):
    assert root.is_dir() and history.is_dir()
    signed = headers()
    for u in PROJECTS:
        gold = set(map(tuple, read(root / f"diagnostic/post_{u}_s6xg.json")["ids"]))
        group = compare(u, *(arm(root, history, k, u, "L") for k in OLD), gold)
        yield {"stage": "historical_shared", **group}
        if (u, "Model") not in signed or (u, "Allocate") not in signed:
            continue
        tag = signed[u, "Model"]["experiment"]
        yield {
            "stage": tag,
            **compare(
                u, arm(root, history, tag, u, "Model"), arm(root, history, tag, u, "Allocate"), gold
            ),
        }


def check():
    data = parsed(PAIRED)
    signed = headers()
    seen = set()
    for r in data:
        uid = int(r["uid"])
        tag = r["stage"]
        assert uid in PROJECTS and (tag, uid) not in seen
        seen.add((tag, uid))
        for k in ("model", "allocate"):
            assert int(r[k + "_hits"]) == int(r["both"]) + int(
                r["gain" if k == "model" else "lost"]
            )
            if tag != "historical_shared":
                record = signed[uid, k.capitalize()]
                assert record["experiment"] == tag and record["receipt_sha"] == r[k + "_sha"]
                assert r[k + "_hits"] == record["exported_hits"]
                assert r[k + "_exports"] == record["exported"]
        assert int(r["added"]) - int(r["removed"]) == int(r["model_exports"]) - int(
            r["allocate_exports"]
        )
        assert int(r["exact_changed"]) >= abs(
            int(r["exact_hits_model"]) - int(r["exact_hits_allocate"])
        )
        assert int(r["joint_changed"]) >= abs(
            int(r["joint_hits_model"]) - int(r["joint_hits_allocate"])
        )
    assert {u for tag, u in seen if tag == "historical_shared"} == set(PROJECTS)
    print("checked", len(data), "matched development rows")


def main(args):
    assert __debug__
    if len(args) == 3 and args[0] == "collect":
        data = list(collect(Path(args[1]), Path(args[2])))
        with PAIRED.open("w", encoding="utf8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(data[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)
    else:
        assert args == ["verify"]
    check()


if __name__ == "__main__":
    main(sys.argv[1:])
