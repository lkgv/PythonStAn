"""Resolve a verifier's actual choice within a multi-target offer after solving.

Position refers to a sorted set of canonical names, never to a model rank.
The public join records only per-request salted IDs. It is deliberately
independent of proposal order, proof frequency and observed ground truth.
"""

from __future__ import annotations

from collections import defaultdict
from functools import lru_cache

from scripts.s3 import claim_evidence as ev, trial_alignment, trial_cost, trial_trace
from scripts.v31.fp_domain import digest
from scripts.v31.native import canonical
from scripts.v31.s3_tables import read

POLICY = {"s6d": "S3", "s6df": "Dialogue", "s6dr": "Bind1", "s6dn": None}


@lru_cache(maxsize=1)
def index():
    groups = read(ev.EVIDENCE)
    votes = trial_alignment.selections()
    indexed = {(g["uid"], g["mode"]): g["rows"] for g in groups}
    assert len(indexed) == len(groups) == 18
    assert set(votes) == {k for group in groups for k in group["rows"]}
    return indexed, votes


def evidence(row):
    groups, _ = index()
    return groups[row["uid"], row["mode"]]


def local_map(raw, physical, records):
    assert raw["source_sha256"] == physical["source"]
    direct, children = ev.statements(raw, physical)
    unique = {r["span"]: k for k, r in records.items()}
    assert len(unique) == len(records)
    offered = {}
    for scope, kind, subject, names in raw["queries"]:
        if kind != ev.KIND:
            continue
        position = (canonical(scope), *map(int, subject.split(".")))
        assert len(position) == 5
        key = unique[digest(position)]
        assert sorted(direct[position]) == records[key]["sites"]
        assert sorted(children[position]) == records[key]["children"]
        assert key not in offered and names
        order = sorted({canonical(name) for name in names})
        offered[key] = [digest([key, name]) for name in order]
        assert sorted(offered[key]) == ev.opaque(key, names)
    return offered


def check_offers(tag, row, offered):
    method = POLICY[tag] if row["label"] == "L" else None
    assert row["label"] == "L" or (tag, row["label"]) == ("s6d", "Scan")
    records = evidence(row)
    _, votes = index()
    sites = {}
    assert offered.keys() <= records.keys()
    for key, r in records.items():
        assert votes[key]["uid"] == row["uid"]
        expected = votes[key]["picks"][method] if method else []
        ordered = offered.get(key, [])
        assert (key in offered) == bool(expected)
        assert sorted(ordered) == sorted(set(expected)) and len(ordered) <= 4
        for site in r["sites"]:
            assert site not in sites
            sites[site] = key
    assert len(offered) == row["execution"]["queries"].get(ev.KIND, 0)
    return sites


def resolve(search, choices, offered, sites):
    actual = defaultdict(set)
    for site, indexes in choices.items():
        key = sites[site]
        assert indexes and all(0 <= i < len(offered[key]) for i in indexes)
        actual[key].update(offered[key][i] for i in indexes)
    for source, site, count, indices, _, _ in search["detail"]["approvals"]:
        if source == "guided":
            assert count == len(offered[sites[site]])
            assert set(indices) <= choices[site]
    for source, site, *_ in search["detail"]["outcomes"]:
        if source == "guided":
            assert sites[site] in offered
    return {k: sorted(v) for k, v in sorted(actual.items())}


def evaluate(tag, row, search, offered):
    meters = trial_cost.reconcile(tag, row, search)
    choices = trial_trace.confirm(search, meters)
    sites = check_offers(tag, row, offered)
    bound = resolve(search, choices, offered, sites)
    return dict(ordered=offered, bound=bound)


def encode(base, tag, row, raw, search):
    physical = read(base / "physical" / row["mode"] / f"{row['uid']}.json")
    offered = local_map(raw, physical, evidence(row))
    return evaluate(tag, row, search, offered)


def validate(tag, row, search, record):
    assert record == evaluate(tag, row, search, record["ordered"])
