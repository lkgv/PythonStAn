"""Validate both levels of search at the original native use site.

Search events are nonexclusive over time. A successful check need not become
an owned link. Recover final, open use-site evidence from settled publication.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
import sys

from scripts.s3 import bridge, clocks, sprint_plan, sprint_records, study_hosts, study_results
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import emit, read

FILE = PUB / "scale3_s6c_search.json"
PHASES = ("stage1", "directed", "enumerated")
VERDICTS = ("refused", "verified")


def load_private(base, arms):
    inputs = base / "s6c_search"
    assert {p.stem for p in inputs.glob("*.json")} == {k.replace(":", "_") for k in arms}
    return {k: read(inputs / (k.replace(":", "_") + ".json")) for k in sorted(arms)}


def directed(record):
    return Counter({(site, verdict, reason.split(".")[-1]): count
                    for site, verdict, reason, count in record["execution"]["directions"]})


def checks(row, audit, *, recovered=0):
    counts, costs, unique, yes = Counter(), Counter(), set(), set()
    visits, events = Counter(), set()
    for tier, site, verdict, reason, count in audit["events"]:
        assert tier in PHASES and verdict in VERDICTS and type(count) is int and count > 0
        assert (tier, site, verdict, reason) not in events
        events.add((tier, site, verdict, reason))
        counts[tier, verdict] += count
        unique.add(site)
        if verdict == "verified":
            yes.add(site)
        if tier == "directed":
            visits[site, verdict, reason.split(".")[-1]] += count
    assert visits == directed(row)
    for tier, ns in audit["cpu_ns"].items():
        assert tier in PHASES and ns >= 0
        costs[tier] += ns
    m = bridge.properties(row)
    assert (len(unique), len(yes)) == (m["unique_candidates"], m["unique_admitted"])
    assert counts.total() == m["candidates"]
    assert sum(counts[t, "refused"] for t in PHASES) == m["refused"]
    assert sum(counts[t, "verified"] for t in PHASES) == m["admitted"]
    assert costs.total() <= m["property_cpu_ns"] <= m["contracts_cpu_ns"]
    result = {}
    for prefix in PHASES:
        tried = sum(counts[prefix, k] for k in VERDICTS)
        assert bool(tried) == bool(costs[prefix])
        result.update({prefix + "_attempts": tried, prefix + "_cpu_ns": costs[prefix]})
        result.update({prefix + "_" + k: counts[prefix, k] for k in VERDICTS})
    assert row["label"] == "L" or not result["directed_attempts"]
    assert row["label"] == "Scan" or not result["enumerated_attempts"]
    result["extension_attempts"] = result["directed_attempts"] + result["enumerated_attempts"]
    result["extension_cpu_ns"] = costs["directed"] + costs["enumerated"]
    # Only D can recover a previously rejected shape. These visits also
    # have to appear as an extension event with a paid CPU interval.
    assert type(recovered) is int and 0 <= recovered <= m["shape_refused"]
    assert recovered == audit.get("branches", {}).get("demand_shape_confirmed", 0)
    assert result["extension_attempts"] <= result["stage1_refused"] + recovered
    return result


def final_uses(row, audit):
    observed = Counter()
    raw_links = Counter()
    per_site = defaultdict(set)
    routed, via = set(), set()
    for owner, site, _, _, _ in row["execution"]["proof"]["linked"]:
        if owner.endswith(bridge.KINDS) and owner.startswith(("Requested", "Enumerated")):
            raw_links[site, owner] += 1
    for site, owner, receiver, target, dependencies, split, parents in audit["positive"]:
        assert min(receiver, target, dependencies) >= 1 and parents >= 0
        assert isinstance(split, bool) and owner.endswith(bridge.KINDS)
        assert owner.startswith(("Requested", "Enumerated"))
        assert owner.startswith("Requested") == (row["label"] == "L")
        outcome = row["views"].get("All", row["views"]["Production"])
        assert site not in outcome["sites"]["mono"] and site not in outcome["sites"]["closed"]
        observed[site, owner] += 1
        per_site[site].add(owner)
        if split:
            routed.add(site)
        if parents:
            via.add(site)
    # An open owner can be present while a binding fails to reach publication.
    # Only actual linked records count toward proof-attributed effect.
    assert raw_links <= observed
    return dict(open_uses=observed.total(), open_sites=len(per_site),
                split_entry_sites=len(routed), dependent_sites=len(via), open_export_links=raw_links.total(),
                open_unlinked=observed.total() - raw_links.total())


def details(arms, archive, files):
    assert arms.keys() == archive.keys() == files.keys()
    for key, row in sorted(arms.items()):
        data = archive[key]
        assert data["cell"] == key == clocks.name(row)
        assert data["file"] == files[key]["file_sha256"]
        yield dict(uid=row["uid"], mode=row["mode"], arm=row["label"], receipt=row["receipt"],
                   **checks(row, data), **final_uses(row, data))


def reasons(arms, data):
    for key, row in sorted(arms.items()):
        counts, sites = Counter(), defaultdict(set)
        for tier, site, verdict, reason, n in data[key]["events"]:
            counts[tier, verdict, reason] += n
            sites[tier, verdict, reason].add(site)
        for (tier, verdict, reason), n in sorted(counts.items()):
            yield dict(uid=row["uid"], mode=row["mode"], arm=row["label"],
                       tier=tier, verdict=verdict, reason=reason, checks=n,
                       unique_sites=len(sites[tier, verdict, reason]))


def release(base=None):
    tag = "s6c"
    spec = sprint_plan.check()
    data = sprint_records.groups(tag)
    arms = study_results.cells(data)
    if base:
        use(FILE, load_private(base, arms))
    raw = read(FILE)
    files = read(PUB / "scale3_s6c_clocks.json")
    emit("s6c_search_tiers", details(arms, raw, files), bool(base))
    emit("s6c_search_outcomes", reasons(arms, raw), bool(base))
    study_hosts.materialize(tag, base, spec, data)
    print("Verification audit", len(raw), "cells", digest(raw))


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or args and (len(args) != 2 or args[0] != "--build"):
        raise ValueError("Use --build STAGING or no arguments")
    release(Path(args[1]) if args else None)
