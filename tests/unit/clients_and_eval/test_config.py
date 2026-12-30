"""Tests for the analysis resource limits and ablation stage matrix."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from typing import cast

import pytest

from pythonstan.clients_and_eval.config import (
    AblationPreset,
    AnalysisConfig,
    build_preset_config,
    validate_config_invariants,
)

pytestmark = pytest.mark.tier0


def test_eight_presets_enable_only_their_allocated_stages() -> None:
    matrix = {
        "Target-0": (True, False, False, False, False, False, False, False),
        "Target-0+": (True, False, False, False, False, False, False, False),
        "Target-1A": (False, True, False, False, False, False, False, False),
        "Target-1B": (True, True, True, True, False, False, False, False),
        "Target-1B-NoBackfill": (True, True, True, False, False, False, False, False),
        "Target-2A": (True, True, True, True, True, False, False, False),
        "Target-2B": (True, True, True, True, False, True, False, False),
        "Target-2C": (True, True, True, True, False, False, True, False),
        "Target-Full": (True, True, True, True, True, True, True, False),
        "Pure-LLM": (False, False, False, False, False, False, False, True),
        "Ungated-Slice-LLM": (True, False, False, False, False, False, False, False),
        "Ablation-Exhaustive-AI": (True, True, True, True, False, False, False, False),
        "Ablation-Weak-Update": (True, True, True, True, False, False, False, False),
        "Ablation-Heuristic-Fixed": (True, True, True, True, False, False, False, False),
        "Ablation-Uniform-Full": (True, True, True, True, False, False, False, False),
    }
    assert {preset.value for preset in AblationPreset} == matrix.keys()
    for preset in AblationPreset:
        config = build_preset_config(preset)
        validate_config_invariants(config)
        assert config.preset is preset
        assert not config.prefer_z3
        actual = (
            config.enable_global_base,
            config.enable_local_refine,
            config.enable_smt,
            config.enable_backfill,
            config.enable_open_seed,
            config.enable_cert_synth,
            config.enable_galois_strat,
            config.is_pure_llm_only,
        )
        assert actual == matrix[preset.value]


def test_defaults_and_identical_custom_token_budgets() -> None:
    full = build_preset_config(AblationPreset.TARGET_FULL)
    assert full.max_slice_funcs == 25
    assert full.max_slice_stmts == 4000
    assert full.max_local_states == 256
    assert full.smt_branch_timeout_ms == 50
    assert full.smt_chain_timeout_ms == 150
    assert full.llm_token_budget == 50_000
    assert full.llm_model_id == "deterministic-mock"
    assert full.sqlite_cache_path == ":memory:"
    for preset in (AblationPreset.TARGET_FULL, AblationPreset.PURE_LLM_BASELINE):
        config = build_preset_config(preset, token_budget=0, cache_path="responses.sqlite")
        assert config.llm_token_budget == 0
        assert config.sqlite_cache_path == "responses.sqlite"
        with pytest.raises(FrozenInstanceError):
            config.llm_token_budget = 50


def test_rejects_invalid_limits_and_unknown_preset() -> None:
    config = build_preset_config(AblationPreset.TARGET_FULL)
    with pytest.raises(ValueError, match="max_slice_funcs"):
        validate_config_invariants(replace(config, max_slice_funcs=0))
    with pytest.raises(ValueError, match="llm_token_budget"):
        build_preset_config(AblationPreset.TARGET_FULL, token_budget=-1)
    with pytest.raises(ValueError, match="Unknown ablation preset"):
        build_preset_config(cast("AblationPreset", "experimental"))


@pytest.mark.parametrize("field", ["enable_global_base", "enable_local_refine"])
def test_rejects_static_stages_in_pure_llm(field: str) -> None:
    pure: AnalysisConfig = build_preset_config(AblationPreset.PURE_LLM_BASELINE)
    with pytest.raises(ValueError, match="Pure-LLM"):
        validate_config_invariants(replace(pure, **{field: True}))
