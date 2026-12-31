"""Independent checks for additive, uncertified getter candidates."""

from __future__ import annotations

from scripts.v31.indirect import VIEWS
from scripts.v31.intervention import validate
from scripts.v31.native import canonical
from scripts.v31.native_report import fingerprint, valid
from scripts.v31.property_candidates import exposed
from scripts.v31.property_measure import RULES, select
from scripts.v31.site_alignment import ANCHORS


def pair(r):
    return canonical(r["caller"]), canonical(r["callee"])


def inspect_entry(uid, r, proof):
    assert r["provenance"] == "HeuristicSeed" and r["stmt"] == proof["stmt"]
    assert r["line"] > 0 and r["stmt"] >= 0 and r["member"].isidentifier()
    assert pair(r)[0] != pair(r)[1]
    names = (r["owner"].rsplit(".", 1)[-1], r["caller"].rsplit(".", 1)[-1], r["member"])
    assert r["public"] is all(map(exposed, names))
    assert all(type(proof[k]) is bool for k in ("witnessed", "native_pair", "native_site"))
    assert not proof["native_site"] or proof["native_pair"]
    if proof["original"] is None:
        assert all(proof[k] is None for k in ("same_member_reads", "line_hit", "span_hit"))
        return
    start, last, left, right = proof["original"]
    assert 0 < start <= last and min(left, right) >= 0 and proof["same_member_reads"] > 0
    assert type(proof["line_hit"]) is bool
    if uid in ANCHORS:
        assert proof["span_hit"] is None
    else:
        assert type(proof["span_hit"]) is bool
    assert not proof["span_hit"] or proof["line_hit"]


def check_rows(uid, cell):
    item = cell["item"]
    assert item["uid"] == uid and item["seal"] == fingerprint(
        {k: v for k, v in item.items() if k != "seal"}
    )
    seen, sites, pairs = {}, {}, {}
    for r, p in zip(item["projections"], cell["witnesses"], strict=True):
        inspect_entry(uid, r, p)
        coordinate = pair(r)
        record = (p["witnessed"], p["native_pair"])
        assert pairs.setdefault(coordinate, record) == record
        assert sites.setdefault((coordinate, r["line"]), p["native_site"]) == p["native_site"]
        assert r["stmt"] not in seen
        seen[r["stmt"]] = p
    assert list(seen) == sorted(seen)
    assert set(cell["policies"]) == set(RULES)
    return seen


def read_counts(novel):
    return dict(
        new_pair_reads=len(novel),
        mapped_reads=sum(p["original"] is not None for r, p in novel),
        observed_lines=sum(p["line_hit"] is True for r, p in novel),
        observed_lines_unique=sum(
            p["line_hit"] is True and p["same_member_reads"] == 1 for r, p in novel
        ),
        available_spans=sum(p["span_hit"] is not None for r, p in novel),
        matching_spans=sum(p["span_hit"] is True for r, p in novel),
        line_pairs=len({pair(r) for r, p in novel if p["line_hit"]}),
        span_pairs=len({pair(r) for r, p in novel if p["span_hit"]}),
    )


def collect(cell, seen, rule, view):
    rows = select(cell["item"], rule)
    events = [(r, seen[r["stmt"]]) for r in rows if valid(view, pair(r))]
    novel = [(r, p) for r, p in events if not p["native_pair"]]
    added = {pair(r) for r, p in novel}
    hits = {pair(r) for r, p in novel if p["witnessed"]}
    lines = {(*pair(r), r["line"]) for r, p in events if not p["native_site"]}
    return (
        added,
        hits,
        dict(
            proposals=len(events),
            distinct=len({pair(r) for r, _ in events}),
            added_locations=len(lines),
            **read_counts(novel),
        ),
    )


def invariant(changes):
    validate(changes)
    for view in VIEWS:
        row = changes[view]
        for field in ("closed_typed", "typed", "open_records", "exact_hits", "exact_supported"):
            assert row["before"][field] == row["after"][field]
        assert not any(row["exact"].values())
        assert not row["direct"]["removed"]
        assert not row["indirect"]["exact_supported_gained"]
        for f in ("supported", "exact_supported", "unsupported"):
            assert not row["indirect"][f + "_lost"]


def check_measure(cell, seen, control, initial_width, rule):
    pulse = cell["policies"][rule]
    assert len(bytes.fromhex(pulse["edge_hash"])) == 32
    changes = pulse["changes"]
    invariant(changes)
    for view in VIEWS:
        row = changes[view]
        assert row["before"] == control[view]
        added, hits, evidence = collect(cell, seen, rule, view)
        assert row["hits_delta"] == fingerprint([sorted(hits), []])
        assert len(hits) == row["direct"]["new_hits"] <= len(added) == row["direct"]["added"]
        before = initial_width[view]
        after = pulse["width"][view]
        assert before["observed"] == after["observed"]
        assert after["width_sum"] == before["width_sum"] + evidence["added_locations"]
        assert before["sites"] <= after["sites"] <= after["width_sum"]
        assert round(after["width_sum"] / max(1, after["sites"]), 4) == row["after"]["mean_width"]
        assert after["sites"] == row["after"]["sites"]
        yield dict(view=view, **evidence)


def audit_pair(rows, views, policy, a, b):
    name = a + "." + b + "." + policy
    data = rows[name]
    validate(data)
    for view in VIEWS:
        for arm, side in ((a, "before"), (b, "after")):
            chosen = views[arm]["policies"][policy]["changes"][view]["after"]
            assert data[view][side] == chosen
    return data
