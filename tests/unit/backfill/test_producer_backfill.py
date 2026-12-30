"""Tests for additive evidence and caller-safe certified backfill."""

from __future__ import annotations

from dataclasses import replace

import pytest
from tests.fixtures.contract_mocks import (
    StubPointsToGraphView,
    StubSymbolIndexView,
    StubTamperIndexView,
)

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core.backfill.producer_backfill import (
    BackfillMode,
    DualModeBackfillBridge,
    select_highest_covered_anchor,
    verify_four_closure_conditions,
)
from pythonstan.tcb_core.global_base.incremental_solver import (
    DependencyFingerprint,
    EdgeKind,
    IncrementalPointsToSolver,
)
from pythonstan.tcb_core.ir_nodes import IRScopeUnit, ScopeKind
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
    SlotDescriptor,
    SlotKind,
    make_anchor_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.backward_slicer import BackwardSlice
from pythonstan.tcb_core.local_refine.transfer_engine import SliceRefinementSummary
from pythonstan.tcb_core.smt_seal.module_sealer import ModuleSealCertificate, SealStatus
from pythonstan.utils.immutable_map import ImmutableMap

pytestmark = pytest.mark.tier0
ENTRY = ScopeId(1)
OTHER = ScopeId(2)
READ = ScopeId(3)
SITE = StmtId(9)
FINGERPRINT = DependencyFingerprint((), frozenset({"pkg"}), 0)
SEALED = ModuleSealCertificate("pkg", SealStatus.SEALED, 0, ())


def _slice() -> BackwardSlice:
    return BackwardSlice(SITE, READ, (ENTRY, READ), (ENTRY,), False, (), 14)


def _summary() -> SliceRefinementSummary:
    return SliceRefinementSummary(
        ProductLatticeVal.from_exact_atom(NONE_ATOM_ID),
        frozenset(),
        ImmutableMap.empty(),
        (),
        False,
        False,
    )


def test_shared_helper_lifts_to_the_only_covered_call_site() -> None:
    intern = SessionInternTable()
    root = intern.intern_slot(make_anchor_slot_desc(SITE))
    first, second = StmtId(19), StmtId(20)
    graph = StubPointsToGraphView(
        callers={READ: ((ENTRY, first), (OTHER, second))}, closed_scopes={READ, ENTRY, OTHER}
    )
    expected = intern.intern_slot(make_anchor_slot_desc(first))
    assert select_highest_covered_anchor(root, _slice(), graph, intern) == (expected, ENTRY)
    all_covered = replace(_slice(), included_scopes=(ENTRY, OTHER, READ))
    assert select_highest_covered_anchor(root, all_covered, graph, intern) == (root, READ)
    ambiguous = replace(graph, closed_scopes={ENTRY, OTHER})
    assert select_highest_covered_anchor(root, all_covered, ambiguous, intern) is None
    nonanchor = intern.intern_slot(SlotDescriptor(SlotKind.VAR, READ, "x"))
    assert select_highest_covered_anchor(nonanchor, _slice(), graph, intern) is None
    specific_other_site = intern.intern_slot(make_anchor_slot_desc(StmtId(123)))
    assert select_highest_covered_anchor(specific_other_site, _slice(), graph, intern) is None
    cyclic = StubPointsToGraphView(callers={READ: ((READ, StmtId(24)),)})
    assert select_highest_covered_anchor(root, _slice(), cyclic, intern) is None


def test_each_closure_requirement_blocks_elimination() -> None:
    base, summary = _slice(), _summary()
    assert verify_four_closure_conditions(
        base, (SEALED,), summary, FINGERPRINT, 0
    ).can_eliminate_open_port
    for report in (
        verify_four_closure_conditions(
            replace(base, is_truncated=True), (SEALED,), summary, FINGERPRINT, 0
        ),
        verify_four_closure_conditions(
            base, (replace(SEALED, status=SealStatus.UNSEALED),), summary, FINGERPRINT, 0
        ),
        verify_four_closure_conditions(
            base, (), replace(summary, hit_state_watchdog=True), FINGERPRINT, 0
        ),
        verify_four_closure_conditions(base, (SEALED,), summary, FINGERPRINT, 1),
        verify_four_closure_conditions(
            base, (replace(SEALED, tamper_epoch=1),), summary, FINGERPRINT, 0
        ),
    ):
        assert not report.can_eliminate_open_port


def test_real_redirect_removes_only_certified_coarse_ports_and_revokes() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    unit = IRScopeUnit(
        READ,
        None,
        ScopeKind.MODULE,
        "pkg",
        "pkg",
        "pkg.py",
        None,
        (),
        frozenset(),
        frozenset(),
        (),
        (),
    )
    graph = IncrementalPointsToSolver(
        intern, norm, StubSymbolIndexView(scope_units={READ: unit}), StubTamperIndexView()
    )
    root = intern.intern_slot(make_anchor_slot_desc(SITE))
    coarse = intern.intern_slot(SlotDescriptor(SlotKind.VAR, READ, "ambiguous"))
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, SITE))
    graph.add_base_fact(coarse, ProductLatticeVal.from_open_port(port))
    graph.add_edge(coarse, root, EdgeKind.DEFAULT_COARSE_SUB)
    graph.solve_to_fixpoint()
    bridge = DualModeBackfillBridge()
    summary = _summary()
    additive = bridge.apply_refinement(root, _slice(), summary, (), FINGERPRINT, graph, intern, 0)
    assert additive and additive.mode is BackfillMode.ADDITIVE_EXPAND
    assert graph.get_slot_val(root).omega_open.contains(port)
    heur = replace(summary, used_heuristic_or_open=True)
    assert (
        bridge.apply_refinement(root, _slice(), heur, (SEALED,), FINGERPRINT, graph, intern, 0)
        is None
    )
    empty = replace(summary, target_slot_val=ProductLatticeVal.bottom())
    assert (
        bridge.apply_refinement(root, _slice(), empty, (SEALED,), FINGERPRINT, graph, intern, 0)
        is None
    )
    redirect = bridge.apply_refinement(
        root, _slice(), summary, (SEALED,), FINGERPRINT, graph, intern, 0
    )
    assert redirect and redirect.mode is BackfillMode.CERTIFIED_ANCHOR_REDIRECT
    assert redirect.eliminated_open_ports == (port,)
    assert graph.get_slot_val(root) == summary.target_slot_val
    graph.invalidate_certificate(redirect.cert_id)
    assert graph.get_slot_val(root).omega_open.contains(port)
    assert (
        bridge.apply_refinement(root, _slice(), summary, (SEALED,), FINGERPRINT, graph, intern, 0)
        is None
    )


def test_missing_scope_coverage_denies_redirect() -> None:
    intern = SessionInternTable()
    graph = IncrementalPointsToSolver(
        intern, ConstantQuotientNormalizer(intern), StubSymbolIndexView(), StubTamperIndexView()
    )
    root = intern.intern_slot(make_anchor_slot_desc(SITE))
    record = DualModeBackfillBridge().apply_refinement(
        root, _slice(), _summary(), (SEALED,), FINGERPRINT, graph, intern, 0
    )
    assert record and record.mode is BackfillMode.ADDITIVE_EXPAND


def test_cluster_queries_by_root_producer_groups_consumers_and_reuses_closed_alias() -> None:
    from pythonstan.tcb_core.backfill.demand_producer_worklist import (
        can_reuse_cluster_summary,
        cluster_queries_by_root_producer,
    )
    from pythonstan.tcb_core.global_base.fast_path import QueryObsKind, QuerySpec, QueryTargetKind
    from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
    from pythonstan.tcb_core.lattice.intern_table import (
        AtomDescriptor,
        AtomKind,
        make_call_target_slot_desc,
        make_var_slot_desc,
    )
    from pythonstan.tcb_core.local_refine.backward_slicer import MethodSafeBackwardSlicer

    intern = SessionInternTable()
    fn_a = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.fn_a"))
    fn_b = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.fn_b"))
    poly = ProductLatticeVal(v_exact=bitset_from_ints((fn_a, fn_b)))
    prod_anchor = intern.intern_slot(make_anchor_slot_desc(StmtId(10)))
    var_slot = intern.intern_slot(make_var_slot_desc(ENTRY, "fn"))
    call1_slot = intern.intern_slot(make_call_target_slot_desc(StmtId(11)))
    call2_slot = intern.intern_slot(make_call_target_slot_desc(StmtId(12)))
    other_anchor = intern.intern_slot(make_anchor_slot_desc(StmtId(30)))
    graph = StubPointsToGraphView(
        slot_values={
            prod_anchor: poly, var_slot: poly, call1_slot: poly, call2_slot: poly, other_anchor: poly,
        },
        producers={var_slot: (prod_anchor,), call1_slot: (var_slot,), call2_slot: (var_slot,)},
    )
    q_prod = QuerySpec(StmtId(10), ENTRY, prod_anchor, QueryObsKind.RUNTIME_TYPE, target_kind=QueryTargetKind.VALUE)
    q_c1 = QuerySpec(StmtId(11), ENTRY, call1_slot, QueryObsKind.CALLEE, target_kind=QueryTargetKind.CALL_CALLEE)
    q_c2 = QuerySpec(StmtId(12), ENTRY, call2_slot, QueryObsKind.CALLEE, target_kind=QueryTargetKind.CALL_CALLEE)
    q_other = QuerySpec(StmtId(30), OTHER, other_anchor, QueryObsKind.RUNTIME_TYPE, target_kind=QueryTargetKind.VALUE)
    slicer = MethodSafeBackwardSlicer(None, lambda: {StmtId(10): ENTRY, StmtId(11): ENTRY, StmtId(12): ENTRY, StmtId(30): OTHER})
    clusters = cluster_queries_by_root_producer((q_c1, q_c2, q_prod, q_other), slicer, graph, intern)
    assert len(clusters) == 2
    main_task = clusters[0]
    assert main_task.producer_anchor == prod_anchor and main_task.representative_query == q_prod
    assert set(main_task.dependent_consumers) == {q_c1, q_c2}
    assert len(cluster_queries_by_root_producer((q_c1, q_c2, q_prod, q_other), slicer, graph, intern, max_clusters=1)) == 1
    closed_rep = replace(_summary(), target_slot_val=ProductLatticeVal.from_exact_atom(fn_a))
    assert can_reuse_cluster_summary(main_task, closed_rep, q_c1, graph, intern)
    open_port = intern.intern_port(OpenBoundaryPort(OpenPortKind.OPEN_CONTAINER_LOOKUP, StmtId(10)))
    open_rep = replace(_summary(), target_slot_val=ProductLatticeVal(v_exact=bitset_from_ints((fn_a,)), omega_open=bitset_from_ints((open_port,))))
    assert not can_reuse_cluster_summary(main_task, open_rep, q_c1, graph, intern)


def test_additive_expand_preserves_open_ports_and_blocks_heuristic_laundering() -> None:
    from pythonstan.tcb_core.backfill.producer_backfill import settle_additive_backfills
    from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
    from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor, AtomKind

    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    unit = IRScopeUnit(
        READ, None, ScopeKind.MODULE, "pkg", "pkg", "pkg.py", None, (), frozenset(), frozenset(), (), (),
    )
    solver = IncrementalPointsToSolver(
        intern, norm, StubSymbolIndexView(scope_units={READ: unit}), StubTamperIndexView()
    )
    root = intern.intern_slot(make_anchor_slot_desc(SITE))
    downstream = intern.intern_slot(SlotDescriptor(SlotKind.VAR, READ, "consumer"))
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.OPEN_CONTAINER_LOOKUP, SITE))
    solver.add_base_fact(root, ProductLatticeVal.from_open_port(port))
    solver.add_edge(root, downstream, EdgeKind.DEFAULT_COARSE_SUB)
    solver.solve_to_fixpoint()

    fn_atom = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.handler"))
    bridge = DualModeBackfillBridge()
    laundered = replace(
        _summary(),
        target_slot_val=ProductLatticeVal(v_exact=bitset_from_ints((fn_atom,)), v_heur=bitset_from_ints((fn_atom,))),
    )
    assert bridge.apply_refinement(root, _slice(), laundered, (SEALED,), FINGERPRINT, solver, intern, 0) is None

    unsealed_summary = replace(
        _summary(),
        target_slot_val=ProductLatticeVal(v_exact=bitset_from_ints((fn_atom,)), omega_open=bitset_from_ints((port,))),
        used_heuristic_or_open=True,
    )
    rec = bridge.apply_refinement(root, replace(_slice(), is_truncated=True), unsealed_summary, (), FINGERPRINT, solver, intern, 0)
    assert rec is not None and rec.mode is BackfillMode.ADDITIVE_EXPAND
    settle_additive_backfills(solver)
    assert solver.get_slot_val(downstream).v_exact.contains(fn_atom)
    assert solver.get_slot_val(root).omega_open.contains(port)


def test_pep570_overlay_prunes_incompatible_functions_and_preserves_decorated_or_dual_polarity(
    tmp_path,
) -> None:
    from runpy import run_path

    from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
    from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
    from pythonstan.clients_and_eval.failure_taxonomy import collect_call_anchor_status
    from pythonstan.clients_and_eval.soundness_diff_guard import SoundnessDiffGuard
    from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

    src = (
        "def wrap(fn):\n"
        "    def inner(*a, **k): return fn(1, 2, 3)\n"
        "    return inner\n"
        "def one_arg(x): return x + 1\n"
        "def three_args(x, y, z): return x + y + z\n"
        "@wrap\n"
        "def decorated_three(x, y, z): return x + y + z\n"
        "class Holder:\n"
        "    def take_self_and_one(self, x): return x\n"
        "    def take_four(self, x, y, z): return x + y + z\n"
        "def dispatch_plain(flag, x):\n"
        "    cb = None\n"
        "    if flag:\n"
        "        cb = one_arg\n"
        "    else:\n"
        "        cb = three_args\n"
        "    return cb(x)\n"
        "def dispatch_table(key, x):\n"
        "    tbl = {'a': one_arg, 'b': three_args}\n"
        "    fn = tbl[key]\n"
        "    return fn(x)\n"
        "def dispatch_decorated(flag, x):\n"
        "    cb = one_arg if flag else decorated_three\n"
        "    return cb(x)\n"
        "def dispatch_unbound_attr(flag):\n"
        "    cls = Holder if flag else Holder\n"
        "    fn = Holder.take_self_and_one if flag else Holder.take_four\n"
        "    return fn(cls(), 7)\n"
    )
    (tmp_path / "pkg_mod.py").write_text(src, encoding="utf-8")
    ns = run_path(str(tmp_path / "pkg_mod.py"))
    assert ns["dispatch_plain"](True, 10) == 11
    assert ns["dispatch_table"]("a", 10) == 11
    assert ns["dispatch_decorated"](False, 10) == 6
    assert ns["dispatch_unbound_attr"](True) == 7

    base = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    refined = DemandDrivenOrchestrator().run_project(str(tmp_path))
    cg = CallGraphClient()
    edges = cg.extract_call_graph(refined)

    plain_callees = {e.callee_qualname for e in edges if e.caller_scope == "pkg_mod.dispatch_plain"}
    assert plain_callees == {"pkg_mod:one_arg"}

    tbl_callees = {e.callee_qualname for e in edges if e.caller_scope == "pkg_mod.dispatch_table"}
    assert tbl_callees == {"pkg_mod:one_arg"}

    dec_callees = {e.callee_qualname for e in edges if e.caller_scope == "pkg_mod.dispatch_decorated"}
    assert "pkg_mod:one_arg" in dec_callees
    assert dec_callees & {"pkg_mod:decorated_three", "pkg_mod:wrap.<locals>.inner"}

    unbound_callees = {e.callee_qualname for e in edges if e.caller_scope == "pkg_mod.dispatch_unbound_attr"}
    assert "pkg_mod:Holder.take_self_and_one" in unbound_callees
    assert "pkg_mod:Holder.take_four" not in unbound_callees

    open_base, total_base = collect_call_anchor_status(base)
    open_ref, total_ref = collect_call_anchor_status(refined)
    assert total_base == total_ref and open_ref < open_base

    dyn_truth = DynamicTraceBundle(
        "pep570_probe",
        frozenset({
            ("pkg_mod.dispatch_plain", "pkg_mod.one_arg"),
            ("pkg_mod.dispatch_table", "pkg_mod.one_arg"),
            ("pkg_mod.dispatch_unbound_attr", "pkg_mod.Holder.take_self_and_one"),
        }),
        {},
        1,
        False,
    )
    report = SoundnessDiffGuard().audit((), edges, cg.caller_open_boundaries(refined), dyn_truth)
    assert report.passed_soundness and not report.closed_bugs


def test_pep570_class_and_slice_subset_overlays_respect_metaclass_new_and_inherited_init(
    tmp_path,
) -> None:
    from runpy import run_path

    from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
    from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
    from pythonstan.clients_and_eval.soundness_diff_guard import SoundnessDiffGuard
    from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

    src = (
        "def pick_a(x): return x + 1\n"
        "def pick_b(x): return x + 2\n"
        "class BaseInit:\n"
        "    def __init__(self, x): self.x = x\n"
        "class SubGood(BaseInit):\n"
        "    pass\n"
        "class BadThree:\n"
        "    def __init__(self, x, y, z): self.x = x\n"
        "class Meta(type):\n"
        "    def __call__(cls, *a): return super().__call__(1, 2, 3)\n"
        "class WithMeta(metaclass=Meta):\n"
        "    def __init__(self, x, y, z): self.x = x\n"
        "class WithNew:\n"
        "    def __new__(cls, x):\n"
        "        obj = object.__new__(cls)\n"
        "        return obj\n"
        "    def __init__(self, x, y, z): pass\n"
        "def make_plain(flag):\n"
        "    cls = SubGood if flag else BadThree\n"
        "    return cls(42)\n"
        "def make_meta(flag):\n"
        "    cls = SubGood if flag else WithMeta\n"
        "    return cls(42)\n"
        "def make_custom_new(flag):\n"
        "    cls = SubGood if flag else WithNew\n"
        "    return cls(42)\n"
    )
    slice_src = (
        "def pick_a(x): return x + 1\n"
        "def pick_b(x): return x + 2\n"
        "def _sliced_dict_call():\n"
        "    tbl = {'a': pick_a, 'b': pick_b}\n"
        "    k = 'a' if True else 'b'\n"
        "    return tbl[k](10)\n"
        "SLICED_VAL = _sliced_dict_call()\n"
    )
    cls_dir, slice_dir = tmp_path / "cls_proj", tmp_path / "slice_proj"
    cls_dir.mkdir()
    slice_dir.mkdir()
    (cls_dir / "cls_mod.py").write_text(src, encoding="utf-8")
    (slice_dir / "slice_mod.py").write_text(slice_src, encoding="utf-8")
    ns = run_path(str(cls_dir / "cls_mod.py"))
    sns = run_path(str(slice_dir / "slice_mod.py"))
    assert ns["make_plain"](True).x == 42
    assert ns["make_meta"](False).x == 1
    assert sns["SLICED_VAL"] == 11

    out = DemandDrivenOrchestrator().run_project(str(cls_dir))
    slice_out = DemandDrivenOrchestrator().run_project(str(slice_dir))
    cg = CallGraphClient()
    edges = cg.extract_call_graph(out)
    slice_edges = cg.extract_call_graph(slice_out)

    plain = {e.callee_qualname for e in edges if e.caller_scope == "cls_mod.make_plain"}
    assert {"cls_mod:SubGood", "cls_mod:BaseInit.__init__"} <= plain
    assert not (plain & {"cls_mod:BadThree", "cls_mod:BadThree.__init__"})

    meta = {e.callee_qualname for e in edges if e.caller_scope == "cls_mod.make_meta"}
    assert "cls_mod:WithMeta" in meta

    cnew = {e.callee_qualname for e in edges if e.caller_scope == "cls_mod.make_custom_new"}
    assert "cls_mod:WithNew" in cnew

    sliced = {e.callee_qualname for e in slice_edges if e.caller_scope == "slice_mod._sliced_dict_call"}
    assert sliced == {"slice_mod:pick_a"} and (
        len(slice_out.mode_a_overlays) == 1
        or slice_out.activation_counters.mode_b_producer_redirects >= 1
    )

    truth = DynamicTraceBundle(
        "cls_probe",
        frozenset({
            ("cls_mod.make_plain", "cls_mod.BaseInit.__init__"),
            ("cls_mod.make_meta", "cls_mod.WithMeta.__init__"),
        }),
        {},
        1,
        False,
    )
    audit = SoundnessDiffGuard().audit((), edges, cg.caller_open_boundaries(out), truth)
    assert audit.passed_soundness and not audit.closed_bugs


def test_object_init_mro_shadowed_bound_method_and_stage2_poly_pruning(tmp_path) -> None:
    from runpy import run_path

    from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
    from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
    from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
    from pythonstan.clients_and_eval.soundness_diff_guard import SoundnessDiffGuard
    from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

    src = (
        "class PlainEmpty:\n"
        "    pass\n"
        "class TakesOne:\n"
        "    def __init__(self, x):\n"
        "        self.x = x\n"
        "class FieldRoot:\n"
        "    def __new__(cls, *args, **kwargs):\n"
        "        return object.__new__(cls)\n"
        "class ChoiceBase(FieldRoot):\n"
        "    def iter_items(self):\n"
        "        return ('base',)\n"
        "class ChoiceSub(ChoiceBase):\n"
        "    def iter_items(self):\n"
        "        return ('sub',) + super().iter_items()\n"
        "    def validate(self):\n"
        "        fn = self.iter_items\n"
        "        return fn()\n"
        "class WorkerA:\n"
        "    def execute(self, x):\n"
        "        return x + 1\n"
        "    def __getattr__(self, name):\n"
        "        return 0\n"
        "class WorkerB:\n"
        "    def execute(self, x, y, z):\n"
        "        return x + y + z\n"
        "class CmdObj:\n"
        "    def __init__(self, fn):\n"
        "        self.fn = fn\n"
        "    def __call__(self, *a):\n"
        "        return self.fn(*a)\n"
        "def dual_dec(label=None):\n"
        "    def wrap(fn):\n"
        "        return CmdObj(fn)\n"
        "    if callable(label):\n"
        "        return wrap(label)\n"
        "    return wrap\n"
        "@dual_dec('tag')\n"
        "def decorated_target():\n"
        "    return 99\n"
        "def build_obj(flag):\n"
        "    try:\n"
        "        cls = TakesOne if flag else PlainEmpty\n"
        "        return cls(7)\n"
        "    except RuntimeError as err:\n"
        "        return err\n"
        "def build_varargs(flag, extra):\n"
        "    cls = TakesOne if flag else PlainEmpty\n"
        "    return cls(*extra)\n"
        "def run_poly(flag):\n"
        "    w = WorkerA() if flag else WorkerB()\n"
        "    return w.execute(10)\n"
        "PROBE = (build_obj(True).x, build_varargs(False, ()), ChoiceSub().validate(), run_poly(True), decorated_target())\n"
    )
    mod_file = tmp_path / "poly_mod.py"
    mod_file.write_text(src, encoding="utf-8")
    ns = run_path(str(mod_file))
    assert ns["PROBE"][0] == 7 and ns["PROBE"][2] == ("sub", "base") and ns["PROBE"][3] == 11 and ns["PROBE"][4] == 99

    cg = CallGraphClient()
    cfg0 = build_preset_config(AblationPreset.TARGET_0_GLOBAL_BASE)
    cfg1 = build_preset_config(AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    out0 = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_global_base=cfg0.enable_global_base,
        enable_local_refine=cfg0.enable_local_refine,
        enable_smt=cfg0.enable_smt,
        enable_backfill=cfg0.enable_backfill,
        pointer_opts=cfg0.pointer,
        ai_opts=cfg0.ai,
    )
    out1 = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_global_base=cfg1.enable_global_base,
        enable_local_refine=cfg1.enable_local_refine,
        enable_smt=cfg1.enable_smt,
        enable_backfill=cfg1.enable_backfill,
        pointer_opts=cfg1.pointer,
        ai_opts=cfg1.ai,
    )
    edges0, edges1 = cg.extract_call_graph(out0), cg.extract_call_graph(out1)

    build_callees = {e.callee_qualname for e in edges1 if e.caller_scope == "poly_mod.build_obj"}
    assert "poly_mod:TakesOne" in build_callees and "poly_mod:PlainEmpty" not in build_callees

    vararg_callees = {e.callee_qualname for e in edges1 if e.caller_scope == "poly_mod.build_varargs"}
    assert {"poly_mod:TakesOne", "poly_mod:PlainEmpty"} <= vararg_callees

    val_callees = {e.callee_qualname for e in edges1 if e.caller_scope == "poly_mod.ChoiceSub.validate"}
    assert "poly_mod:ChoiceSub.iter_items" in val_callees
    assert "poly_mod:ChoiceBase.iter_items" not in val_callees

    sub_iter_callees = {e.callee_qualname for e in edges1 if e.caller_scope == "poly_mod.ChoiceSub.iter_items"}
    assert "poly_mod:ChoiceBase.iter_items" in sub_iter_callees

    poly_callees = {e.callee_qualname for e in edges1 if e.caller_scope == "poly_mod.run_poly"}
    assert "poly_mod:WorkerA.execute" in poly_callees
    assert "poly_mod:WorkerB.execute" not in poly_callees
    assert "poly_mod:WorkerA.__getattr__" not in poly_callees

    mod_line_41 = {e.callee_qualname for e in edges1 if e.caller_scope == "poly_mod" and e.callsite_line == 41}
    assert "poly_mod:CmdObj.__call__" not in mod_line_41
    pruned_callees = {e.callee_qualname for e in edges0 - edges1}
    assert {'poly_mod:PlainEmpty', 'poly_mod:WorkerB.execute', 'poly_mod:WorkerA.__getattr__'} <= pruned_callees
    assert out1.activation_counters.mode_a_consumer_overlays >= 1

    truth = DynamicTraceBundle(
        "poly_probe",
        frozenset({
            ("poly_mod.build_obj", "poly_mod.TakesOne.__init__"),
            ("poly_mod.ChoiceSub.validate", "poly_mod.ChoiceSub.iter_items"),
            ("poly_mod.ChoiceSub.iter_items", "poly_mod.ChoiceBase.iter_items"),
            ("poly_mod.run_poly", "poly_mod.WorkerA.execute"),
            ("poly_mod", "poly_mod.CmdObj.__call__"),
        }),
        {},
        1,
        False,
    )
    audit = SoundnessDiffGuard().audit((), edges1, cg.caller_open_boundaries(out1), truth)
    assert audit.passed_soundness and not audit.closed_bugs


def test_cb04_wrapper_cell_narrowing_and_instance_setattr_getattr(tmp_path):
    (tmp_path / "app.py").write_text(
        "def add_meta(tag):\n"
        "    def id_dec(fn):\n"
        "        return fn\n"
        "    return id_dec\n"
        "def with_ctx(fn):\n"
        "    def wrapped(*a, **kw):\n"
        "        return fn('ctx', *a, **kw)\n"
        "    return wrapped\n"
        "@with_ctx\n"
        "@add_meta('a')\n"
        "def target_one(ctx):\n"
        "    return ctx\n"
        "@add_meta('b')\n"
        "def other_plain():\n"
        "    return 1\n"
        "class Proxy:\n"
        "    def reset(self, k, v):\n"
        "        setattr(self, k, v)\n"
        "    def ping(self):\n"
        "        return 42\n"
        "    def __getattr__(self, name):\n"
        "        return name\n"
        "def entry():\n"
        "    p = Proxy()\n"
        "    p.reset('x', 1)\n"
        "    return target_one(), other_plain(), p.ping()\n",
        encoding="utf-8",
    )
    from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
    from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
    out = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=True, enable_smt=True, enable_backfill=True)
    edges = CallGraphClient().extract_call_graph(out)
    wrapped_callees = {e.callee_qualname for e in edges if "with_ctx.<locals>.wrapped" in e.caller_scope}
    entry_callees = {e.callee_qualname for e in edges if e.caller_scope.endswith("entry")}
    assert "app:target_one" in wrapped_callees
    assert "app:other_plain" not in wrapped_callees
    assert "app:Proxy.ping" in entry_callees
    assert "app:Proxy.__getattr__" not in entry_callees


def test_zero_pos_arg_dual_modal_decorator_prunes_factory_call_fanout(tmp_path) -> None:
    from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
    from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

    (tmp_path / "cmd_mod.py").write_text(
        "def _tag(f):\n"
        "    f._is_cmd = True\n"
        "    return f\n"
        "def cmd_dec(*args, admin=False):\n"
        "    def decorator(func):\n"
        "        return _tag(func)\n"
        "    return decorator(args[0]) if args else decorator\n"
        "class Suite:\n"
        "    @cmd_dec(admin=True)\n"
        "    def first_cmd(self, msg): return msg\n"
        "    @cmd_dec\n"
        "    def second_cmd(self, msg): return msg\n"
        "    @cmd_dec()\n"
        "    def third_cmd(self, msg): return msg\n",
        encoding="utf-8",
    )
    out0 = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    out1 = DemandDrivenOrchestrator().run_project(str(tmp_path))
    cg = CallGraphClient()
    e0 = {e.callee_qualname for e in cg.extract_call_graph(out0) if e.caller_scope == "cmd_mod.Suite" and e.callsite_line == 9}
    e1 = {e.callee_qualname for e in cg.extract_call_graph(out1) if e.caller_scope == "cmd_mod.Suite" and e.callsite_line == 9}
    assert len(e0) >= 3
    assert e1 == {"cmd_mod:cmd_dec", "cmd_mod:cmd_dec.<locals>.decorator"}
