"""Materialize paired interventions. The decision panel has no dynamic input."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.options import ContractKind, ContractQuery, FixpointPlan, SemanticRole
from pythonstan.untrusted_llm.planned_seed import PlannedSeed, Selection
from scripts.v3.arms import configuration
from scripts.v31.fp_decisions import load
from scripts.v31.fp_directory import Directory, LOCK, read
from scripts.v31.fp_domain import digest
from scripts.v31.fp_matrix import MAIN, SENSITIVITY, LIMIT
from scripts.v31.fp_prepare import index
from scripts.v31.native_arms import RolePolicy


def roles(d, ballots):
    base = {q: ticket.role for q, ticket in d.policy.items()}
    static = {r.name.lower(): r for r in SemanticRole}
    native = {q: static[r] for q, r in base.items() if r in static}
    local = {}
    for q, v in ballots.items():
        if v == "KEEP":
            continue
        role = SemanticRole(v)
        assert q in base
        native[q] = role
        if role is SemanticRole.HUB:
            local[q] = "loop" if base[q] == "loop" else "router"
        else:
            local[q] = role.name.lower()
    advisor = RolePolicy(base, local)
    joint = {q: (r, native[q].value if q in native else None)
             for q, r in advisor.roles.items()}
    advisor.roles.update({"src." + q: v for q, v in list(advisor.roles.items())})
    return advisor, tuple(sorted(native.items())), joint


def query(t, vote):
    if t["kind"] == "sentinel":
        caller, = t["related"]
        return ContractQuery(t["scope"], ContractKind.SENTINEL, vote["formal"],
                             (caller, str(vote["index"]), vote["sentinel"]))
    return ContractQuery(t["scope"], ContractKind(t["kind"]), t["subject"],
                         tuple(vote["members"]))


def proposals(arm, tasks, decisions):
    ballots, sites, queries = {}, {}, []
    if arm not in ("P0", "C0", "first"):
        for row in tasks:
            vote = decisions[row["request"]]
            if "scopes" in row:
                if arm != "-A":
                    assert not ballots.keys() & vote["votes"].keys()
                    ballots.update(vote["votes"])
            elif "site" in row:
                if arm != "-O":
                    assert row["site"] not in sites
                    sites[row["site"]] = vote
            elif arm != "-V" and vote["reason"] == "request":
                queries.append(query(row["task"], vote))
    return ballots, sites, tuple(queries)


def selections(d, arm, votes, library):
    if votes:
        assert votes.keys() == d.open.keys()
    for key, t in d.open.items():
        vote = votes.get(key)
        if arm == "first":
            targets, reason = t.choices[:1], "first"
        elif vote is None or (arm == "refill" and vote["reason"] == "active abstention"):
            targets, reason = (d.static[key]["selected"],), "static"
        else:
            targets, reason = tuple(vote["targets"]), vote["reason"]
        # Preserve the reservation even when a member is outside this input.
        if library and not all(t in d.index.defs for t in targets):
            targets, reason = (), "outside library"
        yield Selection(t.site, targets, reason=reason)


def build(d, arm, tasks, decisions, *, library=False):
    assert arm in MAIN[2:] + SENSITIVITY
    ballots, votes, queries = proposals(arm, tasks, decisions)
    advisor, native, joint = roles(d, ballots)
    plan = FixpointPlan(roles=native, queries=queries, split_provenance=arm != "shared")
    cfg = configuration("H", LIMIT)
    cfg = replace(cfg, pointer=replace(cfg.pointer, fixpoint=plan))
    choices = list(selections(d, arm, votes, library))
    selection = [(r.call.site, r.targets, r.reason) for r in choices]
    injector = PlannedSeed(
        d.index, choices, limit=LIMIT, fallback=True, skip_unbound=True,
        reflective_cues=getattr(d, "cues", None),
    )
    requested = [(q.scope, q.kind.value, q.subject, q.members) for q in queries]
    return cfg, injector, advisor, dict(
        roles_sha256=digest(joint), selection_sha256=digest(selection),
        queries_sha256=digest(requested), queries=requested, selection=selection,
        native_roles=Counter(r.value for _, r in native), ballots=Counter(ballots.values()),
        split=plan.split_provenance, stage_one=plan.stage_one,
    )


def dev_config(uid, arm, root, mode):
    spec = index()["projects"][str(uid)]
    if mode == "full":
        d = read(uid)
        assert d.index.digest == spec["source"] == Lens(root, non_test=False).digest
    else:
        assert mode == "library"
        # Reuse the signed *offer list*, never the full graph or a test module.
        # Recompute topology and bindings over only the independent library root.
        saved = json.loads(LOCK.read_text())[str(uid)]["directory"]
        d = Directory(root, (), dict(saved, full=saved["production"]))
        assert d.index.digest == d.prod.digest == saved["production"]
        assert d.static == {r["key"]: r["static"] for r in saved["rows"]}
    decisions = {} if arm in ("P0", "C0", "first") else load()
    return build(d, arm, spec["rows"], decisions, library=mode == "library")
