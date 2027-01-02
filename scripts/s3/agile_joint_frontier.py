"""Verify the frontier and proof scheduling receipts for the nine development inputs.

The private side reads sealed native publications only after scoring. The public
side verifies receipts and how they join with the main coupled run records.
No path here is imported by the analyzer or used in forming a query.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

PUB = Path(__file__).resolve().parents[2] / "artifacts/v31/public"
STEM = "scale3_agile_s6d22_"
CASES = {
    6: ("pilot15x", "library"),
    15: ("pilot09b", "full"),
    17: ("pilot13y", "full"),
    23: ("pilot13y", "full"),
    28: ("pilot25x", "full"),
    39: ("pilot13y", "full"),
    40: ("pilot15x", "library"),
    41: ("pilot10a", "full"),
    46: ("pilot21x", "full"),
}
SOURCE = {
    3: "a371615a2be751f8c050965e9fa902cc1cda5615db76e4a0ce5f0de4bcbc661b",
    31: "d968a96450aa4173708ed66bceff55e81a460cba91f92a8fd7d01383f64e81d7",
}
LOCKS = {
    25: "365282491af714ff84eb55ff5ea926cba08dabd60e94a9610a6494db44d9f891",
    29: "b221ea20a32da56850fd86ba7dd8a3b74a3ff1896fdb4a94f189786639e46230",
}


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def file(k):
    return PUB / f"{STEM}{k}.csv"


def read(p, stamp=None):
    assert stamp is None or sha(p) == stamp
    return json.loads(p.read_bytes())


def csv_rows(k):
    with file(k).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def native(root, uid):
    tag, mode = CASES[uid]
    rel = Path(tag) / mode / f"{uid}.L.json"
    score = read(root / "coupled-scores" / rel)
    snapshot = read(root / "coupled-results" / rel, score["record"])
    assert snapshot["settled"] and not snapshot["exhausted"]
    assert snapshot["uid"] == uid and snapshot["mode"] == mode and snapshot["label"] == "L"
    gold = set(map(tuple, score["observed"]))
    hit = set(map(tuple, score["sets"]["exported"])) & gold
    joint = set(map(tuple, score["sets"]["joint"])) & gold
    assert joint <= hit

    def name(x):
        return x.removeprefix("src.").removesuffix(".<module>")

    incoming = {name(t) for h, t, line, grade in snapshot["raw"] if grade == "Exact"}
    known = hit - joint
    any_event = set()
    requested = set()
    allocation = set()
    for _, h, t, _, grade, event in snapshot["witness_events"]:
        key = name(h), name(t)
        if grade != "HeuristicSeed" or key not in known:
            continue
        any_event.add(key)
        proof = event["proof"]
        if proof["request"] is not None:
            requested.add(key)
            if proof["allocation"] is not None:
                allocation.add(key)
    # A name match is a generous screen. A real ingress still requires statement
    # alignment, a current activation, and independent operand and binding checks.
    return dict(
        uid=uid,
        build=tag,
        mode=mode,
        labels=len(gold),
        exported_hits=len(hit),
        joint_hits=len(joint),
        outside_joint=len(known),
        event=len(any_event),
        request=len(requested),
        incoming=sum(h in incoming for h, t in requested),
        with_allocation=len(allocation),
        record_sha=score["record"],
    )


def schedule(root, uid):
    def selected(k, arm):
        d = root / f"sketch{k:02}"
        index = read(d / "directions.json", SOURCE[k])
        p = d / f"{uid}.{arm}.json"
        doc = read(p, index["files"][p.name])
        assert doc["uid"] == uid and doc["arm"] == arm
        return doc["rows"]

    original = selected(3, "Model")
    strong = selected(31, "Model")
    expanded = selected(31, "AllSupported")
    scan = selected(31, "Scan")
    assert scan == selected(3, "Scan") and original == selected(31, "Baseline")
    assert original == strong[: len(original)] and strong == expanded[: len(strong)]
    keys = {r[4]: r for r in scan}
    assert len(keys) == len(scan)
    for arm, arr in (
        ("AllocateBaseline", original),
        ("Allocate", strong),
        ("AllocateAllSupported", expanded),
    ):
        a = selected(31, arm)
        assert len(a) == len(arr) == len({r[4] for r in a}) == len({r[4] for r in arr})
        assert all(keys[r[4]] == r for r in a + arr)
    out = dict(
        uid=uid,
        old=len(original),
        strong=len(strong),
        promoted=len(strong) - len(original),
        supported=len(expanded),
        scan=len(scan),
        direction_sha=SOURCE[31],
    )
    for i, k in LOCKS.items():
        prefix = f"routes{i}"
        owner = root / prefix
        doc = read(owner / "manifest.json", k)
        packet = read(owner / f"{uid}.json", doc["files"][str(uid)])
        assert packet["project"] == uid
        rows = packet["catalog"]
        assert all(r[3] == doc["channel"] and r[9] is None for r in rows)
        out.update(
            {
                f"offers{i}": len(rows),
                f"pairs{i}": len({(r[0], r[2]) for r in rows}),
                f"panel{i}_sha": k,
            }
        )
    return out


def collect(root):
    for label, method in (("frontier", native), ("schedules", schedule)):
        records = [method(root, i) for i in sorted(CASES)]
        with file(label).open("x", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(records[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(records)


def verify():
    by = {(d["build"], d["mode"], int(d["uid"]), d["arm"]): d for d in csv_rows("cells")}
    front = csv_rows("frontier")
    source = csv_rows("schedules")
    for data in (front, source):
        assert [int(d["uid"]) for d in data] == sorted(CASES)
    for r in front:
        u = int(r["uid"])
        key = r["build"], r["mode"]
        assert key == CASES[u]
        cell = by[(*key, u, "L")]
        assert all(cell[k] == r[k] for k in ("labels", "exported_hits", "joint_hits", "record_sha"))
        assert (
            0
            <= int(r["incoming"])
            <= int(r["request"])
            <= int(r["event"])
            <= int(r["outside_joint"])
        )
        assert 0 <= int(r["with_allocation"]) <= int(r["request"])
        assert int(r["outside_joint"]) == int(r["exported_hits"]) - int(r["joint_hits"])
    for r in source:
        assert 0 <= int(r["old"]) <= int(r["strong"]) <= int(r["supported"]) <= int(r["scan"])
        assert int(r["strong"]) - int(r["old"]) == int(r["promoted"])
        assert r["direction_sha"] == SOURCE[31]
        for i, k in LOCKS.items():
            assert 0 <= int(r[f"pairs{i}"]) <= int(r[f"offers{i}"])
            assert r[f"panel{i}_sha"] == k
    for data, keys in (
        (front, ("outside_joint", "event", "request", "incoming", "with_allocation")),
        (source, ("old", "strong", "supported", "scan", "offers25", "offers29")),
    ):
        print({k: sum(int(r[k]) for r in data) for k in keys})


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    if len(sys.argv) == 3 and sys.argv[1] == "collect":
        collect(Path(sys.argv[2]))
    elif sys.argv[1:] != ["verify"]:
        raise SystemExit("Use verify or collect RESEARCH_DIRECTORY")
    verify()
