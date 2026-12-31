"""Reconcile the public proof inventory and compare tuple shapes at equal query granularity."""

from __future__ import annotations

from itertools import combinations

from scripts.v31.isolated_source import include
from scripts.v31.native import NAMES
from scripts.v31.native_report import fingerprint
from scripts.v31.tuple_panel import settings


def guard(probe):
    return tuple(map(tuple, probe["when"]))


def location(label):
    a, b, c, d = map(int, label.split("."))
    assert a > 0 and c > 0 and min(b, d) >= 0 and (a, b) < (c, d)
    return (a, b), (c, d)


def encoded(records):
    for token, r in records.items():
        assert token == fingerprint(r)
        left, right = location(r["display"])
        location(r["exit"])
        for label, value in r["items"]:
            assert type(value) is bool
            a, b = location(label)
            assert left <= a <= b <= right


def verify_shapes(r, records):
    if r["refusal"]:
        assert set(r) == {"when", "refusal"}
        return
    width = r["width"]
    assert type(width) is int and 0 <= width <= 32
    rows = [records[k] for k in r["rows"]]
    assert 1 <= len(rows) <= 64 and len({x["exit"] for x in rows}) == len(rows)
    assert all(len(x["items"]) == width for x in rows)
    verify_exclusions(r, rows)


def verify_exclusions(r, rows):
    possible = [{i for i, (_, n) in enumerate(row["items"]) if not n} for row in rows]
    both = {pair for support in possible for pair in combinations(sorted(support), 2)}
    universe = set.union(*possible)
    assert r["excludes"] == [
        list(pair) for pair in combinations(sorted(universe), 2) if pair not in both
    ]


def verify_use(item, r, inventory):
    assert item["production"] == include(item["path"])
    assert inventory[item["path"]] == item["source"]
    a, b, c, d = item["call"]
    assert a >= 1 and (a, b) < (c, d)
    use = item["op"]
    if use["mode"] == "unpack":
        assert len(use["names"]) == len(set(use["names"])) == r["width"]
        assert all(x.isidentifier() for x in use["names"])
        assert use["indices"] == list(range(r["width"]))
    else:
        assert use["mode"] == "index" and not use["names"]
        (i,) = use["indices"]
        assert type(i) is int and 0 <= i < r["width"]


def index(meta, data, manifest):
    encoded(data["rows"])
    result = {guard(r): r for r in data["probes"]}
    assert [guard(r) for r in data["probes"]] == list(settings(meta["parameters"]))
    used = set()
    for r in result.values():
        verify_shapes(r, data["rows"])
        used.update(r.get("rows", []))
        for c in r.get("consumers", []):
            verify_use(c, r, manifest[str(meta["uid"])]["files"])
    assert used == set(data["rows"])
    return result


def novel(table, key):
    if key == () or table[key]["refusal"]:
        return False
    weaker = [()] + ([(x,) for x in key] if len(key) == 2 else [])
    for w in weaker:
        if not table[w]["refusal"]:
            assert table[key]["width"] == table[w]["width"]
            return False
    return True


def specific(table, key):
    """Stronger comparison under both formals already assumed to be Boolean."""
    if len(key) != 2 or not novel(table, key):
        return False
    for name, _ in key:
        adjacent = tuple((n, (not v) if n == name else v) for n, v in key)
        if table[adjacent].get("width") == table[key]["width"]:
            return False
    return True


def selector(table, pair):
    if not pair:
        return dict(proofs=0, additional=0, isolated=0, positions=0)
    keys = [k for k in table if {n for n, v in k} == set(pair)]
    assert len(keys) == 4
    return dict(
        proofs=sum(not table[k]["refusal"] for k in keys),
        additional=sum(novel(table, k) for k in keys),
        isolated=sum(specific(table, k) for k in keys),
        positions=sum(table[k].get("width", 0) for k in keys),
    )


def counts(table, depth):
    chosen = [(k, r) for k, r in table.items() if len(k) == depth]
    return dict(
        asked=len(chosen),
        proved=sum(not r["refusal"] for _, r in chosen),
        positions=sum(r.get("width", 0) for _, r in chosen),
        extra=sum(novel(table, k) for k, _ in chosen),
        isolated=sum(specific(table, k) for k, _ in chosen),
    )


def consumers(meta, data, table):
    project = NAMES[meta["uid"]]
    for key, r in table.items():
        for use in r.get("consumers", []):
            op = use["op"]
            indices = op["indices"]
            terms = [data["rows"][k]["items"] for k in r["rows"]]
            for j, i in enumerate(indices):
                sites = {row[i][0] for row in terms}
                yield dict(
                    project=project,
                    label=meta["label"],
                    producer=meta["body"]["name"],
                    production=int(meta["production"] and use["production"]),
                    condition=condition(key),
                    path=use["path"],
                    line=use["call"][0],
                    column=use["call"][1],
                    mode=op["mode"],
                    position=i,
                    local=op["names"][j] if op["names"] else "",
                    expressions=len(sites),
                    origins=" | ".join(sorted(sites)),
                )


def condition(key):
    return " & ".join(f"{k}={v}" for k, v in key) or "unconditional"


def short(meta):
    return dict(
        project=NAMES[meta["uid"]],
        label=meta["label"],
        scope=meta["body"]["module"] + "." + meta["body"]["name"],
        line=meta["body"]["line"],
        production=int(meta["production"]),
    )


def results(meta, data, table):
    record = short(meta)
    for depth, tag in enumerate(("unconditional", "unary", "pair")):
        record.update({tag + "_" + k: v for k, v in counts(table, depth).items()})
    base = table[()]
    record["width"] = base.get("width")
    record["reason"] = base["refusal"]
    record["old_sieve"] = (
        int(["outer", "tuple"] in data["prior"]) if data["prior"] is not None else None
    )
    record["exclusions"] = len(base.get("excludes", []))
    record["display_outcomes"] = len(data["rows"])
    record["scheduled"] = int(bool(meta["request"]))
    record["cheap_pair"] = ",".join(meta["static"] or [])
    record.update({"cheap_" + k: v for k, v in selector(table, meta["static"]).items()})
    return record


def cells(meta, table):
    for k, r in table.items():
        yield dict(
            **short(meta),
            guard=condition(k),
            depth=len(k),
            width=r.get("width"),
            refusal=r["refusal"],
            extra=int(novel(table, k)),
            isolated=int(specific(table, k)),
            returns=len(r.get("rows", [])),
            consumers=len(r.get("consumers", [])),
            exclusions=len(r.get("excludes", [])),
        )
