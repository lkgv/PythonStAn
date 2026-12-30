"""Regression probes through the public demand-driven orchestrator."""

import json
import sys
from dataclasses import replace
from hashlib import sha256
from importlib.machinery import PathFinder
from inspect import CO_OPTIMIZED
from pathlib import Path
from runpy import run_path
from types import FrameType, ModuleType

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
from pythonstan.clients_and_eval.soundness_diff_guard import SoundnessDiffGuard
from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from pythonstan.frontend.entry_discovery import discover_entry_roots
from pythonstan.graph.cfg_model import BlockId
from pythonstan.tcb_core.backfill.producer_backfill import BackfillMode, DualModeBackfillBridge
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.gates.symbol_index_gate import SymbolIndexGate
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver
from pythonstan.tcb_core.ir_nodes import IRCallStmt, IRJumpCond, IRLoadSubscr
from pythonstan.tcb_core.ir_ops import IRWithEnter, IRWithExit
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.intern_table import AtomId, make_var_slot_desc
from pythonstan.tcb_core.options import (
    AbstractInterpOptions,
    EntryPointDiscoveryMode as EntryMode,
    InterprocSliceMode,
    PointerAnalysisOptions,
    ScalarDomainLevel,
    TracePartitionMode,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.tcb_core.protocols import PartitionStrategy, SliceTelemetryDTO
from pythonstan.tcb_core.smt_seal.module_sealer import SealStatus, StratifiedModuleSealer
from pythonstan.tcb_core.telemetry import InMemoryTelemetryRecorder, TelemetryEvent
from pythonstan.untrusted_llm.budget_and_cache import (
    DeterministicMockLLMClient,
    LLMRequest,
    LLMResponse,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)
from pythonstan.untrusted_llm.cert_synth import CertSynthAgent
from pythonstan.untrusted_llm.clue_sanitizer import SanitizedCluePack
from pythonstan.untrusted_llm.galois_strat import GaloisStratAgent
from pythonstan.untrusted_llm.open_seed import OpenSeedAgent

_REGISTRY_LOOP = "while test:\n    d['plugin'] = 11\n    test = a\n    a = b\n    b = c"


class _RecordingOfflineModel(DeterministicMockLLMClient):
    def __init__(self, choices: dict[str, str]) -> None:
        super().__init__(choices)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        return super().complete(request)


def _class_cohort_sources() -> dict[str, str]:
    classes = "class A:\n    def run(self): return 11\nclass B:\n    def run(self): return 23\n"
    selected = "x = A() if True else B()\nprobe = x.run()\n"
    guarded = (
        classes
        + "def __getattr__(name): return None\ndef _go():\n    "
        + selected.replace("\n", "\n    ")
        + "return probe\nprobe = _go()\n"
    )
    return {"guarded": guarded, "sealed": classes + selected}


def _write_native_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sources: dict[str, str]
) -> dict[str, ModuleType]:
    modules = {}
    for name, source in sources.items():
        path = tmp_path / f"{name}.py"
        path.write_text(source, encoding="utf-8")
        native = ModuleType(name)
        monkeypatch.setitem(sys.modules, name, native)
        exec(compile(source, str(path), "exec"), vars(native))
        modules[name] = native
    return modules


def _write_registry_cohort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loop: str
) -> dict[str, ModuleType]:
    sources = _class_cohort_sources()
    sources["registry"] = (
        "d = {'plugin': 'unregistered'}\ntest = True\na = True\nb = True\nc = False\n"
        + loop
        + "\nresult = d['plugin']\n"
    )
    return _write_native_modules(tmp_path, monkeypatch, sources)


@pytest.mark.parametrize("scenario", ["valid", "too_narrow", "foreign_callback"])
def test_isolated_registry_accepts_a_real_certificate_beside_both_backfill_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    loop = _REGISTRY_LOOP
    if scenario == "foreign_callback":
        mutation = (
            "    peer = __import__('guarded')\n"
            "    setattr(peer, 'A', peer.B)\n"
            "    repeated = peer._go()\n"
        )
        loop = loop.replace("while test:\n", f"while test:\n{mutation}")
    native = _write_registry_cohort(tmp_path, monkeypatch, loop)
    assert native["guarded"].probe == native["sealed"].probe == native["registry"].result == 11
    if scenario == "foreign_callback":
        assert native["registry"].repeated == 23

    invariant = "DictClosedKeys(d, {'plugin'})"
    postcondition = "DictClosedKeys(d, {})" if scenario == "too_narrow" else invariant
    reply = json.dumps({"header_inv": invariant, "post_summary": postcondition})
    model = _RecordingOfflineModel({"while test": reply, "REPAIR_ROUND_1": "{}"})
    cache = SQLiteResponseCache(":memory:")
    try:
        summarizer = CertSynthAgent(
            model, PriorityTokenBudgetLedger(), cache, "deterministic-mock", 1
        )
        output = DemandDrivenOrchestrator().run_project(str(tmp_path), loop_summarizer=summarizer)
    finally:
        cache.close()
    assert not output.syntax_residuals
    counters = output.activation_counters
    assert counters.inductive_gate_accepted == int(scenario == "valid")
    certified_modules = {
        record.dep_fingerprint.sealed_modules
        for record in output.backfill_records
        if record.mode is BackfillMode.CERTIFIED_ANCHOR_REDIRECT
    }
    if scenario == "foreign_callback":
        assert not output.mode_a_overlays
        assert frozenset({"sealed"}) not in certified_modules
        return
    assert counters.inductive_gate_checked == 1
    assert counters.mode_a_consumer_overlays == 1 and counters.mode_b_producer_redirects == 2
    assert certified_modules == {frozenset({"sealed"}), frozenset({"registry"})}
    prompt = json.loads(model.requests[0].user_prompt)
    assert prompt["loop_source"] == loop and prompt["scope"].startswith("registry:registry block ")
    if scenario == "too_narrow":
        repair = json.loads(model.requests[1].user_prompt)
        (leak,) = repair["feedback"]["leakage_diffs"]
        assert leak["obligation"] == "exit_entailment"
        assert leak["leaked_atoms"] == ["11"] and "'plugin'" in leak["slot_label"]
    else:
        assert len(model.requests) == 1


_PARTITIONED_REGISTRY = (
    "d = {'plugin': 'unregistered', 'fallback': 0}\nkey = 'fallback'\n"
    "test = True\na = True\nb = True\nc = True\nstop = False\n"
    "while test:\n    d['plugin'] = 11\n    key = 'plugin'\n"
    "    test = a\n    a = b\n    b = c\n    c = stop\nresult = d[key]\n"
)


def _native_cohort_edges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sources: dict[str, str]
) -> tuple[dict[str, ModuleType], DynamicTraceBundle]:
    observed: set[tuple[str, str]] = set()
    paths = {str(tmp_path / f"{name}.py"): name for name in sources}

    def observe(frame: FrameType, event: str, _arg: object) -> None:
        caller = frame.f_back
        if event != "call" or caller is None or not frame.f_code.co_flags & CO_OPTIMIZED:
            return
        target = paths.get(frame.f_code.co_filename)
        module = paths.get(caller.f_code.co_filename)
        if module is not None and target is not None:
            name = caller.f_code.co_qualname
            scope = module if name == "<module>" else f"{module}.{name}"
            observed.add((scope, f"{target}:{frame.f_code.co_qualname}"))

    previous = sys.getprofile()
    sys.setprofile(observe)
    try:
        native = _write_native_modules(tmp_path, monkeypatch, sources)
    finally:
        sys.setprofile(previous)
    truth = DynamicTraceBundle(tmp_path.name, frozenset(observed), {}, len(sources), False)
    return native, truth


def _run_full_cohort(root: Path, seed: bool) -> SessionOutput:
    cfg = build_preset_config(AblationPreset.TARGET_FULL)
    budget = PriorityTokenBudgetLedger(cfg.llm_token_budget)
    cache = SQLiteResponseCache(cfg.sqlite_cache_path)
    model = cfg.llm_model_id
    invariant = "DictClosedKeys(d, {'plugin','fallback'})"
    replies = {
        '"site":"reflection_handler"': json.dumps(
            {"candidates": ["reflect:Service.handle_ping", "reflect:Ghost"]}
        ),
        "d['plugin']": json.dumps({"header_inv": invariant, "post_summary": invariant}),
        '["registry",': json.dumps({"strategy": "ConstKey"}),
    }
    provider = DeterministicMockLLMClient(replies, model_id=model)
    try:
        injector = OpenSeedAgent(
            provider, budget, cache, SymbolIndexGate(), SanitizedCluePack((), ()), model
        )
        return DemandDrivenOrchestrator().run_project(
            str(root),
            seed_injector=injector if seed else None,
            loop_summarizer=CertSynthAgent(provider, budget, cache, model),
            partition_advisor=GaloisStratAgent(
                provider, budget, cache, SoundAbstractionGate(), model
            ),
            max_refinement_queries=cfg.max_refinement_queries,
            pointer_opts=cfg.pointer,
            ai_opts=cfg.ai,
        )
    finally:
        cache.close()


def _reflective_anchor(
    output: SessionOutput,
) -> tuple[IRCallStmt, tuple[str, ...]]:
    (unit,) = (
        unit
        for sid in output.sym_index.scope_ids_in_project()
        if (unit := output.sym_index.get_scope_unit(sid)).qualname == "reflect"
    )
    (read,) = (
        stmt for stmt in unit.stmts if isinstance(stmt, IRCallStmt) and stmt.func_var == "getattr"
    )
    (invoke,) = (
        stmt
        for stmt in unit.stmts
        if isinstance(stmt, IRCallStmt) and stmt.func_var == "reflection_handler"
    )
    anchor = output.intern.intern_slot(ids.make_call_target_slot_desc(invoke.stmt_id))
    value = output.pt_solver.get_slot_val(anchor)
    ports = tuple(output.intern.get_port(ids.PortId(port)) for port in value.omega_open)
    assert any(port.site_stmt_id == read.stmt_id for port in ports)
    assert value.omega_open and not value.v_exact
    heuristic = tuple(output.intern.get_atom(AtomId(atom)).qualname for atom in value.v_heur)
    return invoke, heuristic


@pytest.mark.parametrize("scenario", ["full", "seed_disabled", "reflective_hook"])
def test_native_five_way_closure_with_real_seed_and_loop_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    sources = _class_cohort_sources()
    sources["registry"] = _PARTITIONED_REGISTRY
    declaration = "class Service:\n    def handle_ping(self): return 47\n"
    if scenario == "reflective_hook":
        declaration += (
            "    def handle_other(self): return 83\n"
            "    def __getattribute__(self, label):\n"
            "        return object.__getattribute__(self, 'handle_other')\n"
        )
    sources["reflect"] = declaration + (
        "service = Service()\ntag = 'ping'\n"
        "reflection_handler = getattr(service, 'handle_' + tag)\nresult = reflection_handler()\n"
    )
    native, truth = _native_cohort_edges(tmp_path, monkeypatch, sources)
    assert native["guarded"].probe == native["sealed"].probe == native["registry"].result == 11
    assert native["reflect"].result == (83 if scenario == "reflective_hook" else 47)
    seeded = scenario != "seed_disabled"
    output = _run_full_cohort(tmp_path, seeded)
    assert not output.syntax_residuals
    counters = output.activation_counters
    assert counters.inductive_gate_accepted == 1 and counters.galois_partitions_applied > 0
    assert counters.inductive_gate_checked == 1
    invoke, candidates = _reflective_anchor(output)
    assert counters.open_seed_accepted == int(seeded)
    assert candidates == (("reflect.Service.handle_ping",) if seeded else ())
    if scenario == "reflective_hook":
        assert not output.mode_a_overlays
        assert all(
            "sealed" not in item.dep_fingerprint.sealed_modules for item in output.backfill_records
        )
        return
    assert truth.observed_edges == frozenset(
        {
            ("guarded", "guarded:_go"),
            ("guarded._go", "guarded:A.run"),
            ("sealed", "sealed:A.run"),
            ("reflect", "reflect:Service.handle_ping"),
        }
    )
    assert counters.mode_a_consumer_overlays == 1 and counters.mode_b_producer_redirects == 2
    assert counters.modules_sealed == 2
    roots = discover_entry_roots(EntryMode.FRAMEWORK_AWARE_ROOTS, output.sym_index, output.intern)
    assert len(roots) == counters.synthesized_entry_roots
    assert any(
        root.reason == "public_method"
        and output.sym_index.get_scope_unit(root.target_scope_id).qualname
        == "reflect.Service.handle_ping"
        for root in roots
    )
    client = CallGraphClient()
    edges = client.extract_call_graph(output)
    reflected = {
        (edge.callee_qualname, edge.provenance)
        for edge in edges
        if edge.caller_module == "reflect" and edge.callsite_line == invoke.span.start_line
    }
    assert reflected == ({("reflect:Service.handle_ping", "HeuristicSeed")} if seeded else set())
    report = SoundnessDiffGuard().audit((), edges, client.caller_open_boundaries(output), truth)
    assert report.passed_soundness and not report.closed_bugs
    if seeded:
        assert report.cg_observed_recall == 1 and not report.open_gaps
    else:
        assert [(gap.location, gap.missing_item) for gap in report.open_gaps] == [
            canonical_call_pair("reflect", "reflect:Service.handle_ping")
        ]


@pytest.mark.parametrize(
    ("with_hook", "enable_smt", "published"),
    ((True, True, True), (False, True, False), (True, False, False)),
)
def test_mode_a_consumes_only_a_live_unsealed_direct_call_overlay(
    tmp_path: Path, with_hook: bool, enable_smt: bool, published: bool
) -> None:
    hook = "def __getattr__(name): return None\n" if with_hook else ""
    source = (
        "def a(): return 11\ndef b(): return 23\n"
        + hook
        + "def _go():\n    selected = a if True else b\n    probe = selected()\n_go()\n"
    )
    path = tmp_path / "specimen.py"
    path.write_text(source, encoding="utf-8")
    native = ModuleType("specimen")
    witnessed: set[str] = set()

    def observe(frame: FrameType, event: str, _arg: object) -> None:
        if event == "call" and frame.f_code.co_filename == str(path):
            witnessed.add(frame.f_code.co_name)

    previous = sys.getprofile()
    sys.setprofile(observe)
    try:
        exec(compile(source, str(path), "exec"), vars(native))
    finally:
        sys.setprofile(previous)
    assert witnessed & {"a", "b"} == {"a"}
    if with_hook:
        assert native.missing is None and "missing" not in vars(native)

    ordinary = {"specimen:a", "specimen:b"}
    engine = DemandDrivenOrchestrator()
    coarse = engine.run_project(str(tmp_path), enable_local_refine=False, enable_backfill=False)
    output = engine.run_project(str(tmp_path), enable_smt=enable_smt, enable_backfill=False)
    assert coarse.pt_solver.call_edges() == output.pt_solver.call_edges()
    assert not output.syntax_residuals and not output.backfill_records
    status = (
        StratifiedModuleSealer()
        .evaluate_module("specimen", output.tamper_indexer, frozenset(), frozenset())
        .status
    )
    assert status is (SealStatus.PEP562_GUARDED if with_hook else SealStatus.SEALED)
    scope = next(
        unit
        for sid in output.sym_index.scope_ids_in_project()
        if (unit := output.sym_index.get_scope_unit(sid)).qualname == "specimen._go"
    )
    (site,) = (stmt for stmt in scope.stmts if isinstance(stmt, IRCallStmt))

    def visible(result: SessionOutput) -> set[str]:
        return {
            edge.callee_qualname
            for edge in CallGraphClient().extract_call_graph(result)
            if edge.caller_scope == scope.qualname and edge.callsite_line == site.span.start_line
        }

    assert visible(coarse) == ordinary
    assert visible(output) == ({"specimen:a"} if enable_smt else ordinary)
    assert output.activation_counters.mode_a_consumer_overlays == int(published)
    events = [event for event in output.telemetry_events if event.event_name == "publish_mode_a"]
    assert len(events) == int(published)
    assert len(output.mode_a_overlays) == int(published)
    if published:
        receipt = output.mode_a_overlays.get(site.stmt_id)
        assert receipt is not None
        assert receipt.selected == frozenset({"specimen:a"})
        assert receipt.excluded == frozenset({"specimen:b"})
        output.intern.intern_slot(replace(output.intern.get_slot(receipt.anchor), version_tag=(1,)))
        assert visible(output) == ordinary


@pytest.mark.parametrize(
    ("private", "first"), ((False, True), (False, False), (True, True), (True, False))
)
def test_mode_a_bound_call_differs_between_global_and_deterministic_presets(
    tmp_path: Path, private: bool, first: bool
) -> None:
    declarations = (
        "class A:\n    def run(self): return 11\nclass B:\n    def run(self): return 23\n"
        "def __getattr__(name): return None\n"
    )
    body = f"x = A() if {first} else B()\nprobe = x.run()\n"
    if private:
        body = "def _go():\n    " + body.replace("\n", "\n    ") + "return probe\nprobe = _go()\n"
    source = declarations + body
    path = tmp_path / "specimen.py"
    path.write_text(source, encoding="utf-8")
    native = ModuleType("specimen")
    exec(compile(source, str(path), "exec"), vars(native))
    assert native.probe == (11 if first else 23)
    assert native.missing is None and "missing" not in vars(native)

    engine = DemandDrivenOrchestrator()

    def run(preset: AblationPreset) -> SessionOutput:
        cfg = build_preset_config(preset)
        return engine.run_project(
            str(tmp_path),
            enable_global_base=cfg.enable_global_base,
            enable_local_refine=cfg.enable_local_refine,
            enable_smt=cfg.enable_smt,
            prefer_z3=cfg.prefer_z3,
            enable_backfill=cfg.enable_backfill,
            max_refinement_queries=cfg.max_refinement_queries,
            pointer_opts=cfg.pointer,
            ai_opts=cfg.ai,
        )

    coarse = run(AblationPreset.TARGET_0_GLOBAL_BASE)
    output = run(AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    assert not output.syntax_residuals and not output.backfill_records
    assert output.pt_solver.call_edges() == coarse.pt_solver.call_edges()
    assert not coarse.mode_a_overlays and coarse.activation_counters.mode_a_consumer_overlays == 0
    ((site, receipt),) = tuple(output.mode_a_overlays.items())
    assert output.activation_counters.mode_a_consumer_overlays == 1
    assert len(receipt.allocations) == 1 and len(receipt.constructors) == 2
    assert len(receipt.raw.omega_open) == 2 and receipt.local.is_closed_exact()
    assert output.pt_solver.get_slot_val(receipt.anchor) == receipt.raw
    unit = output.sym_index.get_scope_unit(receipt.scope_id)
    stmt = next(stmt for stmt in unit.stmts if stmt.stmt_id == site)
    assert isinstance(stmt, IRCallStmt) and stmt.target == "probe"

    def visible(result: SessionOutput) -> set[str]:
        return {
            edge.callee_qualname
            for edge in CallGraphClient().extract_call_graph(result)
            if edge.caller_scope == unit.qualname and edge.callsite_line == stmt.span.start_line
        }

    assert visible(coarse) == {"specimen:A.run", "specimen:B.run"}
    assert visible(output) == {f"specimen:{'A' if first else 'B'}.run"}


def _isolated_class_modules(scenario: str, private: bool) -> dict[str, str]:
    declarations = (
        "class A:\n    def run(self): return 11\nclass B:\n    def run(self): return 23\n"
    )
    body = "x = A() if True else B()\nprobe = x.run()\n"
    guarded = declarations + "def __getattr__(name): return None\n"
    if private:
        guarded += "def _go():\n    " + body.replace("\n", "\n    ") + "return probe\n"
        guarded += "probe = _go()\n"
    else:
        guarded += body
    if scenario == "alternate_entry":
        guarded += "first = probe\nA = B\nprobe = _go()\n"
    sealed = declarations + body
    if scenario == "sibling_import":
        sealed += "import guarded\n"
    if scenario == "sibling_mutation":
        sealed += "import guarded\nsetattr(guarded, 'A', B)\nsecond = guarded._go()\n"
    if scenario == "eager_sibling_default":
        sealed = (
            "class B:\n    def run(self): return 23\n"
            "class A:\n    def run(self, data=(setattr(__import__('guarded'), 'A', B),\n"
            "                             __import__('guarded')._go())): return 11\n" + body
        )
    if scenario == "public_sibling_entry":
        sealed = (
            declarations
            + "def go():\n    "
            + body.replace("\n", "\n    ")
            + "return probe\nprobe = go()\n"
        )
    if scenario == "sibling_expression_return":
        sealed = (
            declarations
            + "def _go():\n    x = A() if True else B()\n    return x.run()\nprobe = _go()\n"
        )
    return {"guarded": guarded, "sealed": sealed}


@pytest.mark.parametrize(
    ("scenario", "private"),
    [
        ("independent", False),
        ("independent", True),
        ("sibling_import", False),
        ("sibling_mutation", True),
        ("alternate_entry", True),
        ("eager_sibling_default", True),
        ("public_sibling_entry", False),
        ("sibling_expression_return", False),
    ],
)
def test_independent_modules_publish_consumer_and_producer_modes_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str, private: bool
) -> None:
    module_sources = _isolated_class_modules(scenario, private)
    hashes = {}
    native = {}
    for name, source in module_sources.items():
        path = tmp_path / f"{name}.py"
        path.write_text(source, encoding="utf-8")
        hashes[name] = sha256(path.read_bytes()).hexdigest()
        module = ModuleType(name)
        monkeypatch.setitem(sys.modules, name, module)
        exec(compile(source, str(path), "exec"), vars(module))
        native[name] = module
    assert native["sealed"].probe == 11
    assert native["guarded"].missing is None
    if scenario == "alternate_entry":
        assert (native["guarded"].first, native["guarded"].probe) == (11, 23)
    else:
        assert native["guarded"].probe == 11
    if scenario == "sibling_mutation":
        assert native["sealed"].second == 23
        assert native["guarded"].A is native["sealed"].B
    if scenario == "eager_sibling_default":
        assert native["sealed"].A.run.__defaults__ == ((None, 23),)
        assert native["guarded"].A is native["sealed"].B

    engine = DemandDrivenOrchestrator()
    coarse = engine.run_project(str(tmp_path), enable_local_refine=False)
    verified = engine.run_project(str(tmp_path))
    assert not verified.syntax_residuals
    (scope,) = (
        unit
        for sid in verified.sym_index.scope_ids_in_project()
        if (unit := verified.sym_index.get_scope_unit(sid)).qualname
        == ("guarded._go" if private else "guarded")
    )
    (site,) = (
        stmt for stmt in scope.stmts if isinstance(stmt, IRCallStmt) and stmt.target == "probe"
    )
    counters = verified.activation_counters
    accepted = scenario == "independent"
    assert counters.mode_a_consumer_overlays == int(accepted)
    assert counters.mode_b_producer_redirects == int(accepted)
    assert counters.modules_sealed == int(accepted)
    overlay = verified.mode_a_overlays.get(site.stmt_id)
    if not accepted:
        slot = verified.intern.intern_slot(ids.make_call_target_slot_desc(site.stmt_id))
        assert overlay is None and verified.pt_solver.get_slot_val(slot).omega_open
        return
    assert overlay is not None and overlay.selected == frozenset({"guarded:A.run"})
    assert overlay.excluded == frozenset({"guarded:B.run"})
    coarse_slot = coarse.intern.intern_slot(ids.make_call_target_slot_desc(site.stmt_id))
    assert verified.pt_solver.get_slot_val(overlay.anchor) == coarse.pt_solver.get_slot_val(
        coarse_slot
    )
    exported = {
        edge.callee_qualname
        for edge in CallGraphClient().extract_call_graph(verified)
        if edge.caller_scope == scope.qualname and edge.callsite_line == site.span.start_line
    }
    assert exported == {"guarded:A.run"}
    (record,) = verified.backfill_records
    assert record.mode is BackfillMode.CERTIFIED_ANCHOR_REDIRECT and record.eliminated_open_ports
    assert record.source_inventory == frozenset({"guarded", "sealed"})
    assert dict(record.dep_fingerprint.ast_hashes) == hashes
    assert record.dep_fingerprint.sealed_modules == frozenset({"sealed"})
    revised = tmp_path / "guarded.py"
    revised.write_text(module_sources["guarded"] + "\n# Revised source\n", encoding="utf-8")
    hashes["guarded"] = sha256(revised.read_bytes()).hexdigest()
    current = replace(record.dep_fingerprint, ast_hashes=tuple(sorted(hashes.items())))
    remaining = DualModeBackfillBridge().revalidate_or_revoke_records(
        (record,), current, verified.pt_solver
    )
    assert not remaining
    original = coarse.intern.intern_slot(verified.intern.get_slot(record.target_slot))
    assert verified.pt_solver.get_slot_val(record.target_slot) == coarse.pt_solver.get_slot_val(
        original
    )


@pytest.mark.parametrize("edit", ("dependency", "removed", "outside", "mode_a"))
def test_publication_revalidates_only_the_sources_used_by_its_proofs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edit: str
) -> None:
    scalar = "data = {0: 'other', 1: 11}\nkey = 0\nif True:\n    key = 1\nprobe = data[key]\n"
    sources = (
        _class_cohort_sources()
        if edit == "mode_a"
        else {"left": scalar, "right": scalar, "spare": "probe = 0\n"}
    )
    module = {"mode_a": "guarded", "outside": "spare"}.get(edit, "right")
    changed = tmp_path / f"{module}.py"
    for name, source in sources.items():
        (tmp_path / f"{name}.py").write_text(source)
    assert run_path(str(changed))["probe"] == (0 if edit == "outside" else 11)
    original_hash = sha256(changed.read_bytes()).hexdigest()
    revoked = []
    invalidate = IncrementalPointsToSolver.invalidate_certificate

    def track(solver: IncrementalPointsToSolver, cert: ids.CertId) -> None:
        revoked.append(cert)
        invalidate(solver, cert)

    monkeypatch.setattr(IncrementalPointsToSolver, "invalidate_certificate", track)

    class Editor:
        edited = False

        def record(self, event: TelemetryEvent) -> None:
            counter = (
                "mode_a_consumer_overlays" if edit == "mode_a" else "mode_b_producer_redirects"
            )
            if self.edited or not dict(event.counters).get(counter):
                return
            self.edited = True
            if edit == "removed":
                changed.unlink()
            else:
                replacement = "'replacement'" if edit == "outside" else "(11,)"
                literal = "0" if edit == "outside" else "11"
                changed.write_text(sources[module].replace(literal, replacement))

    engine, editor = DemandDrivenOrchestrator(), Editor()
    if edit == "outside":
        output = engine.run_project(str(tmp_path), telemetry=editor)
        dependencies = {tuple(dict(r.dep_fingerprint.ast_hashes)) for r in output.backfill_records}
        assert editor.edited and not revoked and dependencies == {("left",), ("right",)}
        types = TypeInferenceClient().extract_project_types(output)
        assert all(
            item.inferred_types == ("builtins.int",)
            for item in types
            if item.var_location == "probe"
        )
        assert run_path(str(changed))["probe"] == "replacement"
        return
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED") as captured:
        engine.run_project(str(tmp_path), telemetry=editor, enable_backfill=edit != "mode_a")
    assert editor.edited and captured.value.code == "SOURCE_SNAPSHOT_CHANGED"
    assert captured.value.location == str(changed) and original_hash in captured.value.detail
    assert revoked == ([] if edit == "mode_a" else [ids.CertId(2)])
    if edit == "removed":
        assert "unavailable" in captured.value.detail
    else:
        assert sha256(changed.read_bytes()).hexdigest() in captured.value.detail
        assert run_path(str(changed))["probe"] == (11,)


@pytest.mark.parametrize("route", ("global_only", "zero_queries", "syntax_residual"))
@pytest.mark.parametrize("edit", ("none", "compiled", "admission"))
def test_publication_rechecks_compiled_sources_without_local_cuts(
    tmp_path: Path, route: str, edit: str
) -> None:
    source = "probe = 41\n"
    if route == "syntax_residual":
        source += (
            "async def worker(manager):\n"
            "    async for item, *tail in manager:\n"
            "        return 41\n"
        )
    main, isolated = tmp_path / "main.py", tmp_path / "isolated.py"
    main.write_text(source)
    isolated.write_text("def bad(:\n")
    original_hash = sha256(main.read_bytes()).hexdigest()
    assert run_path(str(main))["probe"] == 41

    class Editor:
        observed_global_solve = False

        def record(self, event: TelemetryEvent) -> None:
            if (event.stage, event.event_name) != ("Stage1_Global", "activation"):
                return
            self.observed_global_solve = True
            if edit == "compiled":
                main.write_text(source.replace("probe = 41", "probe = 'changed'"))
            elif edit == "admission":
                isolated.write_text("admitted = 'changed'\n")

    engine, editor = DemandDrivenOrchestrator(), Editor()

    def run() -> SessionOutput:
        return engine.run_project(
            str(tmp_path),
            enable_local_refine=route != "global_only",
            max_refinement_queries=0 if route == "zero_queries" else 200,
            telemetry=editor,
        )

    if edit == "none":
        output = run()
        assert output.activation_counters.local_slices_executed == 0
        assert bool(output.syntax_residuals) == (route == "syntax_residual")
        assert not output.backfill_records and not output.refined_queries
        (probe,) = (
            r
            for r in TypeInferenceClient().extract_project_types(output)
            if r.var_location == "probe"
        )
        assert probe.inferred_types == ("builtins.int",)
    else:
        with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED") as failure:
            run()
        if edit == "compiled":
            assert failure.value.location == str(main)
            assert original_hash in failure.value.detail
            assert run_path(str(main))["probe"] == "changed"
        else:
            assert failure.value.location == str(isolated)
            assert run_path(str(isolated))["admitted"] == "changed"
    assert editor.observed_global_solve


@pytest.mark.parametrize("edit", ("source", "collision", "invalid", "excluded"))
def test_publication_rechecks_the_discovered_python_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edit: str
) -> None:
    scalar = "data = {0: 'other', 1: 11}\nkey = 0\nif True:\n    key = 1\nprobe = data[key]\n"
    left, right = tmp_path / "left.py", tmp_path / "right.py"
    for path in (left, right):
        path.write_text(scalar)
        assert run_path(str(path))["probe"] == 11
    # A preexisting syntax-isolated path belongs to the original discovery inventory.
    (tmp_path / "existing_invalid.py").write_text("def bad(:\n")
    target = tmp_path / ("left/__init__.py" if edit == "collision" else "new.py")
    native = ModuleType("left")
    exec(compile(scalar, str(left), "exec"), vars(native))
    monkeypatch.setitem(sys.modules, "left", native)
    payload = {
        "source": "import left\nleft.probe = 'replacement'\n",
        "invalid": "def invalid(:\n",
    }.get(edit, scalar)
    revoked: list[ids.CertId] = []
    invalidate = IncrementalPointsToSolver.invalidate_certificate

    def track(solver: IncrementalPointsToSolver, cert: ids.CertId) -> None:
        revoked.append(cert)
        invalidate(solver, cert)

    monkeypatch.setattr(IncrementalPointsToSolver, "invalidate_certificate", track)

    class Editor:
        edited = False

        def record(self, event: TelemetryEvent) -> None:
            if self.edited or not dict(event.counters).get("mode_b_producer_redirects"):
                return
            self.edited = True
            if edit == "excluded":
                hidden = tmp_path / ".hidden"
                hidden.mkdir()
                (hidden / "inside.py").write_text(scalar)
                target.symlink_to(left)
                (tmp_path / "linked").symlink_to(hidden, target_is_directory=True)
            else:
                target.parent.mkdir(exist_ok=True)
                target.write_text(payload)

    engine, editor = DemandDrivenOrchestrator(), Editor()
    if edit == "excluded":
        output = engine.run_project(str(tmp_path), telemetry=editor)
        assert editor.edited and not revoked
        assert output.activation_counters.mode_b_producer_redirects == 2
        assert len(output.backfill_records) == 2
        return
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED") as captured:
        engine.run_project(str(tmp_path), telemetry=editor)
    assert editor.edited and captured.value.location == str(target)
    assert revoked == [ids.CertId(1), ids.CertId(2)]
    if edit == "invalid":
        with pytest.raises(SyntaxError):
            run_path(str(target))
    elif edit == "source":
        assert vars(native)["probe"] == 11
        run_path(str(target))
        assert vars(native)["probe"] == "replacement"
    else:
        spec = PathFinder.find_spec("left", [str(tmp_path)])
        assert spec is not None and spec.origin == str(target)
        assert sha256(target.read_bytes()).digest() == sha256(left.read_bytes()).digest()


def test_publication_rejects_a_dependency_hidden_behind_a_directory_symlink(
    tmp_path: Path,
) -> None:
    folder, hidden = tmp_path / "pkg", tmp_path / ".retired"
    folder.mkdir()
    path = folder / "dependency.py"
    source = "data = {0: 'other', 1: 11}\nkey = 0\nif True:\n    key = 1\nprobe = data[key]\n"
    path.write_text(source)

    class RetireDirectory:
        moved = False

        def record(self, event: TelemetryEvent) -> None:
            if not self.moved and dict(event.counters).get("mode_b_producer_redirects"):
                self.moved = True
                folder.rename(hidden)
                folder.symlink_to(hidden, target_is_directory=True)

    editor = RetireDirectory()
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED") as captured:
        DemandDrivenOrchestrator().run_project(str(tmp_path), telemetry=editor)
    assert editor.moved and captured.value.location == str(path)
    assert "unavailable" in captured.value.detail
    assert not path.is_symlink() and path.read_text() == source
    assert run_path(str(path))["probe"] == 11


@pytest.mark.parametrize("repaired", (True, False))
def test_publication_rechecks_previously_isolated_paths_with_the_lexical_loader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repaired: bool
) -> None:
    left, old = tmp_path / "left.py", tmp_path / "previously_invalid.py"
    left.write_text(
        "data = {0: 'other', 1: 11}\nkey = 0\nif True:\n    key = 1\nprobe = data[key]\n"
    )
    old.write_text("def bad(:\n")
    native = ModuleType("left")
    exec(compile(left.read_bytes(), str(left), "exec"), vars(native))
    monkeypatch.setitem(sys.modules, "left", native)
    revoked: list[ids.CertId] = []
    invalidate = IncrementalPointsToSolver.invalidate_certificate

    def track(solver: IncrementalPointsToSolver, cert: ids.CertId) -> None:
        revoked.append(cert)
        invalidate(solver, cert)

    monkeypatch.setattr(IncrementalPointsToSolver, "invalidate_certificate", track)

    class EditDuringRedirect:
        edited = False

        def record(self, event: TelemetryEvent) -> None:
            if not self.edited and dict(event.counters).get("mode_b_producer_redirects"):
                self.edited = True
                source = "import left\nleft.probe = 'replacement'\n" if repaired else "return 7\n"
                old.write_text(source)

    editor, engine = EditDuringRedirect(), DemandDrivenOrchestrator()
    if not repaired:
        output = engine.run_project(str(tmp_path), telemetry=editor)
        assert editor.edited and len(output.backfill_records) == 1 and not revoked
        with pytest.raises(SyntaxError, match="outside function"):
            run_path(str(old))
        return
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED") as captured:
        engine.run_project(str(tmp_path), telemetry=editor)
    assert editor.edited and captured.value.location == str(old)
    assert revoked == [ids.CertId(1)]
    assert vars(native)["probe"] == 11
    run_path(str(old))
    assert vars(native)["probe"] == "replacement"


def test_publication_revokes_when_an_isolated_file_disappears_during_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "left.py").write_text(
        "data = {0: 'other', 1: 11}\nkey = 0\nif True:\n    key = 1\nprobe = data[key]\n"
    )
    isolated = tmp_path / "isolated.py"
    isolated.write_text("def bad(:\n")
    read_bytes = Path.read_bytes
    read_failures: list[str] = []
    revoked: list[ids.CertId] = []
    invalidate = IncrementalPointsToSolver.invalidate_certificate

    class ArmAfterRedirect:
        armed = False

        def record(self, event: TelemetryEvent) -> None:
            if dict(event.counters).get("mode_b_producer_redirects"):
                self.armed = True

    editor = ArmAfterRedirect()

    def read_during_publication(path: Path) -> bytes:
        if path == isolated and editor.armed:
            path.unlink()
        try:
            return read_bytes(path)
        except FileNotFoundError as exc:
            if path == isolated and exc.filename is not None:
                read_failures.append(exc.filename)
            raise

    def track(solver: IncrementalPointsToSolver, cert: ids.CertId) -> None:
        revoked.append(cert)
        invalidate(solver, cert)

    monkeypatch.setattr(Path, "read_bytes", read_during_publication)
    monkeypatch.setattr(IncrementalPointsToSolver, "invalidate_certificate", track)
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED") as captured:
        DemandDrivenOrchestrator().run_project(str(tmp_path), telemetry=editor)
    assert editor.armed and read_failures == [str(isolated)] and not isolated.exists()
    assert captured.value.location == str(isolated)
    assert "unreadable Python source" in captured.value.detail
    assert revoked == [ids.CertId(1)]


@pytest.mark.parametrize(
    ("reachable", "truncated", "enabled"),
    ((False, False, True), (True, False, True), (False, True, True), (False, False, False)),
)
def test_stage4_disproves_only_unreachable_module_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reachable: bool, truncated: bool, enabled: bool
) -> None:
    write = "    import seal_specimen\n    setattr(seal_specimen, 'token', 17)\n"
    stop = "    break\n"
    loop = write + stop if reachable else stop + write
    source = (
        "token = 7\nvalues = {0: 13, 1: 'other'}\nwhile True:\n"
        + loop
        + "    values = opaque()\nanswer = values[0]\nsecond = values[1]\n"
    )
    path = tmp_path / "seal_specimen.py"
    path.write_text(source, encoding="utf-8")
    native = ModuleType("seal_specimen")
    monkeypatch.setitem(sys.modules, native.__name__, native)
    exec(compile(source, str(path), "exec"), vars(native))
    assert vars(native)["token"] == (17 if reachable else 7)

    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_smt=False,
        enable_backfill=enabled,
        max_slice_stmts=1 if truncated else 4000,
    )
    assert not output.syntax_residuals
    (scope_id,) = output.sym_index.scope_ids_in_project()
    scope = output.sym_index.get_scope_unit(scope_id)
    (site,) = output.tamper_indexer.get_dyn_attr_write_sites(scope.module_qualname)
    graph = output.sym_index.get_cfg(scope_id)
    assert (BlockId(site) in graph.reverse_postorder()) is reachable
    certified = enabled and not truncated and not reachable
    assert output.activation_counters.mode_b_producer_redirects == 2 * int(certified)
    assert output.activation_counters.modules_sealed == int(certified)
    assert output.activation_counters.mode_a_consumer_overlays == 0
    records = {record.target_slot: record for record in output.backfill_records}
    assert len(records) == 2 * int(certified)
    loads = (stmt for stmt in scope.stmts if isinstance(stmt, IRLoadSubscr))
    for load, name in zip(loads, ("answer", "second"), strict=True):
        anchor = output.intern.intern_slot(ids.make_anchor_slot_desc(load.stmt_id))
        value = output.pt_solver.get_slot_val(anchor)
        constants = {output.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact}
        if certified:
            record = records[anchor]
            assert record.mode is BackfillMode.CERTIFIED_ANCHOR_REDIRECT
            assert record.dep_fingerprint.sealed_modules == frozenset({scope.module_qualname})
            assert record.dep_fingerprint.tamper_epoch == output.tamper_indexer.current_epoch()
            assert record.eliminated_open_ports
            assert value.is_closed_exact() and constants == {vars(native)[name]}
        else:
            assert constants == {vars(native)["answer"], vars(native)["second"]}
            assert value.omega_open


@pytest.mark.parametrize("enable_global_base", (False, True))
def test_public_global_activation_counts_settled_initializer_bindings(
    tmp_path: Path, enable_global_base: bool
) -> None:
    (tmp_path / "sample.py").write_text(
        "class Item:\n"
        "    def __init__(self, name):\n"
        "        self.name = name\n"
        "first = Item('first')\n"
        "second = Item('second')\n",
        encoding="utf-8",
    )
    sink = InMemoryTelemetryRecorder()
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_global_base=enable_global_base,
        enable_local_refine=False,
        telemetry=sink,
        pointer_opts=PointerAnalysisOptions(entry_point_discovery=EntryMode.MODULE_TOP_ONLY),
    )

    assert output.activation_counters.class_init_bindings == (2 if enable_global_base else 0)
    assert output.telemetry_events == sink.events()
    counts = [
        dict(event.counters)["class_init_bindings"]
        for event in output.telemetry_events
        if event.stage == "Stage1_Global" and event.event_name == "activation"
    ]
    assert counts == ([2] if enable_global_base else [])


def test_public_global_activation_counts_closed_function_once(tmp_path: Path) -> None:
    (tmp_path / "sample.py").write_text(
        "def identity(value): return value\n"
        "def uncalled(): return None\n"
        "first = identity(1)\n"
        "second = identity(2)\n",
        encoding="utf-8",
    )
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_local_refine=False,
        pointer_opts=PointerAnalysisOptions(entry_point_discovery=EntryMode.MODULE_TOP_ONLY),
    )
    assert output.activation_counters.class_init_bindings == 0
    assert output.activation_counters.per_scope_closed_funcs == 1


@pytest.mark.parametrize(
    ("delay", "narrow", "iterations", "expected_widening", "expected_narrowing"),
    ((1, False, 2, 3, 0), (1, True, 0, 3, 0), (1, True, 1, 3, 1), (8, False, 2, 0, 0)),
)
def test_public_fixpoint_events_report_performed_widening_and_narrowing(
    tmp_path: Path,
    delay: int,
    narrow: bool,
    iterations: int,
    expected_widening: int,
    expected_narrowing: int,
) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(
        "def choose():\n"
        "    i = 0\n"
        "    if i < 0:\n        return -1\n"
        "    while i < 3:\n"
        "        i = i + 1\n"
        "        if i < 0:\n            break\n"
        '    if i > 10:\n        box = ("bad",)\n'
        '    else:\n        box = ("good",)\n'
        "    return box[0]\n"
        "result = choose()\n",
        encoding="utf-8",
    )
    metrics = InMemoryTelemetryRecorder()
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_global_base=False,
        enable_smt=False,
        telemetry=metrics,
        ai_opts=AbstractInterpOptions(
            trace_partition_mode=TracePartitionMode.UNPARTITIONED,
            widening_delay=delay,
            enable_narrowing=narrow,
            narrowing_iterations=iterations,
        ),
    )
    assert _subscript_result(output) == (("good",), False)
    assert metrics.events() == output.telemetry_events
    local = tuple(event for event in output.telemetry_events if event.stage == "Stage2_Local")
    fixed, other, summary = local
    assert (fixed.event_name, fixed.duration_ms) == ("root_fixpoint", 0.0)
    assert dict(fixed.counters) == {
        "widening_steps": expected_widening,
        "narrowing_passes_run": expected_narrowing,
        "galois_partitions_applied": 0,
    }
    assert (other.event_name, other.duration_ms) == ("root_fixpoint", 0.0)
    assert dict(other.counters) == dict.fromkeys(dict(fixed.counters), 0)
    assert (summary.event_name, dict(summary.counters)) == (
        "refine_queries",
        {"local_slices_executed": 2, "inductive_gate_accepted": 0},
    )
    assert metrics.summarize_stage_ms()["Stage2_Local"] == summary.duration_ms
    assert output.activation_counters.narrowing_passes_run == expected_narrowing


@pytest.mark.parametrize(
    ("mode", "expected_partitions", "expected_result"),
    (
        (TracePartitionMode.UNPARTITIONED, 0, ((), True)),
        (TracePartitionMode.HEURISTIC_FIXED, 0, ((), True)),
        (TracePartitionMode.GALOIS_STRAT_GUIDED, 3, ((1, 2), False)),
        (None, 3, ((1, 2), False)),
    ),
)
def test_public_fixpoint_events_report_actual_guided_partitions(
    tmp_path: Path,
    mode: TracePartitionMode | None,
    expected_partitions: int,
    expected_result: tuple[tuple[object, ...], bool],
) -> None:
    module = tmp_path / "sample.py"
    module.write_text(
        "def choose(flag):\n"
        '    values = {"a": 1, "b": 2}\n'
        '    if flag is None:\n        name = "a"\n'
        '    else:\n        name = "b"\n'
        "    return values[name]\n",
        encoding="utf-8",
    )
    choose = run_path(str(module))["choose"]
    assert (choose(None), choose(0)) == (1, 2)

    class Advisor:
        def __init__(self) -> None:
            self.requests: list[SliceTelemetryDTO] = []

        def select_strategy(self, telemetry: SliceTelemetryDTO) -> PartitionStrategy:
            self.requests.append(telemetry)
            return PartitionStrategy.CONST_KEY

    advisor = Advisor()
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_global_base=False,
        enable_smt=False,
        partition_advisor=advisor,
        ai_opts=AbstractInterpOptions(trace_partition_mode=mode) if mode is not None else None,
    )
    assert len(advisor.requests) == (1 if expected_partitions else 0)
    if advisor.requests:
        assert advisor.requests[0].hotspot_qualname == "sample.choose"
    (event,) = (e for e in output.telemetry_events if e.event_name == "root_fixpoint")
    assert dict(event.counters)["galois_partitions_applied"] == expected_partitions
    assert output.activation_counters.galois_partitions_applied == expected_partitions
    assert _subscript_result(output) == expected_result


def _subscript_result(output: SessionOutput) -> tuple[tuple[object, ...], bool]:
    (load,) = (
        stmt
        for scope_id in output.sym_index.scope_ids_in_project()
        for stmt in output.sym_index.get_scope_unit(scope_id).stmts
        if isinstance(stmt, IRLoadSubscr)
    )
    result = output.refined_queries.get(load.stmt_id)
    assert result is not None
    constants = tuple(output.intern.get_atom(AtomId(atom)).const_val for atom in result.v_exact)
    return constants, bool(result.omega_open)


def test_public_scalar_option_reaches_the_local_tuple_query(tmp_path: Path) -> None:
    (tmp_path / "example.py").write_text(
        'def target():\n    return ("first", "second")[1 + 0]\n', encoding="utf-8"
    )
    pipeline = DemandDrivenOrchestrator()
    default = pipeline.run_project(str(tmp_path), enable_global_base=False, enable_smt=False)
    atoms_only = pipeline.run_project(
        str(tmp_path),
        enable_global_base=False,
        enable_smt=False,
        ai_opts=AbstractInterpOptions(scalar_domain_level=ScalarDomainLevel.ATOMS_ONLY),
    )
    assert _subscript_result(default) == (("second",), False)
    assert _subscript_result(atoms_only) == ((), True)


def test_public_short_circuit_option_changes_lowered_condition(tmp_path: Path) -> None:
    (tmp_path / "example.py").write_text('result = "" or right()\n', encoding="utf-8")
    pipeline = DemandDrivenOrchestrator()
    for enabled in (True, False):
        output = pipeline.run_project(
            str(tmp_path),
            enable_global_base=False,
            enable_local_refine=False,
            ai_opts=AbstractInterpOptions(enable_short_circuit_cofactoring=enabled),
        )
        (scope_id,) = output.sym_index.scope_ids_in_project()
        statements = output.sym_index.get_scope_unit(scope_id).stmts
        (jump,) = (stmt for stmt in statements if isinstance(stmt, IRJumpCond))
        (right,) = (stmt for stmt in statements if isinstance(stmt, IRCallStmt))
        assert right.func_var == "right" and right.target is not None
        assert (jump.cond_var == right.target) is enabled


@pytest.mark.parametrize(
    ("provider", "explicit", "open_import"),
    [
        (None, None, True),
        ('__all__ = ["f"]\ndef f(): return 7\n', ("f",), False),
        (
            '__all__ = ["f"]\n'
            'def mutate():\n    __all__.append("g")\n'
            "mutate()\ndef f(): return 7\ndef g(): return 8\n",
            None,
            True,
        ),
    ],
)
def test_public_star_import_uses_source_export_facts(
    tmp_path: Path, provider: str | None, explicit: tuple[str, ...] | None, open_import: bool
) -> None:
    (tmp_path / "main.py").write_text("from provider import *\nresult = f\n", encoding="utf-8")
    if provider is not None:
        (tmp_path / "provider.py").write_text(provider, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path))
    index = output.sym_index
    main = next(
        sid for sid in index.scope_ids_in_project() if index.get_scope_unit(sid).qualname == "main"
    )
    table = index.get_module_export_table("provider")
    assert (table.explicit_all if table is not None else None) == explicit
    assert index.has_open_star_import(main) is open_import
    slot = output.intern.intern_slot(make_var_slot_desc(main, "result"))
    result = output.pt_solver.get_slot_val(slot)
    names = {output.intern.get_atom(AtomId(atom)).qualname for atom in result.v_exact}
    assert names == ({"provider.f"} if provider is not None else set())
    assert bool(result.omega_open) is open_import
    assert not output.syntax_residuals


def test_public_partition_advisor_receives_measured_slice_features(tmp_path: Path) -> None:
    (tmp_path / "example.py").write_text(
        "def target(flag):\n"
        "    if flag:\n        ignored = 0\n"
        '    return ("first", "second")[1 + 0]\n',
        encoding="utf-8",
    )
    observed: list[SliceTelemetryDTO] = []

    class Advisor:
        def select_strategy(self, telemetry: SliceTelemetryDTO) -> PartitionStrategy:
            observed.append(telemetry)
            return PartitionStrategy.ZERO_INSENSITIVE

    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_global_base=False,
        enable_smt=False,
        max_local_states=12,
        partition_advisor=Advisor(),
    )
    (measured,) = observed
    assert measured.hotspot_qualname == "example.target"
    assert "branches=1 natural_loop_depth=0" in measured.signature_snippet
    assert "attr_dict_operations=1 points_to=available" in measured.signature_snippet
    assert (measured.current_state_count, measured.state_budget) == (1, 12)
    assert 0 < measured.attr_dict_op_ratio < 1
    assert _subscript_result(output) == (("second",), False)


def test_public_call_refinement_uses_the_original_source_snapshot(tmp_path: Path) -> None:
    (tmp_path / "example.py").write_text(
        'def choose():\n    return ("first", 7)[1 + 0]\n'
        "def entry():\n    return choose()\nresult = entry()\n",
        encoding="utf-8",
    )
    pipeline = DemandDrivenOrchestrator()
    for mode, expected, opened in (
        (InterprocSliceMode.ROOT_SCOPE_ONLY, {"first", 7}, True),
        (InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES, {7}, False),
    ):
        output = pipeline.run_project(
            str(tmp_path),
            enable_smt=False,
            enable_backfill=False,
            ai_opts=AbstractInterpOptions(interprocedural_slice_mode=mode),
        )
        symbols = output.sym_index
        entry = next(
            scope
            for sid in symbols.scope_ids_in_project()
            if (scope := symbols.get_scope_unit(sid)).qualname == "example.entry"
        )
        (call,) = (stmt for stmt in entry.stmts if isinstance(stmt, IRCallStmt))
        value = output.refined_queries.get(call.stmt_id)
        assert value is not None
        values = {output.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact}
        assert values == expected
        assert bool(value.omega_open) is opened


def test_public_context_lowering_uses_typed_hooks_and_keeps_property_edges(tmp_path: Path) -> None:
    (tmp_path / "example.py").write_text(
        "class Resource:\n"
        "    def __enter__(self): return self\n"
        "    def __exit__(self, typ, exc, tb): return False\n"
        "    @property\n    def prop(self): return 3\n"
        "def entry():\n"
        "    with Resource() as held:\n        return held.prop\n"
        "async def other():\n    async with 42 as held:\n        return held\n"
        "answer = entry()\n",
        encoding="utf-8",
    )
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_backfill=False)
    symbols = output.sym_index
    scopes = {
        symbols.get_scope_unit(sid).qualname: symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
    }
    for name, asynchronous in (("example.entry", False), ("example.other", True)):
        statements = scopes[name].stmts
        (enter,) = (stmt for stmt in statements if isinstance(stmt, IRWithEnter))
        assert enter.as_target is not None and enter.is_async is asynchronous
        exits = [stmt for stmt in statements if isinstance(stmt, IRWithExit)]
        assert exits and all(stmt.is_async is asynchronous for stmt in exits)
    graph = CallGraphClient()
    targets = {
        edge.callee_qualname
        for edge in graph.extract_call_graph(output)
        if edge.caller_scope == "example.entry"
    }
    assert {
        "example:Resource.__enter__",
        "example:Resource.__exit__",
        "example:Resource.prop",
    } <= targets
    assert graph.caller_open_boundaries(output)["example.entry"]
    assert not output.syntax_residuals


@pytest.mark.parametrize(
    ("mode", "activate_library", "activate_framework"),
    [
        (EntryMode.MODULE_TOP_ONLY, False, False),
        (EntryMode.PUBLIC_API_AND_MAIN, True, False),
        (EntryMode.FRAMEWORK_AWARE_ROOTS, True, True),
        (None, True, True),
    ],
)
def test_public_entry_discovery_reaches_solver_without_fabricating_callers(
    tmp_path: Path, mode: EntryMode | None, activate_library: bool, activate_framework: bool
) -> None:
    (tmp_path / "store.py").write_text(
        "class Store:\n"
        "    def set(self, value):\n"
        "        return self._save(value)\n"
        "    def _save(self, value):\n"
        "        return value\n",
        encoding="utf-8",
    )
    (tmp_path / "test_store.py").write_text(
        "def test_registered(fixture):\n    return fixture\n", encoding="utf-8"
    )
    pipeline = DemandDrivenOrchestrator()
    if mode is None:
        output = pipeline.run_project(str(tmp_path), enable_smt=False)
    else:
        output = pipeline.run_project(
            str(tmp_path),
            enable_smt=False,
            pointer_opts=PointerAnalysisOptions(entry_point_discovery=mode),
        )
    intern, solver, index = output.intern, output.pt_solver, output.sym_index
    names = {index.get_scope_unit(scope).qualname: scope for scope in index.scope_ids_in_project()}
    for name, label, expected in (
        ("store.Store.set", "value", activate_library),
        ("test_store.test_registered", "fixture", activate_framework),
    ):
        scope = names[name]
        param = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.PARAM, scope, label))
        ports = (
            intern.get_port(ids.PortId(port)) for port in solver.get_slot_val(param).omega_open
        )
        assert any(port.kind is ids.OpenPortKind.UNRESOLVED_PARAM for port in ports) is expected
        assert solver.callers_of_scope(scope) == ()
        assert not solver.is_all_callers_closed(scope)
    assert all(
        caller in names.values() and site >= 0
        for scope in names.values()
        for caller, site in solver.callers_of_scope(scope)
    )
    assert all(edge.callsite_line > 0 for edge in solver.call_edges())
    exported = CallGraphClient().extract_call_graph(output)
    observed = any(
        canonical_call_pair(edge.caller_scope, edge.callee_qualname)
        == ("store.Store.set", "store.Store._save")
        for edge in exported
    )
    assert observed is activate_library
    assert output.refined_queries
