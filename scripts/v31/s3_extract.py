"""Compress each measured arm after scoring. Never imported by any solving process."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.fp_joint_config import CLOCKS, METERS
from scripts.v31.fp_native_support import bridge
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.s3_graph import filtered, included
from scripts.v31.s3_score import receipt
from scripts.v31.s3_solve import filename, validate
from scripts.v31.s3_type_scores import reference


def identities(data):
    """Sort first and share an index across arms. Keep absent pairs explicit."""
    keys = {tuple(k) for k in data}
    return {pair: i for i, pair in enumerate(sorted(keys))}


def indices(mapping, keys):
    return sorted(mapping[tuple(k)] for k in keys)


def dispatch(row):
    d = row["dispatch"]
    links = d["supported"]
    assert d["omitted"] == sum(not v[-1] for v in links)
    all_sites = {r["stmt"]: r for r in row["projection"]["sites"]}
    direct = set()
    for family, site, u, v, line, exported in links:
        q = canonical(v)
        info = all_sites[site]
        assert q in info["exact"] and [family, q] in info["owned"]
        if exported:
            direct.add((family, site, canonical(u), q, line))
    pp = [p["property"]["owners"] for p in row["phases"]]
    seen = {(site, q) for phase in pp for site, q, *_ in phase}
    retained = {(site, q) for site, q, *_ in pp[-1]} if pp else set()
    return dict(owners=d["owned"], uses=d["candidates"], omitted=d["omitted"],
                stages=len(pp), ever=len(seen), revoked=len(seen-retained),
                last=pp[-1] if pp else [], linked=sorted(direct))


def scopes(row, uid, view, observations):
    """Statement identity stays local to one full or library mode."""
    records = [r for r in row["projection"]["sites"] if included(uid, view, r["module"])]
    layout = [(r["stmt"], r["scope"], r["span"]) for r in records]
    covered, closed, singleton = [], [], []
    names = {}
    counters = Counter()
    for r in records:
        i = r["stmt"]
        values = set(r["exact"]) | set(r["heuristic"])
        if values:
            names[str(i)] = digest(sorted(values))[:24], len(values)
            covered.append(i)
        if r["closed"]:
            closed.append(i)
        if r["mono"]:
            assert r["closed"] and len(values) == 1 and not r["heuristic"]
            singleton.append(i)
        for family, q in r["owned"]:
            if (r["scope"], *r["span"], q) in observations:
                counters[family] += 1
    return dict(layout=digest(sorted(layout)), known=sorted(covered), closed=sorted(closed),
                mono=sorted(singleton), targets=digest(names), expression_links=counters)


def viewed(row, uid, name, output, obs, labels, coords):
    value = output["values"]
    facts = output["type_audit"]
    expr = filtered(uid, name, obs["expression"])
    observed = filtered(uid, name, obs["trace"]["both"])
    historical = filtered(uid, name, obs["archive"])
    support = bridge(row, "All")
    sites = scopes(row, uid, name, expr)
    hits = {}
    for field in ("exported", "exact", "raw", "joint", "linked"):
        pairs = filtered(uid, name, support[field])
        assert len(pairs) == value[field] and len(pairs & historical) == value[field + "_old"]
        hits[field] = indices(labels, pairs & observed)
        assert len(hits[field]) == value[field + "_hits"]
    assert value["labels"] == len(observed) and value["expression_labels"] == len(expr)
    assert len(facts["closed"]) == value["closed"]
    return dict(values=value, hits=hits, sites=sites, closed=indices(coords, facts["closed"]),
                flags=facts["flags"], resolved=facts["resolved"], audit=facts["digest"],
                negatives=output["negative"])


def execution(row):
    plan = row["schedule"] or {}
    activation = row["activation"]
    counters = row["events"]
    guards = activation["smt_branches_pruned"]
    assert 0 <= guards <= counters.get("branch_check", 0)
    telemetry = dict(guards=guards, branch_checks=counters.get("branch_check", 0),
                     inductive_checks=activation["inductive_gate_checked"],
                     inductive_accepts=activation["inductive_gate_accepted"],
                     branch_refinements=activation["branch_refinements_applied"])
    per_phase = [{key: p[key] for key in METERS + CLOCKS} for p in row["phases"]]
    last = row["phases"][-1]["audit"] if row["phases"] else {}
    return dict(metrics=telemetry, frames=row["frames"], domain=row["domain"], proof=dispatch(row),
                directions=last.get("directed", []), candidate_set=digest(last.get("distinct", [])),
                phases=per_phase, scan=row["exhaustive_property"], exposure=row["projection"]["exposure"],
                schedule={k: v for k, v in plan.items() if k != "costs"},
                costs=digest(plan.get("costs", [])), queries=Counter(q[1] for q in row.get("queries", [])),
                stage_one=row.get("stage_one", False), split=row.get("split", False),
                incoming=digest([row.get(k) for k in ("received", "accepted", "admissions", "attempts")]))


def extract(row, score, obs):
    validate(row)
    assert row["source_sha256"] == score["inputs"]
    for f in ("raw", "types", "edges", "attempts", "admissions"):
        assert score["signatures"][f] == digest(row[f])
    assert score["measures"] == receipt(row)
    labels = identities(obs["trace"]["both"])
    coords = identities(obs["types"])
    views = {name: viewed(row, row["uid"], name, output, obs, labels, coords)
             for name, output in score["views"].items()}
    meta = {k: v for k, v in score.items() if k != "views"}
    return dict(**meta, execution=execution(row), views=views, receipt=digest(row),
                label_order=digest(sorted(labels)), coordinate_order=digest(sorted(coords)))


def run(base, tag, uid, mode, folder, names):
    full = filename(base, tag, "full", uid, "B", 200)
    mro = json.loads(full.read_bytes())["projection"]["shape"]["mro"]
    obs = reference(base, uid, mode, mro, folder)
    origin = filename(base, tag + "_scores", mode, uid, "B", 200)
    for path in sorted(origin.parent.glob("*.json")):
        if names and path.stem not in names:
            continue
        score = json.loads(path.read_bytes())
        keys = mode, uid, score["label"], score["k"]
        assert path == filename(base, tag + "_scores", *keys)
        dest = filename(base, tag + "_proof", *keys)
        row = json.loads(filename(base, tag, *keys).read_bytes())
        record = extract(row, score, obs)
        use(dest, record)
        print(*keys, "guards", record["execution"]["metrics"]["guards"],
              "owners", record["execution"]["proof"]["owners"], flush=True)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 6:
        raise SystemExit("Use STAGING TAG UID MODE TYPE_FOLDER [STEM ...]")
    run(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4], Path(sys.argv[5]), sys.argv[6:])
