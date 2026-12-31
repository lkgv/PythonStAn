"""Direct calls must be attributed without copying witness credit across expressions."""

from types import SimpleNamespace

import pytest
from scripts.v31.position_evidence import at_site, check_site, support
from scripts.v31.position_study import change, compare, event, measure, panel
from scripts.v31.runtime_positions import at
from scripts.v31.runtime_witness import PHASES

LOC = (12, 14, 8, 28)
PEER = (12, 12, 9, 19)


def item(choice="b.f", static="a.f"):
    return dict(
        uid=15,
        key="key",
        scope="m.f",
        static=static,
        candidates=["a.f", "b.f"],
        arms={"model": choice, "static": static},
        verified_menu=["a.f"],
    )


def record(a, b, other=None, loc=LOC):
    backends = [{"m.f": part} for part in (a, b)]
    phases = {k: backends for k in PHASES}
    if other is not None:
        phases["all"] = [{"m.f": part | other} for part in (a, b)]
    data = at_site(item(), phases, None if loc is None else (loc, False))
    check_site(item(), data)
    return data


def row_data(actual="b.f"):
    same = {(actual, 14, LOC), ("a.f", 12, PEER)}
    return record(same, same)


def test_line_is_insufficient_for_a_nested_call():
    a = row_data()
    wrong = event(item(), a, "static", "passed", "both")
    assert wrong["pair"] and wrong["line"] and wrong["other_only"]
    assert not (wrong["exact"] or wrong["old_exact"])
    good = event(item(), a, "model", "passed", "both")
    assert good["exact"] and good["rescued"] and good["additional"]


def test_exact_range_counts_when_the_interpreter_line_is_the_closing_line():
    pair, line, exact, other = support({("a.f", 14, LOC)}, LOC)
    assert pair == line == exact == {"a.f"} and not other


def test_off_menu_reachable_call_is_not_a_retrieval():
    r = event(item(), row_data("c.f"), "model", "passed", "both")
    assert r["observed"] and r["out_of_menu"]
    assert not r["retrieved"] and not r["rank1_wrong"]


def test_missing_spans_keep_the_denominator_and_no_exact_or_line_credit():
    a = {("a.f", 12, LOC)}
    rec = record(a, a, loc=None)
    r = event(item(), rec, "static", "passed", "both")
    assert r["tickets"] == 1 and r["pair"] and not r["line"]
    assert not r["mapped"] and not r["exact"]


def test_failed_observation_cannot_rescue_a_missing_witness():
    rec = record(set(), set(), {("b.f", 12, LOC)})
    assert not event(item(), rec, "model", "passed", "both")["exact"]
    assert event(item(), rec, "model", "all", "both")["exact"]


def test_collector_union_cannot_be_substituted_for_agreement():
    a = {("b.f", 12, LOC)}
    rec = record(a, set())
    assert not event(item(), rec, "model", "passed", "both")["exact"]
    assert event(item(), rec, "model", "passed", "either")["exact"]
    rec["passed"]["both"]["exact"]["menu"] = ["b.f"]
    with pytest.raises(AssertionError):
        check_site(item(), rec)


def test_outside_scope_does_not_count():
    phase = [{"else.f": {("a.f", 12, LOC)}}] * 2
    r = at_site(item(), {"passed": phase}, (LOC, False))
    assert not event(item(), r, "static", "passed", "both")["pair"]


def test_selection_conditional_and_unconditional_agreement_differ():
    proof = {15: {"sites": {"key": row_data()}}}
    choices = [item(), item(None), item("a.f")]
    r = measure(choices, proof, "model", "passed", "both")
    assert r["agreement"] == 1 and r["agreement_selected"] == 50
    assert r["agreement_all"] == pytest.approx(100 / 3, abs=1e-4)
    assert r["abstained"] == r["missed_on_abstention"] == 1
    assert r["rank1_wrong"] == 3 and r["rescued"] == 1


def test_two_different_supported_targets_need_not_change_the_score():
    a = {("a.f", 12, LOC), ("b.f", 12, LOC)}
    proof = {15: {"sites": {"key": record(a, a)}}}
    r = change(item(), proof, "exact", "model", "static")
    assert r["different"] and r["both"] and r["delta"] == 0
    assert not event(item(), proof[15]["sites"]["key"], "model", "passed", "both")["rank1_wrong"]


def test_project_deletion_and_old_vs_current_comparison():
    proof = {15: {"sites": {"key": row_data()}}}
    args = [item(), item(None)]
    r = compare(args, proof, "exact", "model", "static")
    assert r["delta"] == 1 and r["without_PyJWT"] == 0
    assert r["without_WTForms"] == 1 and r["p_flip"] == 1
    assert compare(args, proof, "archived", "model", "static")["delta"] == -2


def test_never_invent_interventions_for_singletons():
    only = dict(item(), candidates=["b.f"])
    assert panel([only, item()], "singleton") == [only]
    assert panel([only, item()], "multi") == [item()]


@pytest.mark.parametrize("offset", [-2, 1000])
def test_empty_bytecode_coordinates_are_line_only(offset):
    code = test_empty_bytecode_coordinates_are_line_only.__code__
    assert at(SimpleNamespace(f_code=code, f_lasti=offset)) == (-1,) * 4


def test_saved_coordinates_survive_json_and_detect_true_changes():
    import json

    from scripts.v31.replay_positions import compare_sites

    original = dict(
        mapping={}, sites={"a": dict(bounds=LOC, single=True, targets=["x"])}, captures=["h"]
    )
    saved = json.loads(json.dumps(original))
    assert compare_sites(original, saved) == (0, True)
    saved["sites"]["a"]["targets"].append("y")
    with pytest.raises(AssertionError):
        compare_sites(original, saved)
    saved["captures"] = ["new"]
    assert compare_sites(original, saved) == (1, False)
    saved["sites"]["a"]["bounds"] = PEER
    with pytest.raises(AssertionError):
        compare_sites(original, saved)
