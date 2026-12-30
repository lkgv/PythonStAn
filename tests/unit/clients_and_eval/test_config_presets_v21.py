"""Verify the eight preset contracts and the embedded option validation."""

from dataclasses import replace

import pytest

from pythonstan.clients_and_eval.config import (
    AblationPreset,
    build_preset_config,
    validate_config_invariants,
)
from pythonstan.tcb_core.options import (
    ContainerSensitivityMode,
    ContextPolicyKind,
    EntryPointDiscoveryMode,
    KeywordContextMode,
    MRODescriptorMode,
    PointerAnalysisOptions,
    ScalarDomainLevel,
    TracePartitionMode,
)

_STATIC = {"global", "local", "smt", "backfill"}
_GUIDED = TracePartitionMode.GALOIS_STRAT_GUIDED
_NONE = TracePartitionMode.UNPARTITIONED


@pytest.mark.parametrize(
    ("preset", "stages", "partition"),
    [
        (AblationPreset.TARGET_0_GLOBAL_BASE, {"global"}, _NONE),
        (AblationPreset.TARGET_1A_STANDALONE_LOCAL_AI, {"local"}, _NONE),
        (AblationPreset.TARGET_1B_DETERMINISTIC_FULL, _STATIC, _NONE),
        (AblationPreset.TARGET_2A_PLUS_OPENSEED, _STATIC | {"seed"}, _NONE),
        (AblationPreset.TARGET_2B_PLUS_CERTSYNTH, _STATIC | {"certificate"}, _NONE),
        (AblationPreset.TARGET_2C_PLUS_GALOISSTRAT, _STATIC | {"galois"}, _GUIDED),
        (AblationPreset.TARGET_FULL, _STATIC | {"seed", "certificate", "galois"}, _GUIDED),
        (AblationPreset.PURE_LLM_BASELINE, {"pure"}, _NONE),
    ],
)
def test_v21_preset_enables_the_intended_stages(
    preset: AblationPreset, stages: set[str], partition: TracePartitionMode
) -> None:
    cfg = build_preset_config(preset)
    actual = {
        "global": cfg.enable_global_base,
        "local": cfg.enable_local_refine,
        "smt": cfg.enable_smt,
        "backfill": cfg.enable_backfill,
        "seed": cfg.enable_open_seed,
        "certificate": cfg.enable_cert_synth,
        "galois": cfg.enable_galois_strat,
        "pure": cfg.is_pure_llm_only,
    }
    assert {stage for stage, enabled in actual.items() if enabled} == stages
    assert cfg.ai.trace_partition_mode is partition
    assert cfg.ai.trace_partition_mode is not TracePartitionMode.HEURISTIC_FIXED
    assert cfg.ai.widening_delay == 1
    assert cfg.ai.scalar_domain_level is ScalarDomainLevel.BOUNDED_CONSTS
    assert cfg.ai.reflective_name_window == 1
    if preset is AblationPreset.TARGET_0_GLOBAL_BASE:
        assert cfg.pointer.context_policy is ContextPolicyKind.INSENSITIVE
        assert cfg.pointer.heap_context_depth == 0
        assert cfg.pointer.container_sensitivity is ContainerSensitivityMode.COARSE_ELEM
        assert cfg.pointer.enable_dict_identity_keys is False
        assert cfg.pointer.keyword_context_mode is KeywordContextMode.NONE
        assert cfg.pointer.mro_and_descriptor_mode is MRODescriptorMode.C3_MRO_ONLY
        assert cfg.pointer.entry_point_discovery is EntryPointDiscoveryMode.PUBLIC_API_AND_MAIN
    else:
        assert cfg.pointer == PointerAnalysisOptions()
        assert cfg.pointer.context_policy is ContextPolicyKind.SELECTIVE_1OBJ_INIT
    assert (cfg.llm_token_budget, cfg.max_refinement_queries) == (50_000, 200)
    validate_config_invariants(cfg)


@pytest.mark.parametrize("invalid", (-1, True))
def test_refinement_budget_validates_before_any_analysis(invalid: int) -> None:
    cfg = build_preset_config(AblationPreset.TARGET_FULL)
    with pytest.raises(ValueError, match="max_refinement_queries"):
        validate_config_invariants(replace(cfg, max_refinement_queries=invalid))
