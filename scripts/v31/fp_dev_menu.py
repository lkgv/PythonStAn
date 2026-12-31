"""Audit the 630 upstream expression choices separately from native admission and export."""
from __future__ import annotations

import csv
import io
import json
import sys
from collections import Counter
from pathlib import Path

from pythonstan.frontend.semantic_index_v31 import token_id
from scripts.v31.fp_decisions import load
from scripts.v31.fp_dev_alignment import alignment
from scripts.v31.fp_directory import LOCK
from scripts.v31.fp_prepare import index
from scripts.v31.native import DEV, NAMES, write
from scripts.v31.native_report import PUB

FILE = PUB / "coupled_choices.json"
SCORES = PUB / "coupled_choices.csv"
ANCHORS = (23, 41, 46)
SETTINGS = ("targets", "either")


def choices(uid, panel, requests, votes):
    query = {r["site"]: r["request"] for r in requests if "site" in r}
    assert set(query) == {x["key"] for x in panel.values()}
    for site, t in panel.items():
        inputs = {k: v for k, v in t.items() if k not in ("instructions", "span")}
        request = query[t["key"]]
        vote = votes[request]
        yield dict(project=uid, request=request, picked=vote["targets"], decision=vote["reason"],
                   extended="-" in site.rsplit("@", 1)[1], **inputs)


def record(folder):
    plan = index()
    votes = load()
    data = []
    for uid in DEV:
        items = plan["projects"][str(uid)]["rows"]
        data.extend(choices(uid, alignment(uid, folder), items, votes))
    return sorted(data, key=lambda x: (x["project"], x["key"]))


def ranks(x, seen):
    first, static, display = x["first"], x["static"], x["display"]
    head = next(iter(x["picked"]), None)
    all_picks = set(x["picked"])
    return dict(
        first_hits=first in seen, static_hits=static in seen, display_hits=display in seen,
        learned_first=head in seen, learned_set=bool(all_picks & seen),
        first_agreement=first == head, static_agreement=static == head,
        display_agreement=display == head, includes_static=static in all_picks,
        includes_first=first in all_picks, includes_display=display in all_picks,
        changed_order=display != static, changes_first=first != static,
        gained=bool(seen & all_picks) and static not in seen,
        lost=bool(seen) and static in seen and not bool(all_picks & seen),
    )


def errors(x, seen):
    menu_hit = bool(set(x["choices"]) & seen)
    available = bool(x["picked"])
    correct = bool(set(x["picked"]) & seen)
    first = next(iter(x["picked"]), None) in seen
    for name in ("static", "first", "display"):
        if menu_hit and x[name] not in seen:
            yield name + "_miss", 1
            yield name + "_miss_answered", available
            yield name + "_miss_head_hit", first
            yield name + "_miss_set_hit", correct
        if seen and x[name] in seen and not available:
            yield name + "_hit_declined", 1


def stats(x, setting):
    observed = set(x[setting])
    chosen = set(x["picked"])
    menu = set(x["choices"])
    reached = observed & chosen
    n = len(chosen)
    return dict(
        sites=1, active=int(bool(observed)), observed=len(observed), menu=len(menu),
        retrieved=int(bool(observed & menu)), menu_pairs=len(menu & observed),
        choices=n, nonempty=int(bool(chosen)), paired=int(bool(observed and chosen)),
        singleton=n == 1, double=n == 2, triple=n == 3,
        abstained=x["decision"] == "active abstention", hits=len(reached),
        extra=len(reached - set(x["picked"][:1])), consensus=len(x["targets"]),
        outside=len(chosen - menu), outside_hits=len(reached - menu),
        unseen_picks=len(chosen - observed), extras_suggested=len(chosen & set(x["extras"])),
        group_retrieved=bool(observed) and observed <= menu,
        group_recalled=bool(observed) and observed <= chosen,
        returned_at_active=n if observed else 0, extended=x["extended"],
        **ranks(x, observed), **dict(errors(x, observed)),
    )


def slices(rows):
    yield "Dev-6", rows
    for name, subset in (("Anchor-3", ANCHORS), ("Other-3", (15, 17, 28)),
                         ("Outside Arrow", tuple(u for u in DEV if u != 23))):
        yield name, [r for r in rows if r["project"] in subset]
    for uid in DEV:
        yield NAMES[uid], [r for r in rows if r["project"] == uid]
    yield from by_menu(rows)
    yield from by_vote(rows)


def by_menu(rows):
    yield "Single choice", [r for r in rows if len(r["choices"]) == 1]
    yield "Multiple choices", [r for r in rows if len(r["choices"]) > 1]
    yield "Different first and display", [r for r in rows if r["first"] != r["display"]]
    yield "Different static and display", [r for r in rows if r["static"] != r["display"]]


def by_vote(rows):
    yield "Multiple picked", [r for r in rows if len(r["picked"]) > 1]
    yield "Single picked", [r for r in rows if len(r["picked"]) == 1]
    yield "Refused", [r for r in rows if r["decision"] == "active abstention"]
    yield "Rejected", [r for r in rows if not r["picked"] and r["decision"] != "active abstention"]


def tables(data):
    rows = []
    for setting in SETTINGS:
        for name, selected in slices(data):
            total = Counter()
            for x in selected:
                total.update(stats(x, setting))
            rows.append(dict(observers="both" if setting == "targets" else "either", cohort=name,
                             **total))
    keys = sorted(set.union(*(set(x) for x in rows)) - {"observers", "cohort"})
    return [dict(observers=r["observers"], cohort=r["cohort"],
                 **{k: r.get(k, 0) for k in keys}) for r in rows]


def validate(rows):
    votes = load()
    planned = index()["projects"]
    book = json.loads(LOCK.read_text())
    expected = {(uid, r["site"]): r["request"] for uid in DEV
                for r in planned[str(uid)]["rows"] if "site" in r}
    menus = {(uid, r["key"]): r for uid in DEV for r in book[str(uid)]["directory"]["rows"]}
    assert len(rows) == len(expected) == len(menus) == 630
    for r in rows:
        key = r["project"], r["key"]
        assert key in expected and key in menus
        m = menus[key]
        assert expected.pop(key) == r["request"]
        vote = votes[r["request"]]
        assert r["choices"] == m["choices"] and r["first"] == m["choices"][0]
        assert r["static"] == m["static"]["selected"]
        assert r["display"] == min(r["choices"], key=token_id)
        assert r["picked"] == vote["targets"] and r["decision"] == vote["reason"]
        assert set(r["targets"]) <= set(r["either"])
        assert len(r["original"]) == 4
    assert not expected


def check(data, save=False):
    validate(data)
    table = tables(data)
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=list(table[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(table)
    if save:
        write(FILE, data)
        SCORES.write_text(output.getvalue())
    assert json.loads(FILE.read_text()) == data and SCORES.read_text() == output.getvalue()


def main(args):
    if not __debug__:
        raise RuntimeError("Use assertions")
    if len(args) == 2 and args[0] == "--record":
        check(record(Path(args[1])), True)
    elif not args:
        check(json.loads(FILE.read_text()))
    else:
        raise ValueError("Use --record POSITION_FOLDER or no arguments")


if __name__ == "__main__":
    main(sys.argv[1:])
