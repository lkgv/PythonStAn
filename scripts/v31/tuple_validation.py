"""Compare independently measured normal returns to sealed tuple proofs."""

from __future__ import annotations

from itertools import product

from scripts.v31.native_report import fingerprint
from scripts.v31.runtime_checks import VERSIONS, seal
from scripts.v31.tuple_metrics import novel, specific
from scripts.v31.tuple_observe import SOURCE, TARGETS


def read_repeats(folder):
    results = {}
    for version in VERSIONS:
        path = f"disk-{version}.json"
        group = {
            name: seal(folder / name / path) for name in ("one", "lines", "verify", "trace-verify")
        }
        assert group["one"] == group["verify"] and group["lines"] == group["trace-verify"]
        assert group["lines"]["version"] == version and group["lines"]["source"] == SOURCE
        rows = group["lines"]["rows"]
        normal = [{k: v for k, v in x.items() if k != "lines"} for x in rows]
        assert group["one"] == {**group["lines"], "rows": normal}
        results[version] = dict(rows=rows, hashes={k: fingerprint(v) for k, v in group.items()})
    return dict(repeats=results, source=SOURCE)


def check_repeats(data, version):
    assert data["source"] == SOURCE
    rows = data["repeats"][version]["rows"]
    initial = [{k: v for k, v in x.items() if k != "lines"} for x in rows]
    for k in ("one", "lines", "verify", "trace-verify"):
        body = rows if k in ("lines", "trace-verify") else initial
        receipt = dict(version=version, source=SOURCE, rows=body)
        assert data["repeats"][version]["hashes"][k] == fingerprint(receipt)
    return rows


def compare(record, probe, rows):
    assert type(record["line"]) is int
    if probe["refusal"]:
        return None
    assert record["kind"] == "tuple"
    assert record["width"] == probe["width"] == len(record["none"]) == len(record["types"])
    assert record["none"] == [v == "NoneType" for v in record["types"]]
    actual = set(record["lines"])
    matches = [rows[k] for k in probe["rows"] if int(rows[k]["exit"].split(".")[0]) in actual]
    # Returning through __exit__ can leave f_lineno on a with statement.
    (hit,) = matches
    assert all(not flag or record["none"][i] for i, (_, flag) in enumerate(hit["items"]))
    return int(hit["exit"].split(".")[0])


def per_version(version, rows, by_name):
    expected = list(product(TARGETS, (False, True), (False, True), (False, True)))
    assert len(rows) == len(expected)
    for key, item in zip(expected, rows, strict=True):
        name, hit, expire, tag = key
        assert name == item["name"] and hit is item["hit"]
        assert expire is item["expire_time"] and tag is item["tag"]
        table, detail = by_name[name]
        k = (("expire_time", expire), ("tag", tag))
        matched = table[k]
        if item["normal"]:
            line = compare(item, matched, detail["rows"])
            outcome = item["kind"]
        else:
            assert not hit and name == "peekitem" and item["exception"] == "KeyError"
            line = None
            outcome = item["exception"]
        yield dict(
            version=version,
            name=name,
            hit=int(hit),
            expire_time=int(expire),
            tag=int(tag),
            normal=int(item["normal"]),
            observed=outcome,
            actual_width=item.get("width"),
            proved_width=matched.get("width"),
            verified=int(line is not None),
            requires_pair=int(novel(table, k)),
            isolated=int(specific(table, k)),
            return_line=line,
            profile_line=item.get("line"),
            moved=int(line is not None and line != item["line"]),
        )


def validate(data, materials):
    lookup = {}
    for meta, table, detail in materials:
        if meta["request"]:
            assert meta["body"]["source"] == SOURCE and meta["uid"] == 17
            name = meta["body"]["name"].removeprefix("Cache.")
            assert name not in lookup
            lookup[name] = table, detail
    assert set(lookup) == set(TARGETS)
    assert set(data["repeats"]) == set(VERSIONS)
    rows = [r for v in VERSIONS for r in per_version(v, check_repeats(data, v), lookup)]
    assert data["repeats"][VERSIONS[0]]["rows"] == data["repeats"][VERSIONS[1]]["rows"]
    return rows
