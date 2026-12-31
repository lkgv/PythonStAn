"""Replay an additional observational audit without importing or running the tested packages."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.runtime_witness import captures_for, conditions, summary
from scripts.v31.trial_tables import store
from scripts.v31.witness_checks import source_index, validate
from scripts.v31.witness_rows import table

SCORES = (
    "sites",
    "covered",
    "closed",
    "violations",
    "hits",
    "open_misses",
    "checked_exits",
    "dead_exits",
)


def compress(errors):
    payload = {}
    refs = []
    for row in errors:
        context = {k: row[k] for k in ("family", "arm", "phase", "source", "view")}
        body = {k: v for k, v in row.items() if k not in context}
        key = fingerprint(body)
        assert payload.setdefault(key, body) == body
        refs.append(dict(**context, key=key))
    return dict(payload=payload, refs=refs)


def expand(errors):
    payload = errors["payload"]
    assert all(fingerprint(v) == k for k, v in payload.items())
    assert set(payload) == {r["key"] for r in errors["refs"]}
    return [
        dict(**{k: v for k, v in row.items() if k != "key"}, **payload[row["key"]])
        for row in errors["refs"]
    ]


def totals(projects):
    out = {}
    rows = []
    for data in projects:
        for r in data["audit"]:
            key = r["family"], r["arm"], r["phase"], r["view"], r["source"]
            metrics = {k: r[k] for k in SCORES}
            out.setdefault(key, Counter()).update(metrics)
            if r["phase"] == "passed" and r["source"] in ("either", "both"):
                rows.append(
                    dict(project=NAMES[r["uid"]], **{k: v for k, v in r.items() if k != "uid"})
                )
    for (family, arm, phase, view, source), v in sorted(out.items()):
        rows.append(
            dict(
                project="Dev-6",
                family=family,
                arm=arm,
                phase=phase,
                view=view,
                source=source,
                **dict(v),
            )
        )
    return rows


def compare(data, path):
    uid = data["uid"]
    captures = captures_for(path, uid)
    for previous, current in zip(data["captures"], map(summary, captures), strict=True):
        changed = [k for k in sorted(previous) if previous[k] != current[k]]
        print(NAMES[uid], current["kind"], "capture differences", changed)
    ops = zip(data["counts"], conditions(uid, captures, set(), {}), strict=True)
    for old, (new, _) in ops:
        keys = ("uid", "view", "phase", "source")
        assert all(old[k] == new[k] for k in keys)
        changes = {
            k: (old[k], new[k])
            for k in old
            if not k.startswith(("shared_", "old_")) and old[k] != new[k]
        }
        if changes:
            print(*(new[k] for k in keys), "differences", changes)


def inputs(folder, matched):
    panel = []
    for uid in DEV:
        item = json.loads((folder / f"{uid}.json").read_text())
        assert item["uid"] == uid and item["matched"] is matched
        item["errors"] = compress(item["errors"])
        panel.append(item)
    return panel


def validate_projects(items, matched):
    assert [d["uid"] for d in items] == list(DEV)
    index = source_index(matched)
    for item in items:
        validate(dict(item, errors=expand(item["errors"])), index, matched)
    if matched:
        first = json.loads((PUB / "runtime_witness.json").read_text())
        for a, b in zip(first, items, strict=True):
            assert a["captures"] == b["captures"] and a["counts"] == b["counts"]


def replay(folder=None, matched=False, fresh=None):
    stem = "runtime_witness_matched" if matched else "runtime_witness"
    if folder:
        items = inputs(folder, matched)
        validate_projects(items, matched)
        store(stem, items)
    items = json.loads((PUB / (stem + ".json")).read_text())
    validate_projects(items, matched)
    rows = totals(items)
    table(stem, items, expand, bool(folder))
    verify_file(PUB / (stem + ".csv"), rows, bool(folder))
    if fresh:
        for item in items:
            compare(item, fresh)
    for row in rows:
        if (
            row["project"] == "Dev-6"
            and row["source"] == "both"
            and row["phase"] == "passed"
            and row["view"] == "All"
        ):
            print(
                row["family"],
                row["arm"],
                "closed",
                row["closed"],
                "missed",
                row["violations"],
                "dead",
                row["dead_exits"],
                "of",
                row["checked_exits"],
            )


def main(args):
    assert __debug__
    if len(args) == 2 and args[0] == "--capture":
        replay(fresh=Path(args[1]))
    elif len(args) == 2 and args[0] in ("baseline", "matched"):
        replay(Path(args[1]), args[0] == "matched")
    elif args in ([], ["matched"]):
        replay(matched=bool(args))
    else:
        raise SystemExit("Use no argument for baseline replay, matched for the independent panel")


if __name__ == "__main__":
    main(sys.argv[1:])
