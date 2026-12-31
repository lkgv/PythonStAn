"""Furl same-position replacement and crossed-effect accounting."""

from __future__ import annotations

import pytest
from scripts.v31.exchange_measure import proposals, shifts, swap_plan
from scripts.v31.replay_exchanges import aggregate
from scripts.v31.site_exchange import indices, selection, swap


def test_replacements_preserve_verified_indices():
    x = ["A", "B", "A", "B", "C", "D", "A"]
    assert indices(x, 4) == [(2, 4), (3, 5)]
    assert indices(x, 0) == indices(x, 20) == []
    assert selection(indices(x, 4), "all") == [(2, 4), (3, 5)]


@pytest.mark.parametrize("n", [-1, 2, True, None, "0"])
def test_invalid_replacement(n):
    with pytest.raises(ValueError):
        selection([1, 2], n)


def row(i):
    return ["tests.test_ex.F.g", 100 + i, 12 + i, 1000 + i, "pkg.C.f", True]


def test_exact_position_and_full_control():
    base = [row(i) for i in range(200)]
    stable = base[:100] + base[102:] + [row(201), row(202)]
    plan = swap_plan({"accepted": base}, {"accepted": stable})
    assert [q["position"] for q in plan] == [100, 101]
    assert proposals(base, plan, 0) == base[:100] + [row(201)] + base[101:]
    assert proposals(base, plan, 1) == base[:101] + [row(202)] + base[102:]
    assert proposals(base, plan, "all") == base[:100] + [row(201), row(202)] + base[102:]


def test_refuse_production_site_and_source_change():
    base = [row(i) for i in range(200)]
    incoming = row(205)
    for bad in (["pkg.C.g", *incoming[1:]], [*incoming, "source"], [*incoming[:-1], False]):
        with pytest.raises(AssertionError):
            swap_plan({"accepted": base}, {"accepted": [*base[1:], bad]})


def test_reorder_interleaved_ineligible_items():
    pairs = [("tests.test_ex.f", str(i)) for i in [0] * 7 + list(range(1, 7))]
    qualified = list(zip(range(0, len(pairs) * 2, 2), pairs, strict=True))
    pool = list(range(len(pairs) * 2))
    log = {}
    result = swap(pool, qualified, 7, "O2", 1, log)
    assert result[1::2] == pool[1::2]
    assert result[4] == 16 and result[16] == 4
    assert len(log["changes"]) == 1 and len(log["plan"]) == 6
    assert sorted(result) == pool
    assert result[:4] == pool[:4]


def fake(added, lost):
    return {"delta": {"Production": shifts(set(lost), set(added))}}


def test_union_interactions():
    data = {"trials": {"0": fake("AB", "X"), "1": fake("BC", "Y"), "all": fake("ACD", "Y")}}
    a = aggregate(data, "Production", 2, "plus")
    assert a == {
        "plus_individual_sum": 4,
        "plus_individual_union": 3,
        "plus_group": 3,
        "plus_only_group": 1,
        "plus_only_individual": 1,
        "plus_in_both": 2,
    }
    b = aggregate(data, "Production", 2, "minus")
    assert b["minus_only_individual"] == b["minus_group"] == 1
