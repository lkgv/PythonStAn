"""Identify the exact admitted atom and its ordinary provenance in changed programs."""
from __future__ import annotations

from collections import Counter
import json
import sys

from scripts.v31.fp_body_panel import ROOT, RESULT, table
from scripts.v31.fp_domain import digest
from scripts.v31.fp_pairs import read
from scripts.v31.native import write

RECORD = RESULT.with_name("decorated_admissions.json")


def facts(row):
    return dict(admissions=row["admissions"], targets=row.get("selection", []),
                attempted=row["domain"]["attempts"], published=row["edges"], raw=row["raw"],
                merged=row["domain"]["merged"])


def rows(left, right):
    for original, trial in zip(left, right, strict=True):
        uid = original["uid"]
        assert uid == trial["uid"]
        for group, folder in (("arms", "original"), ("display", "display")):
            keys = tuple(original[group])
            assert set(keys) == set(trial[group])
            if not keys:
                continue
            a, b = (read(ROOT / v / folder, uid, keys) for v in ("unified", "rebound"))
            for arm in keys:
                x, y = a[arm], b[arm]
                if arm not in ("B", "U"):
                    assert x["selection"] == y["selection"]
                assert x["attempts"] == x["admissions"]
                assert y["attempts"] == y["admissions"]
                yield dict(uid=uid, group=group, arm=arm, old=facts(x), new=facts(y))


def gather(left, right):
    data = list(rows(left, right))
    changed = [r for r in data if r["old"] != r["new"]]
    return dict(total=len(data), unchanged=len(data) - len(changed), receipts=changed,
                fingerprint=digest(data))


def _new_edges(old, new, k):
    prior, after = (set(map(tuple, obs[k])) for obs in (old, new))
    assert prior <= after
    return after - prior


def validate(row, reference):
    old, new = row["old"], row["new"]
    assert old["merged"] == new["merged"] == (row["arm"] in ("CL", "C0"))
    assert old["targets"] == new["targets"] and old["attempted"] == new["attempted"] == 1
    x, = old["admissions"]
    y, = new["admissions"]
    assert x[:3] == y[:3] and x[0] == "CallTargetAnchor"
    a, = x[3]
    b, = y[3]
    assert a[1:] == b[1:] and a[0] == "Instance" and b[0] == "Function"
    tag = "Exact" if new["merged"] else "HeuristicSeed"
    call, = _new_edges(old, new, "raw")
    assert call[1] == b[1] and call[-1] == tag
    assert call[:2] in reference
    released = _new_edges(old, new, "published")
    assert call in released and len(released) == 2
    extra, = released - {call}
    assert extra in set(map(tuple, old["raw"]))
    assert extra[0] == call[1] and extra[1].startswith("builtins.") and extra[-1] == "Exact"
    assert extra[:2] not in reference
    return tag


def verify(saved, panel):
    refs = {r["uid"]: {tuple(e) for e in r["truth"]} for r in panel}
    changed = saved["receipts"]
    assert saved["total"] == 1496 == saved["unchanged"] + len(changed)
    assert len({r["uid"] for r in changed}) == 1
    assert len(changed) == len({(r["group"], r["arm"]) for r in changed})
    counts = Counter(validate(r, refs[r["uid"]]) for r in changed)
    print("Changed admissions", len(changed), dict(counts), digest(saved))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build only to record matched inputs")
    active = table("rebound")
    if sys.argv[1:]:
        write(RECORD, gather(table("unified"), active))
    verify(json.loads(RECORD.read_text()), active)
