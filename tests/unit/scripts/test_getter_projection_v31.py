"""Separate heuristic getter expansions from native claims and source observations."""

import pytest
from scripts.v31.intervention import study
from scripts.v31.native_report import fingerprint
from scripts.v31.property_audit import check_rows, collect, inspect_entry, invariant
from scripts.v31.property_locations import evidence, reads
from scripts.v31.property_measure import extend, select


def choice(stmt=1, line=2):
    return dict(
        stmt=stmt,
        line=line,
        provenance="HeuristicSeed",
        owner="src.m.Box",
        declaring="src.m.Box",
        member="x",
        public=True,
        caller="src.m.Box.show",
        callee="src.m.Box.x",
    )


def mark(stmt=1, prior=False):
    return dict(
        stmt=stmt,
        witnessed=True,
        native_pair=prior,
        native_site=False,
        line_hit=True,
        span_hit=None,
        original=[12, 12, 4, 10],
        same_member_reads=1,
    )


def cell():
    rows = [choice(), choice(2), choice(3, 3)]
    item = dict(uid=41, projections=rows)
    return dict(
        item=dict(item, seal=fingerprint(item)),
        witnesses=[mark(i) for i in (1, 2, 3)],
        policies={"public": {}, "named": {}},
    )


def test_mapping_proves_structure_and_keeps_duplicate_reads_apart():
    source = "def f(self: object):\n    return (self.x, self.x)\n"
    same = "def f(self):\n    return (self.x, self.x)\n"
    entries = reads(source, same)
    assert len(entries) == 2 and all(v[1] == 2 for v in entries.values())
    assert not reads(source, same.replace("x", "y", 1))
    assert not reads("self.x=3", "self.x=3")


def test_witness_uses_original_positions_and_normalizes_source_root():
    locations = {1: ("m.Box.show", "x", (2, 2, 0, 6), ((12, 12, 4, 10), 1))}
    lines = {("m.Box.show", 12): {"m.Box.x"}}
    spans = {("m.Box.show", (12, 12, 4, 10)): {"m.Box.x"}}
    assert evidence(choice(), locations, lines, spans)["span_hit"]
    assert evidence(choice(), locations, lines, None)["span_hit"] is None
    assert not evidence(choice(), locations, lines, {})["span_hit"]
    with pytest.raises(AssertionError):
        evidence(choice(), locations, {}, spans)
    with pytest.raises(AssertionError):
        evidence(choice(line=12), locations, lines, spans)


def test_unmapped_is_unavailable_not_a_failed_match():
    pos = {1: ("m.Box.show", "x", (2, 2, 0, 6), None)}
    result = evidence(choice(), pos, {}, {})
    assert all(v is None for v in result.values())


def test_novel_line_does_not_overwrite_a_certified_dispatch():
    before = dict(edges=[["src.m.Box.show", "src.m.Box.x", 2, "Exact"]], types=[], raw=[])
    rows = cell()["item"]["projections"]
    after = extend(before, rows)
    assert len(before["edges"]) == 1
    assert after["edges"] == before["edges"] + [["m.Box.show", "m.Box.x", 3, "HeuristicSeed"]]
    assert after["raw"] is before["raw"] and after["types"] is before["types"]
    assert extend(after, rows) == after
    delta = study(before, after, {("m.Box.show", "m.Box.x")})
    invariant(delta)
    assert delta["Production"]["direct"]["new_hits"] == 0
    assert delta["All"]["after"]["exact_hits"] == 1


def test_projection_cannot_be_certified_or_run_under_an_unknown_rule():
    with pytest.raises(ValueError):
        extend(dict(edges=[]), [dict(choice(), provenance="Exact")])
    with pytest.raises(ValueError):
        select(cell()["item"], "expanded")


def test_getter_read_occurrences_are_not_distinct_line_or_pair_hits():
    source = cell()
    seen = check_rows(41, source)
    added, hits, info = collect(source, seen, "named", "All")
    assert len(added) == len(hits) == 1
    assert info["new_pair_reads"] == 3 and info["added_locations"] == 2
    assert info["observed_lines"] == 3 and info["line_pairs"] == 1
    assert info["available_spans"] == 0


@pytest.mark.parametrize(
    "change",
    [
        {"stmt": 2},
        {"line_hit": None},
        {"span_hit": True},
        {"same_member_reads": 0},
        {"original": None},
        {"native_site": True},
        {"witnessed": 1},
    ],
)
def test_inconsistent_read_evidence_rejected(change):
    with pytest.raises(AssertionError):
        inspect_entry(41, choice(), dict(mark(), **change))


@pytest.mark.parametrize(
    "change",
    [
        {"member": "a.b"},
        {"public": False},
        {"provenance": "Exact"},
        {"callee": "m.Box.show"},
        {"line": 0},
        {"stmt": -1},
    ],
)
def test_inconsistent_candidate_rejected(change):
    with pytest.raises(AssertionError):
        inspect_entry(41, dict(choice(), **change), mark())


def test_complete_receipt_covers_project_and_triplets():
    data = cell()
    data["item"]["projections"][0]["callee"] = "m.other"
    with pytest.raises(AssertionError):
        check_rows(41, data)


def test_inconsistent_native_pair_status_is_detected_between_lines():
    data = cell()
    data["witnesses"][2]["native_pair"] = True
    with pytest.raises(AssertionError):
        check_rows(41, data)
