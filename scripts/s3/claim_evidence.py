"""Inspect all frozen two-hop nominations against exact passing-phase expressions.

This aggregate check requires no prompt text. A proposal is a set. Lack of
an aligned expression is unassessed. Observed matches supply positive evidence
without establishing the completeness required of the native verifier.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import json

from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.native_report import PUB
from scripts.v31.s3_api import FILE, event
from scripts.v31.s3_commitments import LOCK
from scripts.v31.s3_graph import filtered
from scripts.v31.s3_solve import filename
from scripts.v31.s3_type_scores import reference

KIND = "PropertyInvocation"
EVIDENCE = PUB / "scale3_nominations.json"


def inputs():
    plans = json.loads(LOCK.read_bytes())["projects"]
    ledger = json.loads(FILE.read_bytes())
    result = {}
    for spec, project in zip(plans, ledger, strict=True):
        assert spec["uid"] == project["uid"] and spec["digest"] == project["panel"]
        operations = {v["request"]: v for v in project["operations"] if v["task"] == KIND}
        assert list(operations) == [k for k, family, *_ in spec["rows"] if family == KIND]
        result[spec["uid"]] = (spec["digest"], project["signed"], operations)
    return result


def proposals(base, uid, spec):
    panel, decisions, expected = spec
    plan = json.loads((base / f"plans/requests-{uid}.json").read_bytes())
    votes = json.loads((base / f"plans/votes-{uid}.json").read_bytes())
    assert digest(plan) == panel and digest(votes) == decisions
    requests = {}
    for row in plan["rows"]:
        key = row["request"]
        if key not in expected:
            continue
        tag = row["task"]
        reply = votes["decisions"][key]
        assert tag["kind"] == KIND and event(row, reply) == expected[key]
        scope = canonical(tag["scope"])
        span = (scope, *map(int, tag["subject"].split(".")))
        assert len(span) == 5
        members = tuple(reply["members"])
        assert bool(members) == (reply["reason"] == "request")
        query = [tag["scope"], KIND, tag["subject"], list(members)] if members else None
        requests[key] = span, members, query
    assert list(requests) == list(expected)
    return requests


def opaque(key, names):
    """Use a different salt for every nomination. Emit no prompt body or target strings."""
    return sorted({digest([key, canonical(q)]) for q in names})


def statements(row, physical):
    direct, child = defaultdict(list), defaultdict(list)
    children = physical["children"]
    for site in row["projection"]["sites"]:
        stmt, name, span = site["stmt"], site["scope"], site["span"]
        direct[name, *span].append(stmt)
        kid = children.get(str(stmt))
        if kid:
            actual, owner, *coords = kid
            assert actual == name and span == coords
            child[owner, *span].append(stmt)
    return direct, child


def assemble(uid, mode, requests, base, folder):
    ref = reference(base, uid, mode, {}, folder)
    seen = defaultdict(set)
    for *leg, target in filtered(uid, "Production", ref["expression"]):
        seen[tuple(leg)].add(target)
    physical = json.loads((base / f"physical/{mode}/{uid}.json").read_bytes())
    raw = json.loads(filename(base, "s2r", mode, uid, "L", 200).read_bytes())
    assert raw["source_sha256"] == physical["source"]
    actual = [r for r in raw["queries"] if r[1] == KIND]
    submitted = [r for _, _, r in requests.values() if r]
    assert actual == submitted
    sites, children = statements(raw, physical)
    details = {}
    for key, (position, nominees, _) in requests.items():
        details[key] = dict(span=digest(position), members=opaque(key, nominees),
                            seen=opaque(key, seen[position]), sites=sorted(sites[position]),
                            children=sorted(children[position]))
    return dict(uid=uid, mode=mode, receipt=digest(raw), kind=ref["spans_in"], rows=details)


def stage(base, folder, uid):
    spec = inputs()[uid]
    data = proposals(base, uid, spec)
    for mode in ("full", "library"):
        raw = assemble(uid, mode, data, base, folder)
        use(base / "s2r_nominations" / mode / f"{uid}.json", raw)
        print("diagnostic", uid, mode, len(raw["rows"]), digest(raw), flush=True)


def gather(base, folder):
    result = []
    for uid in inputs():
        if any(not (base / "s2r_nominations" / mode / f"{uid}.json").exists() for mode in ("full", "library")):
            stage(base, folder, uid)
        for mode in ("full", "library"):
            part = json.loads((base / "s2r_nominations" / mode / f"{uid}.json").read_bytes())
            result.append(part)
    use(EVIDENCE, result)


def directed(arm):
    by_stmt = defaultdict(Counter)
    for stmt, outcome, _, n in arm["execution"]["directions"]:
        by_stmt[stmt][outcome] += n
    return by_stmt


def supports(arm):
    pairs = defaultdict(set)
    for family, stmt, _, q, _ in arm["execution"]["proof"]["linked"]:
        if family.endswith(("FieldInvocation", "PropertyInvocation", "CachedInvocation")):
            pairs[stmt].add(q)
    return pairs
