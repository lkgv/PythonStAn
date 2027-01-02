"""Matched work accounting. Inputs and nested operations remain distinguishable."""

from __future__ import annotations

from collections import Counter

from pythonstan.tcb_core.options import ContractKind


def legacy(r):
    used = r.get("legacy_used", 0)
    assert 0 <= used <= len(r["queries"])
    selected = r["queries"][:used]
    requests = [q for q in selected if q[1] != ContractKind.PROPERTY.value]
    assert not r.get("exhaustive_property") or len(requests) == used
    return dict(
        legacy_delivered=used,
        legacy_nonproperty=len(requests),
        legacy_members=sum(len(q[-1]) for q in requests),
    )


def _offers(costs, expected):
    groups = sum(r[0] for r in costs.values())
    members = sum(r[1] for r in costs.values())
    assert all(0 <= r[0] <= r[1] for r in costs.values())
    assert members == expected
    return groups, members


def _properties(m):
    k = m["test_counts"]
    total = m["property_candidates_attempted"]
    primary = k.get("property_primary_attempts", 0)
    extra = k.get("property_extension_attempts", 0)
    directed = m["property_directed_attempts"]
    assert total == m["property_candidates_admitted"] + m["property_candidates_refused"]
    assert total == primary + extra and 0 <= directed <= extra
    costs = {
        j: k.get("property_" + j + "_check_ns", 0) for j in ("primary", "enumerated", "directed")
    }
    assert sum(costs.values()) <= m["property_cpu_ns"] <= m["contracts_cpu_ns"]
    return dict(
        property=total,
        primary=primary,
        extension=extra,
        directed=directed,
        enumerated=extra - directed,
        refusals=m["property_candidates_refused"],
        property_accepted=m["property_candidates_admitted"],
        primary_cpu=costs["primary"] / 1e9,
        enumeration=costs["enumerated"] / 1e9,
        directed_cpu=costs["directed"] / 1e9,
        extension_cpu=(costs["directed"] + costs["enumerated"]) / 1e9,
    )


def economics(d):
    """Historical work, broader requests and separate CPU, never a sum over timers."""
    m = d["metrics"]
    z = m["allchecks"]
    seq = _properties(m)
    groups, offers = _offers(m["costs"], m["choices"])
    extra, expansion = _offers(m["expanded_costs"], m["expanded"])
    assert d["arm"] == "OpenScan" or not (expansion or m["expanded_added"])
    assert z.get("expansion_new_open", 0) == m["expanded_added"]
    assert len(d["sets"]["exported"]) == d["views"]["Production"]["values"]["exported"]
    assert groups + m["legacy_delivered"] == m["contracts"]
    calls = m["attempts"]
    aliases = z.get("alias_attempts", 0)
    initializers = z.get("init_application_attempts", 0)
    core = calls + seq["property"]
    total = core + offers + expansion
    authority = m["support_audit"]["authority"]
    kinds = Counter(r["form"] for r in authority)
    assert set(kinds) <= {"instance", "class"}
    assert len(authority) == sum(m["proofs"].values())
    return dict(
        **seq,
        checks=calls,
        commits=m["admissions"],
        groups=groups + extra,
        offers=offers + expansion,
        primary_offers=offers,
        expanded=expansion,
        expanded_cpu=z.get("expanded_cpu_ns", 0) / 1e9,
        expanded_endpoints=m["expanded_added"],
        alias_checks=aliases,
        alias_refused=z.get("alias_refused", 0),
        alias_steps=z.get("alias_backsteps", 0),
        alias_cpu=z.get("alias_cpu_ns", 0) / 1e9,
        init_checks=initializers,
        init_refused=z.get("init_application_refused", 0),
        init_cpu=z.get("init_application_cpu_ns", 0) / 1e9,
        proof_checks=seq["property"] + aliases,
        legacy=m["legacy"],
        legacy_nonproperty=m["legacy_nonproperty"],
        legacy_members=m["legacy_members"],
        offered_total=total,
        queries_total=core + groups + extra,
        extended_total=total + m["legacy_nonproperty"] + aliases + initializers,
        exact_events=sum(m["credits"].values()),
        instance_receipts=kinds["instance"],
        class_receipts=kinds["class"],
        requested_receipts=sum(r["request"] is not None for r in authority),
        process_cpu=m["process_cpu"],
        solver=m["solver"],
        raw_cpu=m["cpu"],
        contracts=m["contracts_cpu_ns"] / 1e9,
        property_cpu=m["property_cpu_ns"] / 1e9,
        witness_cpu=z.get("cpu_ns", 0) / 1e9,
        search=z.get("producer_cpu_ns", 0) / 1e9,
    )
