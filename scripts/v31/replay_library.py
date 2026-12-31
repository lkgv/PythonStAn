"""Recompute the tradeoff in closed-program negatives under external clients."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.isolate_decisions import BASE
from scripts.v31.library_effect import LABELS, gather
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, fingerprint, pooled
from scripts.v31.order_report import verify_file
from scripts.v31.trial_tables import store

STEM = "library_entry"


def counts(items, label):
    assert label in LABELS
    keep = {"kept", *LABELS[LABELS.index(label) + 1 :]}
    left = [e for e in items if e["withdrawal"] in keep]
    return dict(
        negatives=len(left),
        contradictions=sum(e["seen"] for e in left),
        withdrawn=len(items) - len(left),
        withdrawn_witnessed=sum(e["seen"] for e in items) - sum(e["seen"] for e in left),
        public_kept=sum(e["access"] == "public" for e in left),
        private_kept=sum(e["access"] == "private" for e in left),
    )


def audit(item, original, checks):
    assert item["publication"] == original["published"]
    assert item["signatures"] == original["emissions"]
    assert set(item["hashes"]) == set(LABELS)
    for v in (item["seal"], item["surface_hash"], *item["hashes"].values()):
        assert len(bytes.fromhex(v)) == 32
    assert 0 <= item["add_public"] <= item["public"] <= item["named"]
    assert item["add_public"] <= item["add_all"] <= item["named"]
    assert item["public"] - item["add_public"] <= item["named"] - item["add_all"] <= item["roots"]
    assert 0 <= item["checked"] == checks["checked"] <= item["universe"]
    events = item["events"]
    assert len({v["symbol"] for v in events}) == checks["negatives"] == len(events)
    assert item["unknown"] + item["positive"] + len(events) == item["universe"]
    for e in events:
        assert type(e["seen"]) is bool and e["access"] in ("public", "private", "other")
        assert e["withdrawal"] in ("kept", "convention", "inclusive")
    seen = {e["symbol"] for e in events if e["seen"]}
    assert seen == {e["symbol"] for e in original["negatives"]}
    assert len(seen) == checks["false_silences"]
    base = {k: item[k] for k in ("universe", "checked", "unknown")}
    base.update(negatives=len(events), false_silences=sorted(seen))
    assert item["as_closed"] == fingerprint(base)
    for i, name in enumerate(LABELS[1:]):
        same = item["hashes"][name] == item["hashes"][LABELS[i]]
        assert same == (not any(v["withdrawal"] == name for v in events))


def project(uid, source, items):
    allocation = source["plan"]["design"]
    assert set(allocation) == set(BASE) and set(items) == set(allocation.values())
    references = {}
    for key, x in source["effects"].items():
        for pos, arm in enumerate(key.split(".")):
            check = x["checks"][pos]
            assert references.setdefault(arm, check) == check
    fixed = ("roots", "public", "named", "add_public", "add_all", "surface_hash")
    assert len({tuple(x[k] for k in fixed) for x in items.values()}) == 1
    for arm in BASE:
        r = items[allocation[arm]]
        audit(r, source["reports"][arm], references[arm])
        fields = {k: r[k] for k in ("roots", "public", "named", "universe", "checked", "positive")}
        for label, extra in zip(LABELS, (0, r["add_public"], r["add_all"]), strict=True):
            x = counts(r["events"], label)
            yield dict(
                project=NAMES[uid],
                arm=arm,
                policy=label,
                **fields,
                additional_roots=extra,
                unknown=r["unknown"] + x["withdrawn"],
                **x,
            )


def run(base=None):
    record = base is not None
    source = json.loads((PUB / "isolated_tree.json").read_text())
    data = gather(base, source) if record else json.loads((PUB / (STEM + ".json")).read_text())
    assert set(data) == set(source) == set(map(str, DEV))
    rows = [r for uid in DEV for r in project(uid, source[str(uid)], data[str(uid)])]
    if record:
        store(STEM, data)
    result = pooled(rows, ("arm", "policy"), lambda r: {})
    verify_file(PUB / (STEM + ".csv"), result, record)
    print("Library roots", sum(map(len, data.values())), "separate solves")
    for r in result:
        if r["project"] == "Dev-6" and r["arm"] in ("H", "S2", "O2", "full"):
            print(
                r["arm"], r["policy"], r["negatives"], "negative,", r["contradictions"], "witnessed"
            )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Enable assertions and supply an optional trial directory")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
