"""The fallback sampler changes order only, with no new admission authority."""

from itertools import combinations, product
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest
from scripts.v31.fallback_breadth import Adjust, rank, rearrange

from pythonstan.untrusted_llm import routed_seed as fallback


def test_bounded_priority_has_maximum_distinctness_and_stability():
    for xs in product("abc", repeat=5):
        for k in range(6):
            p = rank(xs, k)
            assert (
                sorted(p) == list(range(len(xs)))
                and p[:k] == sorted(p[:k])
                and p[k:] == sorted(p[k:])
            )
            best = max(len(set(a)) for a in combinations(xs, k))
            assert len({xs[i] for i in p[:k]}) == best


def test_first_target_and_each_caller_are_independent():
    p = rank([("x", "a"), ("x", "a"), ("y", "a"), ("x", "b")], 3)
    assert p == [0, 2, 3, 1]
    assert rank(["a", "b", "a", "a", "c"], 4) == [0, 1, 2, 4, 3]
    assert rank([], 0) == []
    assert rank(["a", "a", "b"], 200) == [0, 1, 2]


@pytest.mark.parametrize("value", [-1, False, 5.4, None])
def test_invalid_quota(value):
    with pytest.raises(ValueError):
        rank(["x"], value)


def route(i, candidate="pkg:Foo", evidence=1):
    return fallback.Route(
        i, 2 * i, "caller", 3 * i, (candidate,) if candidate is not None else (), evidence
    )


def test_skip_empty_invalid_unsupported_and_leave_suffix_lazy():
    seen = []
    items = [
        route(0),
        route(1),
        route(2, None),
        route(3, "pkg:Foo", 0),
        route(4, "!"),
        route(5, "pkg:Other"),
        route(6, "pkg:Third"),
    ]

    def stream():
        for e in items:
            seen.append(e)
            yield e

    log = {}
    new = rearrange(stream(), 2, 3, log)
    assert next(new) == items[0] and seen == items[:6]
    assert list(new) == [items[j] for j in (5, 2, 3, 4, 1, 6)]
    assert log["scanned"] == 6 and log["qualified"] == 3
    assert (log["original_unique"], log["preferred_unique"], log["substitutions"]) == (1, 2, 1)
    assert log["before"] != log["after"]


def test_full_budget_keeps_order_even_with_duplicates():
    items = [route(i) for i in range(5)] + [route(6, "pkg:Next")]
    log = {}
    assert list(rearrange(iter(items), 6, 6, log)) == items
    assert log["substitutions"] == 0 and log["before"] == log["after"]
    with pytest.raises(ValueError):
        list(rearrange(iter(items), 7, 6, log))


def test_wrapper_is_one_shot_and_restores_verification_functions_on_error():
    original = fallback.route_rows

    def verify(*_):
        assert [r.slot for r in fallback.route_rows(None, None, None)] == [0, 2, 1]
        raise RuntimeError("native refusal")

    def stream(*_):
        return [route(0), route(1), route(2, "pkg:Next")]

    injector = NS(choices=None, limit=2)
    run = Adjust(3).adapt(verify)
    with patch.object(fallback, "route_rows", stream):
        with pytest.raises(RuntimeError, match="native refusal"):
            run(injector, (), None, None, None)
        assert fallback.route_rows is stream
    with pytest.raises(ValueError):
        run(injector, (), None, None, None)
    assert fallback.route_rows is original
