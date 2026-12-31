"""Score a fixed static ordering after both its choices and native reruns are sealed."""

from __future__ import annotations

import json
from collections import Counter
from itertools import product

from scripts.v31.inheritance_votes import choose, receipt
from scripts.v31.locale_probe import ACTIONS, ORIGIN
from scripts.v31.locale_study import VIEWS, observed, site
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, ratio
from scripts.v31.order_report import flip
from scripts.v31.position_evidence import tickets, validate

CHOICES = ("static", "inheritance", "model")
EVIDENCE = ("archived", "exact")
SUBSETS = ("scheduled", "multi", "tied", "changed")
PARTITIONS = ("Dev-6", "outside_Arrow", "outside_description", "description")


def verify_input(uid, inventory, item, control, schedule):
    assert inventory["uid"] == uid and inventory["source"] == control["source"]
    assert set(inventory) == {"uid", "source", "offers"}
    assert item == receipt(inventory, item["answers"])
    index = {t["key"]: t for t in schedule}
    assert len(index) == len(schedule)
    seen = {}
    for offer, answer, old in zip(
        inventory["offers"], item["answers"], control["offers"], strict=True
    ):
        key = old["key"]
        row = index.pop(key)
        assert old == {k: row[k] for k in ("key", "static", "model", "protected")}
        assert offer == dict(
            key=key, names=row["candidates"], weights=row["weights"], protected=row["protected"]
        )
        for name, score in zip(offer["names"], answer["support"], strict=True):
            assert seen.setdefault(name, score) == score
        expected = choose(offer["names"], offer["weights"], seen)
        assert dict(key=key, **expected) == answer
    assert not index
    return {v["key"]: v for v in item["answers"]}


def decision(uid, ticket, order, observations):
    choices = dict(static=ticket["static"], model=ticket["model"], inheritance=order["selected"])
    key = ticket["key"]
    assert (
        ticket["uid"] == uid
        and choices["static"] == ticket["candidates"][0]
        and key == order["key"]
    )
    evidence = dict(
        archived=ticket["verified_menu"],
        exact=observations["sites"][key]["passed"]["both"]["exact"]["menu"],
    )
    motivated = uid == 23 and ticket["scope"] == ORIGIN and ticket["requested"] in ACTIONS
    return dict(
        uid=uid,
        key=key,
        family=motivated,
        multi=len(ticket["candidates"]) > 1,
        tied=order["top"] > 1,
        changed=order["rank"] > 1,
        choices=choices,
        evidence=evidence,
        rank=order["rank"],
        scope=ticket["scope"],
        requested=ticket["requested"],
    )


def compare_inputs(inventories, decisions):
    controls = json.loads((PUB / "method_choices.json").read_text())
    observations = json.loads((PUB / "position_evidence.json").read_text())
    schedule = tickets()
    for uid, inventory, order, proof in zip(DEV, inventories, decisions, observations, strict=True):
        validate(uid, schedule[uid], proof)
        answers = verify_input(uid, inventory, order, controls[str(uid)], schedule[uid])
        for ticket in schedule[uid]:
            yield decision(uid, ticket, answers[ticket["key"]], proof)


def belong(r, part):
    if part == "Dev-6":
        return True
    if part == "outside_Arrow":
        return r["uid"] != 23
    if part == "outside_description":
        return not r["family"]
    if part == "description":
        return r["family"]
    return NAMES[r["uid"]] == part


def subsets(rows, part, subset):
    group = [r for r in rows if belong(r, part)]
    if subset == "scheduled":
        return group
    return [r for r in group if r[subset]]


def compare(rows, evidence, left, right):
    a = b = gains = lost = seen = agree = selected = available = base = 0
    delta = Counter()
    for r in rows:
        l, rhs = r["choices"][left], r["choices"][right]
        targets = set(r["evidence"][evidence])
        assert None not in targets
        x, y = l in targets, rhs in targets
        a += x
        b += y
        gains += x and not y
        lost += y and not x
        selected += l is not None
        base += rhs is not None
        seen += bool(targets)
        available += bool(targets) and not y
        agree += l == rhs
        delta[r["uid"]] += int(x) - int(y)
    assert a - b == gains - lost == sum(delta.values()) and a <= selected and b <= base
    return dict(
        n=len(rows),
        left_selected=selected,
        right_selected=base,
        agreement=agree,
        menu_witness=seen,
        left_hits=a,
        right_hits=b,
        net=a - b,
        gained=gains,
        lost=lost,
        recoverable=available,
        rescue_pct=ratio(gains, available, 100),
        projects=len(delta),
        p_flip=flip(list(delta.values())),
        positive=sum(v > 0 for v in delta.values()),
        negative=sum(v < 0 for v in delta.values()),
    )


def scores(rows):
    pairs = (("inheritance", "static"), ("model", "inheritance"), ("model", "static"))
    sections = (*PARTITIONS, *(NAMES[u] for u in DEV))
    for part, subset in product(sections, SUBSETS):
        group = subsets(rows, part, subset)
        if not group:
            continue
        for evidence, (left, right) in product(EVIDENCE, pairs):
            yield dict(
                section=part,
                subset=subset,
                evidence=evidence,
                left=left,
                right=right,
                **compare(group, evidence, left, right),
            )


def changes(rows):
    for r in rows:
        if r["changed"]:
            support = {
                e + "_" + k: int(v in r["evidence"][e])
                for e in EVIDENCE
                for k, v in r["choices"].items()
            }
            yield dict(
                project=NAMES[r["uid"]],
                key=r["key"],
                scope=r["scope"],
                requested=r["requested"],
                motivating=int(r["family"]),
                rank=r["rank"],
                **r["choices"],
                **support,
            )


def stress(rows):
    data = json.loads((PUB / "locale_matrix.json").read_text())
    items = observed()
    lookup = {r["key"]: r["choices"] for r in rows if r["family"]}
    assert len(lookup) == len(items)
    for view, arm in product(VIEWS, CHOICES):
        totals = Counter()
        for i, point in enumerate(data["bounds"]):
            item = items[tuple(point)]
            choices = lookup[item["key"]]
            assert all(item["arms"][k] == choices[k] for k in ("static", "model"))
            measured = site(data, dict(item, arms=choices), i, view, arm)
            totals.update(
                {
                    k: measured[k]
                    for k in (
                        "trials",
                        "normal",
                        "selected_started",
                        "selected_normal",
                        "completed",
                        "locations",
                    )
                }
            )
        yield dict(view=view, arm=arm, **totals)
