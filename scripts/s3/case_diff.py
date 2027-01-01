"""Attach the eight registered comparators to the precommitted S6 sample.

The release contains minimal IR, query and edge projections. It deliberately
makes no single-prompt causal claims from a treatment-wide ablation.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import sys

from scripts.s3 import examples as ex
from scripts.v31.fp_native_support import lines
from scripts.v31.fp_policy import query
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.s3_commitments import digest
from scripts.v31.s3_graph import filtered
from scripts.v31.s3_solve import filename
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_type_scores import reference


def at(record, physical):
    subject, category = record["where"], record["category"]
    if category == "seed":
        [(name, f)] = [(n, r) for n, r in physical["records"].items() if r["ticket"] == subject["ticket"]]
        return dict(scopes=[f["span"][0]], span=f["span"], key=name, physical=f["positions"],
                    first=canonical(f["static"]), menu=len(f["choices"]))
    if category == "role":
        return dict(scopes=sorted(map(canonical, subject["scopes"])))
    scope = canonical(subject["scope"])
    extra = {}
    if category == "composite":
        extra["span"] = [scope, *map(int, subject["subject"].split("."))]
        assert len(extra["span"]) == 5
    return dict(scopes=[scope], **extra)


def query_key(private):
    vote = private["vote"]
    if vote["reason"] != "request" or "task" not in private["metadata"]:
        return None
    q = query(private["metadata"]["task"], vote)
    return [q.scope, q.kind.value, q.subject, list(q.members)]


def facts(record, private, physical, observations, universe):
    target = at(record, physical)
    span = target.get("span")
    local = sorted({t[-1] for t in observations if span and tuple(span) == t[:-1]})
    eligible = [i for i, r in enumerate(universe) if canonical(r[2]) in target["scopes"]]
    return dict(location=target, observed=local, query=query_key(private),
                eligible=eligible, arms={})


def dispatch(site, public, joint):
    owner, line = site["scope"], site["span"][0]
    exact, other = set(site["exact"]), set(site["heuristic"])
    return dict(stmt=site["stmt"], scope=owner, span=site["span"], owners=site["owned"],
                exact=sorted(exact), speculative=sorted(other), mono=site["mono"], closed=site["closed"],
                exported=sorted(q for q in exact | other if (owner, q, line) in public),
                joint=sorted(q for q in exact if (owner, q, line) in joint))


def locate(raw, entries, loc):
    span = loc.get("span")
    if loc.get("key"):
        selected = set(loc["physical"])
        sites = [r for r in raw["projection"]["sites"] if r["stmt"] in selected]
        assert all(r["span"] == span[1:] for r in sites)
    else:
        sites = entries.get(tuple(span), []) if span else []
    return sites


def project(raw, proof, cases):
    assert digest(raw) == proof["receipt"]
    assert raw["source_sha256"] == proof["inputs"]
    public = lines(raw["edges"], tag=None)
    joint = lines(raw["raw"]) & lines(raw["edges"])
    entries = defaultdict(list)
    for site in raw["projection"]["sites"]:
        entries[site["scope"], *site["span"]].append(site)
    selections = {site: [list(map(canonical, names)), reason] for site, names, reason in raw["selection"]}
    assert len(selections) == len(raw["selection"])
    for case in cases:
        loc = case["location"]
        sites = locate(raw, entries, loc)
        projected = [dispatch(st, public, joint) for st in sites]
        value = dict(receipt=proof["receipt"], sites=projected,
                     scope_exports=sorted([u, q, line] for u, q, line in public if u in loc["scopes"]),
                     scope_joint=sorted([u, q, line] for u, q, line in joint if u in loc["scopes"]),
                     requested=bool(case["query"] and case["query"] in raw["queries"]),
                     selection=selections.get(loc.get("key")))
        case["arms"][raw["label"]] = value


def assemble(base, uid, mode, released, private):
    physical = ex.read(base / "physical" / mode / f"{uid}.json")
    baseline = ex.read(filename(base, "s2r", mode, uid, "B", 200))
    assert baseline["source_sha256"] == physical["source"]
    items = baseline["projection"]["universe"]["items"]
    observations = reference(base, uid, mode, {}, None)
    expressions = filtered(uid, "Production", observations["expression"])
    cases = [facts(r, p, physical, expressions, items) for r, p in zip(released, private, strict=True)]
    del baseline, observations
    for label in ex.ARMS:
        raw = ex.read(filename(base, "s2r", mode, uid, label, 200))
        proof = ex.read(filename(base, "s2r_proof", mode, uid, label, 200))
        assert raw["schedule"]["ordered"] == digest(items)
        assert raw["source_sha256"] == physical["source"]
        project(raw, proof, cases)
        del raw
    for rec, result in zip(released, cases, strict=True):
        rec["modes"][mode] = result


def build(base, uid):
    sample = ex.capture(base, uid)
    _, ops = ex.planned(uid)
    released = [ex.disclose(r, op) for r, op in zip(sample, ops, strict=True)]
    for mode in ("full", "library"):
        assemble(base, uid, mode, released, sample)
    dest = base / "transcript" / f"evaluation-{uid}.json"
    use(dest, released)
    print(uid, "paired", len(released), digest(released), flush=True)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3 or int(sys.argv[2]) not in PANEL:
        raise SystemExit("Supply staging directory and a completed Scale-3 project number")
    build(Path(sys.argv[1]), int(sys.argv[2]))
