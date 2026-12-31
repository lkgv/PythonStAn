"""Pin the typed analysis schema and each field's runtime validation."""

from collections.abc import Callable
from dataclasses import FrozenInstanceError, asdict, replace
from enum import Enum
from typing import cast

import pytest

from pythonstan.tcb_core.options import (
    AbstractInterpOptions,
    ContainerDomainLevel,
    ContainerSensitivityMode,
    ContextPolicyKind,
    EntryPointDiscoveryMode,
    ExceptionPrecisionMode,
    InterprocSliceMode,
    KeywordContextMode,
    MethodContextRule,
    MRODescriptorMode,
    PointerAnalysisOptions,
    ScalarDomainLevel,
    StdlibSummaryTier,
    TracePartitionMode,
    WorklistSchedulePolicy,
    validate_ai_options,
    validate_pointer_options,
)

_POINTER = PointerAnalysisOptions()
_AI = AbstractInterpOptions()
_Options = PointerAnalysisOptions | AbstractInterpOptions
_OptionValue = Enum | int | float | str | None

_POLICIES = (
    "0-cfa",
    "1-cfa",
    "2-cfa",
    "3-cfa",
    "1-obj",
    "2-obj",
    "3-obj",
    "1-type",
    "2-type",
    "3-type",
    "1-rcv",
    "2-rcv",
    "3-rcv",
    "1-param",
    "2-param",
    "3-param",
    "1c1o",
    "2c1o",
    "1c2o",
    "selective-1obj-init",
)

# Each row binds one options field to the exact JSON names accepted by its enum.
_ENUMS = (
    (_POINTER, "context_policy", ContextPolicyKind, _POLICIES),
    (
        _POINTER,
        "container_sensitivity",
        ContainerSensitivityMode,
        ("coarse_elem", "tuple_exact_dict_const", "full_index_and_identity_key"),
    ),
    (_POINTER, "keyword_context_mode", KeywordContextMode, ("none", "receiver_key_v1")),
    (
        _POINTER,
        "mro_and_descriptor_mode",
        MRODescriptorMode,
        ("disabled", "c3_mro_only", "full_c3_and_descriptors"),
    ),
    (
        _POINTER,
        "stdlib_summary_tier",
        StdlibSummaryTier,
        ("minimal_builtins", "tier1_core_stdlib", "tier2_with_stubs"),
    ),
    (
        _POINTER,
        "entry_point_discovery",
        EntryPointDiscoveryMode,
        ("module_top_only", "public_api_and_main", "framework_aware_roots"),
    ),
    (
        _POINTER,
        "worklist_schedule_policy",
        WorklistSchedulePolicy,
        ("fifo", "lifo_scc_priority", "consumer_fair"),
    ),
    (
        _AI,
        "scalar_domain_level",
        ScalarDomainLevel,
        ("atoms_only", "bounded_consts", "consts_plus_interval_and_str_pattern"),
    ),
    (
        _AI,
        "container_domain_level",
        ContainerDomainLevel,
        ("heap_slots_only", "exact_tuple_and_dict_parts", "full_views_and_iterators"),
    ),
    (
        _AI,
        "trace_partition_mode",
        TracePartitionMode,
        ("unpartitioned", "heuristic_fixed", "galois_strat_guided", "uniform_full"),
    ),
    (
        _AI,
        "interprocedural_slice_mode",
        InterprocSliceMode,
        ("root_scope_only", "bottom_up_summaries", "bounded_inline_plus_summaries"),
    ),
    (
        _AI,
        "exception_precision_mode",
        ExceptionPrecisionMode,
        ("coarse_catch_all", "typed_mro_exception_routing"),
    ),
)

_BOUNDS = (
    (_POINTER, "heap_context_depth", 0, 2),
    (_POINTER, "max_tuple_exact_slots", 1, 32),
    (_POINTER, "max_dict_exact_keys", 1, 128),
    (_POINTER, "max_const_quotient_k", 2, 64),
    (_POINTER, "max_solver_steps", 1_000, 2_000_000),
    (_AI, "max_const_ints", 1, 32),
    (_AI, "max_const_strs", 1, 64),
    (_AI, "max_tuple_len_exact", 1, 32),
    (_AI, "max_tuple_alts", 1, 16),
    (_AI, "max_dict_parts", 1, 64),
    (_AI, "range_enum_window", 1, 64),
    (_AI, "reflective_name_window", 1, 32),
    (_AI, "widening_delay", 1, 16),
    (_AI, "narrowing_iterations", 0, 8),
    (_AI, "max_partitions_per_block", 1, 32),
    (_AI, "max_inline_depth", 0, 5),
)

_BOOL_FIELDS = (
    (_POINTER, "enable_dict_identity_keys"),
    (_AI, "enable_branch_refinement"),
    (_AI, "enable_short_circuit_cofactoring"),
    (_AI, "enable_narrowing"),
)


class _IntegerSubclass(int):
    pass


class _OtherPolicy(Enum):
    SELECTIVE_1OBJ_INIT = "selective-1obj-init"


def test_pointer_default_schema() -> None:
    assert asdict(_POINTER) == {
        "context_policy": ContextPolicyKind.SELECTIVE_1OBJ_INIT,
        "method_context_rules": (),
        "heap_context_depth": 1,
        "container_sensitivity": ContainerSensitivityMode.FULL_INDEX_AND_IDENTITY_KEY,
        "max_tuple_exact_slots": 8,
        "max_dict_exact_keys": 32,
        "enable_dict_identity_keys": True,
        "keyword_context_mode": KeywordContextMode.RECEIVER_KEY_V1,
        "mro_and_descriptor_mode": MRODescriptorMode.FULL_C3_AND_DESCRIPTORS,
        "stdlib_summary_tier": StdlibSummaryTier.TIER2_WITH_STUBS,
        "entry_point_discovery": EntryPointDiscoveryMode.FRAMEWORK_AWARE_ROOTS,
        "worklist_schedule_policy": WorklistSchedulePolicy.LIFO_SCC_PRIORITY,
        "max_const_quotient_k": 16,
        "max_solver_steps": 200_000,
        "fixpoint": None,
        "expand_starred_generators": False,
        "literal_methodcaller": False,
        "batch_additive_backfills": False,
        "enforce_slice_bounds": False,
        "external_library_callers": False,
        "include_private_library_callers": False,
        "separate_decorator_returns": False,
    }
    validate_pointer_options(_POINTER)


def test_ai_default_schema() -> None:
    assert asdict(_AI) == {
        "scalar_domain_level": ScalarDomainLevel.CONSTS_PLUS_INTERVAL_AND_STR_PATTERN,
        "max_const_ints": 8,
        "max_const_strs": 12,
        "container_domain_level": ContainerDomainLevel.FULL_VIEWS_AND_ITERATORS,
        "max_tuple_len_exact": 8,
        "max_tuple_alts": 4,
        "max_dict_parts": 24,
        "range_enum_window": 16,
        "reflective_name_window": 8,
        "enable_branch_refinement": True,
        "enable_short_circuit_cofactoring": True,
        "enable_strong_updates": True,
        "widening_delay": 3,
        "enable_narrowing": True,
        "narrowing_iterations": 2,
        "trace_partition_mode": TracePartitionMode.GALOIS_STRAT_GUIDED,
        "max_partitions_per_block": 8,
        "interprocedural_slice_mode": InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES,
        "max_inline_depth": 2,
        "exception_precision_mode": ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING,
    }
    validate_ai_options(_AI)


def _replace_field(opts: _Options, field: str, value: _OptionValue) -> _Options:
    # Deliberately pass dynamic values through the public constructor for runtime validation.
    runtime_replace: Callable[..., _Options] = replace
    return runtime_replace(opts, **{field: value})


@pytest.mark.parametrize(("opts", "field", "enum_type", "spellings"), _ENUMS)
def test_enum_schema_and_type_validation(
    opts: _Options, field: str, enum_type: type[Enum], spellings: tuple[str, ...]
) -> None:
    assert tuple(member.value for member in enum_type) == spellings
    for spelling in spellings:
        member = enum_type(spelling)
        assert getattr(_replace_field(opts, field, member), field) is member
    for invalid in (spellings[0], _OtherPolicy.SELECTIVE_1OBJ_INIT, False, 1, None):
        with pytest.raises(ValueError, match=field):
            _replace_field(opts, field, invalid)


@pytest.mark.parametrize(("opts", "field", "lower", "upper"), _BOUNDS)
def test_integer_boundaries_and_strict_types(
    opts: _Options, field: str, lower: int, upper: int
) -> None:
    for valid in (lower, upper):
        changed = _replace_field(opts, field, valid)
        assert getattr(changed, field) == valid
    for invalid in (
        lower - 1,
        upper + 1,
        -1,
        10**9,
        True,
        False,
        float(lower),
        str(lower),
        _IntegerSubclass(lower),
    ):
        with pytest.raises(ValueError, match=field):
            _replace_field(opts, field, invalid)


@pytest.mark.parametrize(("opts", "field"), _BOOL_FIELDS)
def test_boolean_fields_reject_numeric_and_other_types(opts: _Options, field: str) -> None:
    for valid in (True, False):
        assert getattr(_replace_field(opts, field, valid), field) is valid
    for invalid in (0, 1, "True", None):
        with pytest.raises(ValueError, match=field):
            _replace_field(opts, field, invalid)


def test_method_rules_allow_exact_and_wildcard_patterns() -> None:
    exact = MethodContextRule("pkg.handlers", "pkg.handlers.C.resolve", ContextPolicyKind.OBJ_2)
    pattern = MethodContextRule("pkg.*", "pkg.*.resolve", ContextPolicyKind.CALL_1)
    opts = PointerAnalysisOptions(method_context_rules=(exact, pattern))
    assert opts.method_context_rules == (exact, pattern)
    assert hash(opts) == hash(replace(opts))
    for value in (opts, _AI, exact, pattern):
        assert not hasattr(value, "__dict__")
    with pytest.raises(FrozenInstanceError):
        opts.__setattr__("context_policy", ContextPolicyKind.INSENSITIVE)
    with pytest.raises(FrozenInstanceError):
        _AI.__setattr__("max_const_ints", 1)
    with pytest.raises(FrozenInstanceError):
        exact.__setattr__("module", "different")


def test_method_rules_reject_untyped_rows_and_members() -> None:
    policy = ContextPolicyKind.CALL_2
    mutable_rows: list[MethodContextRule] = []
    for raw in (mutable_rows, None, ("pkg.resolve",), (("pkg", "pkg.resolve", policy),)):
        with pytest.raises(ValueError, match="method_context_rules"):
            PointerAnalysisOptions(method_context_rules=cast(tuple[MethodContextRule, ...], raw))
    with pytest.raises(ValueError, match="module"):
        MethodContextRule(cast(str, 3), "pkg.resolve", policy)
    with pytest.raises(ValueError, match="qualname"):
        MethodContextRule("pkg", cast(str, 2), policy)
    with pytest.raises(ValueError, match="policy"):
        MethodContextRule("pkg", "pkg.resolve", cast(ContextPolicyKind, "2-cfa"))
    for blank in ("", " \t"):
        with pytest.raises(ValueError, match="module"):
            MethodContextRule(blank, "pkg.resolve", policy)
        with pytest.raises(ValueError, match="qualname"):
            MethodContextRule("pkg", blank, policy)
