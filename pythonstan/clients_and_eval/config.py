"""Immutable analysis settings and deterministic ablation presets."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from pythonstan.tcb_core.options import (
    AbstractInterpOptions,
    ContainerSensitivityMode,
    ContextPolicyKind,
    EntryPointDiscoveryMode,
    KeywordContextMode,
    MRODescriptorMode,
    PointerAnalysisOptions,
    ScalarDomainLevel,
    TracePartitionMode,
    validate_ai_options,
    validate_pointer_options,
)


class AblationPreset(Enum):
    """Identify each canonical target, external LLM baseline, and S9 PL mechanism ablation."""

    TARGET_0_GLOBAL_BASE = "Target-0"
    TARGET_0_PLUS_GLOBAL_ENHANCED = "Target-0+"
    TARGET_1A_STANDALONE_LOCAL_AI = "Target-1A"
    TARGET_1B_DETERMINISTIC_FULL = "Target-1B"
    TARGET_1B_NO_BACKFILL = "Target-1B-NoBackfill"
    TARGET_2A_PLUS_OPENSEED = "Target-2A"
    TARGET_2B_PLUS_CERTSYNTH = "Target-2B"
    TARGET_2C_PLUS_GALOISSTRAT = "Target-2C"
    TARGET_FULL = "Target-Full"
    PURE_LLM_BASELINE = "Pure-LLM"
    UNGATED_SLICE_LLM = "Ungated-Slice-LLM"
    ABLATION_EXHAUSTIVE_AI = "Ablation-Exhaustive-AI"
    ABLATION_WEAK_UPDATE_ONLY = "Ablation-Weak-Update"
    ABLATION_HEURISTIC_FIXED = "Ablation-Heuristic-Fixed"
    ABLATION_UNIFORM_FULL_PARTITION = "Ablation-Uniform-Full"


_GLOBAL_ONLY_PRESETS = frozenset(
    {
        AblationPreset.TARGET_0_GLOBAL_BASE,
        AblationPreset.TARGET_0_PLUS_GLOBAL_ENHANCED,
        AblationPreset.UNGATED_SLICE_LLM,
    }
)


@dataclass(frozen=True, slots=True)
class AnalysisConfig:
    """Select analysis stages, resource limits, and offline LLM configuration."""

    preset: AblationPreset
    enable_global_base: bool
    enable_local_refine: bool
    enable_smt: bool
    prefer_z3: bool
    enable_backfill: bool
    enable_open_seed: bool
    enable_cert_synth: bool
    enable_galois_strat: bool
    is_pure_llm_only: bool
    max_slice_funcs: int = 25
    max_slice_stmts: int = 4000
    max_local_states: int = 256
    smt_branch_timeout_ms: int = 50
    smt_chain_timeout_ms: int = 150
    llm_token_budget: int = 50_000
    llm_model_id: str = "deterministic-mock"
    sqlite_cache_path: str = ":memory:"
    pointer: PointerAnalysisOptions = field(default_factory=PointerAnalysisOptions)
    ai: AbstractInterpOptions = field(default_factory=AbstractInterpOptions)
    max_refinement_queries: int = 200

    @classmethod
    def from_preset(
        cls,
        preset: AblationPreset,
        token_budget: int = 50_000,
        cache_path: str = ":memory:",
    ) -> AnalysisConfig:
        """Construct the validated AnalysisConfig for an AblationPreset."""
        return build_preset_config(preset, token_budget=token_budget, cache_path=cache_path)


def _partition_mode(preset: AblationPreset) -> TracePartitionMode:
    if preset in (AblationPreset.TARGET_FULL, AblationPreset.TARGET_2C_PLUS_GALOISSTRAT):
        return TracePartitionMode.GALOIS_STRAT_GUIDED
    if preset is AblationPreset.ABLATION_HEURISTIC_FIXED:
        return TracePartitionMode.HEURISTIC_FIXED
    if preset is AblationPreset.ABLATION_UNIFORM_FULL_PARTITION:
        return TracePartitionMode.UNIFORM_FULL
    return TracePartitionMode.UNPARTITIONED


def _pointer_options(preset: AblationPreset) -> PointerAnalysisOptions:
    if preset in (AblationPreset.TARGET_0_GLOBAL_BASE, AblationPreset.UNGATED_SLICE_LLM):
        return PointerAnalysisOptions(
            context_policy=ContextPolicyKind.INSENSITIVE,
            heap_context_depth=0,
            container_sensitivity=ContainerSensitivityMode.COARSE_ELEM,
            enable_dict_identity_keys=False,
            keyword_context_mode=KeywordContextMode.NONE,
            mro_and_descriptor_mode=MRODescriptorMode.C3_MRO_ONLY,
            entry_point_discovery=EntryPointDiscoveryMode.PUBLIC_API_AND_MAIN,
        )
    return PointerAnalysisOptions()


def _ai_options(preset: AblationPreset) -> AbstractInterpOptions:
    return AbstractInterpOptions(
        scalar_domain_level=ScalarDomainLevel.BOUNDED_CONSTS,
        reflective_name_window=1,
        enable_strong_updates=preset is not AblationPreset.ABLATION_WEAK_UPDATE_ONLY,
        widening_delay=1,
        trace_partition_mode=_partition_mode(preset),
    )


def _slice_limits(preset: AblationPreset) -> tuple[int, int, int]:
    if preset is AblationPreset.ABLATION_EXHAUSTIVE_AI:
        return 10_000, 200_000, 10_000
    return 25, 4000, 200


def build_preset_config(
    preset: AblationPreset, token_budget: int = 50_000, cache_path: str = ":memory:"
) -> AnalysisConfig:
    """Build and validate the reproducible configuration for a preset."""
    if not isinstance(preset, AblationPreset):
        raise ValueError(f"Unknown ablation preset {preset!r}")
    global_only = preset in _GLOBAL_ONLY_PRESETS
    local_only = preset is AblationPreset.TARGET_1A_STANDALONE_LOCAL_AI
    pure_llm = preset is AblationPreset.PURE_LLM_BASELINE
    deterministic_pipeline = not (global_only or local_only or pure_llm)
    no_backfill = preset is AblationPreset.TARGET_1B_NO_BACKFILL
    full = preset is AblationPreset.TARGET_FULL
    max_funcs, max_stmts, max_queries = _slice_limits(preset)
    config = AnalysisConfig(
        preset=preset,
        enable_global_base=not (local_only or pure_llm),
        enable_local_refine=not (global_only or pure_llm),
        enable_smt=deterministic_pipeline,
        prefer_z3=False,
        enable_backfill=deterministic_pipeline and not no_backfill,
        enable_open_seed=full or preset is AblationPreset.TARGET_2A_PLUS_OPENSEED,
        enable_cert_synth=full or preset is AblationPreset.TARGET_2B_PLUS_CERTSYNTH,
        enable_galois_strat=full or preset is AblationPreset.TARGET_2C_PLUS_GALOISSTRAT,
        is_pure_llm_only=pure_llm,
        max_slice_funcs=max_funcs,
        max_slice_stmts=max_stmts,
        llm_token_budget=token_budget,
        sqlite_cache_path=cache_path,
        pointer=_pointer_options(preset),
        ai=_ai_options(preset),
        max_refinement_queries=max_queries,
    )
    validate_config_invariants(config)
    return config


def validate_config_invariants(cfg: AnalysisConfig) -> None:
    """Reject invalid budgets and static stages in the pure LLM baseline."""
    if cfg.max_slice_funcs <= 0:
        raise ValueError("max_slice_funcs must be positive")
    if cfg.llm_token_budget < 0:
        raise ValueError("llm_token_budget must be nonnegative")
    if type(cfg.max_refinement_queries) is not int or cfg.max_refinement_queries < 0:
        raise ValueError("max_refinement_queries must be a nonnegative integer")
    if cfg.is_pure_llm_only and (cfg.enable_global_base or cfg.enable_local_refine):
        raise ValueError("Pure-LLM must disable the global base and local refinement")
    validate_pointer_options(cfg.pointer)
    validate_ai_options(cfg.ai)
