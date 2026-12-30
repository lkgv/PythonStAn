"""Unit tests for CARD-S10-PILOT3 soundness auditor, three-valued reachability, and InferCG adapter."""

from __future__ import annotations

from pathlib import Path

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.infercg_baseline_adapter import run_infercg_on_project
from pythonstan.clients_and_eval.state_inclusion_auditor import (
    audit_state_inclusion,
    evaluate_hotspot_narrowing,
    extract_two_level_gate_funnel,
    issubtype_or_concretizes,
)
from pythonstan.clients_and_eval.three_valued_reachability_client import (
    ReachabilityVerdict,
    build_cascade_recovery_profile,
    classify_three_valued_reachability,
    discover_unified_entry_roots,
    evaluate_binary_or_5signal_baseline,
)
from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.tcb_core.protocols import RawCallEdgeDTO
from pythonstan.untrusted_llm.budget_and_cache import LLMRequest, LLMResponse


class _RealFlagTestClient:
    def complete(self, req: LLMRequest) -> LLMResponse:
        return LLMResponse('{"candidates":["pkg.ImplA.handle"]}', 20, 8, False, 12.5, "gemini-3.8-flash", True)


def test_state_inclusion_and_exact_first_local_projection(tmp_path: Path) -> None:
    src = (
        "class Base:\n    pass\n"
        "class Sub(Base):\n    def work(self):\n        return 42\n"
        "def helper(flag):\n"
        "    x = Sub()\n"
        "    return x.work()\n"
    )
    (tmp_path / "mod.py").write_text(src, encoding="utf-8")
    out = DemandDrivenOrchestrator().run_project(str(tmp_path))
    recs = TypeInferenceClient().extract_project_types(out)
    truth = {
        ("mod", "helper", "x"): frozenset({"mod.Sub"}),
        ("mod", "helper", "<return>"): frozenset({"builtins.int"}),
    }
    rep = audit_state_inclusion(recs, truth, output=out)
    assert rep.certified_closed_violations == 0
    assert rep.normal_exit_dead_violations == 0
    assert rep.covered_inclusion_rate == 1.0
    assert issubtype_or_concretizes("builtins.bool", "builtins.int")
    assert issubtype_or_concretizes("builtins.dict_keys", "collections.abc.MappingView")


def test_three_valued_reachability_zero_false_silence_and_selectivity(tmp_path: Path) -> None:
    (tmp_path / "lib.py").write_text(
        "class Active:\n"
        "    def ping(self):\n        return 1\n"
        "    def validate_hook(self):\n        return 2\n"
        "class UnusedDecoy:\n"
        "    def dead(self):\n        return -1\n"
        "def never_called():\n    return 0\n",
        encoding="utf-8",
    )
    (tmp_path / "test_lib.py").write_text(
        "import lib\n"
        "def test_run():\n"
        "    obj = lib.Active()\n"
        "    return obj.ping()\n",
        encoding="utf-8",
    )
    out = DemandDrivenOrchestrator().run_project(str(tmp_path))
    edges = CallGraphClient().extract_call_graph(out)
    roots = discover_unified_entry_roots(out)
    exec_fns = frozenset({"lib.Active.ping"})
    rep, verdicts = classify_three_valued_reachability(out, edges, roots, exec_fns)
    assert rep.false_silence_count == 0
    assert verdicts["lib.Active.ping"] is ReachabilityVerdict.REACHABLE
    assert verdicts["lib.UnusedDecoy.dead"] is ReachabilityVerdict.CERTIFIED_UNREACHABLE
    assert verdicts["lib.never_called"] is ReachabilityVerdict.CERTIFIED_UNREACHABLE
    assert rep.certified_unreachable_selectivity > 0.5
    s5 = evaluate_binary_or_5signal_baseline(
        out, [(e.caller_scope, e.callee_qualname) for e in edges], roots, exec_fns, tool_label="5Sig", use_5signal=True
    )
    assert s5.false_silence_count == 0


def test_hotspot_funnel_cascade_and_infercg_adapter(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg.py"
    pkg.write_text(
        "class ImplA:\n    def handle(self):\n        return 1\n"
        "class ImplB:\n    def handle(self):\n        return 2\n"
        "def dispatch(x):\n    return x.handle()\n",
        encoding="utf-8",
    )
    out = DemandDrivenOrchestrator().run_project(str(tmp_path))
    e_base = (
        RawCallEdgeDTO("pkg", "pkg.dispatch", 6, "pkg.ImplA.handle", "Exact"),
        RawCallEdgeDTO("pkg", "pkg.dispatch", 6, "pkg.ImplB.handle", "Exact"),
    )
    e_ref = (RawCallEdgeDTO("pkg", "pkg.dispatch", 6, "pkg.ImplA.handle", "Exact"),)
    truth = frozenset({("pkg.dispatch", "pkg.ImplA.handle")})
    hot = evaluate_hotspot_narrowing(e_base, e_ref, truth)
    assert hot.refined_monomorphic_rate == 1.0
    assert hot.eliminated_spurious_edges == 1
    assert hot.lost_truth_edges == 0
    funnel = extract_two_level_gate_funnel({"open_seed_accepted": 3, "galois_partitions_applied": 5, "sound_gate_merges": 2}, e_ref)
    assert funnel.s2c_net_effective_partitions == 3
    cas = build_cascade_recovery_profile(out, frozenset({"pkg.dispatch"}), frozenset({"pkg.ImplA.handle"}), (), e_ref, e_ref)
    assert cas.t1b_exec_reached == 1
    icg = run_infercg_on_project(out, _RealFlagTestClient(), str(tmp_path / "icg.sqlite3"), truth_edges=truth)
    assert icg.all_from_real_api
    assert icg.pruned_recall == 1.0
