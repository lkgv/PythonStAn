"""Cross-check expression-guard baselines, accepted symbols and actual method binding."""

from __future__ import annotations

import json
import sys
from collections import Counter
from itertools import product

from scripts.v31.check_public import load
from scripts.v31.method_effect import ARMS, VIEWS
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, pooled
from scripts.v31.order_report import verify_file
from scripts.v31.pilot_sites import EVIDENCE
from scripts.v31.replay_anchor import screen

REASONS = (
    "open",
    "ambiguous_span",
    "no_unique_anchor",
    "closed_or_empty",
    "exact_atom",
    "exact_edge",
    "unavailable",
)
TARGET = PUB / "anchor_admissions.csv"


def baseline(uid, arm, item, reference, table):
    assert item["emissions"][0] == reference[f"{uid}.{arm}.coarse"]
    for view in VIEWS:
        previous = table[NAMES[uid], arm, view]
        local = item["changes"][view]["before"]
        checks = {k for k in local if k in previous}
        assert checks == {
            "hits",
            "exports",
            "sites",
            "mean_width",
            "exact_hits",
            "closed_typed",
            "typed",
            "open_records",
        }
        assert all(local[k] == float(previous[k]) for k in checks)


def binding(pre, out):
    eligible = screen(pre)
    target = out["target"]
    checked = out["installed"]
    tags = out["tags"]
    if checked:
        assert target and eligible and out["action"] != "none"
    else:
        assert not tags and out["action"] == "none"
    bound = out["action"] in ("coarse", "seen")
    if bound:
        assert "HeuristicSeed" in tags
    return target, checked, tags, bound


def projected(pre, out, pilot):
    target, checked, tags, bound = binding(pre, out)
    span = pilot is not None and target in pilot["span"]
    assert not span or out["line"]
    return dict(
        chosen=bool(target),
        admitted=checked,
        bound=bound,
        unbound=checked and not bound,
        raw=bool(tags),
        hint_only=tags == ["HeuristicSeed"],
        raw_exact="Exact" in tags,
        raw_export=bool(tags) and out["exported"],
        raw_export_line=bool(tags) and out["exported"] and out["line"],
        raw_export_span=bool(tags) and out["exported"] and span,
        exact_span_panel=pilot is not None,
    )


def measure(uid, arm, block, pilot):
    items = block["evidence"]["pre"]["items"]
    after = block["evidence"]["post"]
    assert items.keys() == after.keys()
    outcomes = Counter(dict.fromkeys(REASONS, 0))
    fields = (
        "chosen",
        "admitted",
        "bound",
        "unbound",
        "raw",
        "hint_only",
        "raw_exact",
        "raw_export",
        "raw_export_line",
        "raw_export_span",
        "exact_span_panel",
    )
    outcomes.update(dict.fromkeys(fields, 0))
    for key, pre in items.items():
        assert pre["reason"] in REASONS
        outcomes[pre["reason"]] += 1
        event = pilot["events"][key] if pilot else None
        values = projected(pre, after[key], event)
        assert tuple(values) == fields
        outcomes.update({k: int(v) for k, v in values.items()})
    assert outcomes["admitted"] == block["source"]["after"] - block["source"]["before"]
    lost = block["fallback"]["before"] - block["fallback"]["unchanged"]
    return dict(
        project=NAMES[uid], arm=arm, screened=len(items), displaced_fallback=lost, **outcomes
    )


def run(record=False):
    pilot = json.loads(EVIDENCE.read_text())
    reference = json.loads((PUB / "method_replay.json").read_text())
    table = {
        (r["project"], r["arm"], r["view"]): r
        for r in load("method_global.csv")
        if r["receiver"] == "coarse"
    }
    data = json.loads((PUB / "anchor_global.json").read_text())
    rows = []
    for uid, arm in product(DEV, ARMS):
        item = data[str(uid)]["arms"][arm]
        baseline(uid, arm, item, reference, table)
        rows.append(measure(uid, arm, item, pilot.get(str(uid))))
    results = pooled(rows, ("arm",), lambda _: {})
    verify_file(TARGET, results, record)
    for x in results[-2:]:
        assert x["screened"] == 72
        print(
            x["arm"],
            x["admitted"],
            "admitted",
            x["bound"],
            "bound",
            x["raw_export_line"],
            "line witnesses",
        )


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["record"]):
        raise SystemExit("Enable assertions, optional record")
    run(bool(sys.argv[1:]))
