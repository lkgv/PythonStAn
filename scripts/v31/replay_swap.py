"""Audit one-query replacements, leave-one-out controls and a repeated transfer."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31 import swap_types
from scripts.v31.indirect import VIEWS
from scripts.v31.intervention import validate
from scripts.v31.matched import LIMIT
from scripts.v31.native import write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.queue_cost import counts
from scripts.v31.queue_swap import CONTROL, INCOMING
from scripts.v31.replay_queue import check_direct, check_selection, subset
from scripts.v31.swap_effect import ARMS, COMPARISONS, EXTRA, TREATMENTS, generate


def target(receipt, stmt):
    codes = [r["key"] for r in receipt["pool"] if r["stmt"] == stmt]
    (key,) = [k for k in codes if k in receipt["selected"]]
    return key


def alternatives(ref):
    a, b = (ref[k] for k in ARMS)
    focus = target(a, INCOMING)
    other = target(b, CONTROL)
    assert focus not in b["selected"] and other not in a["selected"]
    assert [k for k in b["selected"] if k not in a["selected"]][-1] == other
    return focus, other


def expected_labels(name, ref):
    arm, mode = name.split("_")
    if mode == "repeat":
        assert arm == "AO2"
        return ref["H"]["selected"]
    assert mode in ("drop", "swap")
    focus, other = alternatives(ref)
    lost, gained = (focus, other) if arm == "H" else (other, focus)
    items = ref[arm]["selected"]
    pos = items.index(lost)
    return items[:pos] + ([gained] if mode == "swap" else []) + items[pos + 1 :]


def verify_selection(prior, records, audits):
    ref = prior["counterfactual"]
    assert set(records) == set(audits) == set(EXTRA)
    for name in EXTRA:
        rec = records[name]
        control = ref[name.split("_")[0]]
        assert rec["before"] == control["before"]
        assert rec["natural"] == control["natural"]
        assert rec["snapshots"]["accepted"] == control["snapshots"]["accepted"]
        chosen = expected_labels(name, ref)
        check_selection(name, rec, prior["menus"], chosen, LIMIT - int(name.endswith("_drop")))
        r = audits[name]
        assert 0 < r["checked"] <= r["universe"] and not r["false_silences"]
        yield dict(
            **counts(name, rec),
            checked=r["checked"],
            negatives=r["negatives"],
            false_silences=len(r["false_silences"]),
        )


def focus_row(name, record, stmt, key):
    visits = [(i, r) for i, r in enumerate(record["work"], 1) if r["query"] == key]
    admitted = key in record["selected"]
    assert len(visits) <= int(admitted)
    index, row = visits[0] if visits else (0, {})
    return dict(
        arm=name,
        statement=stmt,
        position=1 + record["selected"].index(key) if admitted else 0,
        visit=index,
        accepted=int(row.get("accepted", False)),
        watchdog=int(row.get("watchdog", False)),
        truncated=int(row.get("truncated", False)),
        upstream=int(row.get("upstream", False)),
        changes=sum(row.get("modes", {}).values()),
        adds=row.get("adds", 0),
        removes=row.get("removes", 0),
    )


def queries(prior, records):
    ref = prior["counterfactual"]
    both = ref | records
    tokens = alternatives(ref)
    for name in TREATMENTS + EXTRA:
        for stmt, key in zip((INCOMING, CONTROL), tokens, strict=True):
            yield focus_row(name, both[name], stmt, key)


def presence(rows, k):
    return {row["id"] for row in rows if k in row["published"]}


def validate_pairs(prior, rows):
    names = set(TREATMENTS + EXTRA)
    assert len(rows) == len({r["id"] for r in rows})
    for row in rows:
        assert 0 < len(row["published"]) < len(names)
        for field in ("exact", "published", "raw"):
            assert set(row[field]) <= names and sorted(set(row[field])) == row[field]
        assert set(row["exact"]) <= set(row["published"])
    before, after = (presence(rows, a) for a in ARMS)
    assert before ^ after == {x["id"] for x in prior["cases"]}
    for entry in prior["cases"]:
        for arm, info in entry["stages"].items():
            assert info["present"] == (entry["id"] in presence(rows, arm))


def summary(view, rows, left, right, result):
    reach = {k: presence(rows, k) for k in set((*ARMS, left, right))}
    before, after = reach[left], reach[right]
    gains, losses = after - before, before - after
    h, a = reach["H"], reach["AO2"]
    old = h - a
    model = a - h
    check_direct(result["direct"], len(gains), len(losses))
    u, v = result["before"], result["after"]
    return dict(
        view=view,
        reference=left,
        changed=right,
        hits_before=u["hits"],
        hits_after=v["hits"],
        exports_before=u["exports"],
        exports_after=v["exports"],
        gained=len(gains),
        lost=len(losses),
        h_only_gain=len(gains & old),
        h_only_loss=len(losses & old),
        ao_only_gain=len(gains & model),
        ao_only_loss=len(losses & model),
        other_gain=len(gains - (old | model)),
        other_loss=len(losses - (old | model)),
        exact_hits=v["exact_hits"] - u["exact_hits"],
        closed=v["closed_typed"] - u["closed_typed"],
        five=v["supported"] - u["supported"],
        five_exact=v["exact_supported"] - u["exact_supported"],
        unsupported=v["unsupported"] - u["unsupported"],
    )


def effects(data, receipts):
    results = {}
    assert set(data["contrasts"]) == {x + "." + y for x, y in COMPARISONS}
    for left, right in COMPARISONS:
        row = data["contrasts"][left + "." + right]
        validate(row["effects"])
        for k in ("edges", "raw", "types", "accepted"):
            hashes = [receipts[name]["snapshots"][k] for name in (left, right)]
            assert (k in row["fields"]) == (hashes[0] != hashes[1])
        for view in VIEWS:
            outcome = row["effects"][view]
            for name, step in ((left, "before"), (right, "after")):
                assert results.setdefault((name, view), outcome[step]) == outcome[step]
            rows = subset(data["membership"], view)
            yield {**summary(view, rows, left, right, outcome), **swap_types.compare(view, row)}


def replay(data, prior):
    assert fingerprint(prior) == data["original"]
    validate_pairs(prior, data["membership"])
    items = data["records"]
    work = list(verify_selection(prior, items, data["audits"]))
    visits = list(queries(prior, items))
    deltas = list(effects(data, prior["counterfactual"] | items))
    return {"effort": work, "visits": visits, "effects": deltas}


def run(directory=None):
    dest = PUB / "arrow_swap.json"
    prior = json.loads((PUB / "arrow_schedule.json").read_text())
    data = generate(directory) if directory else json.loads(dest.read_text())
    files = replay(data, prior)
    if directory:
        if dest.exists() and json.loads(dest.read_text()) != data:
            raise ValueError("Arrow replacement drift")
        write(dest, data)
    for label, rows in files.items():
        verify_file(PUB / f"arrow_swap_{label}.csv", rows, directory is not None)
    for x in files["effects"]:
        print(
            "Arrow", x["view"], x["reference"], x["changed"], "gain", x["gained"], "loss", x["lost"]
        )
    print("Repeated H menu, changed fields", data["contrasts"]["AO2_hmenu.AO2_repeat"]["fields"])


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use optional completed instrument folder")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
