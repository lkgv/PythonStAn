"""Paired order sensitivity over the preselected production tickets, including abstentions."""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter, defaultdict
from itertools import product

from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, ratio
from scripts.v31.order_control import LOCK, RESULT
from scripts.v31.profile import csv_rows
from scripts.v31.provider import LEDGER
from scripts.v31.score_open import VARIANTS

from pythonstan.frontend.semantic_index_v31 import token_id

SCORES = PUB / "order_scores.csv"
DIFFS = PUB / "order_pairs.csv"
PAIRS = (
    ("forward", "reverse"),
    ("model", "no_tools"),
    ("model", "static"),
    ("forward", "model"),
    ("reverse", "model"),
)


def _ledger():
    with LEDGER.open() as f:
        return {r["request_sha256"]: r for r in csv.DictReader(f) if r["request_sha256"]}


def values(row, ticket, log, receipts):
    arms = log["decisions"]
    conditions = ticket["conditions"]
    assert set(arms) == set(conditions) == set(VARIANTS.values())
    ranked = row["candidates"]
    assert len(ranked) > 1 and ranked == ticket["ordered"] and ranked[0] == row["static"]
    targets = {"static": ranked[0]}
    for arm, decision in arms.items():
        key = conditions[arm]["request"]
        receipt = receipts[key]
        assert receipt["experiment"] == conditions[arm]["label"]
        if receipt["status"] != "ok":
            assert decision["reason"] == receipt["status"]
            assert decision["target"] is None
        value = decision["target"]
        if arm in row["decisions"]:
            assert row[arm] == value and key == row["decisions"][arm]["request"]
        assert value is None or value in (ranked if arm == "no_tools" else row["allowed"])
        targets[arm] = value
    return targets


def gather():
    records = json.loads((PUB / "selector_receipts.json").read_text())
    eligible = {
        (r["uid"], r["key"]): r for r in records if r["scheduled"] and len(r["candidates"]) > 1
    }
    protocol = json.loads(LOCK.read_text())
    observed = json.loads(RESULT.read_text())
    receipts = _ledger()
    table = []
    for plan, r in zip(protocol["tickets"], observed, strict=True):
        uid, key = plan["uid"], plan["key"]
        assert (uid, key) == (r["uid"], r["key"])
        row = eligible.pop((uid, key))
        decision = values(row, plan, r, receipts)
        order = row["candidates"]
        wire = {k: v["wire"] for k, v in plan["conditions"].items()}
        assert wire["forward"] != wire["reverse"]
        table.append(
            dict(
                uid=uid,
                key=key,
                panel=row["panel"],
                ranked=order,
                canonical=sorted(order, key=token_id),
                decision=decision,
                truth=set(row["verified_menu"]),
                wire=wire,
            )
        )
    assert not eligible and len(table) == 236
    return table


def hits(row, arm):
    return int(row["decision"][arm] in row["truth"])


def endpoints(row, arm):
    if arm == "reverse":
        return row["ranked"][-1], row["ranked"][0]
    order = row["ranked"] if arm in ("static", "forward") else row["canonical"]
    return order[0], order[-1]


def result(rows, arm):
    c = Counter()
    for r in rows:
        choice = r["decision"][arm]
        first, last = endpoints(r, arm)
        wrong = bool(r["truth"].intersection(r["ranked"])) and not hits(r, "static")
        c["picks"] += int(choice is not None)
        c["hits"] += hits(r, arm)
        c["top1"] += int(choice == r["ranked"][0])
        c["first"] += int(choice == first)
        c["last"] += int(choice == last)
        c["first_correct"] += int(first in r["truth"])
        c["wrong_top1"] += int(wrong)
        c["rescued"] += int(wrong) * hits(r, arm)
        c["lost"] += int(hits(r, "static") and not hits(r, arm))
    return dict(
        arm=arm,
        n=len(rows),
        **c,
        hit_pct=ratio(c["hits"], c["picks"], 100),
        top1_pct=ratio(c["top1"], len(rows), 100),
        rescue_pct=ratio(c["rescued"], c["wrong_top1"], 100),
    )


def flip(deltas):
    # Descriptive random-sign comparison at the project level. Ties contribute zero.
    total = abs(sum(deltas))
    stats = [
        abs(sum(a * b for a, b in zip(signs, deltas, strict=True)))
        for signs in product((-1, 1), repeat=len(deltas))
    ]
    return sum(v >= total for v in stats) / len(stats)


def changes(rows, a, b):
    delta = defaultdict(int)
    c = Counter()
    for r in rows:
        x, y = r["decision"][a], r["decision"][b]
        hx, hy = hits(r, a), hits(r, b)
        delta[r["uid"]] += hx - hy
        c["left_only"] += int(hx > hy)
        c["right_only"] += int(hy > hx)
        c["both_hit"] += hx * hy
        c["both_miss"] += int(not hx and not hy)
        c["changed"] += int(x != y)
        c["changed_selected"] += int(x is not None and y is not None and x != y)
        c["both_abstain"] += int(x is None and y is None)
        c["both_first"] += int(x == endpoints(r, a)[0] and y == endpoints(r, b)[0])
        c["equal_prompt"] += int(r["wire"].get(a) == r["wire"].get(b))
    assert sum(delta.values()) == c["left_only"] - c["right_only"]
    return dict(
        left=a,
        right=b,
        n=len(rows),
        net=sum(delta.values()),
        **c,
        projects=len(delta),
        p_project_flips=flip(tuple(delta.values())),
    )


def groups(table):
    for cohort, rows in [("multi", table), ("outside_panel", [x for x in table if not x["panel"]])]:
        yield dict(cohort=cohort, project="Dev-6"), rows
        for u in DEV:
            items = [r for r in rows if r["uid"] == u]
            if items:
                yield dict(cohort=cohort, project=NAMES[u]), items


def verify_file(path, rows, record):
    if record:
        csv_rows(path, rows)
    with path.open() as f:
        assert list(csv.DictReader(f)) == [
            {k: ("" if v is None else str(v)) for k, v in r.items()} for r in rows
        ]


def report(record=False):
    table = gather()
    scores = [
        {**keys, **result(rows, arm)}
        for keys, rows in groups(table)
        for arm in ("static", "forward", "reverse", "model", "no_tools")
    ]
    pairs = [{**keys, **changes(rows, a, b)} for keys, rows in groups(table) for a, b in PAIRS]
    verify_file(SCORES, scores, record)
    verify_file(DIFFS, pairs, record)
    for r in scores[:5]:
        print(r["arm"], r["hits"], "/", r["picks"], "first", r["first"], "of", r["n"])
    for r in pairs[:3]:
        print(r["left"], r["right"], "net", r["net"], "changed", r["changed"])


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["record"]):
        raise SystemExit("Use Python with assertions enabled, optional record")
    report(bool(sys.argv[1:]))
