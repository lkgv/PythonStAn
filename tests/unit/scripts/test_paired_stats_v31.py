"""Exact small-panel tests keep one independent sign per nonzero project."""

import pytest
from scripts.v31.paired_stats import family, holm, paired, rank_twice, sign_probability


def test_six_projects_bound_resolution():
    data = paired([1, 2, 3, 4, 5, 6])
    assert data["w_plus"] == 21 and data["w_minus"] == 0
    assert data["p_signed_rank"] == data["p_signed_sum"] == 2 / 64
    assert paired([-1, -2, -3, -4, -5, -6])["p_signed_rank"] == 2 / 64


def test_midrank_ties_and_zeros():
    assert rank_twice([0, 1, -1, 4, 2, -2]) == [3, -3, 10, 7, -7]
    r = paired([0, 1, -1, 0])
    assert r["ties"] == 2 and r["p_signed_rank"] == 1 and r["w_plus"] == r["w_minus"] == 1.5
    assert paired([0, 0, 0])["p_signed_rank"] == 1
    assert paired([1, 1, -1, 0])["p_signed_rank"] == 1
    assert paired([0, 5, 5, 5])["p_signed_rank"] == 0.25
    assert paired([0.1, 0.2, -0.3])["p_signed_sum"] == 1
    assert sign_probability([2, 3, -1]) == 0.5


def test_holm_preserves_input_order_and_monotonicity():
    assert holm([0.04, 0.01, 0.02, 0.2]) == [0.08, 0.04, 0.06, 0.2]
    assert holm([0.01, 0.01, 0.01]) == [0.03] * 3
    assert holm([0.8, 0.6, 0.8]) == [1.0] * 3
    assert holm([]) == []
    raw = [paired([1] * 6), paired([0] * 6), paired([-1] * 6)]
    assert [r["p_holm"] for r in family(raw)] == [0.09375, 1.0, 0.09375]
    assert all("p_holm" not in r for r in raw)


def test_guard_fractional_and_oversize_inputs():
    with pytest.raises(ValueError):
        paired([])
    with pytest.raises(ValueError):
        sign_probability([1] * 17)
    with pytest.raises(ValueError):
        holm([float("nan")])
