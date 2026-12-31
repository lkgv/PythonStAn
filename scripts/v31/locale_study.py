"""Reconcile the two observer logs and tie each scalar or multi-unit call to its original site."""

from __future__ import annotations

import json
from collections import Counter
from itertools import product

from scripts.v31.locale_probe import ACTIONS, ORIGIN, grid
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.position_evidence import VARIANTS, tickets
from scripts.v31.runtime_witness import BACKENDS

DIRECTIONS = (-1, 1)
VIEWS = ("class", "alias", "default")


def observed(uid=23, proof=None):
    items = [r for r in tickets()[uid] if r["scope"] == ORIGIN and r["requested"] in ACTIONS]
    if proof is None:
        (proof,) = [
            r for r in json.loads((PUB / "position_evidence.json").read_text()) if r["uid"] == uid
        ]
    assert proof["uid"] == uid
    result = {}
    for item in items:
        event = proof["sites"][item["key"]]
        bounds = tuple(event["bounds"])
        assert len(bounds) == 4 and bounds not in result
        result[bounds] = dict(item, previous=event["passed"]["both"]["exact"]["menu"])
    assert Counter(v["requested"] for v in result.values()) == {"describe": 16, "describe_multi": 1}
    return result


def answer(case, expected):
    k, side, status, events = case
    assert status and k in range(len(grid())) and side in DIRECTIONS
    assert len(events) == 1
    ((line, end, col, last, target, n),) = events
    assert n == 1 and target == expected
    return tuple((line, end, col, last))


def signatures(row, points):
    coordinates = []
    index = {}
    assert set(row["methods"]) == set(ACTIONS)
    for k, side, state, events in row["answers"]:
        assert (k, side) not in index
        expected = row["methods"]["describe_multi" if k == 16 else "describe"]
        coord = answer((k, side, state, events), expected)
        assert k not in points or points[k] == coord
        points[k] = coord
        if state != "returned":
            coordinates.append([k, side, state])
        index[k, side] = state
    assert index.keys() == set(product(range(len(grid())), DIRECTIONS))
    return dict(methods=row["methods"], exceptions=coordinates, sha=fingerprint(row["answers"]))


def reconcile(data):
    classes = {}
    aliases = {}
    points = {}
    default = None
    for row in data["rows"]:
        check = signatures(row, points)
        cls = row["cls"]
        assert classes.setdefault(cls, check) == check
        key = row["alias"]
        if key is None:
            assert default is None
            default = cls
        else:
            assert isinstance(key, str) and key and key not in aliases
            aliases[key] = cls
    assert default and default == aliases[data["default"]]
    assert set(aliases.values()) == set(classes)
    assert len(set(points.values())) == len(points) == len(grid())
    return dict(
        default=data["default"],
        classes=classes,
        aliases=aliases,
        bounds=[points[k] for k in range(len(grid()))],
        version=data["version"],
    )


def collect(folder):
    rows, digests = [], {}
    for kind in BACKENDS:
        path = folder / f"23-{kind}/observations.json"
        assert path.is_file() and not path.is_symlink()
        data = json.loads(path.read_text())
        assert data["backend"] == kind
        digests[kind] = fingerprint(data)
        rows.append(reconcile(data))
    assert rows[0] == rows[1]
    return dict(**rows[0], digests=digests)


def answers(data, cls):
    spec = data["classes"][cls]
    states = {(k, d): v for k, d, v in spec["exceptions"]}
    assert len(states) == len(spec["exceptions"])
    return [
        [
            i,
            side,
            states.get((i, side), "returned"),
            [[*coord, spec["methods"]["describe_multi" if i == 16 else "describe"], 1]],
        ]
        for i, coord in enumerate(data["bounds"])
        for side in DIRECTIONS
    ]


def validate(data, items):
    coords = list(map(tuple, data["bounds"]))
    assert set(coords) == set(items) and len(coords) == len(items) == len(grid())
    assert data["classes"].keys() == set(data["aliases"].values())
    assert set(data["digests"]) == set(BACKENDS)
    for cls, spec in data["classes"].items():
        assert fingerprint(answers(data, cls)) == spec["sha"]
    default = data["aliases"][data["default"]]
    names = [(None, default), *sorted(data["aliases"].items())]
    for kind in BACKENDS:
        rows = [
            dict(
                alias=k,
                cls=cls,
                methods=data["classes"][cls]["methods"],
                answers=answers(data, cls),
            )
            for k, cls in names
        ]
        raw = dict(backend=kind, default=data["default"], version=data["version"], rows=rows)
        assert fingerprint(raw) == data["digests"][kind]
        assert fingerprint(reconcile(raw)) == fingerprint(
            {k: v for k, v in data.items() if k != "digests"}
        )
    for i, coord in enumerate(coords):
        assert items[coord]["requested"] == ("describe_multi" if i == 16 else "describe")


def receivers(data, view):
    if view == "class":
        return sorted(data["classes"])
    if view == "alias":
        return list(data["aliases"].values())
    assert view == "default"
    return [data["aliases"][data["default"]]]


def targets(data, view, idx, item):
    starts, returned = Counter(), Counter()
    for cls in receivers(data, view):
        spec = data["classes"][cls]
        target = spec["methods"][item["requested"]]
        starts[target] += 2
        returned[target] += 2 - sum(k == idx for k, _, _ in spec["exceptions"])
    return starts, returned


def site(data, item, idx, view, arm):
    selected = item["arms"][arm]
    started, normal = targets(data, view, idx, item)
    menu = set(item["candidates"])
    live = {target for target, n in normal.items() if n}
    was = selected in item["verified_menu"]
    tested = selected in item["previous"]
    return dict(
        view=view,
        arm=arm,
        slot=idx,
        key=item["key"],
        masked_line=item["line"],
        source_line=data["bounds"][idx][0],
        seconds=grid()[idx][0],
        action=item["requested"],
        target=selected,
        menu=len(menu),
        entered_targets=len(started),
        returned_targets=len(live),
        witnessed_candidates=len(menu & started.keys()),
        normal_candidates=len(menu & live),
        outside=sum(n for t, n in started.items() if t not in menu),
        trials=started.total(),
        normal=normal.total(),
        errors=started.total() - normal.total(),
        selected_started=started[selected],
        selected_normal=normal[selected],
        locations=1,
        pair_hit=int(was),
        suite_hit=int(tested),
        unconfirmed=int(was and not tested),
        reached=int(selected in started),
        completed=int(selected in live),
        new_site=int(was and not tested and selected in live),
    )


def matrix(data, items):
    for view, arm in product(VIEWS, VARIANTS):
        for idx, coord in enumerate(data["bounds"]):
            yield site(data, items[tuple(coord)], idx, view, arm)


def summary(rows):
    for view, arm in product(VIEWS, VARIANTS):
        part = [row for row in rows if row["view"] == view and row["arm"] == arm]
        assert len(part) == len(grid())
        fields = (
            "menu",
            "witnessed_candidates",
            "normal_candidates",
            "outside",
            "trials",
            "normal",
            "errors",
            "selected_started",
            "selected_normal",
            "locations",
            "pair_hit",
            "suite_hit",
            "unconfirmed",
            "reached",
            "completed",
            "new_site",
        )
        sums = {field: sum(item[field] for item in part) for field in fields}
        assert sums["normal"] + sums["errors"] == sums["trials"]
        assert sums["selected_normal"] <= sums["selected_started"] <= sums["trials"]
        assert sums["new_site"] <= sums["unconfirmed"] <= sums["pair_hit"]
        yield dict(view=view, arm=arm, **sums)
