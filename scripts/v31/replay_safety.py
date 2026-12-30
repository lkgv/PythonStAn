"""Check the publication interventions, replay metadata, and matched method comparisons."""

import csv
import json
import re

from scripts.v31.check_public import ART, ROOT, load
from scripts.v31.native import DEV, NAMES


def verify_probes():
    probes = json.loads((ART / "seed_interventions.json").read_text())
    assert len(probes) == 8
    for uid in (17, 28):
        group = {x["arm"]: x for x in probes if x["project"] == NAMES[uid]}
        assert (
            group["all"]["applied"] == group["omit"]["applied"] + group["focus"]["applied"] == 200
        )
        assert group["none"]["applied"] == 0
        for name, r in group.items():
            active = name in ("focus", "all")
            v = r["values"]
            assert not v["ports"] and not v["exact"] and not v["callers_closed"]
            assert r["anchors"] == group["all"]["anchors"]
            assert v["unproved"] == active and v["reported_open"] != active
            assert len(r["failures"]) == int(active)


def safety(part):
    counts = load(f"types_{part}.csv")
    checks = load(f"inclusion_{part}.csv")
    assert len(counts) == 2 * len(checks)
    for r in counts:
        delta = int(r["old_closed"]) - int(r["guarded_closed"])
        assert delta == sum(int(r[k]) for k in ("heuristic_only", "open_callers_only", "both"))
    for r in checks:
        assert int(r["closed_after"]) <= int(r["closed_before"]) <= int(r["checked"])
        assert int(r["missed_after"]) == int(r["exit_flags"]) == 0
    print(part, len(checks), "same-state comparisons with no remaining measured violations")


def choices():
    published = json.loads((ART / "method_choices.json").read_text())
    scheduled = json.loads((ART / "selector_receipts.json").read_text())
    by_key = {(r["uid"], r["key"]): r for r in scheduled if r["scheduled"]}
    assert len(by_key) == 366
    for uid in DEV:
        for row in published[str(uid)]["offers"]:
            expected = by_key.pop((uid, row["key"]))
            assert set(row) == {"key", "model", "static", "protected"}
            assert all(expected[k] == v for k, v in row.items())
    assert not by_key


def test_deltas(table):
    lookup = {(r["project"], r["arm"], r["receiver"], r["view"]): r for r in table}
    assert len(lookup) == len(table)
    for (name, arm, rule, view), r in lookup.items():
        plain = lookup[name, arm, "plain", view]
        static = lookup[name, "S2", rule, view]
        for pre, base in [("vs_plain_", plain), ("vs_static_", static)]:
            assert int(r["hits"]) - int(base["hits"]) == int(r[pre + "new_hits"]) - int(
                r[pre + "lost_hits"]
            )
            assert int(r["exports"]) - int(base["exports"]) == int(r[pre + "added"]) - int(
                r[pre + "removed"]
            )


def receiver(part):
    test_deltas(load(f"method_{part}.csv"))
    checks = load(f"method_{part}_checks.csv")
    archive = json.loads((ART / "method_replay.json").read_text())
    ids = {v: k for k, v in NAMES.items()}
    for r in checks:
        key = f"{ids[r['project']]}.{r['arm']}"
        rule = r["receiver"]
        assert sum(int(r[k]) for k in ("seen", "coarse", "plain", "refused")) == int(r["requests"])
        assert all(
            int(r[k]) == 0 for k in ("exit_flags", "silences", "closed_errors", "global_exhausted")
        )
        sample = archive[key + "." + rule]
        assert archive[key + ".plain"]["accepted"] == sample["accepted"]
        assert all(len(bytes.fromhex(v)) == 32 for v in sample.values())
    print(part, len(checks), "method runs reconciled")


def swaps():
    records = load("method_swap.csv")
    archive = json.loads((ART / "method_replay.json").read_text())
    assert len(records) == 4
    for view in ("Production", "All"):
        row = {r["arm"]: r for r in records if r["view"] == view}
        left, right = row["S2"], row["O2"]
        assert all(left[k] == right[k] for k in ("caller", "line", "stmt"))
        for a, b in (("previous", "replacement"), ("added", "removed"), ("new_hits", "lost_hits")):
            assert (left[a], left[b]) == (right[b], right[a])
        assert all(
            r["added"] == r["new_hits"] and r["removed"] == r["lost_hits"] for r in row.values()
        )
        assert int(left["new_hits"]) == 1 + int(left["immediate_downstream_hits"])
    for arm in ("S2", "O2"):
        before, after = (archive[f"28.{arm}{tag}.coarse"] for tag in ("", "_swap"))
        assert set(before) == set(after)
        assert all(len(bytes.fromhex(v)) == 32 for v in after.values())
        assert all(before[k] != after[k] for k in ("accepted", "edges", "raw"))
    print("WTForms reverse intervention reconciled")


def reviews():
    with (ROOT / "artifacts/api_cost_ledger.csv").open() as f:
        approved = [r["request_sha256"] for r in csv.DictReader(f)]
    text = (ART / "transcript_review.md").read_text()
    examples = re.findall(r"^\| ([a-f0-9]{12}) \|", text, re.M)
    assert len(set(examples)) == len(examples) == 38
    assert all(sum(r.startswith(x) for r in approved) == 1 for x in examples)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Use Python with assertions enabled")
    verify_probes()
    safety("pilot")
    reviews()
    choices()
    receiver("wtforms")
    swaps()
