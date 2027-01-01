"""Supplementary verification and cost contrasts over the published S2R receipts.

This reader has no solver, provider or checkout inputs. Counts of verification
visits can exceed the number of candidate sites because later solve phases revisit
previously seen sites. Evidence is reported by treatment, then by matched pair.
"""
from __future__ import annotations

import sys
from collections import Counter

from scripts.v31.s3_graph import included
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import collect, emit

BASES = ("P0", "NoV", "-V", "L", "Scan")
PAIRINGS = (("NoV", "-V"), ("-V", "L"), ("NoV", "L"), ("-V", "Scan"), ("L", "Scan"))
KINDS = ("PropertyInvocation", "FieldInvocation", "CachedInvocation")


def directed(rec):
    visited, checks = set(), Counter()
    for site, decision, reason, n in rec["directions"]:
        assert decision in {"verified", "refused"} and n > 0 and reason
        visited.add(site)
        checks[decision] += n
    return visited, checks


def properties(arm):
    rec, values = arm["execution"], arm["measures"]
    visited, checks = directed(rec)
    attempts = values["property_candidates_attempted"]
    approved = values["property_candidates_admitted"]
    refused = values["property_candidates_refused"]
    assert attempts == approved + refused
    assert sum(checks.values()) == values["property_directed_attempts"]
    assert checks["verified"] <= approved and checks["refused"] <= refused
    assert len(visited) <= values["property_unique_candidates"] <= attempts
    assert 0 <= values["property_unique_admitted"] <= approved
    assert values["property_cpu_ns"] <= values["contracts_cpu_ns"]
    proof = rec["proof"]
    owners = {k: v for k, v in proof["owners"].items() if k.endswith(KINDS)}
    return dict(
        examined=values["property_sites_examined"], shape_refused=values["property_shape_refused"],
        candidates=attempts, refused=refused, admitted=approved,
        unique_candidates=values["property_unique_candidates"],
        unique_admitted=values["property_unique_admitted"], directed_sites=len(visited),
        directed_refused=checks["refused"], directed_admitted=checks["verified"],
        writes=values["proof_writes"], property_writes=sum(owners.values()),
        requested_writes=sum(n for k, n in owners.items() if k.startswith("Requested")),
        structural_writes=sum(n for k, n in owners.items() if k.startswith("Structural")),
        enumerated_writes=sum(n for k, n in owners.items() if k.startswith("Enumerated")),
        revoked=proof["revoked"], live_dispatches=len(proof["linked"]),
        contract_queries=values["contracts"], guards=rec["metrics"]["guards"],
        property_cpu_ns=values["property_cpu_ns"], contracts_cpu_ns=values["contracts_cpu_ns"],
        commit_cpu_ns=values["commit_cpu_ns"], propagation_cpu_ns=values["propagate_cpu_ns"],
        solver_cpu_s=values["solver"], through_export_s=values["cpu"], total_cpu_s=values["total"],
    )


def costs(groups):
    for group in groups:
        for row in group["arms"]:
            if row["k"] == 200 and row["label"] in BASES:
                yield dict(uid=row["uid"], mode=row["mode"], arm=row["label"], **properties(row))


def matched(a, b):
    """Verify pairing from the frozen commitments before interpreting differences."""
    assert a["inputs"] == b["inputs"]
    assert a["label_order"] == b["label_order"] and a["coordinate_order"] == b["coordinate_order"]
    assert a["signatures"]["selection_plan"] == b["signatures"]["selection_plan"]
    assert a["execution"]["schedule"]["plan"] == b["execution"]["schedule"]["plan"]
    assert a["execution"]["schedule"]["ordered"] == b["execution"]["schedule"]["ordered"]
    assert a["k"] == b["k"] == 200
    before, after = properties(a), properties(b)
    differences = {k + "_delta": round(after[k] - v, 9) for k, v in before.items()}
    for view, left in a["views"].items():
        right = b["views"][view]
        assert left["sites"]["layout"] == right["sites"]["layout"]
        assert left["values"]["labels"] == right["values"]["labels"]
        gain = set(right["hits"]["joint"]) - set(left["hits"]["joint"])
        loss = set(left["hits"]["joint"]) - set(right["hits"]["joint"])
        backed = gain & set(right["hits"]["linked"])
        yield dict(uid=b["uid"], mode=b["mode"], view=view, control=a["label"], arm=b["label"],
                   **differences, joint_gained=len(gain), joint_lost=len(loss),
                   joint_delta=len(gain)-len(loss), new_joint_with_support=len(backed),
                   **quality(a, b, view))


def links(row, view):
    uid = row["uid"]
    return {(site, caller, target) for family, site, caller, target, _ in row["execution"]["proof"]["linked"]
            if family.endswith(KINDS) and included(uid, view, caller) and included(uid, view, target)}


def quality(a, b, view):
    before, after = links(a, view), links(b, view)
    left, right = a["views"][view], b["views"][view]
    site_edges = {(u, v) for _, u, v in after} - {(u, v) for _, u, v in before}
    first, last = [set(x["sites"]["mono"]) for x in (left, right)]
    mono = last - first
    return dict(property_dispatch_gain=len(after-before), property_dispatch_loss=len(before-after),
                new_property_pairs=len(site_edges), property_pairs_after=len({(u, v) for _, u, v in after}),
                mono_gain=len(mono), mono_loss=len(first-last), mono_delta=len(last)-len(first),
                new_mono_with_property=len(mono & {i for i, _, _ in after}),
                closed_delta=right["values"]["closed"] - left["values"]["closed"],
                exact_hit_delta=right["values"]["exact_hits"]-left["values"]["exact_hits"],
                linked_hit_delta=right["values"]["linked_hits"]-left["values"]["linked_hits"],
                expression_linked_delta=right["values"]["expression_linked"]-left["values"]["expression_linked"])


def effects(groups):
    for group in groups:
        index = {r["label"]: r for r in group["arms"] if r["k"] == 200}
        for left, right in PAIRINGS:
            if right == "Scan" and group["uid"] not in PANEL:
                continue
            yield from matched(index[left], index[right])


def blocks(groups):
    for g in groups:
        arm, = [r for r in g["arms"] if r["k"] == 200 and r["label"] == "L"]
        by = Counter()
        sites = {}
        for site, outcome, reason, count in arm["execution"]["directions"]:
            by[outcome, reason] += count
            sites.setdefault((outcome, reason), set()).add(site)
        for key in sorted(by):
            yield dict(uid=g["uid"], mode=g["mode"], outcome=key[0], location=key[1],
                       visits=by[key], sites=len(sites[key]))


def scan_equality(groups):
    for g in groups:
        if g["uid"] not in PANEL:
            continue
        roles = {r["label"]: r for r in g["arms"] if r["k"] == 200}
        a, b = roles["L"], roles["Scan"]
        assert a["inputs"] == b["inputs"]
        equal = {key: int(value == b["signatures"][key]) for key, value in sorted(a["signatures"].items())}
        assert equal["roles_plan"] and equal["selection_plan"]
        assert a["execution"]["schedule"]["plan"] == b["execution"]["schedule"]["plan"]
        yield dict(uid=g["uid"], mode=g["mode"], **equal, identical_views=int(a["views"] == b["views"]),
                   compare=a["receipt"], scan=b["receipt"])


def release(groups, build):
    cost = list(costs(groups))
    changes = list(effects(groups))
    assert len(cost) == 78 and len(changes) == 99
    emit("property_costs", cost, build)
    emit("scan_equality", scan_equality(groups), build)
    emit("property_contrasts", changes, build)
    data = list(blocks(groups))
    if data:
        emit("property_verdicts", data, build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build once, or no arguments for replay")
    release(collect(), bool(sys.argv[1:]))
