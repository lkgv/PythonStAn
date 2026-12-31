"""Check public paired transfer receipts, including source, routing and safety controls."""
from __future__ import annotations

import json

from scripts.v31.fp_dev_receipts import VIEWS, compress, consistency, verify_arm
from scripts.v31.fp_directory import WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_native_support import bridge, lines
from scripts.v31.fp_pairs import read
from scripts.v31.fp_transfer_comparison import ARMS, KEYS, check_transitions, links, transitions
from scripts.v31.native import truth_for


def subset(r, arms):
    data = compress(r)
    for key in ("arms", "panel"):
        data[key] = {k: v for k, v in data[key].items() if k in arms}
    for view, table in data["direct"].items():
        data["direct"][view] = {k: v for k, v in table.items() if k in arms}
    return data


def details(raw):
    result = raw.get("projection", {})
    return dict(
        identity=[raw[key] for key in KEYS], raw=digest(raw["raw"]), graph=digest(raw["edges"]),
        proposals=digest(raw["attempts"]), admissions=digest(raw["admissions"]),
        types=digest(raw["types"]), reach=digest(raw["reach"]), linked=list(links(raw)),
        owned=raw["dispatch"]["owned"], projections=result.get("projections", []),
        exposure=result.get("exposure"), recipe=raw.get("invocation_study", raw.get("library_study")),
    )


def _cells(uid, mode, folders, arms):
    scores, receipts, tables, locations = {}, {}, {}, {}
    for name, (score, folder) in folders.items():
        file = WORK / "scores" / score / mode / f"{uid}.json"
        scores[name] = r = subset(json.loads(file.read_text()), arms)
        rows = read(WORK / folder / mode, uid, arms=arms)
        receipts[name] = {k: details(v) for k, v in rows.items()}
        tables[name], locations[name] = {}, {}
        for arm, row in rows.items():
            for k in ("raw", "graph"):
                assert r["arms"][arm][k] == receipts[name][arm][k]
            tables[name][arm] = {v: bridge(row, v) for v in VIEWS[mode]}
            locations[name][arm] = {k: lines(row[k], "All") for k in ("raw", "edges")}
    return scores, receipts, tables, locations


def compare(uid, mode, folders, comparisons, arms=ARMS):
    scores, receipts, tables, locations = _cells(uid, mode, folders, arms)
    moves, steps = {}, {}
    gold = truth_for(uid)[0]
    for old, new in comparisons:
        label = old + "-" + new
        moves[label], steps[label] = {}, {}
        for a in arms:
            moves[label][a] = {v: list(transitions(tables[old][a][v], tables[new][a][v], gold))
                               for v in VIEWS[mode]}
            steps[label][a] = {}
            for k in ("raw", "edges"):
                left, right = locations[old][a][k], locations[new][a][k]
                steps[label][a][k] = dict(before=len(left), after=len(right),
                                           added=sorted(right - left), removed=sorted(left - right))
    return dict(scores=scores, receipts=receipts, moves=moves, coordinate_changes=steps)


def _coordinates(changes):
    for k in ("raw", "edges"):
        t = changes[k]
        added, removed = (set(map(tuple, t[q])) for q in ("added", "removed"))
        assert len(added) == len(t["added"]) and len(removed) == len(t["removed"])
        assert not added & removed
        assert t["after"] - t["before"] == len(added) - len(removed)
        assert all(len(e) == 3 and type(e[2]) is int for e in added | removed)


def _verify_movements(data, scores, changes, mode, comparisons, arms):
    for old, new in comparisons:
        key = old + "-" + new
        assert set(changes[key]) == set(arms)
        for a in arms:
            _coordinates(data["coordinate_changes"][key][a])
            for v in VIEWS[mode]:
                left, right = (scores[n]["direct"][v][a] for n in (old, new))
                assert left["digests"][:2] == right["digests"][:2]
                check_transitions(left, right, changes[key][a][v], v)


def validate(data, uid, mode, names, comparisons, arms=ARMS):
    scores, receipts, changes = (data[k] for k in ("scores", "receipts", "moves"))
    assert set(scores) == set(receipts) == set(names)
    assert set(changes) == set(data["coordinate_changes"]) == {x + "-" + y for x, y in comparisons}
    for key in ("source", "universe", "captures", "trace_counts", "execution_counts"):
        assert len({digest(z[key]) for z in scores.values()}) == 1
    for a in arms:
        assert len({tuple(t[a]["identity"]) for t in receipts.values()}) == 1
    for name, r in scores.items():
        assert r["mode"] == mode and r["uid"] == uid
        assert set(r["arms"]) == set(receipts[name]) == set(arms)
        assert set(r["direct"]) == set(VIEWS[mode])
        for v, result in r["direct"].items():
            assert set(result) == set(arms)
            consistency(result, r["changed"][v])
        for a in arms:
            verify_arm(r, a)
            info = receipts[name][a]
            assert info["identity"][0] == r["source"]
            assert all(info[k] == r["arms"][a][k] for k in ("raw", "graph"))
    _verify_movements(data, scores, changes, mode, comparisons, arms)
