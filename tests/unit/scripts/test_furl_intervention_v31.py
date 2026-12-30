"""Control isolation, path semantics and signed score arithmetic."""

from types import SimpleNamespace

import pytest
from scripts.v31.furl_bridge import SETTER, TARGET, omit
from scripts.v31.furl_choice import CHILD, CHOICE, HOST, SITE, decide
from scripts.v31.furl_effect import accepted_changes, safety
from scripts.v31.furl_grid import sensitivity, witness
from scripts.v31.indirect import adjacency
from scripts.v31.intervention import diff, study, validate
from scripts.v31.replay_furl import interact, verify_condition


def offer(key=CHOICE, closed=False):
    return {"key": key, "model": CHILD, "static": HOST, "protected": closed}


@pytest.mark.parametrize(("arm", "first", "second"), [("S2", CHILD, HOST), ("O2", HOST, CHILD)])
def test_single_choice_switch(arm, first, second):
    rows = decide([offer(), offer("else")], {CHOICE: "a", "else": "b"}, arm)
    assert rows == [("a", first, False), ("b", second, False)]


@pytest.mark.parametrize("offers", [[offer("other")], [offer(), offer()], [offer(closed=True)]])
def test_fail_on_missing_duplicate_or_shielded(offers):
    with pytest.raises(AssertionError):
        decide(offers, {CHOICE: "a", "other": "b"}, "O2")


def action(name, site=SITE):
    return [HOST, 1402, site, 11, name, True, "source"]


def test_only_named_choice_changes():
    a, b = action(HOST), action(CHILD)
    assert accepted_changes([a], [b]) == (HOST, CHILD)
    with pytest.raises(ValueError):
        accepted_changes([a, b], [b, a])
    with pytest.raises(AssertionError):
        accepted_changes([a], [action(CHILD, SITE + 1)])


def test_omitting_the_method_keeps_the_receipt():
    pos = (SETTER, 997, 0, 997, 30)
    other = (SETTER, 996, 0, 996, 30)
    instance = SimpleNamespace(method_sites={pos, other}, lookup={pos: TARGET, other: HOST})
    returned = omit(instance)
    assert (
        returned is instance and instance.method_sites == {other} and instance.lookup[pos] == TARGET
    )
    with pytest.raises(ValueError):
        omit(instance)


def test_negative_is_checked_against_both_ends():
    labels = {s: "CERTIFIED_UNREACHABLE" for s in ("a", "b", "c")}
    result = safety(labels, {("a", "b")})
    assert result["false_silences"] == ["a", "b"] and result["negatives"] == 3
    with pytest.raises(AssertionError):
        verify_condition(
            "global",
            dict(scheduled=0, visited=0, deferred=0, cpu_limit_ms=0, cpu_used_ms=0),
            result,
        )


def test_bounded_path_with_alternate_and_cycle():
    edges = {
        (HOST, CHILD),
        (CHILD, TARGET),
        (HOST, "a"),
        ("a", SETTER),
        (SETTER, TARGET),
        ("a", HOST),
    }
    q = sensitivity(edges, edges)
    assert q["long"] == q["short"] == 2 and q["chain"] == [HOST, CHILD, TARGET]
    r = sensitivity(edges - {(HOST, CHILD)}, edges)
    assert q["destinations"] == r["destinations"] and r["chain"] == [HOST, "a", SETTER, TARGET]
    assert witness(adjacency(edges), HOST, TARGET, 1) == []


def test_measurement_does_not_turn_missing_hop_into_hit():
    obs = {("a", "b"), ("b", "c")}
    before = {"edges": [("a", "b", 1, "Exact")], "types": []}
    after = {"edges": before["edges"] + [("a", "c", 2, "Exact")], "types": []}
    analysis = study(before, after, obs)
    validate(analysis)
    assert not analysis["All"]["after"]["supported"]
    assert analysis["Production"]["direct"]["new_unwitnessed"] == 1
    analysis["Production"]["direct"]["new_unwitnessed"] = 0
    with pytest.raises(AssertionError):
        validate(analysis)


def test_diff_keeps_duplicate_type_rows():
    a = {"types": [["a"], ["a"], ["b"]]}
    b = {"types": [["a"], ["b"]]}
    assert diff(a, b, "types")["removed"] == 1
    assert diff(a, b, "types")["unchanged"] == 2


def test_signed_interaction():
    cells = {
        k: {"metrics": {"All": {"long": v}}}
        for k, v in zip(["00", "01", "10", "11"], [0, 5, 3, 4], strict=True)
    }
    assert interact(cells, "All", "long") == (5, 1, -4)
