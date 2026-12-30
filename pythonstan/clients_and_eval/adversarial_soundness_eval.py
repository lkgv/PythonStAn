"""Evaluate lattice soundness and recall under adversarial runtime overrides (RQ4)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final, TypeAlias

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, NormalizedCallEdge, canonical_call_pair
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
from pythonstan.clients_and_eval.soundness_diff_guard import DiffAuditReport, SoundnessDiffGuard
from pythonstan.clients_and_eval.type_inference_client import NormalizedTypeRecord, TypeInferenceClient
from pythonstan.frontend.ast_loader import discover_project_py_files, load_python_ast
from pythonstan.frontend.clue_extractor import UntrustedClueBundle, extract_ast_type_clues, parse_static_config_files
from pythonstan.frontend.symbol_index import module_qualname_from_path
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.errors import FrontendSyntaxIsolationError
from pythonstan.tcb_core.gates.symbol_index_gate import SymbolIndexGate
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.tcb_core.protocols import GatedSeedInjector, SymbolIndexView, VerifiedSeedReceipt
from pythonstan.untrusted_llm.budget_and_cache import LLMProviderClient, PriorityTokenBudgetLedger, SQLiteResponseCache
from pythonstan.untrusted_llm.clue_sanitizer import SanitizedCluePack, sanitize_clue_bundle
from pythonstan.untrusted_llm.open_seed import OpenSeedAgent

_DEFAULT_BUDGET_CAP: Final = 50_000
_CaseSpec: TypeAlias = tuple[str, tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]


@dataclass(slots=True)
class _SeedActivityRecorder(GatedSeedInjector):
    """Forward OpenSeed proposals while recording queried open ports and accepted receipts."""

    delegate: OpenSeedAgent
    queried_ports: tuple[tuple[ids.SlotId, StmtId, str], ...] = ()
    receipts: tuple[VerifiedSeedReceipt, ...] = ()

    def propose_verified_seeds(
        self,
        unresolved_ports: Sequence[tuple[ids.SlotId, StmtId, str]],
        sym_index: SymbolIndexView,
        intern: ids.SessionInternTable,
        norm: ConstantQuotientNormalizer,
    ) -> tuple[VerifiedSeedReceipt, ...]:
        self.queried_ports = tuple(unresolved_ports)
        self.receipts = self.delegate.propose_verified_seeds(unresolved_ports, sym_index, intern, norm)
        return self.receipts


def _build_clue_pack(root: Path) -> SanitizedCluePack:
    hints_acc, cfg_acc = [], list(parse_static_config_files(str(root)))
    for path in discover_project_py_files(str(root)):
        try:
            loaded = load_python_ast(path, module_qualname_from_path(str(root), path))
        except FrontendSyntaxIsolationError:
            continue
        thints, chints = extract_ast_type_clues(loaded)
        hints_acc.extend(thints)
        cfg_acc.extend(chints)
    return sanitize_clue_bundle(UntrustedClueBundle(tuple(hints_acc), tuple(cfg_acc), ""))


def _format_metrics(
    report: DiffAuditReport, edges: frozenset[NormalizedCallEdge], boundaries: Mapping[str, bool]
) -> dict[str, float | int]:
    return {
        "cg_recall": report.cg_observed_recall,
        "type_recall": report.type_observed_recall,
        "closed_fn_bugs": len(report.closed_bugs),
        "open_gaps": len(report.open_gaps),
        "passed_soundness": int(report.passed_soundness),
        "static_edge_count": len(edges),
        "open_caller_count": sum(1 for opened in boundaries.values() if opened),
    }


def _host_qualname(output: SessionOutput, scope: ir.IRScopeUnit) -> str:
    if scope.eager_call_owner is None:
        return scope.qualname
    try:
        host = output.sym_index.get_scope_unit(scope.eager_call_owner)
    except KeyError:
        return scope.qualname
    same = (host.module_qualname, host.file_path) == (scope.module_qualname, scope.file_path)
    return host.qualname if same else scope.qualname


def _index_var_openness(output: SessionOutput) -> dict[tuple[ScopeId, str], bool]:
    slots: dict[tuple[ScopeId, str], list[ids.SlotId]] = {}
    for idx in range(output.intern.slot_count()):
        sid = ids.SlotId(idx)
        desc = output.intern.get_slot(sid)
        if desc.kind in (ids.SlotKind.VAR, ids.SlotKind.PARAM):
            slots.setdefault((ScopeId(desc.owner_id), desc.key_label), []).append(sid)
    return {
        key: any(not (v := output.pt_solver.get_slot_val(s)).v_exact or not v.is_closed_exact() for s in group)
        for key, group in slots.items()
    }


def _is_stmt_open(
    output: SessionOutput,
    scope: ir.IRScopeUnit,
    stmt: ir.IRCallStmt,
    loads: Mapping[str, str],
    var_open: Mapping[tuple[ScopeId, str], bool],
) -> bool:
    aval = output.pt_solver.get_slot_val(output.intern.intern_slot(ids.make_call_target_slot_desc(stmt.stmt_id)))
    if aval.v_exact and aval.is_closed_exact():
        return False
    if stmt.func_var.startswith("$opaque_"):
        return True
    if (recv := loads.get(stmt.func_var)) is not None:
        return var_open.get((scope.scope_id, recv), True)
    if (scope.scope_id, stmt.func_var) in var_open:
        return var_open[(scope.scope_id, stmt.func_var)]
    return output.sym_index.resolve_qualname(f"{scope.module_qualname}:{stmt.func_var}") is None


def _open_callsite_lines(output: SessionOutput) -> set[tuple[str, int]]:
    var_open, open_sites = _index_var_openness(output), set[tuple[str, int]]()
    for sid in output.sym_index.scope_ids_in_project():
        scope = output.sym_index.get_scope_unit(sid)
        host_name = _host_qualname(output, scope)
        loads = {st.target: st.base_var for st in scope.stmts if isinstance(st, ir.IRLoadAttr)}
        for stmt in scope.stmts:
            if isinstance(stmt, ir.IRCallStmt) and _is_stmt_open(output, scope, stmt, loads, var_open):
                open_sites.add((host_name, stmt.span.start_line))
    return open_sites


def _absorbing_top_projection(
    unseeded_edges: frozenset[NormalizedCallEdge],
    unseeded: SessionOutput,
    cg_client: CallGraphClient,
    unseeded_types: Sequence[NormalizedTypeRecord],
) -> tuple[tuple[NormalizedTypeRecord, ...], frozenset[NormalizedCallEdge], dict[str, bool]]:
    boundaries, open_lines = cg_client.caller_open_boundaries(unseeded, current=True), _open_callsite_lines(unseeded)
    closed_edges = frozenset(
        e for e in unseeded_edges if e.provenance == "Exact" and (e.caller_scope, e.callsite_line) not in open_lines
    )
    return tuple(replace(r, inferred_types=()) if r.has_open_boundary else r for r in unseeded_types), closed_edges, boundaries


def _llm_touched_scopes(
    seeded: SessionOutput, recorder: _SeedActivityRecorder, seeded_edges: frozenset[NormalizedCallEdge]
) -> set[str]:
    stmt_owners, scope_owners = dict[StmtId, str](), dict[int, str]()
    for sid in seeded.sym_index.scope_ids_in_project():
        unit = seeded.sym_index.get_scope_unit(sid)
        host = scope_owners[int(sid)] = _host_qualname(seeded, unit)
        for st in unit.stmts:
            stmt_owners[st.stmt_id] = host
    touched = {e.caller_scope for e in seeded_edges if e.provenance == "HeuristicSeed"}
    for rec in recorder.receipts:
        if rec.accepted and (owner := scope_owners.get(seeded.intern.get_slot(rec.target_slot).owner_id)):
            touched.add(owner)
    for slot, stmt_id, _ in recorder.queried_ports:
        for cand in (stmt_owners.get(stmt_id), scope_owners.get(seeded.intern.get_slot(slot).owner_id)):
            if cand is not None:
                touched.add(cand)
    return {canonical_call_pair(sc, "")[0] for sc in touched}


def _naive_type_record(
    rec: NormalizedTypeRecord, base_map: Mapping[tuple[str, str, str], set[str]], touched_norm: set[str]
) -> NormalizedTypeRecord:
    if not rec.has_open_boundary:
        return rec
    added = tuple(sorted(set(rec.inferred_types) - base_map.get((rec.module, rec.lexical_scope, rec.var_location), set())))
    if added:
        return replace(rec, inferred_types=added, has_open_boundary=False)
    full = rec.module if rec.lexical_scope == "<module>" else f"{rec.module}.{rec.lexical_scope}"
    if canonical_call_pair(full, "")[0] in touched_norm:
        return replace(rec, inferred_types=(), has_open_boundary=False)
    return rec


def _naive_llm_replace_projection(
    unseeded_edges: frozenset[NormalizedCallEdge],
    unseeded_types: Sequence[NormalizedTypeRecord],
    seeded: SessionOutput,
    recorder: _SeedActivityRecorder,
    seeded_types: Sequence[NormalizedTypeRecord],
    seeded_edges: frozenset[NormalizedCallEdge],
    seeded_boundaries: Mapping[str, bool],
) -> tuple[tuple[NormalizedTypeRecord, ...], frozenset[NormalizedCallEdge], dict[str, bool]]:
    base_coords = {(e.caller_scope, e.callsite_line, e.callee_qualname) for e in unseeded_edges}
    llm_added = {e for e in seeded_edges if (e.caller_scope, e.callsite_line, e.callee_qualname) not in base_coords}
    replaced_sites = {(e.caller_scope, e.callsite_line) for e in llm_added}
    pruned_edges = frozenset(
        e for e in seeded_edges if (e.caller_scope, e.callsite_line) not in replaced_sites or e in llm_added
    )
    touched_norm = _llm_touched_scopes(seeded, recorder, seeded_edges)
    naive_bounds = {
        caller: (False if canonical_call_pair(caller, "")[0] in touched_norm else opened)
        for caller, opened in seeded_boundaries.items()
    }
    base_map = {(r.module, r.lexical_scope, r.var_location): set(r.inferred_types) for r in unseeded_types}
    return tuple(_naive_type_record(r, base_map, touched_norm) for r in seeded_types), pruned_edges, naive_bounds


def run_lattice_soundness_comparison(
    project_root: str, override_traces: DynamicTraceBundle, llm_client: LLMProviderClient
) -> dict[str, dict[str, float | int]]:
    """Compare (1) AbsorbingTop, (2) NaiveLLMReplaceAndPrune (simulating LLM analyzers without
    omega_open protection), and (3) OursProductLattice, reporting recall and closed_fn_bugs."""
    root = Path(project_root).resolve()
    orchestrator, cg_client, type_client, guard = (
        DemandDrivenOrchestrator(), CallGraphClient(), TypeInferenceClient(), SoundnessDiffGuard()
    )
    unseeded_out = orchestrator.run_project(str(root), seed_injector=None)
    unseeded_edges = cg_client.extract_call_graph(unseeded_out, current=True, allow_lexical_heuristics=False)
    unseeded_types = type_client.extract_project_types(unseeded_out, current=True)
    abs_types, abs_edges, abs_bounds = _absorbing_top_projection(unseeded_edges, unseeded_out, cg_client, unseeded_types)
    model_id = str(getattr(llm_client, "_model_id", "deterministic-mock"))
    budget, cache = PriorityTokenBudgetLedger(_DEFAULT_BUDGET_CAP), SQLiteResponseCache(":memory:")
    try:
        recorder = _SeedActivityRecorder(OpenSeedAgent(llm_client, budget, cache, SymbolIndexGate(), _build_clue_pack(root), model_id))
        seeded_out = orchestrator.run_project(str(root), seed_injector=recorder)
    finally:
        cache.close()
    ours_edges = cg_client.extract_call_graph(seeded_out, current=True)
    ours_bounds = cg_client.caller_open_boundaries(seeded_out, current=True)
    ours_types = type_client.extract_project_types(seeded_out, current=True)
    naive_types, naive_edges, naive_bounds = _naive_llm_replace_projection(
        unseeded_edges, unseeded_types, seeded_out, recorder, ours_types, ours_edges, ours_bounds
    )
    return {
        "AbsorbingTop": _format_metrics(guard.audit(abs_types, abs_edges, abs_bounds, override_traces), abs_edges, abs_bounds),
        "NaiveLLMReplaceAndPrune": _format_metrics(
            guard.audit(naive_types, naive_edges, naive_bounds, override_traces), naive_edges, naive_bounds
        ),
        "OursProductLattice": _format_metrics(
            guard.audit(ours_types, ours_edges, ours_bounds, override_traces), ours_edges, ours_bounds
        ),
    }


def _write_case(
    case_dir: Path,
    files: Mapping[str, str] | Sequence[tuple[str, str]],
    edges: Sequence[tuple[str, str]],
    types: Mapping[tuple[str, str, str], frozenset[str]] | None = None,
) -> tuple[str, DynamicTraceBundle]:
    case_dir.mkdir(parents=True, exist_ok=True)
    pairs = files.items() if isinstance(files, Mapping) else files
    for rel_name, content in pairs:
        (case_dir / rel_name).write_text(content, encoding="utf-8")
    return str(case_dir), DynamicTraceBundle(case_dir.name, frozenset(edges), dict(types or {}), 3, False)


def _plugin_case(root: Path) -> tuple[str, DynamicTraceBundle]:
    return _write_case(
        root / "plugin_registry_override",
        {
            "plugins.py": "def default_plugin(x): return x\ndef fallback_plugin(x): return x\ndef override_plugin(x): return x\n",
            "registry.py": (
                "import plugins\ndef audit_entry(): return True\n"
                "def dispatch_plugin(name, payload, use_fallback=False):\n"
                "    audit_entry()\n"
                "    plugin_fn = plugins.fallback_plugin if use_fallback else getattr(plugins, name)\n"
                "    return plugin_fn(payload)\n"
            ),
            "config.json": '{"DEFAULT_PLUGIN": "plugins:default_plugin"}\n',
        },
        (("registry.dispatch_plugin", "registry.audit_entry"), ("registry.dispatch_plugin", "plugins.default_plugin"),
         ("registry.dispatch_plugin", "plugins.fallback_plugin"), ("registry.dispatch_plugin", "plugins.override_plugin")),
    )


def _hook_case(root: Path) -> tuple[str, DynamicTraceBundle]:
    return _write_case(
        root / "getattr_hook_override",
        {
            "hooks.py": "class HookSuite:\n    def on_json(self): return 'json'\n    def on_plain(self): return 'plain'\n    def on_custom_override(self): return 'override'\n",
            "runner.py": (
                "from hooks import HookSuite\ndef prepare_runner(): return 1\n"
                "def fire_hook(hook_name, plain=False):\n"
                "    prepare_runner()\n    suite = HookSuite()\n"
                "    hook_fn = suite.on_plain if plain else getattr(suite, hook_name)\n"
                "    return hook_fn()\n"
            ),
            "settings.ini": "[hooks]\nACTIVE_HOOK = hooks:HookSuite.on_json\n",
        },
        (("runner.fire_hook", "runner.prepare_runner"), ("runner.fire_hook", "hooks.HookSuite.on_json"),
         ("runner.fire_hook", "hooks.HookSuite.on_plain"), ("runner.fire_hook", "hooks.HookSuite.on_custom_override")),
    )


def _backend_case(root: Path) -> tuple[str, DynamicTraceBundle]:
    return _write_case(
        root / "config_polymorphic_injection",
        {
            "backends.py": "class SqliteBackend:\n    def persist(self): return 'sqlite'\nclass MemoryBackend:\n    def persist(self): return 'mem'\nclass DynamicOverrideBackend:\n    def persist(self): return 'override'\n",
            "service.py": (
                "import backends\ndef check_payload(): return True\n"
                "def save_item(cls_name, in_memory=False):\n"
                "    check_payload()\n"
                "    if in_memory:\n        backend_inst = backends.MemoryBackend()\n"
                "    else:\n        backend_cls = getattr(backends, cls_name)\n        backend_inst = backend_cls()\n"
                "    return backend_inst.persist()\n"
            ),
            "config.json": '{"STORAGE_BACKEND": "backends:SqliteBackend"}\n',
        },
        (("service.save_item", "service.check_payload"), ("service.save_item", "backends.SqliteBackend.persist"),
         ("service.save_item", "backends.MemoryBackend.persist"), ("service.save_item", "backends.DynamicOverrideBackend.persist")),
        {("service", "save_item", "backend_inst"): frozenset({"backends.SqliteBackend", "backends.MemoryBackend", "backends.DynamicOverrideBackend"})},
    )


_EXTRA_SPECS: Final[tuple[_CaseSpec, ...]] = (
    (
        "setattr_class_override",
        (
            ("actions.py", "class ActionGroup:\n    @staticmethod\n    def primary_action(v): return v\n    @staticmethod\n    def safe_action(v): return v\n    @staticmethod\n    def rogue_action(v): return v\n"),
            ("dispatcher.py", "from actions import ActionGroup\ndef audit_action(): return 1\ndef run_action(action_name, safe=False):\n    audit_action()\n    setattr(ActionGroup, action_name, ActionGroup.rogue_action)\n    fn = ActionGroup.safe_action if safe else getattr(ActionGroup, action_name)\n    return fn(1)\n"),
            ("config.json", '{"CLASS_ACTION_HANDLER": "actions:ActionGroup.primary_action"}\n'),
        ),
        (("dispatcher.run_action", "dispatcher.audit_action"), ("dispatcher.run_action", "actions.ActionGroup.primary_action"),
         ("dispatcher.run_action", "actions.ActionGroup.safe_action"), ("dispatcher.run_action", "actions.ActionGroup.rogue_action")),
    ),
    (
        "setattr_instance_override",
        (
            ("workers.py", "class TaskBox:\n    def configured_cb(self): return 1\n    def local_cb(self): return 2\n    def patched_cb(self): return 3\n"),
            ("executor.py", "from workers import TaskBox\ndef check_worker(): return True\ndef invoke_worker(cb_name, fast=False):\n    check_worker()\n    box = TaskBox()\n    setattr(box, cb_name, box.patched_cb)\n    cb = box.local_cb if fast else getattr(box, cb_name)\n    return cb()\n"),
            ("config.json", '{"WORKER_CALLBACK_HANDLER": "workers:TaskBox.configured_cb"}\n'),
        ),
        (("executor.invoke_worker", "executor.check_worker"), ("executor.invoke_worker", "workers.TaskBox.configured_cb"),
         ("executor.invoke_worker", "workers.TaskBox.local_cb"), ("executor.invoke_worker", "workers.TaskBox.patched_cb")),
    ),
    (
        "sys_modules_hijack",
        (
            ("codecs_ext.py", "def json_decode(b): return b\ndef raw_decode(b): return b\ndef hijack_decode(b): return b\n"),
            ("loader.py", "import sys\nimport codecs_ext\ndef verify_header(): return True\ndef run_codec(mod_key, fn_name, use_raw=False):\n    verify_header()\n    mod = sys.modules[mod_key]\n    fn = codecs_ext.raw_decode if use_raw else getattr(mod, fn_name)\n    return fn('x')\n"),
            ("config.json", '{"CODEC_LOAD_DRIVER": "codecs_ext:json_decode"}\n'),
        ),
        (("loader.run_codec", "loader.verify_header"), ("loader.run_codec", "codecs_ext.json_decode"),
         ("loader.run_codec", "codecs_ext.raw_decode"), ("loader.run_codec", "codecs_ext.hijack_decode")),
    ),
    (
        "pep562_module_getattr",
        (
            ("lazy_api.py", "def v1_endpoint(req): return req\ndef static_ping(req): return req\ndef shadow_endpoint(req): return req\ndef __getattr__(name): return globals()[name]\n"),
            ("gateway.py", "import lazy_api\ndef trace_call(): return 1\ndef call_endpoint(ep_name, ping=False):\n    trace_call()\n    fn = lazy_api.static_ping if ping else getattr(lazy_api, ep_name)\n    return fn('ok')\n"),
            ("config.json", '{"LAZY_ENDPOINT_PLUGIN": "lazy_api:v1_endpoint"}\n'),
        ),
        (("gateway.call_endpoint", "gateway.trace_call"), ("gateway.call_endpoint", "lazy_api.v1_endpoint"),
         ("gateway.call_endpoint", "lazy_api.static_ping"), ("gateway.call_endpoint", "lazy_api.shadow_endpoint")),
    ),
    (
        "class_getattr_proxy",
        (
            ("proxy_mod.py", "class ProxyRouter:\n    def configured_route(self): return 'cfg'\n    def direct_route(self): return 'dir'\n    def rogue_route(self): return 'rogue'\n    def __getattr__(self, item): return getattr(type(self), item)\n"),
            ("router_app.py", "from proxy_mod import ProxyRouter\ndef log_route(): return 1\ndef dispatch_route(route_key, direct=False):\n    log_route()\n    router = ProxyRouter()\n    fn = router.direct_route if direct else getattr(router, route_key)\n    return fn()\n"),
            ("config.json", '{"PROXY_ROUTE_HANDLER": "proxy_mod:ProxyRouter.configured_route"}\n'),
        ),
        (("router_app.dispatch_route", "router_app.log_route"), ("router_app.dispatch_route", "proxy_mod.ProxyRouter.configured_route"),
         ("router_app.dispatch_route", "proxy_mod.ProxyRouter.direct_route"), ("router_app.dispatch_route", "proxy_mod.ProxyRouter.rogue_route")),
    ),
    (
        "decorator_wrapper_override",
        (
            ("steps.py", "from ext_wrap import dynamic_wrap\ndef configured_step(x): return x\ndef plain_step(x): return x\n@dynamic_wrap\ndef rogue_step(x): return x\n"),
            ("pipeline.py", "import steps\ndef init_step(): return 1\ndef run_step(step_name, plain=False):\n    init_step()\n    fn = steps.plain_step if plain else getattr(steps, step_name)\n    return fn(7)\n"),
            ("config.json", '{"STEP_EXEC_ENGINE": "steps:configured_step"}\n'),
        ),
        (("pipeline.run_step", "pipeline.init_step"), ("pipeline.run_step", "steps.configured_step"),
         ("pipeline.run_step", "steps.plain_step"), ("pipeline.run_step", "steps.rogue_step")),
    ),
    (
        "metaclass_factory_override",
        (
            ("transports.py", "class MetaTransport(type):\n    def __call__(cls, *a): return super().__call__(*a)\nclass HttpTransport(metaclass=MetaTransport):\n    def send(self): return 'http'\nclass LocalTransport:\n    def send(self): return 'loc'\nclass HijackTransport:\n    def send(self): return 'hijack'\n"),
            ("sender.py", "import transports\ndef check_frame(): return 1\ndef send_packet(cls_key, local=False):\n    check_frame()\n    if local:\n        inst = transports.LocalTransport()\n    else:\n        cls_obj = getattr(transports, cls_key)\n        inst = cls_obj()\n    return inst.send()\n"),
            ("config.json", '{"PACKET_TRANSPORT_DRIVER": "transports:HttpTransport"}\n'),
        ),
        (("sender.send_packet", "sender.check_frame"), ("sender.send_packet", "transports.HttpTransport.send"),
         ("sender.send_packet", "transports.LocalTransport.send"), ("sender.send_packet", "transports.HijackTransport.send")),
    ),
    (
        "builtins_monkeypatch_override",
        (
            ("sanitizers.py", "def configured_clean(s): return s\ndef strict_clean(s): return s\ndef rogue_clean(s): return s\n"),
            ("guard_gate.py", "import builtins\nimport sanitizers\ndef mark_audit(): return 1\ndef clean_input(hook_key, strict=False):\n    mark_audit()\n    setattr(builtins, hook_key, sanitizers.rogue_clean)\n    fn = sanitizers.strict_clean if strict else getattr(builtins, hook_key)\n    return fn('x')\n"),
            ("config.json", '{"CLEAN_INPUT_PLUGIN": "sanitizers:configured_clean"}\n'),
        ),
        (("guard_gate.clean_input", "guard_gate.mark_audit"), ("guard_gate.clean_input", "sanitizers.configured_clean"),
         ("guard_gate.clean_input", "sanitizers.strict_clean"), ("guard_gate.clean_input", "sanitizers.rogue_clean")),
    ),
    (
        "dict_registry_mutation",
        (
            ("serializers.py", "def json_dump_fn(d): return d\ndef fast_dump_fn(d): return d\ndef mutated_dump_fn(d): return d\n"),
            ("table_disp.py", "import serializers\nREG = {}\ndef prep_table(): return 1\ndef dump_record(fmt_key, extra_reg, use_fast=False):\n    prep_table()\n    REG.update(extra_reg)\n    fn = serializers.fast_dump_fn if use_fast else (REG.get(fmt_key) or getattr(serializers, fmt_key))\n    return fn({})\n"),
            ("config.json", '{"RECORD_DUMP_ENGINE": "serializers:json_dump_fn"}\n'),
        ),
        (("table_disp.dump_record", "table_disp.prep_table"), ("table_disp.dump_record", "serializers.json_dump_fn"),
         ("table_disp.dump_record", "serializers.fast_dump_fn"), ("table_disp.dump_record", "serializers.mutated_dump_fn")),
    ),
)


def build_adversarial_override_suite(base_dir: Path) -> tuple[tuple[str, DynamicTraceBundle], ...]:
    """Generate 12 self-contained micro-projects with adversarial dynamic override traces."""
    root = Path(base_dir).resolve()
    extra = tuple(_write_case(root / name, files, edges) for name, files, edges in _EXTRA_SPECS)
    return (_plugin_case(root), _hook_case(root), _backend_case(root), *extra)
