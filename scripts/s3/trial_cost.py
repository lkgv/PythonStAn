"""Reconcile the outer verifier meter, secondary branches and live links.

Each extension visit has its usual cost. Internal work is reported separately.
No atom, name or project id is required to check the conservation relations.
"""

from __future__ import annotations

from collections import Counter

from scripts.s3 import trial_matrix as trial

PRODUCERS = (
    "member",
    "field",
    "slot",
    "super",
    "registry",
    "namespace",
    "factory",
    "copy",
    "component",
)
FIELDS = (
    "binding_confirmed",
    "binding_obtained",
    "call_checked",
    "call_refused",
    "caller_limit",
    "copy_witness",
    "descriptor_checked",
    "descriptor_refused",
    "staticmethod_bound",
    "classmethod_bound",
    "explicit_carrier",
    "factory_witness",
    "field_witness",
    "formal_witness",
    "link_attempt",
    "link_bound",
    "initializer_checked",
    "initializer_confirmed",
    "initializer_refused",
    "link_ready",
    "link_refused",
    "link_selected",
    "missing_host",
    "module_witness",
    "no_incoming",
    "no_receiver",
    "off_direction",
    "owner_resolved",
    "predecessor_attempt",
    "predecessor_verified",
    "producer_attempt",
    "producer_refused",
    "redundant",
    "resubmitted",
    "retracted",
    "registry_witness",
    "relay_fallback",
    "relay_witness",
    "route_attempt",
    "route_limit",
    "route_ready",
    "route_refused",
    "shape_attempt",
    "shape_confirmed",
    "shape_refused",
    "site_attempt",
    "super_witness",
    "unbound_argument",
    "verified",
    "weak_witness",
    "with_receiver",
)


def fields():
    return (*FIELDS, *(p + op for p in ("try_", "found_") for op in PRODUCERS))


def flow(counts):
    assert set(counts) <= set(fields())
    assert all(type(v) is int and v >= 0 for v in counts.values())
    d = Counter(counts)
    assert d["resubmitted"] <= d["retracted"]
    assert d["shape_attempt"] == d["shape_confirmed"] + d["shape_refused"]
    assert d["predecessor_verified"] <= d["predecessor_attempt"] <= 2 * d["missing_host"]
    assert d["site_attempt"] == d["with_receiver"] + d["no_receiver"]
    assert d["call_refused"] <= d["call_checked"] <= 12 * d["site_attempt"]
    assert d["initializer_confirmed"] + d["initializer_refused"] == d["initializer_checked"]
    assert d["initializer_checked"] <= 4 * d["call_checked"]
    assert d["initializer_confirmed"] <= d["call_checked"]
    assert d["binding_confirmed"] <= d["binding_obtained"] <= 12 * d["call_checked"]
    assert d["binding_confirmed"] <= 12 * d["site_attempt"]
    assert d["route_ready"] + d["route_refused"] == d["route_attempt"]
    assert d["route_ready"] <= d["owner_resolved"] <= d["route_attempt"] <= 4 * d["with_receiver"]
    assert d["route_ready"] <= d["producer_attempt"] <= len(PRODUCERS) * d["route_ready"]
    assert sum(d["try_" + p] for p in PRODUCERS) == d["producer_attempt"]
    for op in PRODUCERS:
        assert d["found_" + op] <= d["try_" + op] <= d["route_ready"]
    found = sum(d["found_" + p] for p in PRODUCERS)
    assert found + d["producer_refused"] == d["producer_attempt"]
    assert found <= d["link_attempt"] <= 4 * found
    assert d["descriptor_checked"] <= d["link_attempt"]
    assert (
        d["descriptor_checked"]
        == d["descriptor_refused"] + d["staticmethod_bound"] + d["classmethod_bound"]
    )
    assert d["link_ready"] + d["link_refused"] + d["redundant"] == d["link_attempt"]
    assert d["link_selected"] + d["off_direction"] + d["redundant"] == d["link_bound"]
    assert (
        d["verified"]
        <= d["link_ready"]
        <= d["link_selected"]
        <= d["link_bound"]
        <= d["link_attempt"]
    )
    assert d["predecessor_verified"] <= d["verified"] <= d["with_receiver"]
    assert d["off_direction"] <= d["link_refused"]
    return {k: d[k] for k in fields()}


def reconcile(tag, row, search):
    from scripts.s3 import sprint_search

    assert tag in trial.TAGS
    assert search["cell"] == f"{row['uid']}:{row['mode']}:{row['label']}:200"
    branches = search["branches"]
    assert all(k.startswith("demand_") for k in branches)
    assert not branches or tag in trial.OFFLINE
    d = flow({k.removeprefix("demand_"): v for k, v in branches.items()})
    audit = sprint_search.checks(row, search, recovered=d["shape_confirmed"])
    positive = sprint_search.final_uses(row, search)
    n = audit["extension_attempts"]
    assert d["shape_confirmed"] <= n
    assert d["shape_attempt"] <= row["measures"]["property_shape_refused"]
    assert d["predecessor_attempt"] <= audit["directed_attempts"]
    assert d["verified"] <= audit["directed_verified"] + audit["enumerated_verified"]
    assert d["site_attempt"] <= n
    assert not d["off_direction"] or row["label"] == "L"
    if tag == "s6dn":
        assert not branches and not n
    return dict(**audit, **positive, **{"demand_" + k: v for k, v in d.items()})
