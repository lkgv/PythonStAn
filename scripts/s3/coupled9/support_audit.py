"""Post-solve cross-checks for support, physical ingress and authority.

This recorder has no access to the dynamic labels or the requested frontiers.
The unchanged native graph supplies every pair score. Primary diagnostics
separate nested calls from the expression they implement.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from scripts.v31.native import canonical
from scripts.v31.s3_project import key

from pythonstan.tcb_core.gates import witness_publication_v31 as publication
from pythonstan.tcb_core.global_base.call_support_v31 import duplicate_support


def _site(row, group):
    exact, weak = set(), set()
    for edge in group:
        target = canonical(key(edge)[1])
        (exact if edge.provenance == "Exact" else weak).add(target)
    # Only exact physical duplicates may be shadowed. A canonical-name
    # collision surviving native comparison must still block Mono.
    return dict(
        exact=sorted(exact),
        heuristic=sorted(weak),
        mono=bool(row["closed"] and len(exact) == 1 and not weak),
    )


def _projection(s, projection):
    journal = s.raw_call_edges_by_statement()
    visible = s.call_edges_by_statement()
    primary = s.call_targets_by_statement()
    redundant = duplicate_support(s)
    nested = frozenset(s.call_effects_by_statement())
    assert set(primary) <= set(visible) <= set(journal)
    assert set(journal) - set(visible) <= redundant
    assert set(visible) - set(primary) <= nested
    assert set(s.call_edges()) == {e for _, e in visible}
    changed = {site for site, _ in set(journal) - set(primary)}
    ledger = {}
    by_site = [defaultdict(set) for _ in range(3)]
    for index, source in zip(by_site, (journal, visible, primary), strict=True):
        for site, edge in source:
            if site in changed:
                index[site].add(edge)
    for row in projection["sites"]:
        site = row["stmt"]
        if site not in changed:
            continue
        raw, all_calls, direct = [_site(row, index[site]) for index in by_site]
        assert all(all_calls[k] == row[k] for k in all_calls)
        assert set(direct["exact"]) <= set(raw["exact"])
        ledger[str(site)] = dict(journal=raw, visible=all_calls, direct=direct)
    counts = Counter()
    for change in ledger.values():
        for view, entry in change.items():
            counts[view + "_mono"] += int(entry["mono"])
    return dict(
        projection_basis="visible",
        journal=len(journal),
        visible=len(visible),
        direct=len(primary),
        changed=ledger,
        duplicate=len(redundant),
        nested=len(nested),
        counts=counts,
        duplicate_sites=sorted({site for site, _ in redundant}),
        nested_sites=sorted({site for site, _ in nested}),
    )


def _authority(s):
    batch = publication.current(s)
    records = []
    if batch is not None:
        for c in batch.certificates:
            event = c.event
            origin = event.proof
            allocation = s._intern.get_atom(event.receiver.ident)
            assert c.current(s) and c.frame_current(s)
            if event.receiver.form == "class":
                # A call to an exact class establishes a constructor hook.
                # It never supplies an allocated *instance* to a later use.
                assert origin.allocation is None
                assert (event.site, event.receiver.cls) in c.allocation
            else:
                assert event.receiver.form == "instance"
                assert allocation.alloc_stmt_id == origin.allocation
                assert origin.allocation is not None and origin.allocation >= 0
                assert (origin.allocation, allocation.class_qualname) in c.allocation
            assert any(
                i == origin.anchor and val.v_exact.contains(event.receiver.ident)
                for i, val in c.inputs
            )
            records.append(
                dict(
                    site=event.site,
                    family=c.family,
                    host=event.host,
                    target=event.target,
                    atom=event.receiver.ident,
                    anchor=origin.anchor,
                    form=event.receiver.form,
                    creation=[i for i, _ in c.allocation],
                    alloc_stmt_id=origin.allocation,
                    request=origin.request,
                    frames=c.frames,
                    watched=len(c.inputs),
                    hashes=len(c.fingerprint.ast_hashes),
                    driver=c.driver.owner.scope_id if c.driver else None,
                )
            )
    return records


def audit(s, projection):
    before = s.settled_publication()
    assert before is not None
    data = _projection(s, projection)
    data["authority"] = _authority(s)
    assert s.settled_publication() is before
    return data


def state_digest(s, row):
    """Compare a matched open-only sweep against the guided solve after both terminate."""
    from hashlib import sha256

    from scripts.v31.fp_domain import digest

    spectrum = sha256()
    for slot, v in sorted(s._vals.items()):
        # IDs and order are stable under the fixed interpreter and hash seed.
        data = (slot, tuple(v.v_exact), tuple(v.v_heur), tuple(v.omega_open))
        spectrum.update(repr(data).encode("ascii") + b"\n")
    batch = publication.current(s)
    return dict(
        stores=spectrum.hexdigest(),
        routes=digest(sorted(s._frames.routes)),
        types=digest(row["types"]),
        raw_exact=digest([r for r in row["raw"] if r[3] == "Exact"]),
        authorizations=digest(row["support_audit"]["authority"]),
        property_visits=digest(row["property_visits"]),
        physical_events=digest([x for x in row["witness_events"] if x[4] == "Exact"]),
        primary_events=digest(
            [x for x in row["witness_events"] if (x[0], x[-1]["target"]) not in batch.open_only]
        ),
        descriptor_conflicts=digest(sorted(batch.descriptor_conflicts)),
    )
