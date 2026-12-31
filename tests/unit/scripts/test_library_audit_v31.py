"""Validate counts and make drift in library replays visible."""

import pytest
from scripts.v31.library_effect import (
    NEGATIVE,
    POSITIVE,
    UNKNOWN,
    align,
    compare,
    describe,
)
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_library import audit, counts


def example():
    surface = dict(
        roots=["src.pkg"], public=["src.pkg.run"], named=["src.pkg._a", "src.pkg._b", "src.pkg.run"]
    )
    closed = {
        "src.pkg.run": NEGATIVE,
        "src.pkg._a": NEGATIVE,
        "src.pkg._b": NEGATIVE,
        "src.pkg.known": POSITIVE,
        "src.pkg.maybe": UNKNOWN,
    }
    convention = {**closed, "src.pkg.run": UNKNOWN}
    inclusive = {**convention, "src.pkg._b": UNKNOWN}
    row = dict(
        views=dict(closed=closed, convention=convention, inclusive=inclusive),
        surface=surface,
        seal=fingerprint("fixture"),
        published=fingerprint("graph"),
        signatures={},
    )
    item = describe(row, {"pkg.run", "pkg._b", "pkg.known"})
    item["as_closed"] = fingerprint(
        dict(universe=5, unknown=1, checked=3, negatives=3, false_silences=["pkg._b", "pkg.run"])
    )
    original = dict(
        published=row["published"],
        emissions={},
        negatives=[dict(symbol="pkg.run"), dict(symbol="pkg._b")],
    )
    checks = dict(false_silences=2, negatives=3, checked=3)
    return item, original, checks


def test_monotone_withdrawals_preserve_private_control_counts():
    item, original, checks = example()
    audit(item, original, checks)
    for name, left, witnesses in (("closed", 3, 2), ("convention", 2, 1), ("inclusive", 1, 0)):
        x = counts(item["events"], name)
        assert (x["negatives"], x["contradictions"]) == (left, witnesses)
        assert x["withdrawn"] == x["withdrawn_witnessed"] == 3 - left
    assert counts(item["events"], "inclusive")["private_kept"] == 1


@pytest.mark.parametrize(
    "source,target",
    [(POSITIVE, UNKNOWN), (UNKNOWN, NEGATIVE), (UNKNOWN, POSITIVE), (NEGATIVE, POSITIVE)],
)
def test_rejects_other_reclassifications(source, target):
    with pytest.raises(AssertionError):
        compare({"f": source}, {"f": target})


def test_cannot_erase_universe_or_collapse_incompatible_names():
    with pytest.raises(AssertionError):
        compare({"f": NEGATIVE}, {})
    with pytest.raises(AssertionError):
        align({"src.pkg.f": NEGATIVE, "pkg.f": UNKNOWN})


@pytest.mark.parametrize(
    "key,value",
    [
        ("unknown", 2),
        ("positive", 2),
        ("checked", 1),
        ("add_all", 0),
        ("publication", "drift"),
        ("as_closed", "drift"),
        ("signatures", {"raw": "drift"}),
    ],
)
def test_rejects_aggregate_or_receipt_drift(key, value):
    item, original, checks = example()
    item[key] = value
    with pytest.raises(AssertionError):
        audit(item, original, checks)


def test_same_count_cannot_move_to_another_witness():
    item, original, checks = example()
    original["negatives"][0]["symbol"] = "pkg._a"
    with pytest.raises(AssertionError):
        audit(item, original, checks)


def test_changed_policy_cannot_have_identical_map():
    item, original, checks = example()
    item["hashes"]["inclusive"] = item["hashes"]["convention"]
    with pytest.raises(AssertionError):
        audit(item, original, checks)


def comparisons():
    same = dict(publication="b" * 64, signatures={}, hashes={}, surface_hash="c" * 64)
    old = dict(
        **same,
        add_all=2,
        events=[
            dict(symbol="m.Box.public", withdrawal="convention"),
            dict(symbol="m.Box._private", withdrawal="inclusive"),
            dict(symbol="m.Box.old", withdrawal="kept"),
        ],
    )
    row = dict(**same, extra=2, reasons={"src.m:Box.public": "public", "m.Box._private": "named"})
    return row, old


@pytest.mark.parametrize("key", ("publication", "signatures", "hashes", "surface_hash", "extra"))
def test_reporting_client_matches_both_graph_and_verdict_hashes(key):
    from scripts.v31.library_replication import check

    current, old = comparisons()
    check(current, old)
    with pytest.raises(AssertionError):
        check(dict(current, **{key: None}), old)


@pytest.mark.parametrize("case", ("drop", "invent", "reason", "alias"))
def test_typed_client_withdrawals_cannot_change_the_original_exposure(case):
    from scripts.v31.library_replication import check

    current, old = comparisons()
    x = current["reasons"]
    if case == "drop":
        del x["m.Box._private"]
    elif case == "invent":
        x["m.Box.old"] = "public"
    elif case == "reason":
        x["m.Box._private"] = "public"
    elif case == "alias":
        x["m.Box.public"] = "public"
    with pytest.raises(AssertionError):
        check(current, old)
