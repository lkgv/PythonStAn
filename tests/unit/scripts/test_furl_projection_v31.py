"""Test the setter controls, graph projection and permutation averages."""

from types import SimpleNamespace

import pytest
from scripts.v31.furl_choice import CHILD, HOST
from scripts.v31.furl_projection import comparison, endpoints, project
from scripts.v31.furl_subset import ROUTES, confirmed, connection, patterns, select
from scripts.v31.replay_projection import check_change, effects, prediction_table


def links():
    return [connection(x) for x, *_ in ROUTES] + [(HOST, CHILD)]


def test_predeclared_table_includes_all_orders():
    table = prediction_table()
    assert len(table) == 32
    assert [table["S2", x] for x in ("0000", "0001", "1110", "1111")] == [3, 17, 17, 17]
    assert [table["O2", x] for x in ("0000", "0001", "1110", "1111")] == [19, 20, 20, 20]


@pytest.mark.parametrize("mask", patterns())
def test_omitting_binding_does_not_change_the_offers(mask):
    lookup = {}
    actions = []
    for digit, (k, n, sid, _) in zip(mask, ROUTES, strict=True):
        src, dest = connection(k)
        lookup[(src, n, 1, n, 8)] = dest
        actions.append(
            dict(
                scope=src,
                callee=dest,
                stmt=sid,
                line=n,
                action="coarse" if digit == "1" else "plain",
            )
        )
    unrelated = ("other", 1, 0, 1, 5)
    injector = SimpleNamespace(method_sites=set(lookup) | {unrelated}, lookup=dict(lookup))
    updated = select(injector, mask)
    assert updated.lookup == lookup
    assert updated.method_sites == {k for d, k in zip(mask, lookup, strict=True) if d == "1"} | {
        unrelated
    }
    confirmed({"receiver": {"items": actions}}, mask)
    actions[0]["line"] += 1
    with pytest.raises(AssertionError):
        confirmed({"receiver": {"items": actions}}, mask)


def test_projection_requires_all_four_links_in_support():
    truth = set(links()) | {(HOST, "direct"), ("direct", "next")}
    extra = {("missing", "link")}
    assert project(extra | truth, truth, "0000") == truth - set(links())
    assert project(extra, truth, "1111") == set(links())
    with pytest.raises(AssertionError):
        project(extra, truth - {(HOST, CHILD)}, "1111")
    with pytest.raises(AssertionError):
        project(extra, truth, "111")


def test_reach_counts_exclude_observed_direct_even_if_reached_indirectly():
    observed = {(HOST, "a"), ("a", "b"), ("b", HOST), (HOST, "b"), ("b", "c")}
    assert endpoints(observed - {(HOST, "b")}, observed) == {"c"}
    with pytest.raises(AssertionError):
        endpoints(observed | {("a", "unknown")}, observed)


def test_replacement_with_equal_count_is_not_an_exact_projection():
    change = comparison({"x", "y"}, {"x", "z"})
    check_change(change)
    assert change["old"] == change["new"] == 2 and change["gained"] == change["lost"] == 1
    with pytest.raises(AssertionError):
        check_change(dict(change, last=change["first"]))


def test_shapley_includes_redundancy_synergy_and_signed_effect():
    y = {}
    for i in range(16):
        f, p, q, t = map(int, f"{i:04b}")
        y[f"{i:04b}"] = 10 + 4 * (f or t) + 6 * (p and t) - 2 * q
    records = {r["setting"]: r for r in effects(y)}
    assert [r["mean"] for r in records.values()] == [2, 3, -2, 5]
    assert records["fragment"]["zeros"] == 12 and records["path"]["minimum"] == 0
    assert records["target"]["maximum"] == 10 and records["query"]["maximum"] == -2
    assert sum(r["total"] for r in records.values()) == 24 * (y["1111"] - y["0000"])
    del y["0100"]
    with pytest.raises(KeyError):
        list(effects(y))


def test_directed_switches_have_permutation_weights():
    from scripts.v31.furl_switches import switches

    rows = list(switches([{"code": f"{i:04b}"} for i in range(16)]))
    assert len(rows) == len(set(rows)) == 32
    assert all(x.count("1") + 1 == y.count("1") for _, x, y, _ in rows)
    assert all(sum(a != b for a, b in zip(x, y, strict=True)) == 1 for _, x, y, _ in rows)
    for label in ("fragment", "path", "query", "target"):
        contribution = [v for kind, x, y, v in rows if kind == label]
        assert sorted(contribution) == [2] * 6 + [6] * 2


def test_type_counts_preserve_multiplicity_and_openness():
    from scripts.v31.furl_switches import change, validate_types

    old = ["m", "C.f", "x", [], True]
    fresh = ["m", "C.f", "y", ["str"], False]
    delta = change([old, old], [fresh, old])
    assert delta == dict(removed=[old], added=[fresh])
    a, b = ({"receipts": {"types": value}} for value in ("x", "y"))
    assert validate_types(delta, a, b) == dict(lost=1, gained=1, closed_lost=0, closed_gained=1)
    with pytest.raises(AssertionError):
        validate_types(delta, a, a)
    with pytest.raises(AssertionError):
        validate_types(None, a, b)


def test_opposite_order_with_same_count_is_not_a_type_regression():
    from scripts.v31.furl_switches import change

    x, y = ["m", "a", "x", ["str"], False], ["m", "a", "x", ["int"], True]
    assert change([x, y], [y, x]) == dict(removed=[], added=[])
