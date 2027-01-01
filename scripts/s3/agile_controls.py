"""Exploratory equal-count controls for receiver selection. No scored data in ranking."""

from __future__ import annotations

import sys
from collections import Counter
from math import comb

from scripts.s3 import agile_outcomes as results, agile_queries as q, agile_votes as audit
from scripts.s3.agile_menu import stable
from scripts.v31.s3_tables import emit, read


def strengths(row):
    options = q.candidates(row)
    info = options[0]
    points = info["rank"]
    margin = points - options[1]["rank"]
    return dict(score=points, margin=margin, connected=(int(bool(row["routes"])), points, margin))


def order(rows):
    rankings = {key: strengths(row) for key, row in rows.items()}
    names = ("score", "margin", "connected")

    def keys(metric):
        def value(k):
            return rankings[k][metric], stable(["tiebreak", k])

        return sorted(rows, key=value, reverse=True)

    return {metric: keys(metric) for metric in names}


def expected(rows, count):
    n = len(rows)
    freq = Counter()
    truth = {}
    for r in rows.values():
        for name, p in r["choices"][0]["pairs"].items():
            if not p["exported"]:
                freq[name] += 1
                truth[name] = p["observed"]
    terms = {k: 1 - comb(n - v, count) / comb(n, count) for k, v in freq.items()}
    return round(sum(terms.values()), 6), round(sum(v for k, v in terms.items() if truth[k]), 6)


def assess(entries, masks, votes):
    arms = list(results.ARMS)
    assert set(entries) == {k for k, _ in votes}
    n = sum(bool(v["rank"]) for (k, i), v in votes.items() if not i)
    out = []
    for method, keys in masks.items():
        assert sorted(keys) == sorted(entries)
        selected = {k: entries[k] for k in keys[:n]}
        stats, found = results.candidates("Static", selected, votes)
        _, model = results.candidates("Primary", entries, votes)
        assert stats["choices"] == n and all(a in arms for a in ("Static", "Primary"))
        out.append(
            dict(arm=method, **stats, model_only=len(model - found), static_only=len(found - model))
        )
    return dict(uniform=expected(entries, n), n=n), out


def checks():
    votes = results.receipt()
    rows = read(results.NAMED)["groups"]
    return rows, votes


def run(materialize):
    path = results.PUB / "scale3_agile_origin_ranks.json"
    if materialize:
        _, _, _, books = audit.panel()
        masks = order(books)
        q.immutable(path, (q.p.canonical(masks) + "\n").encode())
    rows, votes = checks()
    fixed, comparisons = assess(rows, read(path), votes)
    emit("agile_origin_ranks", comparisons, materialize)
    print(fixed, comparisons)


if __name__ == "__main__":
    assert sys.argv[1:] in ([], ["--prepare"])
    run(bool(sys.argv[1:]))
