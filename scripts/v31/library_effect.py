"""Audit conditional withdrawals after the library and closed views are sealed."""

from __future__ import annotations

import json

from scripts.v31.isolate_decisions import BASE, identity
from scripts.v31.native import DEV, NAMES, canonical, truth_for
from scripts.v31.native_report import fingerprint

NEGATIVE = "CERTIFIED_UNREACHABLE"
UNKNOWN = "OPEN_GUARDED_UNKNOWN"
POSITIVE = "REACHABLE"
LABELS = ("closed", "convention", "inclusive")


def align(raw):
    values = {}
    for name, result in raw.items():
        assert result in (NEGATIVE, UNKNOWN, POSITIVE)
        assert values.setdefault(canonical(name), result) == result
    return values


def compare(a, b):
    assert a.keys() == b.keys()
    changed = {k for k in a if a[k] != b[k]}
    assert all(a[k] == NEGATIVE and b[k] == UNKNOWN for k in changed)
    return changed


def cases(base, first, extra, public, named, executed):
    public_keys = {canonical(n) for n in public}
    all_keys = {canonical(n) for n in named}
    events = []
    for name, value in sorted(base.items()):
        if value != NEGATIVE:
            continue
        events.append(
            dict(
                symbol=name,
                seen=name in executed,
                access="public"
                if name in public_keys
                else "private"
                if name in all_keys
                else "other",
                withdrawal="convention"
                if name in first
                else "inclusive"
                if name in extra
                else "kept",
            )
        )
    return events


def describe(row, executed):
    surfaces = row["surface"]
    assert set(surfaces) == {"roots", "public", "named"}
    assert all(v == sorted(set(v)) for v in surfaces.values())
    roots, public, named = (set(surfaces[k]) for k in ("roots", "public", "named"))
    assert public <= named
    views = row["views"]
    assert set(views) == set(LABELS)
    compare(views["closed"], views["convention"])
    compare(views["convention"], views["inclusive"])
    base, middle, last = (align(views[label]) for label in LABELS)
    first = compare(base, middle)
    extra = compare(middle, last)
    assert not first & extra
    events = cases(base, first, extra, public, named, executed)
    return dict(
        seal=row["seal"],
        publication=row["published"],
        signatures=row["signatures"],
        surface_hash=fingerprint(surfaces),
        hashes={k: fingerprint(views[k]) for k in LABELS},
        roots=len(roots),
        public=len(public),
        named=len(named),
        add_public=len(public - roots),
        add_all=len(named - roots),
        universe=len(base),
        checked=len(set(base) & executed),
        positive=sum(v == POSITIVE for v in base.values()),
        unknown=sum(v == UNKNOWN for v in base.values()),
        events=events,
    )


def read(folder, uid, plan, arm):
    trial = plan["design"][arm]
    row = json.loads((folder / (trial + ".json")).read_text())
    assert row["seal"] == fingerprint({k: v for k, v in row.items() if k != "seal"})
    assert row["trial"] == trial and row["uid"] == uid
    assert row["lock"] == plan["choices"]["lock"] and row["arm"] == identity(arm)
    return row


def project(directory, uid, plan):
    folder = directory / "library" / str(uid)
    distinct = {}
    for arm in BASE:
        key = plan["design"][arm]
        if key not in distinct:
            distinct[key] = read(folder, uid, plan, arm)
    obs, _ = truth_for(uid)
    executed = {q for edge in obs for q in edge}
    records = {key: describe(r, executed) for key, r in distinct.items()}
    for trial, record in records.items():
        path = directory / "isolated" / str(uid) / "scored" / (trial + ".json")
        initial = json.loads(path.read_text())["r10"]["after"]
        expected = {k: record[k] for k in ("universe", "checked", "unknown")}
        expected["false_silences"] = [e["symbol"] for e in record["events"] if e["seen"]]
        expected["negatives"] = len(record["events"])
        assert initial == expected
        record["as_closed"] = fingerprint(expected)
    return records


def gather(directory, isolated):
    results = {}
    for uid in DEV:
        plan = isolated[str(uid)]["plan"]
        results[str(uid)] = project(directory, uid, plan)
        print(NAMES[uid], len(results[str(uid)]), "library publications checked", flush=True)
    return results
