"""Publish separate reservations, deliveries, visits, internal counters and clocks."""

from __future__ import annotations

from collections import Counter

from scripts.s3.s6d23_review import common as c

METERS = [
    "mixed",
    "active",
    "shortcut",
    "selected",
    "proof_writes",
    "linked_sites",
    "linked_exports",
    "ir",
    "scopes",
    "packages",
    "watchdog",
    "truncated",
    "outside",
    "eligible",
    "deadline",
    "local_ms",
    "scheduled",
    "visited",
    "interpreted",
    "oversize",
    "property_sites_examined",
    "property_shape_refused",
    "property_unique_candidates",
    "property_unique_admitted",
    "legacy_delivered",
]
NESTED = [
    "argument_checks",
    "operator_attempts",
    "operator_replays",
    "operator_bind_checks",
    "family_source_binder_attempts",
    "family_target_binder_attempts",
    "family_binder_attempts",
    "carrier_target_binder_attempts",
    "accessor_binder_checks",
    "access_argument_checks",
    "demand_attempts",
    "demand_argument_checks",
    "producer_attempts",
    "ctor_binders",
    "alias_checks",
]
WITNESS = [
    "alias_candidates",
    "alias_enumerated",
    "alias_admitted",
    "alias_uses",
    "alias_producers",
    "alias_bindings",
    "alias_paths",
    "alias_prefix_checked",
    "alias_prefix_passed",
    "alias_earlier_exit",
    "alias_unproved_prefix",
    "init_application_candidates",
    "init_application_unentered",
    "init_application_deferred",
    "init_application_admitted",
    "init_application_entries",
    "init_application_binds",
    "init_driver_candidates",
    "init_driver_paths",
    "init_driver_prefixes",
    "init_driver_feasible",
    "init_driver_earlier_exit",
    "init_driver_unproved_prefix",
    "init_driver_confirmed",
]
FIXPOINT = [
    "direct_attempts",
    "registry_attempt",
    "decorated_entries_checked",
    "physical_site_attempt",
    "physical_chain_attempt",
    "demand_property_attempt",
    "property_primary_refused",
    "property_extension_refused",
]


def visits(raw, work):
    checks = Counter()
    outcomes = Counter()
    distinct = set()
    accepted = set()
    for site, phase, result, times in raw["property_visits"]:
        assert phase in ("primary", "directed", "enumerated")
        assert type(times) is int and times > 0
        checks[phase] += times
        outcomes[phase] += times * int(result == "refused")
        distinct.add(site)
        if result != "refused":
            accepted.add(site)
    assert len(distinct) == raw["property_unique_candidates"]
    assert len(accepted) == raw["property_unique_admitted"]
    assert sum(outcomes.values()) == work["refusals"]
    assert all(work[k] == checks[k] for k in ("primary", "directed", "enumerated"))
    assert sum(checks.values()) == work["property"]
    return {f"visit_{k}_refused": outcomes[k] for k in ("primary", "directed", "enumerated")}


def units(queries, families):
    """Recount the signed queue in delivery order, before admission and deduplication."""
    offset = 0
    total = 0
    for family, (groups, charged) in families.items():
        assert type(groups) is int and type(charged) is int and 0 <= groups <= charged
        members = queries[offset : offset + groups]
        assert len(members) == groups
        if family in ("mix06", "sketch05"):
            assert charged == sum(len(q[-1]) for q in members)
        else:
            assert charged == groups
        total += charged
        offset += groups
    assert offset == len(queries)
    return total


def raw_work(raw, w):
    """Check the recorded work against the raw boundary lists, queries and clocks."""
    domain = raw["domain"]
    assert w["checks"] == len(raw["attempts"]) == domain["attempts"]
    assert w["commits"] == len(raw["admissions"]) == domain["inserted"]
    assert c.digest(raw["attempts"]) == domain["incoming"]
    assert c.digest(raw["admissions"]) == domain["support"]
    remaining = iter(raw["attempts"])
    assert all(accepted in remaining for accepted in raw["admissions"])
    used = raw.get("legacy_used", 0)
    assert 0 <= used <= len(raw["queries"])
    primary = raw["queries"][used:]
    extra = raw["expanded_queries"]
    assert w["groups"] == len(primary) + len(extra)
    assert w["primary_offers"] == units(primary, raw["auxiliary"]) == raw["witness_offers"]
    assert w["expanded"] == units(extra, raw["expanded"]) == raw["expanded_offers"]
    assert w["solver"] == raw["solver_cpu_ns"] / 1e9
    assert w["raw_cpu"] == raw["cpu_ns"] / 1e9
    assert w["process_cpu"] == raw["process_ns"] * 1e-9


def costs(raw, score):
    from scripts.s3.coupled_report.evaluate import measures
    from scripts.s3.coupled_report.meter import economics

    m = score["metrics"]
    assert measures(raw) == m
    w = economics(score)
    assert score["work"] == w
    raw_work(raw, w)
    out = {k: v for k, v in w.items() if k != "legacy"}
    out.update(visits(raw, w))
    out.update({k: m[k] for k in METERS})
    seeds, requests, members = w["legacy"] or (0, 0, 0)
    out.update(
        quota_seeds=seeds,
        quota_legacy=requests,
        quota_legacy_members=members,
        delivered_groups=m["legacy_delivered"] + w["groups"],
        local_deferred=(m["local_budget"] or {}).get("deferred", 0),
        local_cpu=m["local_cpu_ns"] / 1e9 if raw["schedule"] is not None else 0.0,
        elapsed=m["elapsed"],
        exhausted=int(m["exhausted"]),
        settled=int(m["settled"]),
        commit_cpu=m["commit_cpu_ns"] / 1e9,
        propagate_cpu=m["propagate_cpu_ns"] / 1e9,
    )
    z = m["allchecks"]
    out.update({k: z.get(k, 0) for k in WITNESS})
    out.update({"inner_" + k: m["test_counts"].get(k, 0) for k in FIXPOINT})
    out.update({"primary_" + k: z.get(k, 0) for k in NESTED})
    out.update({"expanded_" + k: z.get("expanded_" + k, 0) for k in NESTED})
    out["init_uninstalled"] = (
        w["init_checks"] - w["init_refused"] - out["init_application_admitted"]
    )
    assert out["init_uninstalled"] >= 0
    assert out["init_application_candidates"] == (
        out["init_checks"] + out["init_application_unentered"] + out["init_application_deferred"]
    )
    assert out["alias_checks"] == out["alias_admitted"] + out["alias_refused"]
    assert out["inner_property_primary_refused"] == out["visit_primary_refused"]
    assert out["inner_property_extension_refused"] == (
        out["visit_directed_refused"] + out["visit_enumerated_refused"]
    )
    return out
