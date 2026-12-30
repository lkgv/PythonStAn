"""Check a frozen prediction, and average marginal contributions over all switch orders."""

from __future__ import annotations

import json
import sys
from itertools import permutations
from pathlib import Path

from scripts.v31.furl_bridge import ARMS
from scripts.v31.furl_projection import FACTORS, gather
from scripts.v31.furl_subset import EXISTING, patterns
from scripts.v31.indirect import VIEWS
from scripts.v31.native import write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file

OUTCOMES = ("endpoints", "five", "unsupported", "hits", "exports", "exact_hits", "five_exact")


def prediction_table():
    table = {}
    for line in (PUB / "furl_factorial.md").read_text().splitlines():
        fields = [x.strip() for x in line.strip("|").split("|")]
        if fields[0] not in patterns():
            continue
        assert len(fields) == 5
        for position, arm in enumerate(ARMS):
            for bit in (0, 1):
                key = arm, fields[0] + str(bit)
                assert key not in table
                table[key] = int(fields[1 + position * 2 + bit])
    assert len(table) == 32
    return table


def effects(y):
    n = len(FACTORS)
    results = [[] for i in range(n)]
    for order in permutations(range(n)):
        bits = ["0"] * n
        prior = y["".join(bits)]
        for i in order:
            bits[i] = "1"
            current = y["".join(bits)]
            results[i].append(current - prior)
            prior = current
    assert sum(sum(r) for r in results) == 24 * (y["1111"] - y["0000"])
    for name, gains in zip(FACTORS, results, strict=True):
        yield dict(
            setting=name,
            orders=len(gains),
            total=sum(gains),
            mean=round(sum(gains) / 24, 6),
            minimum=min(gains),
            maximum=max(gains),
            zeros=gains.count(0),
        )


def check_change(r):
    assert r["new"] - r["old"] == r["gained"] - r["lost"]
    assert 0 <= r["gained"] <= r["new"] and 0 <= r["lost"] <= r["old"]
    assert (r["first"] == r["last"]) == (r["gained"] == r["lost"] == 0)
    for key in ("first", "last"):
        assert len(bytes.fromhex(r[key])) == 32


def qualified(row, prior, expected):
    arm, code = row["arm"], row["code"]
    assert arm in ARMS and len(code) == 4 and code[:3] in patterns() and code[3] in "01"
    assert row["prior_design"] == (code[:3] in EXISTING)
    assert row["safety"]["checked"] and not row["safety"]["false_silences"]
    control = prior["interaction"][arm]
    assert row["receipts"]["accepted"] == control["1" + code[3]]["receipts"]["accepted"]
    if row["prior_design"]:
        assert row["receipts"] == control[code[0] + code[3]]["receipts"]
    check_change(row["projection"])
    check_change(row["matched"])
    assert row["projection"]["old"] == expected
    assert row["projection"]["new"] == row["outcomes"]["Production"]["endpoints"]
    assert row["matched"]["new"] == row["outcomes"]["Production"]["hits"]
    assert len(row["bindings"]) == 3
    assert all(type(x) is bool for x in [row["direct"], *row["bindings"]])
    assert set(row["outcomes"]) == set(VIEWS)
    for x in row["outcomes"].values():
        assert set(x) == set(OUTCOMES)
        assert all(type(v) is int and v >= 0 for v in x.values())
        assert x["exact_hits"] <= x["hits"] <= x["exports"]
        assert max(x["five_exact"], x["endpoints"]) <= x["five"]


def summarize(data, prior, expected):
    compact = []
    index = {(r["arm"], r["code"]): r for r in data}
    assert len(data) == len(index) == 32 and index.keys() == expected.keys()
    for (a, k), x in sorted(index.items()):
        qualified(x, prior, expected[a, k])
        d = x["projection"]
        c = prior["interaction"][a]["1" + k[-1]]
        compact.append(
            dict(
                background=a,
                receivers="FPQ-" + k[:3],
                model1402=int(k[3]),
                earlier_grid=int(x["prior_design"]),
                projected=d["old"],
                actual=d["new"],
                observed_links="FPQT-"
                + "".join(str(int(b)) for b in [*x["bindings"], x["direct"]]),
                links_as_expected=int([*x["bindings"], x["direct"]] == [c == "1" for c in k]),
                extra=d["gained"],
                missing=d["lost"],
                types_changed=int(c["receipts"]["types"] != x["receipts"]["types"]),
                other_matched_additions=x["matched"]["gained"],
                other_matched_removals=x["matched"]["lost"],
                checked=x["safety"]["checked"],
                negatives=x["safety"]["negatives"],
            )
        )
    return compact


def average(data):
    for arm in ARMS:
        for view in VIEWS:
            sample = {r["code"]: r["outcomes"][view] for r in data if r["arm"] == arm}
            for metric in OUTCOMES:
                y = {k: q[metric] for k, q in sample.items()}
                for effect in effects(y):
                    yield dict(background=arm, view=view, metric=metric, **effect)


def run(directory=None):
    path = PUB / "furl_projection.json"
    old = json.loads((PUB / "furl_global.json").read_text())
    obs = prediction_table()
    data = gather(directory) if directory else json.loads(path.read_text())
    rows = summarize(data, old, obs)
    averages = list(average(data))
    if directory:
        if path.exists() and fingerprint(data) != fingerprint(json.loads(path.read_text())):
            raise ValueError("Changed Furl results")
        write(path, data)
    verify_file(PUB / "furl_projection.csv", rows, directory is not None)
    verify_file(PUB / "furl_marginal.csv", averages, directory is not None)
    for part in (0, 1):
        batch = [r for r in rows if r["earlier_grid"] == part]
        unchanged = sum(r["extra"] + r["missing"] == 0 for r in batch)
        print(
            "Earlier grid" if part else "Additional",
            len(batch),
            "cells of which",
            unchanged,
            "matched destinations",
        )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Optional root containing the original and additional trials")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
