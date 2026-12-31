"""Exercise paired production settings and audit both kinds of degradation."""

from collections.abc import Iterable
from dataclasses import fields, replace
from functools import partial
from pathlib import Path

import pytest

from pythonstan.clients_and_eval import config_truth_verifier as verifier
from pythonstan.clients_and_eval.config import AblationPreset as Preset
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
from pythonstan.clients_and_eval.soundness_diff_guard import (
    AblationMonotonicityGuard,
    AblationStageAudit,
    OpenPortCeilingGuard,
    SoundnessDiffGuard,
)
from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.options import AbstractInterpOptions, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.tcb_core.protocols import RawCallEdgeDTO


@pytest.fixture(scope="module")
def config_truth() -> verifier.ConfigTruthReport:
    return verifier.verify_all_options_differential()


def test_report_lists_every_authority_field_and_counts_measured_differences(
    config_truth: verifier.ConfigTruthReport,
) -> None:
    inventory = (*fields(PointerAnalysisOptions), *fields(AbstractInterpOptions))
    assert [entry.option for entry in config_truth.evidence] == [field.name for field in inventory]
    assert config_truth.total == 42
    live = {entry.option for entry in config_truth.evidence if entry.verified}
    assert config_truth.verified_live == len(live)
    assert live.issuperset(
        {
            "context_policy",
            "fixpoint",
            "expand_starred_generators",
            "literal_methodcaller",
            "external_library_callers",
            "include_private_library_callers",
            "batch_additive_backfills",
            "enforce_slice_bounds",
            "separate_decorator_returns",
            "method_context_rules",
            "heap_context_depth",
            "keyword_context_mode",
            "mro_and_descriptor_mode",
            "stdlib_summary_tier",
            "entry_point_discovery",
            "worklist_schedule_policy",
            "max_const_quotient_k",
            "max_solver_steps",
            "scalar_domain_level",
            "container_domain_level",
            "max_tuple_len_exact",
            "max_dict_parts",
            "enable_branch_refinement",
            "enable_short_circuit_cofactoring",
            "interprocedural_slice_mode",
        }
    )
    for entry in config_truth.evidence:
        if entry.verified:
            assert (
                entry.lower is not None and entry.upper is not None and entry.lower != entry.upper
            )
            assert not entry.reason
        else:
            assert entry.reason
    assert config_truth.dead_options == tuple(
        entry.option for entry in config_truth.evidence if not entry.verified
    )


def test_reflective_window_closes_only_when_both_names_fit(
    config_truth: verifier.ConfigTruthReport,
) -> None:
    (observed,) = (
        entry for entry in config_truth.evidence if entry.option == "reflective_name_window"
    )
    assert observed.lower == ((), True)
    assert observed.upper == ((("str", "first"), ("str", "second")), False)
    assert observed.verified


@pytest.mark.parametrize("option", ["trace_partition_mode", "max_partitions_per_block"])
def test_trace_options_keep_both_distinct_receiver_paths(
    config_truth: verifier.ConfigTruthReport,
    option: str,
) -> None:
    (observed,) = (entry for entry in config_truth.evidence if entry.option == option)
    assert observed.lower == ((), True)
    assert observed.upper == ((("int", 11), ("int", 22)), False)
    assert observed.verified


def test_range_window_changes_the_observed_iteration_value(
    config_truth: verifier.ConfigTruthReport,
) -> None:
    (observed,) = (entry for entry in config_truth.evidence if entry.option == "range_enum_window")
    assert observed.lower == ((), True)
    assert observed.upper == ((("int", 0),), False)
    assert observed.verified


@pytest.mark.parametrize(
    ("option", "steps"),
    [("widening_delay", (3, 0)), ("enable_narrowing", (0, 1)), ("narrowing_iterations", (0, 4))],
)
def test_fixpoint_options_measure_actual_work_with_the_same_closed_result(
    config_truth: verifier.ConfigTruthReport,
    option: str,
    steps: tuple[int, int],
) -> None:
    (observed,) = (entry for entry in config_truth.evidence if entry.option == option)
    exact = ((("str", "good"),), False)
    assert (observed.lower, observed.upper) == ((steps[0], exact), (steps[1], exact))
    assert observed.verified


def test_inline_depth_changes_completed_work_and_checked_summary_reuse(
    config_truth: verifier.ConfigTruthReport,
) -> None:
    (row,) = (entry for entry in config_truth.evidence if entry.option == "max_inline_depth")
    exact = ((("int", 7),), False)
    assert (row.lower, row.upper) == ((3, 2, 10, exact), (39, 0, 0, exact))
    assert row.verified


def test_inline_differential_requires_published_counts() -> None:
    (probe,) = (item for item in verifier._PROBES if item.option == "max_inline_depth")
    without_call_frame = replace(probe, source=probe.source + "after = 1\n")
    unknown_metric = replace(
        probe,
        observe=partial(verifier._local_work, "interproc_calls", ("unpublished",), probe.observe),
    )
    for unavailable in (without_call_frame, unknown_metric):
        row = verifier._run(unavailable)
        assert row.lower is None and row.upper is None
        assert not row.verified and row.reason


@pytest.mark.parametrize("option", ("container_sensitivity", "max_tuple_exact_slots"))
def test_global_tuple_options_select_the_proved_position(
    config_truth: verifier.ConfigTruthReport, option: str
) -> None:
    (row,) = (entry for entry in config_truth.evidence if entry.option == option)
    assert row.lower == ((("str", "first"), ("str", "second")), False)
    assert row.upper == ((("str", "second"),), False)
    assert row.verified and not row.reason


def test_exception_precision_refines_the_native_outer_handler(
    config_truth: verifier.ConfigTruthReport,
) -> None:
    (row,) = (
        entry for entry in config_truth.evidence if entry.option == "exception_precision_mode"
    )
    assert row.lower == ((), True)
    assert row.upper == ((("str", "outer"),), False)
    assert row.verified


def test_global_dict_budget_preserves_residual_entries(
    config_truth: verifier.ConfigTruthReport,
) -> None:
    (row,) = (entry for entry in config_truth.evidence if entry.option == "max_dict_exact_keys")
    assert row.lower == ((("str", "first"), ("str", "second")), False)
    assert row.upper == ((("str", "first"),), False)
    assert row.verified


def test_global_dict_identity_option_tracks_the_last_binding(
    config_truth: verifier.ConfigTruthReport,
) -> None:
    (row,) = (item for item in config_truth.evidence if item.option == "enable_dict_identity_keys")
    assert row.lower == ((("str", "other"), ("str", "overwritten"), ("str", "selected")), False)
    assert row.upper == ((("str", "selected"),), False)
    assert row.verified


def test_all_42_options_have_a_production_differential(
    config_truth: verifier.ConfigTruthReport,
) -> None:
    assert config_truth.verified_live == config_truth.total == 42, config_truth.dead_options
    assert config_truth.dead_options == ()


def test_inert_pair_does_not_pass_even_when_the_probe_expectation_is_inert() -> None:
    before = verifier._PROBES[0]
    probe = replace(
        before,
        choices=(before.choices[0], before.choices[0]),
        expected=(before.expected[0], before.expected[0]),
    )
    observed = verifier._run(probe)
    assert observed.lower == observed.upper == before.expected[0]
    assert not observed.verified and observed.reason


def test_verifier_reports_absent_and_advisory_evidence_as_unknown(tmp_path: Path) -> None:
    (tmp_path / "sample.py").write_text("def api(): return 7\n", encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    assert verifier._entry_port(output) is None
    assert verifier._fixpoint("widening_steps", output) is None

    advisory = ProductLatticeVal(
        v_exact=AdaptiveBitSet.singleton(ids.TRUE_ATOM_ID),
        v_heur=AdaptiveBitSet.singleton(ids.FALSE_ATOM_ID),
    )
    assert verifier._measure(output, advisory) is None


def test_disappearing_observer_coordinate_cannot_pass_the_pair() -> None:
    probe = next(probe for probe in verifier._PROBES if probe.option == "entry_point_discovery")
    result = verifier._run(replace(probe, source="unrelated_value = 7\n"))
    assert result.lower is None and result.upper is None
    assert not result.verified
    assert result.reason == "StopIteration"


def test_unregistered_option_evidence_remains_unverified() -> None:
    row = verifier._unmeasured("unregistered")
    assert (row.lower, row.upper, row.verified) == (None, None, False)
    assert row.reason == "No proven public differential."


def _open_and_closed_slots() -> tuple[ProductLatticeVal, ProductLatticeVal]:
    intern = ids.SessionInternTable()
    boundary = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, StmtId(1)))
    return ProductLatticeVal.from_open_port(boundary), ProductLatticeVal.from_exact_atom(
        ids.NONE_ATOM_ID
    )


def _stage(
    values: Iterable[ProductLatticeVal], *, present: bool, caller_open: bool = True
) -> AblationStageAudit:
    edge = RawCallEdgeDTO("pkg", "pkg.f", 2, "pkg:g", "Exact")
    trace = DynamicTraceBundle("pkg", frozenset({("pkg.f", "pkg.g")}), {}, 0, False)
    observed = SoundnessDiffGuard().audit(
        [], frozenset({edge}) if present else frozenset(), {"pkg.f": caller_open}, trace
    )
    return AblationStageAudit(observed, OpenPortCeilingGuard(0.75).audit(values))


def test_soundness_alone_cannot_clear_an_all_open_or_empty_result() -> None:
    opened, closed = _open_and_closed_slots()
    all_open = _stage((opened, opened), present=False)
    assert all_open.observed.passed_soundness
    assert all_open.open_ports.ratio == 1.0 and not all_open.open_ports.passed
    empty = _stage((), present=True)
    assert empty.open_ports.ratio is None and not empty.open_ports.passed
    mixed = _stage((opened, closed), present=True)
    assert mixed.open_ports.ratio == 0.5 and mixed.open_ports.passed
    with pytest.raises(ValueError, match="ceiling"):
        OpenPortCeilingGuard(1.0)


def test_ablation_guard_compares_real_dependencies_and_bisects_closed_miss() -> None:
    opened, closed = _open_and_closed_slots()
    complete = _stage((closed, closed), present=True)
    standalone = _stage((opened, closed), present=False)
    stages: dict[Preset, AblationStageAudit] = {
        preset: complete for preset in Preset if preset is not Preset.PURE_LLM_BASELINE
    }
    stages[Preset.TARGET_1A_STANDALONE_LOCAL_AI] = standalone
    guard = AblationMonotonicityGuard()
    assert guard.audit(stages).passed
    stages[Preset.TARGET_FULL] = _stage((opened, closed), present=False, caller_open=False)
    report = guard.audit(stages)
    assert not report.passed
    assert any("observed recall decreased" in item for item in report.violations)
    assert any("open-port ratio increased" in item for item in report.violations)
    (alert,) = report.closed_bugs
    assert alert.suspect_stage == "Stage3_LLM_or_Integration"
    assert not guard.audit({}).passed
