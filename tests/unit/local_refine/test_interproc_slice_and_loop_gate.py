"""Native source oracles for interprocedural scope execution and loop proofs."""

from __future__ import annotations

import ast
import json
import runpy
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from textwrap import dedent, indent
from typing import cast

import pytest

from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.graph.cfg_model import BlockId, CellId, EdgeChannel, ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.inductive_proof_gate import (
    InductiveProofGate,
    compute_state_leakage_diff,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine import interproc_slice_runner as runner
from pythonstan.tcb_core.local_refine.backward_slicer import (
    ASTDirectGraphView,
    BackwardSlice,
    MethodSafeBackwardSlicer,
    extract_intra_method_cone,
    initialized_lexical_function_bindings,
)
from pythonstan.tcb_core.local_refine.domains.dict_view_domain import DictMapVal, KeySig, Presence
from pythonstan.tcb_core.local_refine.domains.scalar_domains import ScalarFactBundle
from pythonstan.tcb_core.local_refine.domains.tuple_seq_domain import TupleDisjVal, TupleExact
from pythonstan.tcb_core.local_refine.local_state import (
    AllocCount,
    FieldSlotKey,
    GenActivationPhase,
    GenPhaseKind,
    LocalExecState,
    WriteEventId,
    join_local_states,
)
from pythonstan.tcb_core.local_refine.transfer_engine import (
    DictReadArgumentOrigin,
    DictStoreCommit,
    LocalAbstractInterpreter,
    ObservedHeapRead,
    _Flow,
    _Transfer,
    replay_local_stmt,
)
from pythonstan.tcb_core.options import (
    AbstractInterpOptions,
    ContainerDomainLevel,
    InterprocSliceMode,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.tcb_core.protocols import RelInvProposal
from pythonstan.tcb_core.smt_seal.multi_hop_encoder import CallChainHop, MultiHopFeasibilityEncoder
from pythonstan.tcb_core.smt_seal.qf_ufidl_native import NativeQFUFIDLSolver
from pythonstan.tcb_core.telemetry import InMemoryTelemetryRecorder
from pythonstan.untrusted_llm.budget_and_cache import (
    DeterministicMockLLMClient,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)
from pythonstan.untrusted_llm.cert_synth import CertSynthAgent
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet, immutable_map_from_pairs

_Val = ProductLatticeVal
_Mode = InterprocSliceMode
_Disposition = runner.SliceCallDisposition
_SOURCE = """
class DriverA:
    def exec(self):
        return self

def select_driver(driver):
    return driver.exec()

def make_cfg(driver):
    return select_driver(driver)

def entry(driver):
    return make_cfg(driver)
"""


def _project(tmp_path: Path, source: str) -> tuple[SessionOutput, dict[str, ir.IRScopeUnit]]:
    (tmp_path / "main.py").write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    units = (
        output.sym_index.get_scope_unit(sid) for sid in output.sym_index.scope_ids_in_project()
    )
    return output, {unit.qualname: unit for unit in units}


def test_module_function_evidence_is_tied_to_the_original_direct_invocation(tmp_path: Path) -> None:
    source = dedent('''
        """Pristine module."""
        argument = 7
        def helper(flag): return flag
        def entry(flag): return helper(flag)
        observed = entry(argument)
    ''')
    output, units = _project(tmp_path, source)
    assert runpy.run_path(str(tmp_path / "main.py"))["observed"] == 7
    root = units["main.entry"].scope_id
    bindings = initialized_lexical_function_bindings(
        root, output.sym_index, output.intern, module_tree=ast.parse(source)
    )
    assert bindings.keys() == {("main", "helper"), ("main", "entry")}
    for (_, name), atom in bindings.items():
        descriptor = output.intern.get_atom(atom)
        assert descriptor.kind is ids.AtomKind.FUNCTION and descriptor.qualname == f"main.{name}"
    assert not initialized_lexical_function_bindings(root, output.sym_index, output.intern)


@pytest.mark.parametrize("case", ["pristine", "decorated", "rebound"])
def test_generator_definition_evidence_leaves_activation_lazy(tmp_path: Path, case: str) -> None:
    source = "@decorate\n" if case == "decorated" else ""
    source += "def produce():\n    touch('resumed')\n    yield 71\n"
    if case == "rebound":
        source += "produce = None\n"
    source += "def entry():\n    return produce()\nobserved = entry()\n"
    output, units = _project(tmp_path, source)
    trace: list[str] = []
    env = {"touch": trace.append, "decorate": lambda value: value}
    path = str(tmp_path / "main.py")
    if case == "rebound":
        with pytest.raises(TypeError):
            runpy.run_path(path, init_globals=env)
    else:
        generator = runpy.run_path(path, init_globals=env)["observed"]
        assert trace == []
        assert next(generator) == 71 and trace == ["resumed"]
    bindings = initialized_lexical_function_bindings(
        units["main.entry"].scope_id,
        output.sym_index,
        output.intern,
        module_tree=ast.parse(source),
    )
    if case == "pristine":
        definition = output.intern.get_atom(bindings["main", "produce"])
        assert (definition.kind, definition.qualname) == (ids.AtomKind.FUNCTION, "main.produce")
    else:
        assert not bindings


@pytest.mark.parametrize(
    ("preamble", "tail", "expected"),
    [
        ("", "observed = entry()\nfuture = 'late'\n", NameError),
        ("", "observed = entry()\ndef future(): return 'late'\n", NameError),
        ("future = 'safe'\nexec(\"future = 'dynamic'\")\n", "observed = entry()\n", "dynamic"),
        (
            "def helper(): return 'old'\ndef replacement(): return 'new'\n"
            "globals()['helper'].__code__ = replacement.__code__\nfuture = helper\n",
            "observed = entry()()\n",
            "new",
        ),
        (
            "future = 'safe'\nomitted: exec(\"future = 'annotation'\")\n",
            "observed = entry()\n",
            "annotation",
        ),
        (
            "future = 'first'\nfuture = 'second'\n",
            "observed = entry()\n",
            "second",
        ),
        ("future = 'safe'\n", "observed = entry()\nobserved = entry()\n", "safe"),
        ("future = 'safe'\n", "dispatch = entry\nobserved = dispatch()\n", "safe"),
    ],
)
def test_module_function_evidence_abstains_on_unproved_execution(
    tmp_path: Path, preamble: str, tail: str, expected: str | type[NameError]
) -> None:
    source = preamble + "def entry(): return future\n" + tail
    output, units = _project(tmp_path, source)
    path = str(tmp_path / "main.py")
    if isinstance(expected, type):
        with pytest.raises(expected):
            runpy.run_path(path)
    else:
        assert runpy.run_path(path)["observed"] == expected
    assert not initialized_lexical_function_bindings(
        units["main.entry"].scope_id,
        output.sym_index,
        output.intern,
        module_tree=ast.parse(source),
    )


@pytest.mark.parametrize(
    "hidden",
    [
        'exec("helper.__code__ = replacement.__code__").attr: int',
        'def nested(arg: exec("helper.__code__ = replacement.__code__")): pass',
    ],
)
def test_module_function_evidence_rejects_effects_erased_inside_bodies(
    tmp_path: Path, hidden: str
) -> None:
    source = (
        "def helper(): return 'old'\ndef replacement(): return 'new'\n"
        f"def entry():\n    {hidden}\n    return helper()\n"
        "observed = entry()\n"
    )
    output, units = _project(tmp_path, source)
    assert runpy.run_path(str(tmp_path / "main.py"))["observed"] == "new"
    assert not initialized_lexical_function_bindings(
        units["main.entry"].scope_id,
        output.sym_index,
        output.intern,
        module_tree=ast.parse(source),
    )


def test_duplicate_module_units_prevent_even_an_exact_named_lookup(tmp_path: Path) -> None:
    source = "def helper(): return 7\ndef entry(): return helper()\nobserved = entry()\n"
    output, units = _project(tmp_path, source)
    symbols, intern = output.sym_index, output.intern
    original = units["main"]
    duplicate = ScopeId(900)
    symbols.register_module_units(
        [replace(original, scope_id=duplicate)],
        [replace(symbols.get_cfg(original.scope_id), scope_id=duplicate)],
        intern,
    )
    assert symbols.all_module_qualnames() == ("main",)
    assert not initialized_lexical_function_bindings(
        units["main.entry"].scope_id, symbols, intern, module_tree=ast.parse(source)
    )


@pytest.mark.parametrize("kind", [ids.SlotKind.VAR, ids.SlotKind.RET])
@pytest.mark.parametrize("unrelated_call", [False, True])
def test_tuple_return_cut_includes_its_call_producers_only(
    tmp_path: Path, kind: ids.SlotKind, unrelated_call: bool
) -> None:
    unrelated = "    discard = noise()\n" if unrelated_call else ""
    source = (
        "def driver(): return 7\n"
        "def choose(registry, item):\n"
        "    registry['chosen'] = item\n"
        "    return {'factory': item}\n"
        "def make(registry, item): return choose(registry, item)\n"
        "def noise(): return 'unused'\n"
        "def entry():\n    registry = {}\n"
        f"{unrelated}"
        "    exported = make(registry, driver)\n"
        "    pair = registry['chosen'], exported['factory']\n"
        "    return pair\nresult = entry()\n"
    )
    output, units = _project(tmp_path, source)
    native = runpy.run_path(str(tmp_path / "main.py"))
    assert native["result"] == (native["driver"], native["driver"])
    root, module = units["main.entry"], units["main"]
    (returned,) = (stmt for stmt in root.stmts if isinstance(stmt, ir.IRReturnStmt))
    intern = output.intern
    key = "pair" if kind is ids.SlotKind.VAR else "return"
    slot = intern.intern_slot(ids.SlotDescriptor(kind, root.scope_id, key))
    slicer = MethodSafeBackwardSlicer()
    lookup = (root.scope_id, returned.stmt_id, slot, output.sym_index, output.pt_solver, intern)
    cut = slicer.extract_slice(*lookup)
    required = [root, module, units["main.make"], units["main.choose"]]
    assert not cut.is_truncated
    assert set(cut.included_scopes) == {scope.scope_id for scope in required}
    assert cut.total_ir_stmts == sum(len(scope.stmts) for scope in required)
    funcs = slicer.extract_slice(*lookup, max_funcs=3)
    assert funcs.is_truncated and len(funcs.included_scopes) == 3
    assert slot in funcs.truncated_boundary_slots
    budget = len(root.stmts) + len(module.stmts)
    stmts = slicer.extract_slice(*lookup, max_stmts=budget)
    assert stmts.is_truncated and stmts.total_ir_stmts == budget
    assert stmts.included_scopes == (root.scope_id, module.scope_id)
    assert slot in stmts.truncated_boundary_slots
    if unrelated_call:
        return
    result = LocalAbstractInterpreter().interpret_slice(
        cut,
        slot,
        output.sym_index,
        output.pt_solver,
        intern,
        output.norm,
        options=AbstractInterpOptions(interprocedural_slice_mode=_Mode.BOTTOM_UP_SUMMARIES),
        module_trees={module.scope_id: ast.parse(source)},
    )
    assert result.target_slot_val.is_closed_exact()
    (normal,) = result.branch_summaries
    assert normal.exit_channel == "Norm" and normal.return_val == result.target_slot_val
    (pair,) = result.target_slot_val.v_exact
    shape = normal.out_state.tuple_map.get(ids.AtomId(pair))
    assert shape is not None
    (alternative,) = shape.exact_alts
    driver = output.sym_index.resolve_qualname("main.driver")
    assert driver is not None
    expected = _Val.from_exact_atom(driver)
    assert alternative.elems == (expected, expected)
    assert len(result.visible_write_events) == 1


def _empty() -> LocalExecState:
    return LocalExecState(*(ImmutableMap.empty(),) * 6)


def _load(state: LocalExecState, scope: ir.IRScopeUnit, name: str | None) -> _Val:
    if name is None:
        return _Val.from_exact_atom(ids.NONE_ATOM_ID)
    value = state.env_map.get((scope.scope_id, name))
    assert value is not None
    return value


@dataclass
class _SourceTransfer:
    output: SessionOutput
    units: dict[str, ir.IRScopeUnit]
    calls: list[_Disposition] = field(default_factory=list)
    completed: list[str] = field(default_factory=list)

    def _call(
        self,
        state: LocalExecState,
        scope: ir.IRScopeUnit,
        stmt: ir.IRCallStmt,
        method: tuple[ir.IRScopeUnit, ids.AtomId] | None,
        resolve: runner.ResolveSliceCall,
    ) -> LocalExecState:
        values = tuple(_load(state, scope, name) for name, star in stmt.pos_args if not star)
        assert len(values) == len(stmt.pos_args) and not stmt.kw_args
        target, receiver = (self.units["main." + stmt.func_var], None) if method is None else method
        if receiver is not None:
            values = (_Val.from_exact_atom(receiver), *values)
        sig = target.param_sig
        assert sig is not None
        env = state.env_map
        for name, value in zip(sig.pos_or_kw_params, values, strict=True):
            env = env.put((target.scope_id, name), value)
        hop = runner.ResolvedSliceCall(scope.scope_id, stmt, target, receiver)
        outcome = resolve(hop, replace(state, env_map=env))
        self.calls.append(outcome.disposition)
        if outcome.summary is None:
            port = ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, stmt.stmt_id)
            value = _Val.from_open_port(self.output.intern.intern_port(port))
        else:
            effect = outcome.summary
            assert effect.normal is not None and effect.exception is effect.suspended_yield is None
            state, value = effect.normal, effect.return_value
        assert stmt.target is not None
        return replace(state, env_map=state.env_map.put((scope.scope_id, stmt.target), value))

    def run(
        self, scope: ir.IRScopeUnit, state: LocalExecState, resolve: runner.ResolveSliceCall
    ) -> runner.FunctionTransferSummary:
        methods: dict[str, tuple[ir.IRScopeUnit, ids.AtomId]] = {}
        for stmt in scope.stmts:
            if isinstance(stmt, ir.IRCallStmt):
                state = self._call(state, scope, stmt, methods.get(stmt.func_var), resolve)
            elif isinstance(stmt, ir.IRLoadAttr):
                receiver = _load(state, scope, stmt.base_var)
                assert receiver.is_closed_exact()
                (atom,) = receiver.v_exact
                desc = self.output.intern.get_atom(ids.AtomId(atom))
                target = self.units[f"{desc.class_qualname}.{stmt.attr_name}"]
                methods[stmt.target] = target, ids.AtomId(atom)
            elif isinstance(stmt, ir.IRReturnStmt):
                self.completed.append(scope.qualname)
                return runner.FunctionTransferSummary(_load(state, scope, stmt.value_var), state)
            else:
                updated = replay_local_stmt(
                    state, scope, stmt, self.output.sym_index, self.output.norm
                )
                assert updated is not None
                state = updated
        raise AssertionError("fixture scope requires an explicit return")


def _check_chain(output: SessionOutput) -> runner.CheckCallChain:
    encoder = MultiHopFeasibilityEncoder(NativeQFUFIDLSolver(), output.intern)

    def check(path: Sequence[runner.ResolvedSliceCall], state: LocalExecState) -> bool:
        hops = tuple(
            CallChainHop(
                h.caller_scope, h.call_stmt, h.callee_scope, h.receiver_atom, h.guard_preds
            )
            for h in path
        )
        return encoder.is_chain_feasible(hops, state)

    return check


def _slice(root: ir.IRScopeUnit, units: Sequence[ir.IRScopeUnit]) -> BackwardSlice:
    return BackwardSlice(
        root.stmts[-1].stmt_id,
        root.scope_id,
        tuple(unit.scope_id for unit in units),
        (root.scope_id,),
        False,
        (),
        sum(len(unit.stmts) for unit in units),
    )


@pytest.mark.parametrize("case", ("current", "detached", "wrong-operand", "reversed"))
def test_heap_read_is_carried_only_from_the_current_root_binding(tmp_path: Path, case: str) -> None:
    source = """\
def leaf(item, /):
    return item

def middle(item, /):
    data = {}
    data['key'] = 11
    data['key'] = item
    return leaf(data['key'])

def entry():
    data = {}
    data['key'] = 11
    data['key'] = 29
    return middle(data['key'])

result = entry()
"""
    _, units = _project(tmp_path, source)
    assert runpy.run_path(str(tmp_path / "main.py"))["result"] == 29
    module, root, middle, leaf = (units[name] for name in (
        "main", "main.entry", "main.middle", "main.leaf",
    ))
    activation = next(stmt.stmt_id for stmt in module.stmts if isinstance(stmt, ir.IRCallStmt))
    initial = _empty()
    exact = _Val.from_exact_atom(ids.AtomId(29))
    witnesses: list[tuple[ObservedHeapRead | None, ...]] = []

    def check(path: Sequence[runner.ResolvedSliceCall], state: LocalExecState) -> bool:
        assert state is initial
        witnesses.append(tuple(hop.heap_read for hop in path))
        return True

    def evaluate(
        scope: ir.IRScopeUnit, state: LocalExecState, resolve: runner.ResolveSliceCall
    ) -> runner.FunctionTransferSummary:
        if scope is leaf:
            return runner.FunctionTransferSummary(exact, state)
        callee = middle if scope is root else leaf
        (call,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
        (read,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadSubscr))
        commits = tuple(
            WriteEventId(stmt.stmt_id) for stmt in scope.stmts if isinstance(stmt, ir.IRStoreSubscr)
        )
        field = FieldSlotKey(ids.AtomId(20), "const_key", repr("key"))
        origin = DictStoreCommit(
            scope.scope_id, activation, read.stmt_id, field, commits[-1], exact
        )
        arg = DictReadArgumentOrigin(origin, call.stmt_id, 0, read.target, callee.scope_id, "item")
        bound = replace(state, env_map=state.env_map.put((callee.scope_id, "item"), exact))
        proof = ObservedHeapRead(arg, commits, call, bound)
        if scope is root and case == "detached":
            proof = replace(proof, bound=replace(bound))
        if scope is root and case == "wrong-operand":
            proof = replace(proof, origin=replace(arg, operand_var="other"))
        if scope is root and case == "reversed":
            proof = replace(proof, committed_writes=commits[::-1])
        hop = runner.ResolvedSliceCall(scope.scope_id, call, callee, heap_read=proof)
        assert proof.matches_binding(hop, bound) == (scope is middle or case == "current")
        result = resolve(hop, bound)
        assert result.summary is not None
        return result.summary

    coordinator = runner.InterprocSliceCoordinator(
        _slice(root, (root, middle, leaf)), AbstractInterpOptions(), check_chain=check,
    )
    summary = coordinator.run(root, initial, evaluate)
    assert summary is not None and summary.return_value == exact
    first, second = witnesses
    assert len(first) == 1 and (first[0] is not None) == (case == "current")
    assert len(second) == 2 and second[0] is first[0] and second[1] is None


@pytest.mark.parametrize(
    ("mode", "depth", "statuses"),
    (
        (_Mode.ROOT_SCOPE_ONLY, 1, (_Disposition.OUTSIDE_SLICE,)),
        (_Mode.BOTTOM_UP_SUMMARIES, 1, (_Disposition.SUMMARY,) * 3),
        (
            _Mode.BOUNDED_INLINE_PLUS_SUMMARIES,
            1,
            (_Disposition.SUMMARY, _Disposition.SUMMARY, _Disposition.INLINE),
        ),
        (
            _Mode.BOUNDED_INLINE_PLUS_SUMMARIES,
            2,
            (_Disposition.SUMMARY, _Disposition.INLINE, _Disposition.INLINE),
        ),
        (_Mode.BOUNDED_INLINE_PLUS_SUMMARIES, 3, (_Disposition.INLINE,) * 3),
    ),
)
def test_native_three_hops_and_real_mode_differences(
    tmp_path: Path, mode: _Mode, depth: int, statuses: tuple[_Disposition, ...]
) -> None:
    output, units = _project(tmp_path, _SOURCE)
    native = runpy.run_path(str(tmp_path / "main.py"))
    concrete = cast("type[object]", native["DriverA"])()
    assert cast("Callable[[object], object]", native["entry"])(concrete) is concrete
    root = units["main.entry"]
    obj = output.intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.INSTANCE, "native.DriverA", StmtId(1), "main.DriverA")
    )
    state = replace(
        _empty(),
        env_map=immutable_map_from_pairs((((root.scope_id, "driver"), _Val.from_exact_atom(obj)),)),
    )
    execution = _SourceTransfer(output, units)
    opts = AbstractInterpOptions(interprocedural_slice_mode=mode, max_inline_depth=depth)
    agenda = _slice(root, tuple(units.values()))
    coord = runner.InterprocSliceCoordinator(agenda, opts, check_chain=_check_chain(output))
    result = coord.run(root, state, execution.run)
    assert result is not None
    assert tuple(execution.calls) == statuses
    if mode is _Mode.ROOT_SCOPE_ONLY:
        assert result.return_value.omega_open and not result.return_value.v_exact
        assert execution.completed == ["main.entry"]
    else:
        assert result.return_value == _Val.from_exact_atom(obj)
        assert execution.completed == [
            "main.DriverA.exec",
            "main.select_driver",
            "main.make_cfg",
            "main.entry",
        ]


def test_summary_cache_requires_same_state_and_preserves_all_channels(tmp_path: Path) -> None:
    output, units = _project(tmp_path, _SOURCE)
    root, helper = units["main.entry"], units["main.make_cfg"]
    call = next(stmt for stmt in root.stmts if isinstance(stmt, ir.IRCallStmt))
    hop = runner.ResolvedSliceCall(root.scope_id, call, helper)
    calls: list[_Val] = []
    initial = _empty()
    recorder = InMemoryTelemetryRecorder()
    coord = runner.InterprocSliceCoordinator(
        _slice(root, (root, helper)),
        AbstractInterpOptions(interprocedural_slice_mode=_Mode.BOTTOM_UP_SUMMARIES),
        telemetry=recorder,
    )

    def evaluate(
        scope: ir.IRScopeUnit, state: LocalExecState, resolve: runner.ResolveSliceCall
    ) -> runner.FunctionTransferSummary:
        if scope.scope_id == helper.scope_id:
            val = _load(state, scope, "driver")
            calls.append(val)
            return runner.FunctionTransferSummary(val, state, initial, initial)
        result = None
        for aid in range(9):
            val = _Val.from_exact_atom(ids.AtomId(aid))
            bound = replace(state, env_map=state.env_map.put((helper.scope_id, "driver"), val))
            first = resolve(hop, bound)
            second = resolve(hop, bound)
            if aid < 8:
                assert first.summary is second.summary
            assert first.summary is not None
            assert first.summary.return_value == val
            assert first.summary.normal is bound
            assert first.summary.exception is first.summary.suspended_yield is initial
            result = first.summary
        assert result is not None
        return result

    answer = coord.run(root, initial, evaluate)
    assert answer is not None and answer.return_value == _Val.from_exact_atom(ids.AtomId(8))
    assert len(calls) == 10
    (event,) = recorder.events()
    assert (event.stage, event.event_name, event.duration_ms) == (
        "Stage2_Local",
        "interproc_calls",
        0,
    )
    assert dict(event.counters) == {
        "inline_evaluations": 0,
        "summary_evaluations": 10,
        "summary_reuses": 8,
    }
    assert coord.run(root, initial, lambda *_: None) is None
    with pytest.raises(ValueError, match="outside"):
        coord.run(units["main.DriverA.exec"], initial, evaluate)
    assert not output.syntax_residuals


@pytest.mark.parametrize(
    ("name", "callee", "expected"),
    (
        ("bad_binding", "after", _Disposition.INFEASIBLE),
        ("recursive", "recursive", _Disposition.RECURSION),
    ),
)
def test_infeasible_and_recursive_calls_cannot_become_closed_results(
    tmp_path: Path, name: str, callee: str, expected: _Disposition
) -> None:
    output, units = _project(
        tmp_path,
        "def bad_binding():\n    return after()\n"
        "def after(x):\n    return x\n"
        "def recursive(x):\n    return recursive(x)\n",
    )
    opts = AbstractInterpOptions()
    root, target = units["main." + name], units["main." + callee]
    call = next(stmt for stmt in root.stmts if isinstance(stmt, ir.IRCallStmt))
    hop = runner.ResolvedSliceCall(root.scope_id, call, target)

    def evaluate(
        scope: ir.IRScopeUnit, state: LocalExecState, resolve: runner.ResolveSliceCall
    ) -> runner.FunctionTransferSummary:
        with pytest.raises(ValueError, match="witness"):
            resolve(replace(hop, caller_scope=units["main"].scope_id), state)
        result = resolve(hop, state)
        assert result.disposition is expected and result.summary is None
        return runner.FunctionTransferSummary(_Val.bottom(), exception=state)

    coord = runner.InterprocSliceCoordinator(
        _slice(root, (root, target)), opts, check_chain=_check_chain(output)
    )
    answer = coord.run(root, _empty(), evaluate)
    assert answer is not None and answer.exception is not None and answer.normal is None


def test_single_method_cone_is_extracted_without_narrowing_scope(tmp_path: Path) -> None:
    output, units = _project(tmp_path, _SOURCE)
    root = units["main.entry"]
    ret = next(stmt for stmt in root.stmts if isinstance(stmt, ir.IRReturnStmt))
    call = next(stmt for stmt in root.stmts if isinstance(stmt, ir.IRCallStmt))
    slot = output.intern.intern_slot(ids.make_var_slot_desc(root.scope_id, ret.value_var or ""))
    slicer = MethodSafeBackwardSlicer()
    arguments = root.scope_id, ret.stmt_id, slot, output.sym_index, output.pt_solver, output.intern
    cut = slicer.extract_slice(*arguments, max_funcs=1)
    assert cut.included_scopes == (root.scope_id,)
    assert cut.total_ir_stmts == len(root.stmts)
    assert {ret.stmt_id, call.stmt_id} <= cut.intra_method_cone
    assert not slicer.extract_slice(*arguments, max_funcs=1, max_stmts=0).intra_method_cone
    assert not slicer.extract_slice(*arguments, max_funcs=3).intra_method_cone


@pytest.mark.parametrize("use_snapshot", [False, True])
def test_slice_anchor_owners_follow_the_first_read_of_each_cut(
    tmp_path: Path, use_snapshot: bool
) -> None:
    output, units = _project(tmp_path, _SOURCE)
    root, first, old, new = (
        units[f"main.{name}"] for name in ("entry", "select_driver", "make_cfg", "DriverA.exec")
    )
    index, intern = output.sym_index, output.intern
    site = old.stmts[-1]
    target = intern.intern_slot(ids.make_var_slot_desc(root.scope_id, "driver"))
    a = intern.intern_slot(ids.make_anchor_slot_desc(first.stmts[-1].stmt_id))
    b = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.VERSIONED_PROD, site.stmt_id, "test"))
    calls = 0

    def snapshot() -> Mapping[StmtId, ScopeId] | None:
        nonlocal calls
        calls += 1
        return index.statement_owner_snapshot() if use_snapshot else None

    class LiveView:
        def get_slot_val(self, _slot: ids.SlotId) -> _Val:
            return _Val.bottom()

        def callers_of_scope(self, _scope: ScopeId) -> tuple[tuple[ScopeId, StmtId], ...]:
            return ()

        def is_all_callers_closed(self, _scope: ScopeId) -> bool:
            return False

        def incoming_producers(self, slot: ids.SlotId) -> tuple[ids.SlotId, ...]:
            if slot == target:
                return (a,)
            if slot == a:
                index.register_module_units(
                    (replace(old, stmts=old.stmts[:-1]), replace(new, stmts=(*new.stmts, site))),
                    (),
                    intern,
                )
                return (b,)
            return ()

    slicer = MethodSafeBackwardSlicer(index, snapshot)
    arguments = root.scope_id, root.stmts[-1].stmt_id, target, index, LiveView(), intern
    before = slicer.extract_slice(*arguments)
    after = slicer.extract_slice(*arguments)
    assert before.included_scopes == (root.scope_id, first.scope_id, old.scope_id)
    assert after.included_scopes == (root.scope_id, first.scope_id, new.scope_id)
    separate, _ = _project(tmp_path, _SOURCE)
    independently_cut = slicer.extract_slice(
        root.scope_id, root.stmts[-1].stmt_id, target, separate.sym_index, LiveView(), intern
    )
    assert independently_cut.included_scopes == before.included_scopes
    assert calls == 2


def test_standalone_slices_keep_package_relative_import_evidence(tmp_path: Path) -> None:
    package = tmp_path / "local_package"
    package.mkdir()
    imports = "from .helpers import identity as leaf\nimport local_package.helpers as helpers\n"
    (package / "__init__.py").write_text(imports, encoding="utf-8")
    (package / "worker.py").write_text(imports, encoding="utf-8")
    (package / "helpers.py").write_text("def identity(value): return value\n", encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    symbols = output.sym_index
    scopes = (symbols.get_scope_unit(scope) for scope in symbols.scope_ids_in_project())
    modules = {scope.qualname: scope for scope in scopes if scope.kind is ir.ScopeKind.MODULE}
    direct = ASTDirectGraphView(symbols, output.intern)
    targets = {
        "leaf": symbols.resolve_qualname("local_package.helpers:identity"),
        "helpers": symbols.resolve_qualname("local_package.helpers"),
    }
    assert all(atom is not None for atom in targets.values())
    for module in (modules["local_package"], modules["local_package.worker"]):
        for alias, atom in targets.items():
            slot = output.intern.intern_slot(ids.make_var_slot_desc(module.scope_id, alias))
            value = direct.get_slot_val(slot)
            assert tuple(value.v_exact) == (atom,)
            assert not value.omega_open.is_empty()
        import_site = next(
            stmt.stmt_id for stmt in module.stmts if isinstance(stmt, ir.IRImportStmt)
        )
        anchor = output.intern.intern_slot(ids.make_anchor_slot_desc(import_site))
        unknown = output.intern.intern_slot(ids.make_var_slot_desc(module.scope_id, "missing"))
        for slot, site in ((anchor, import_site), (unknown, StmtId(0))):
            value = direct.get_slot_val(slot)
            assert value.v_exact.is_empty()
            (port,) = value.omega_open
            assert output.intern.get_port(ids.PortId(port)) == ids.OpenBoundaryPort(
                ids.OpenPortKind.EXT_OPEN_TOP, site
            )


def test_standalone_call_inventory_and_producers_keep_unresolved_callers_open(
    tmp_path: Path,
) -> None:
    source = dedent("""
        def identity(value):
            return value

        def forwards(value):
            result = identity(value)
            unknown(value)
            return result

        answer = identity(4)
    """)
    output, units = _project(tmp_path, source)
    direct = ASTDirectGraphView(output.sym_index, output.intern)
    root, forwards, identity = (units[name] for name in ("main", "main.forwards", "main.identity"))
    callsites = {
        (scope.scope_id, stmt.stmt_id)
        for scope in (root, forwards)
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "identity"
    }
    assert len(callsites) == 2
    assert set(direct.callers_of_scope(identity.scope_id)) == callsites
    assert direct.callers_of_scope(forwards.scope_id) == ()
    assert not direct.is_all_callers_closed(identity.scope_id)

    ret = next(stmt for stmt in identity.stmts if isinstance(stmt, ir.IRReturnStmt))
    result = output.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, identity.scope_id, ""))
    producer = output.intern.intern_slot(ids.make_anchor_slot_desc(ret.stmt_id))
    assert direct.incoming_producers(result) == (producer,)
    assert direct.incoming_producers(producer) == ()
    missing = output.intern.intern_slot(ids.make_var_slot_desc(forwards.scope_id, "missing"))
    assert direct.incoming_producers(missing) == ()


def test_single_method_cone_keeps_guarded_write_and_its_call(tmp_path: Path) -> None:
    source = dedent("""
        def observe(flag, receiver):
            unused = "independent"
            if flag:
                receiver.value = calibrate(receiver)
            return receiver.value
    """)
    output, units = _project(tmp_path, source)
    root = units["main.observe"]
    graph = output.sym_index.get_cfg(root.scope_id)
    ret = next(stmt for stmt in root.stmts if isinstance(stmt, ir.IRReturnStmt))
    cone = extract_intra_method_cone(graph, root, ret.stmt_id)
    dependent = (ir.IRJumpCond, ir.IRCallStmt, ir.IRStoreAttr, ir.IRLoadAttr, ir.IRReturnStmt)
    assert {stmt.stmt_id for stmt in root.stmts if isinstance(stmt, dependent)} <= cone
    assert all(stmt.stmt_id not in cone for stmt in root.stmts if stmt.span.start_line == 3)
    assert extract_intra_method_cone(graph, root, StmtId(-1)) == frozenset()


def _direct_loop_inputs(
    output: SessionOutput, scope: ir.IRScopeUnit, entry: LocalExecState | None = None
) -> tuple[BlockId, LocalExecState, LocalExecState]:
    symbols = output.sym_index
    graph = symbols.get_cfg(scope.scope_id)
    header = next(b.block_id for b in graph.blocks if b.is_loop_header)
    members = runner._loop_members(graph, header, runner._exception_checked_blocks(scope, graph))
    body_sites = {
        site for block in graph.blocks if block.block_id in members for site in block.stmts
    }
    entry = entry if entry is not None else _empty()
    for stmt in scope.stmts:
        if stmt.stmt_id in body_sites:
            break
        if isinstance(stmt, ir.IRGoto):
            continue
        state = replay_local_stmt(entry, scope, stmt, symbols, output.norm)
        assert state is not None
        entry = state
    replay = runner._Replay(scope, graph, header, members, symbols, output.norm, output.intern)
    backedge, _ = replay.run(entry)
    widened = join_local_states(entry, backedge, output.norm)
    assert widened is not None
    return header, entry, widened


def _dictionary_loop_inputs(
    output: SessionOutput, scope: ir.IRScopeUnit
) -> tuple[BlockId, LocalExecState, LocalExecState]:
    header, entry, widened = _direct_loop_inputs(output, scope)
    assert widened.dict_map != entry.dict_map
    return header, entry, widened


@pytest.mark.parametrize("in_header", [False, True])
@pytest.mark.parametrize(
    ("bound", "leaking_var"),
    [
        ("TypeSub(held,{builtins.str})", None),
        ("TypeSub(held,{builtins.int})", "held"),
        ("VarSub(function,{main.token,main.workload})", None),
        ("VarSub(function,{main.workload})", "function"),
        ("VarSub(function,{main.missing})", "unknown symbol"),
        ("TypeSub(held,{builtins.int});TypeSub(held,{builtins.str})", "held"),
        ("Guarded(enabled,TypeSub(held,{builtins.int}))", "held"),
        ("Guarded(disabled,TypeSub(held,{builtins.int}))", None),
        ("TypeSub(unmentioned,{builtins.int})", "unmentioned"),
        ("VarSub(written,{main.workload});VarSub(written,{main.token})", "written"),
        ("VarSub(written,{main.token,main.workload});VarSub(written,{main.token})", None),
    ],
)
def test_loop_variable_bounds_are_all_checked_without_rebinding_readonly_values(
    tmp_path: Path, in_header: bool, bound: str, leaking_var: str | None
) -> None:
    source = dedent("""
        def token():
            return 7

        def workload(function):
            held = "native text"
            enabled, disabled = True, False
            written = function
            keep_going = True
            while keep_going:
                written = function
                keep_going = False
            return held, written()
    """)
    output, units = _project(tmp_path, source)
    native = runpy.run_path(str(tmp_path / "main.py"))
    assert native["workload"](native["token"]) == ("native text", 7)
    scope = units["main.workload"]
    symbols, intern, norm = output.sym_index, output.intern, output.norm
    function_site = scope.scope_id, "function"
    token = symbols.resolve_qualname("main.token")
    assert token is not None
    frame = _empty()
    frame = replace(frame, env_map=frame.env_map.put(function_site, _Val.from_exact_atom(token)))
    header, entry, widened = _direct_loop_inputs(output, scope, frame)
    verify = runner.build_trusted_loop_verify_callback(
        symbols, intern, norm, InductiveProofGate().verify_proposal
    )
    legal = "TypeSub(keep_going,{builtins.bool})"
    proposal = RelInvProposal(bound, legal) if in_header else RelInvProposal(legal, bound)
    accepted, post, diffs, feedback = verify(scope, header, entry, widened, proposal)
    if leaking_var is None:
        assert accepted and post is not None
        assert post.env_map.get(function_site) == entry.env_map.get(function_site)
        held_site = scope.scope_id, "held"
        assert post.env_map.get(held_site) == entry.env_map.get(held_site)
    elif leaking_var == "unknown symbol":
        assert not accepted and post is None and not diffs
        assert json.loads(feedback)["rejected"] == "DSL_UNKNOWN_SYMBOL"
    else:
        assert not accepted and post is None
        obligation = "initiation" if in_header else "exit_entailment"
        assert [(diff.obligation, diff.slot_label) for diff in diffs] == [
            (obligation, f"variable:{scope.scope_id}:{leaking_var}")
        ]


@pytest.mark.parametrize("in_header", [False, True])
@pytest.mark.parametrize("guard_values", [(False,), (True,), (False, True)])
@pytest.mark.parametrize(
    ("claim", "leaking_kind"),
    [
        ("TypeSub(text,{builtins.str})", None),
        ("TypeSub(text,{builtins.int})", "variable"),
        ("DictEntrySub(table,'item',Var(text))", None),
        ("DictEntrySub(table,'item',Var(wrong))", "heap"),
    ],
)
def test_guarded_loop_bounds_are_checked_for_each_feasible_boolean(
    tmp_path: Path,
    in_header: bool,
    guard_values: tuple[bool, ...],
    claim: str,
    leaking_kind: str | None,
) -> None:
    source = dedent("""
        def unfold(enabled):
            text = "present"
            table = {"item": text}
            wrong = 7
            repeat = True
            while repeat:
                repeat = False
            return enabled, text, table
    """)
    output, units = _project(tmp_path, source)
    native = runpy.run_path(str(tmp_path / "main.py"))["unfold"]
    assert [native(flag) for flag in guard_values] == [
        (flag, "present", {"item": "present"}) for flag in guard_values
    ]
    scope = units["main.unfold"]
    flag_site = scope.scope_id, "enabled"
    flag = _Val(
        bitset_from_ints(ids.TRUE_ATOM_ID if yes else ids.FALSE_ATOM_ID for yes in guard_values)
    )
    frame = _empty()
    frame = replace(frame, env_map=frame.env_map.put(flag_site, flag))
    header, entry, widened = _direct_loop_inputs(output, scope, frame)
    verify = runner.build_trusted_loop_verify_callback(
        output.sym_index, output.intern, output.norm, InductiveProofGate().verify_proposal
    )
    guarded = f"Guarded(enabled,{claim})"
    legal = "TypeSub(repeat,{builtins.bool})"
    proposal = RelInvProposal(guarded, legal) if in_header else RelInvProposal(legal, guarded)
    if in_header and guard_values == (True,) and claim == "DictEntrySub(table,'item',Var(text))":
        # Repeat the established heap bound in the post-state for this native control.
        proposal = RelInvProposal(guarded, guarded)
    accepted, post, diffs, _ = verify(scope, header, entry, widened, proposal)
    if leaking_kind is None or True not in guard_values:
        assert accepted and post is not None
        assert post.env_map.get(flag_site) == flag
    else:
        obligation = "initiation" if in_header else "exit_entailment"
        assert not accepted and post is None
        assert [(diff.obligation, diff.slot_label.split(":", 1)[0]) for diff in diffs] == [
            (obligation, leaking_kind)
        ]


@pytest.mark.parametrize("entering_value", [False, True])
def test_guarded_loop_bound_can_become_active_on_the_backedge(
    tmp_path: Path, entering_value: bool
) -> None:
    source = dedent(f"""
        def unfold():
            enabled = {entering_value}
            text = "present"
            repeat = True
            while repeat:
                enabled = {not entering_value}
                repeat = False
            return enabled, text
    """)
    output, units = _project(tmp_path, source)
    assert runpy.run_path(str(tmp_path / "main.py"))["unfold"]() == (not entering_value, "present")
    scope = units["main.unfold"]
    header, entry, widened = _direct_loop_inputs(output, scope)
    verify = runner.build_trusted_loop_verify_callback(
        output.sym_index, output.intern, output.norm, InductiveProofGate().verify_proposal
    )
    legal = "TypeSub(repeat,{builtins.bool})"
    predicate = "!enabled" if entering_value else "enabled"
    for name in ("str", "int"):
        claim = f"Guarded({predicate},TypeSub(text,{{builtins.{name}}}))"
        accepted, post, diffs, _ = verify(
            scope, header, entry, widened, RelInvProposal(claim, legal)
        )
        assert accepted == (name == "str")
        if accepted:
            assert post is not None
        else:
            assert post is None
            assert [(diff.obligation, diff.slot_label) for diff in diffs] == [
                ("consecution", f"variable:{scope.scope_id}:text")
            ]


@pytest.mark.parametrize("in_header", [False, True])
@pytest.mark.parametrize(
    ("guard_values", "guarded", "accepted"),
    [
        ((), True, False),
        ((False, True), True, False),
        ((True,), True, False),
        ((False,), True, True),
        ((True,), False, False),
    ],
)
def test_loop_entry_bound_requires_a_proved_dictionary_owner(
    tmp_path: Path,
    guard_values: tuple[bool, ...],
    guarded: bool,
    in_header: bool,
    accepted: bool,
) -> None:
    source = dedent("""
        def unfold(enabled, choose_first):
            first = {"item": "allowed"}
            second = {"item": "forbidden"}
            allowed = "allowed"
            if choose_first:
                selected = first
            else:
                selected = second
            repeat = True
            while repeat:
                repeat = False
            return selected
    """)
    output, units = _project(tmp_path, source)
    native = runpy.run_path(str(tmp_path / "main.py"))["unfold"]
    assert [native(True, choice)["item"] for choice in (True, False)] == ["allowed", "forbidden"]
    scope = units["main.unfold"]
    symbols, intern, norm = output.sym_index, output.intern, output.norm
    graph = symbols.get_cfg(scope.scope_id)
    header = next(block.block_id for block in graph.blocks if block.is_loop_header)
    stmts = {stmt.stmt_id: stmt for stmt in scope.stmts}
    flag = _Val(
        bitset_from_ints(ids.TRUE_ATOM_ID if yes else ids.FALSE_ATOM_ID for yes in guard_values)
    )

    def follow_choice(choice: bool) -> LocalExecState:
        choice_value = _Val.from_exact_atom(ids.TRUE_ATOM_ID if choice else ids.FALSE_ATOM_ID)
        env = _empty().env_map.put((scope.scope_id, "choose_first"), choice_value)
        if guard_values:
            env = env.put((scope.scope_id, "enabled"), flag)
        current = replace(_empty(), env_map=env)
        block = graph.entry_block
        while block != header:
            outgoing = [
                edge for edge in graph.succs(block) if edge.channel is not EdgeChannel.EXCEPTION
            ]
            for site in graph.get_block(block).stmts:
                stmt = stmts[site]
                if isinstance(stmt, ir.IRJumpCond):
                    assert current.env_map.get((scope.scope_id, stmt.cond_var)) == choice_value
                    outgoing = [edge for edge in outgoing if edge.guard_polarity is choice]
                elif not isinstance(stmt, ir.IRGoto):
                    step = replay_local_stmt(current, scope, stmt, symbols, norm)
                    assert step is not None
                    current = step
            (edge,) = outgoing
            block = edge.dst
        return current

    entry = join_local_states(follow_choice(True), follow_choice(False), norm)
    assert entry is not None
    receiver = entry.env_map.get((scope.scope_id, "selected"))
    assert receiver is not None and receiver.is_closed_exact() and len(receiver.v_exact) == 2
    members = runner._loop_members(graph, header, runner._exception_checked_blocks(scope, graph))
    backedge, _ = runner._Replay(scope, graph, header, members, symbols, norm, intern).run(entry)
    widened = join_local_states(entry, backedge, norm)
    assert widened is not None
    verify = runner.build_trusted_loop_verify_callback(
        symbols, intern, norm, InductiveProofGate().verify_proposal
    )
    claimed = "DictEntrySub(selected,'item',Var(allowed))"
    if guarded:
        claimed = f"Guarded(enabled,{claimed})"
    legal = "TypeSub(repeat,{builtins.bool})"
    proposal = RelInvProposal(claimed, legal) if in_header else RelInvProposal(legal, claimed)
    ok, post, diffs, feedback = verify(scope, header, entry, widened, proposal)
    assert ok == accepted
    assert not diffs
    if accepted:
        assert post is not None and post.env_map.get((scope.scope_id, "selected")) == receiver
    else:
        assert post is None
        assert json.loads(feedback)["rejected"] == "UNPROVED_DICT_OWNER"


@pytest.mark.parametrize("in_header", [False, True])
@pytest.mark.parametrize(
    ("clauses", "allowed"),
    [
        (("wrong", "right"), False),
        (("right", "wrong"), False),
        (("wrong", "alias"), False),
        (("wrong", "enabled"), False),
        (("wrong", "wrong", "right"), False),
        (("disabled", "alias"), True),
        (("right", "alias"), True),
    ],
)
def test_dict_entry_conjuncts_on_the_same_owner_are_all_checked(
    tmp_path: Path, clauses: tuple[str, ...], allowed: bool, in_header: bool
) -> None:
    source = dedent("""
        def choose():
            table = {"item": "allowed"}
            alias = table
            right = "allowed"
            wrong = 7
            enabled, disabled = True, False
            repeat = True
            while repeat:
                repeat = False
            return table, alias
    """)
    output, units = _project(tmp_path, source)
    table, alias = runpy.run_path(str(tmp_path / "main.py"))["choose"]()
    assert alias is table and table == {"item": "allowed"}
    scope = units["main.choose"]
    header, entry, widened = _direct_loop_inputs(output, scope)
    verify = runner.build_trusted_loop_verify_callback(
        output.sym_index, output.intern, output.norm, InductiveProofGate().verify_proposal
    )
    right = "DictEntrySub(table,'item',Var(right))"
    wrong = "DictEntrySub(table,'item',Var(wrong))"
    terms = {
        "right": right,
        "wrong": wrong,
        "alias": "DictEntrySub(alias,'item',Var(right))",
        "enabled": f"Guarded(enabled,{right})",
        "disabled": f"Guarded(disabled,{wrong})",
    }
    claim = ";".join(terms[name] for name in clauses)
    legal = "TypeSub(repeat,{builtins.bool})"
    proposal = RelInvProposal(claim, right) if in_header else RelInvProposal(legal, claim)
    accepted, post, diffs, _ = verify(scope, header, entry, widened, proposal)
    assert accepted == allowed
    if accepted:
        assert post is not None and not diffs
    else:
        assert post is None
        obligation = "initiation" if in_header else "exit_entailment"
        (diff,) = diffs
        assert diff.obligation == obligation and diff.slot_label.endswith(":const_key:'item'")


@pytest.mark.parametrize(
    "claim", ["DictClosedKeys(table,{})", "DictEntrySub(table,'forbidden',Var(pair))"]
)
def test_lost_dictionary_facts_after_caught_store_cannot_certify(
    tmp_path: Path, claim: str
) -> None:
    source = dedent("""
        def complete():
            table = {"forbidden": 1}
            pair = (1,)
            try:
                pair[0] = 2
            except TypeError:
                pass
            repeat = True
            while repeat:
                repeat = False
            return table
    """)
    output, units = _project(tmp_path, source)
    assert runpy.run_path(str(tmp_path / "main.py"))["complete"]() == {"forbidden": 1}
    scope = units["main.complete"]
    symbols, intern, norm = output.sym_index, output.intern, output.norm
    graph = symbols.get_cfg(scope.scope_id)
    header = next(block.block_id for block in graph.blocks if block.is_loop_header)
    ret = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRReturnStmt))
    selection = (scope.scope_id,)
    query = BackwardSlice(
        ret.stmt_id, scope.scope_id, selection, selection, False, (), len(scope.stmts)
    )
    flow = _Flow(
        _Transfer(intern, norm, symbols),
        scope,
        graph,
        query,
        ids.make_var_slot_desc(scope.scope_id, "table"),
        None,
        128,
    )
    statements = {stmt.stmt_id: stmt for stmt in scope.stmts}
    pending = [(graph.entry_block, _empty())]
    entries = []
    while pending:
        block, state = pending.pop()
        if block == header:
            entries.append(state)
        else:
            pending.extend(flow.step(statements, block, state))
    (entry,) = entries
    members = runner._loop_members(graph, header, runner._exception_checked_blocks(scope, graph))
    backedge, _ = runner._Replay(scope, graph, header, members, symbols, norm, intern).run(entry)
    widened = join_local_states(entry, backedge, norm)
    assert widened is not None
    verify = runner.build_trusted_loop_verify_callback(
        symbols, intern, norm, InductiveProofGate().verify_proposal
    )
    accepted, post, diffs, _ = verify(scope, header, entry, widened, RelInvProposal(claim, claim))
    assert not accepted and post is None
    assert [(diff.obligation, diff.slot_label.split(":")[0]) for diff in diffs] == [
        ("initiation", "heap")
    ]


def test_real_dictionary_loop_accepts_and_rejects_proposals(tmp_path: Path) -> None:
    source = """
x = 0
registry = {}
key = 'driver'
flag = True
while flag:
    x = 'registered'
    registry[key] = x
    flag = False
"""
    output, units = _project(tmp_path, source)
    assert runpy.run_path(str(tmp_path / "main.py"))["registry"] == {"driver": "registered"}
    scope = units["main"]
    header, entry, widened = _dictionary_loop_inputs(output, scope)
    recorder = InMemoryTelemetryRecorder()
    gate = InductiveProofGate(recorder)
    bare = gate.verify_proposal
    assert InductiveProofGate().measure_verifier(bare) is bare
    checked = runner.build_trusted_loop_verify_callback(
        output.sym_index,
        output.intern,
        output.norm,
        gate.measure_verifier(bare),
        step_statement=replay_local_stmt,
    )
    legal = "TypeSub(x, {builtins.int, builtins.str})"
    results = [
        checked(scope, header, entry, widened, RelInvProposal(inv, legal))
        for inv in (legal, "TypeSub(x, {builtins.int})")
    ]
    assert sum(result[0] for result in results) == 1, results
    _, post, _, _ = results[0]
    assert post is not None and post.dict_map == widened.dict_map
    _, rejected, diffs, _ = results[1]
    assert rejected is None and [(d.obligation, d.leaked_atoms) for d in diffs] == [
        ("consecution", ("'registered'",))
    ]
    nonloop = output.sym_index.get_cfg(scope.scope_id).entry_block
    skipped = checked(scope, nonloop, entry, widened, RelInvProposal(legal, legal))
    assert not skipped[0] and json.loads(skipped[3]) == {"abstain": "missing_loop_backedge"}
    assert recorder.build_activation_counters().inductive_gate_checked == 2
    elapsed = recorder.summarize_stage_ms()["Stage2_Local"]
    assert round(elapsed * 1_000_000) == gate.elapsed_ns


@pytest.mark.parametrize(("operator", "native_mask"), (("&", 0), ("|", 13), ("^", 13)))
@pytest.mark.parametrize("correct_postcondition", (True, False))
def test_real_widening_checks_native_bitwise_loop_proposals(
    tmp_path: Path, operator: str, native_mask: int, correct_postcondition: bool
) -> None:
    path = tmp_path / "main.py"
    path.write_text(
        "d = {'plugin': 'unregistered'}\n"
        "repeat = True\na = True\nb = True\nc = False\nmask = 8\n"
        f"while repeat:\n    mask = mask {operator} 5\n"
        "    d['plugin'] = 11\n    repeat = a\n    a = b\n    b = c\n"
        "result = d['plugin']\n",
        encoding="utf-8",
    )
    native = runpy.run_path(str(path))
    assert native["result"] == 11 and native["mask"] == native_mask
    invariant = "DictClosedKeys(d, {'plugin'})"
    post = invariant if correct_postcondition else "TypeSub(mask,{builtins.str})"
    budget = build_preset_config(AblationPreset.TARGET_2B_PLUS_CERTSYNTH)
    provider = DeterministicMockLLMClient(
        {"d['plugin']": json.dumps({"header_inv": invariant, "post_summary": post})}
    )
    cache = SQLiteResponseCache(":memory:")
    try:
        agent = CertSynthAgent(
            provider,
            PriorityTokenBudgetLedger(budget.llm_token_budget),
            cache,
            "deterministic-mock",
            max_repairs=0,
        )
        output = DemandDrivenOrchestrator().run_project(
            str(tmp_path),
            enable_backfill=False,
            loop_summarizer=agent,
            pointer_opts=budget.pointer,
            ai_opts=budget.ai,
            max_refinement_queries=budget.max_refinement_queries,
        )
    finally:
        cache.close()
    assert not output.syntax_residuals
    assert any(dict(event.counters).get("widening_steps", 0) for event in output.telemetry_events)
    assert output.activation_counters.inductive_gate_checked == 1
    assert output.activation_counters.inductive_gate_accepted == int(correct_postcondition)


@pytest.mark.parametrize("case", ("reflected_int", "raw_int_subclass", "open"))
def test_bitwise_loop_proof_keeps_unproved_integer_exceptions(tmp_path: Path, case: str) -> None:
    output, units = _project(
        tmp_path,
        "def mask_bits(x, mask, repeat):\n"
        "    while repeat:\n        x = x & mask\n        repeat = False\n"
        "    return x\n\nclass Custom(int):\n"
        "    def __rand__(self, other): raise LookupError('custom mask')\n",
    )
    native = runpy.run_path(str(tmp_path / "main.py"))
    assert native["mask_bits"](-8, 5, True) == 0
    with pytest.raises(LookupError, match="custom mask"):
        native["mask_bits"](-8, native["Custom"](5), True)

    intern, scope = output.intern, units["main.mask_bits"]
    x = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "-8", const_val=-8))
    five = ids.AtomDescriptor(ids.AtomKind.CONST_INT, "5", const_val=5)
    if case == "reflected_int":
        five = ids.AtomDescriptor(
            ids.AtomKind.INSTANCE, "main.Custom", class_qualname="main.Custom"
        )
    elif case == "raw_int_subclass":
        five = replace(five, qualname="non-native-mask-payload", const_val=native["Custom"](5))
    mask = _Val.from_exact_atom(intern.intern_atom(five))
    if case == "open":
        unknown = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, StmtId(0)))
        mask = replace(mask, omega_open=bitset_from_ints((unknown,)))
    sid = scope.scope_id
    state = replace(
        _empty(),
        env_map=immutable_map_from_pairs(
            (
                ((sid, "x"), _Val.from_exact_atom(x)),
                ((sid, "mask"), mask),
                ((sid, "repeat"), _Val.from_exact_atom(ids.TRUE_ATOM_ID)),
            )
        ),
    )
    symbols, norm = output.sym_index, output.norm
    header = next(block.block_id for block in symbols.get_cfg(sid).blocks if block.is_loop_header)
    verify = runner.build_trusted_loop_verify_callback(
        symbols, intern, norm, InductiveProofGate().verify_proposal
    )
    formula = "TypeSub(x,{builtins.int})"
    accepted, post, leaks, feedback = verify(
        scope, header, state, state, RelInvProposal(formula, formula)
    )
    assert not accepted and post is None and not leaks
    assert json.loads(feedback)["abstain"].startswith("unproved_integer_effect:")


@pytest.mark.parametrize("binding", ["absent", "bottom", "explicit_unbound", "present"])
def test_native_zero_iteration_requires_initialized_lexical_binding(
    tmp_path: Path, binding: str
) -> None:
    prefix = "    answer = value\n" if binding == "present" else ""
    source = (
        "class Token: pass\ndef f(flag, value):\n"
        + prefix
        + "    while flag:\n        answer = value\n        flag = False\n    return answer\n"
    )
    output, units = _project(tmp_path, source)
    native = runpy.run_path(str(tmp_path / "main.py"))
    assert native["f"](True, native["Token"]) is native["Token"]
    if binding == "present":
        assert native["f"](False, native["Token"]) is native["Token"]
    else:
        with pytest.raises(UnboundLocalError):
            native["f"](False, native["Token"])

    scope = units["main.f"]
    symbols, intern = output.sym_index, output.intern
    graph = symbols.get_cfg(scope.scope_id)
    header = next(block.block_id for block in graph.blocks if block.is_loop_header)
    members = runner._loop_members(graph, header, runner._exception_checked_blocks(scope, graph))
    token_atom = symbols.resolve_qualname("main.Token")
    assert token_atom is not None
    token = _Val.from_exact_atom(token_atom)
    state = _empty()
    key = scope.scope_id, "answer"
    env = state.env_map.put((scope.scope_id, "value"), token)
    if binding == "present":
        env = env.put(key, token)
    elif binding == "bottom":
        env = env.put(key, _Val.bottom())
    elif binding == "explicit_unbound":
        port = intern.intern_port(
            ids.OpenBoundaryPort(ids.OpenPortKind.UNBOUND_LOCAL, scope.stmts[0].stmt_id)
        )
        env = env.put(key, _Val.from_open_port(port))
    flags = _Val(v_exact=bitset_from_ints((ids.TRUE_ATOM_ID, ids.FALSE_ATOM_ID)))
    entry = replace(state, env_map=env.put((scope.scope_id, "flag"), flags))
    replay = runner._Replay(scope, graph, header, members, symbols, output.norm, intern)
    backedge, _ = replay.run(entry)
    widened = join_local_states(entry, backedge, output.norm)
    assert widened is not None
    proposal = "VarSub(answer, {main.Token})"
    verify = runner.build_trusted_loop_verify_callback(
        symbols, intern, output.norm, InductiveProofGate().verify_proposal
    )
    ok, post, diffs, _ = verify(scope, header, entry, widened, RelInvProposal(proposal, proposal))
    if binding == "present":
        assert ok and post is not None and post.env_map.get(key) == token
    else:
        assert not ok and post is None
        assert len(diffs) == 1 and diffs[0].obligation == "initiation"
        assert diffs[0].slot_label == f"variable:{scope.scope_id}:answer"
        assert any(label.startswith("UnboundLocal") for label in diffs[0].leaked_open_ports)


@pytest.mark.parametrize("case", ["absent", "agreeing", "wrong", "may", "inactive", "active"])
def test_dictionary_invariant_checks_active_bound_on_possible_present_key(
    tmp_path: Path, case: str
) -> None:
    initial = {} if case == "absent" else {"plugin": "seed"}
    replacement = "seed" if case == "agreeing" else "other"
    source = (
        "def read(flag):\n"
        f"    d = {initial!r}\n    replacement = {replacement!r}\n"
        f"    enable = {case != 'inactive'!r}\n"
        "    while flag:\n        flag = False\n    return d['plugin']\n"
    )
    output, units = _project(tmp_path, source)
    native = runpy.run_path(str(tmp_path / "main.py"))
    if initial:
        assert native["read"](False) == native["read"](True) == "seed"
    else:
        with pytest.raises(KeyError, match="plugin"):
            native["read"](False)

    scope = units["main.read"]
    symbols, intern, norm = output.sym_index, output.intern, output.norm
    graph = symbols.get_cfg(scope.scope_id)
    header = next(block.block_id for block in graph.blocks if block.is_loop_header)
    members = runner._loop_members(graph, header, runner._exception_checked_blocks(scope, graph))
    body = {site for block in graph.blocks if block.block_id in members for site in block.stmts}
    entry = _empty()
    for stmt in scope.stmts:
        if stmt.stmt_id in body:
            break
        if isinstance(stmt, ir.IRGoto):
            continue
        prepared = replay_local_stmt(entry, scope, stmt, symbols, norm)
        assert prepared is not None
        entry = prepared
    flags = _Val(v_exact=bitset_from_ints((ids.TRUE_ATOM_ID, ids.FALSE_ATOM_ID)))
    entry = replace(entry, env_map=entry.env_map.put((scope.scope_id, "flag"), flags))
    receiver = entry.env_map.get((scope.scope_id, "d"))
    assert receiver is not None
    owner = ids.AtomId(next(iter(receiver.v_exact)))
    shape = entry.dict_map.get(owner)
    assert shape is not None
    if case == "may":
        shape = shape.join(DictMapVal.empty(), AbstractInterpOptions(), norm)
        entry = replace(entry, dict_map=entry.dict_map.put(owner, shape))
    key = KeySig("str", "plugin")
    expected = (
        Presence.ABSENT if case == "absent" else Presence.MAY if case == "may" else Presence.PRESENT
    )
    assert shape.lookup_getitem(key, norm)[1] == expected
    slot = FieldSlotKey(owner, "const_key", repr("plugin"))
    assert entry.heap_ver_map.get(slot) is None

    replay = runner._Replay(scope, graph, header, members, symbols, norm, intern)
    back, _ = replay.run(entry)
    widened = join_local_states(entry, back, norm)
    assert widened is not None
    bound = "DictEntrySub(d, 'plugin', Var(replacement))"
    if case in {"inactive", "active"}:
        bound = f"Guarded(enable, {bound})"
    proposal = RelInvProposal("TypeSub(flag, {builtins.bool})", bound)
    verify = runner.build_trusted_loop_verify_callback(
        symbols, intern, norm, InductiveProofGate().verify_proposal
    )
    accepted, post, diffs, _ = verify(scope, header, entry, widened, proposal)
    if case in {"absent", "agreeing", "inactive"}:
        assert accepted and post is not None and not diffs
        certified = post.dict_map.get(owner)
        assert certified is not None and certified.lookup_getitem(key, norm)[1] == expected
        assert (post.heap_ver_map.get(slot) is None) == (case == "inactive")
    else:
        assert not accepted and post is None
        assert [(diff.obligation, diff.leaked_atoms) for diff in diffs] == [
            ("exit_entailment", ("'seed'",))
        ]


@pytest.mark.parametrize(
    ("case", "native_keys", "allowed", "suffix"),
    [
        ("empty", (), "{}", None),
        ("listed_absent", (), "{'allowed'}", None),
        ("listed_possible", ("allowed", None), "{'allowed'}", None),
        ("excluded_present", ("excluded",), "{'allowed'}", "const_key:'excluded'"),
        ("excluded_possible", ("excluded", None), "{'allowed'}", "const_key:'excluded'"),
        ("non_string", (42,), "{'42'}", "int_key:42"),
        ("unknown_remainder", ("excluded",), "{'allowed'}", "any_key:*"),
        ("finite_looking_remainder", ("allowed", "excluded"), "{'allowed'}", "any_key:*"),
        ("owner_alias", ("excluded",), "{}", "const_key:'excluded'"),
        ("conditional_value", ("excluded",), "{}", "const_key:'excluded'"),
    ],
)
def test_closed_dictionary_keys_check_native_possibility(
    tmp_path: Path,
    case: str,
    native_keys: tuple[str | int | None, ...],
    allowed: str,
    suffix: str | None,
) -> None:
    output, units = _project(
        tmp_path,
        dedent("""
        def collect(repeat, table):
            alias = table
            replacement = 1
            while repeat:
                repeat = False
            return tuple(alias)
    """),
    )
    native = runpy.run_path(str(tmp_path / "main.py"))["collect"]
    for key in native_keys or (None,):
        table = {} if key is None else {key: 1}
        assert native(False, table) == native(True, table) == tuple(table)

    scope = units["main.collect"]
    symbols, intern, norm = output.sym_index, output.intern, output.norm
    atom = intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.INSTANCE, "table", class_qualname="builtins.dict")
    )
    receiver = _Val.from_exact_atom(atom)
    opts = AbstractInterpOptions(
        container_domain_level=ContainerDomainLevel.EXACT_TUPLE_AND_DICT_PARTS
    )
    value = _Val.from_exact_atom(
        intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "1", const_val=1))
    )
    initial_key = next(iter(native_keys), "allowed")
    assert initial_key is not None
    kind = ids.AtomKind.CONST_STR if isinstance(initial_key, str) else ids.AtomKind.CONST_INT
    key_value = _Val.from_exact_atom(
        intern.intern_atom(ids.AtomDescriptor(kind, repr(initial_key), const_val=initial_key))
    )
    key = KeySig.from_builtin_value(key_value, intern)
    assert key is not None
    empty = DictMapVal.empty()
    shape = empty.store(key, key_value, value, opts, norm)
    if case == "empty":
        shape = empty
    elif case == "listed_absent":
        shape, _, _ = shape.apply_pop(key, norm)
        assert shape.lookup_getitem(key, norm)[1] is Presence.ABSENT
    elif case in {"listed_possible", "excluded_possible"}:
        shape = shape.join(empty, opts, norm)
        assert shape.lookup_getitem(key, norm)[1] is Presence.MAY
    elif case in {"unknown_remainder", "finite_looking_remainder"}:
        shape = DictMapVal(empty.entries, unknown_key_val=value)
        if case == "finite_looking_remainder":
            coarse = replace(opts, container_domain_level=ContainerDomainLevel.HEAP_SLOTS_ONLY)
            known = empty.store(key, key_value, value, coarse, norm)
            shape = shape.join(known, opts, norm)
            assert shape == known and shape.unknown_key_domain == key_value

    start = _empty()
    flags = _Val(v_exact=bitset_from_ints((ids.TRUE_ATOM_ID, ids.FALSE_ATOM_ID)))
    env = immutable_map_from_pairs(
        ((scope.scope_id, name), item)
        for name, item in (
            ("repeat", flags),
            ("table", receiver),
            ("alias", receiver),
            ("replacement", value),
        )
    )
    entry = replace(
        start,
        env_map=env,
        alloc_counts=start.alloc_counts.put(atom, AllocCount.ONE),
        dict_map=start.dict_map.put(atom, shape),
    )
    graph = symbols.get_cfg(scope.scope_id)
    header = next(block.block_id for block in graph.blocks if block.is_loop_header)
    members = runner._loop_members(graph, header, runner._exception_checked_blocks(scope, graph))
    backedge, actual_exit = runner._Replay(
        scope, graph, header, members, symbols, norm, intern
    ).run(entry)
    widened = join_local_states(entry, backedge, norm)
    assert widened is not None and actual_exit.dict_map.get(atom) == shape
    assert not actual_exit.heap_ver_map

    condition = f"DictClosedKeys(alias, {allowed})"
    if case == "owner_alias":
        condition += ";DictClosedKeys(table, {'excluded'})"
    elif case == "conditional_value":
        condition += ";DictEntrySub(table, 'excluded', Var(replacement))"
    invariant = "TypeSub(repeat, {builtins.bool})"
    obligation = "exit_entailment"
    if case == "excluded_present":
        invariant += ";" + condition
        obligation = "initiation"
    verify = runner.build_trusted_loop_verify_callback(
        symbols, intern, norm, InductiveProofGate().verify_proposal
    )
    accepted, post, diffs, _ = verify(
        scope, header, entry, widened, RelInvProposal(invariant, condition)
    )
    if suffix is None:
        assert accepted and post is not None and post.dict_map.get(atom) == shape and not diffs
    else:
        assert not accepted and post is None
        assert [(diff.obligation, diff.slot_label) for diff in diffs] == [
            (obligation, f"heap:{atom}:{suffix}")
        ]


def test_loop_gate_rejects_initiation_exit_and_invalid_syntax(tmp_path: Path) -> None:
    output, units = _project(
        tmp_path,
        """
registry = {}
key = 'driver'
x = 0
flag = True
while flag:
    x = 'registered'
    registry[key] = x
    flag = False
""",
    )
    scope = units["main"]
    header, entry, widened = _dictionary_loop_inputs(output, scope)
    verify = runner.build_trusted_loop_verify_callback(
        output.sym_index,
        output.intern,
        output.norm,
        InductiveProofGate().verify_proposal,
        step_statement=replay_local_stmt,
    )
    legal = "TypeSub(x, {builtins.int, builtins.str})"
    controls = (
        (RelInvProposal("TypeSub(x, {builtins.str})", legal), "initiation", "0"),
        (RelInvProposal(legal, "TypeSub(x, {builtins.int})"), "exit_entailment", "'registered'"),
    )
    for proposal, obligation, label in controls:
        ok, post, diffs, _ = verify(scope, header, entry, widened, proposal)
        assert not ok and post is None
        assert [(diff.obligation, diff.leaked_atoms) for diff in diffs] == [(obligation, (label,))]
    ok, post, diffs, feedback = verify(scope, header, entry, widened, RelInvProposal("!", legal))
    assert not ok and post is None and not diffs
    assert json.loads(feedback)["rejected"]


def test_mutating_generator_cannot_use_a_nonresumable_loop_proof(tmp_path: Path) -> None:
    output, units = _project(
        tmp_path,
        """
def generate(flag):
    registry = {}
    while flag:
        registry['tag'] = 1
        yield registry
""",
    )
    scope = units["main.generate"]
    assert any(isinstance(stmt, ir.IRYieldStmt) for stmt in scope.stmts)
    assert any(isinstance(stmt, ir.IRStoreSubscr) for stmt in scope.stmts)

    def body(_state: LocalExecState) -> tuple[LocalExecState, LocalExecState]:
        pytest.fail("A mutable suspension reached body replay")

    outcome = InductiveProofGate().verify_proposal(
        RelInvProposal("!", "!"),
        scope,
        scope.stmts,
        _empty(),
        _empty(),
        frozenset(),
        body,
        output.sym_index,
        output.intern,
        output.norm,
    )
    assert not outcome.accepted and outcome.certified_post_state is None
    assert json.loads(outcome.feedback_json) == {"abstain": "yield_escape"}


def test_induction_keeps_heap_and_cell_provenance_when_values_agree() -> None:
    intern = ids.SessionInternTable()
    owner = ids.AtomId(ids.NONE_ATOM_ID)
    field = FieldSlotKey(owner, "attr", "value")
    cell = CellId(7)
    retained, missing = WriteEventId(12), WriteEventId(13)
    value = _Val.from_exact_atom(ids.NONE_ATOM_ID)
    empty = _empty()
    observed_slot = value, ImmutableSet.singleton(missing)
    observed = replace(
        empty,
        heap_ver_map=empty.heap_ver_map.put(field, observed_slot),
        cell_map=empty.cell_map.put(cell, observed_slot),
    )
    old_slot = value, ImmutableSet.singleton(retained)
    old = replace(
        observed,
        heap_ver_map=observed.heap_ver_map.put(field, old_slot),
        cell_map=observed.cell_map.put(cell, old_slot),
    )
    diffs = compute_state_leakage_diff("consecution", observed, old, intern)
    assert {diff.slot_label for diff in diffs} == {
        f"write_events:heap:{owner}:attr:value",
        f"write_events:cell:{cell}",
    }
    assert all(not diff.leaked_atoms and not diff.leaked_open_ports for diff in diffs)
    assert not compute_state_leakage_diff("consecution", observed, observed, intern)


def test_induction_reports_uncovered_runtime_bindings_and_open_ports() -> None:
    intern = ids.SessionInternTable()
    cls = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, "fixture.Active"))
    representative = intern.intern_atom(
        ids.AtomDescriptor(
            ids.AtomKind.CLASS_REP, "fixture.Active*", class_qualname="fixture.Active"
        )
    )
    instance = intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.INSTANCE, "at call", class_qualname="fixture.Active")
    )
    integer = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "7", const_val=7))
    generator = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.GENERATOR, "fixture.generate"))
    open_port = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, StmtId(2)))
    targeted = intern.intern_port(
        ids.OpenBoundaryPort(ids.OpenPortKind.EXTERNAL_MUT, StmtId(3), instance)
    )
    slot = ScopeId(1), "value"
    base = _empty()
    live = _Val(
        bitset_from_ints((integer, instance, cls)),
        omega_open=bitset_from_ints((open_port, targeted)),
    )
    top = _Val(bitset_from_ints((ids.INT_TOP_ID, representative, cls)))
    state = replace(
        base,
        env_map=base.env_map.put(slot, live),
        path_guards=(StmtId(4),),
        live_class_map=base.live_class_map.put(instance, bitset_from_ints((cls,))),
        gen_phase_map=base.gen_phase_map.put(
            generator, ImmutableSet.singleton(GenActivationPhase(GenPhaseKind.CREATED))
        ),
    )
    narrowed = replace(base, env_map=base.env_map.put(slot, top), path_guards=(StmtId(5),))
    assert not compute_state_leakage_diff("consecution", state, state, intern)
    diffs = compute_state_leakage_diff("consecution", state, narrowed, intern)
    assert {diff.slot_label for diff in diffs} == {
        f"generator:{generator}",
        f"live_class:{instance}",
        "path_guards",
        "variable:1:value",
    }
    variable = next(diff for diff in diffs if diff.slot_label == "variable:1:value")
    assert not variable.leaked_atoms
    assert set(variable.leaked_open_ports) == {"ExtOpenTop@2", f"ExternalMut@3:{instance}"}


def test_proof_rejects_unsupported_composite_precision_assumptions(tmp_path: Path) -> None:
    output, units = _project(tmp_path, "x = 1\n")
    sid = units["main"].scope_id
    owner = ids.NONE_ATOM_ID
    original = _empty()
    candidate = replace(
        original,
        scalar_map=immutable_map_from_pairs((((sid, "x"), ScalarFactBundle()),)),
        tuple_map=immutable_map_from_pairs(((owner, TupleDisjVal((TupleExact(()),))),)),
        dict_map=immutable_map_from_pairs(((owner, DictMapVal.empty()),)),
        partition_tag="unproved",
    )
    leaked = compute_state_leakage_diff("consecution", original, candidate, output.intern)
    assert {d.slot_label.split(":")[0] for d in leaked} == {
        "scalar",
        "tuple",
        "dict",
        "partition_tag",
    }
    assert not compute_state_leakage_diff("consecution", candidate, original, output.intern)


def test_scope_exit_adapter_preserves_committed_channels_and_escapes(tmp_path: Path) -> None:
    output, units = _project(tmp_path, _SOURCE)
    caller, callee = units["main.entry"].scope_id, units["main.make_cfg"].scope_id
    atom = ids.TRUE_ATOM_ID
    one = _Val.from_exact_atom(atom)
    none = _Val.from_exact_atom(ids.NONE_ATOM_ID)
    outer = replace(
        _empty(),
        env_map=_empty().env_map.put((caller, "value"), one),
        scalar_map=_empty().scalar_map.put((caller, "value"), ScalarFactBundle()),
        path_guards=(StmtId(90),),
        partition_tag="caller",
    )
    before = replace(
        outer,
        env_map=outer.env_map.put((callee, "stale"), none),
        scalar_map=outer.scalar_map.put((callee, "stale"), ScalarFactBundle()),
    )
    clean = runner.discard_scope_frame(before, callee)
    assert clean.env_map == outer.env_map and clean.scalar_map == outer.scalar_map
    later = replace(
        before,
        env_map=before.env_map.put((callee, "$exception"), one),
        dict_map=before.dict_map.put(atom, DictMapVal.empty()),
        tuple_map=before.tuple_map.put(atom, TupleDisjVal((TupleExact((one,)),))),
        path_guards=(StmtId(91),),
        partition_tag="callee",
    )
    opts = AbstractInterpOptions()
    summary = runner.summarize_scope_exits(
        (("Norm", none, outer), ("Norm", one, outer), ("Exc", one, later), ("Yield", none, before)),
        output.norm,
        opts,
    )
    assert summary is not None and summary.return_value == none.join(one, output.norm)
    assert (
        summary.normal == outer
        and summary.suspended_yield == before
        and summary.yielded_value == none
    )
    assert summary.exception == later and summary.exception_value == one
    projected = runner.project_call_exit(later, callee, outer)
    assert (
        projected.env_map == outer.env_map and projected.env_map.get((callee, "$exception")) is None
    )
    assert projected.path_guards == outer.path_guards and projected.partition_tag == "caller"
    assert projected.dict_map is later.dict_map and projected.tuple_map is later.tuple_map
    raised = runner.summarize_scope_exits((("Exc", one, later),), output.norm, opts)
    assert raised is not None and raised.normal is None and raised.exception_value == one
    assert runner.summarize_scope_exits((), output.norm, opts) is None
    assert runner.summarize_scope_exits((("Exc", _Val.bottom(), later),), output.norm, opts) is None


@pytest.mark.parametrize(
    ("body", "stop", "after", "native_value"),
    (
        ("pass", True, "", 0),
        ("x = 0", True, "", 0),
        ("x = 0", False, "", 0),
        ("x = 'exit'", True, "", "exit"),
        ("x = 'exit'", False, "", 0),
        ("x = 1 // 0", True, "", ZeroDivisionError),
        ("pass", True, "x = 'after'\n", "after"),
    ),
)
def test_gate_preserves_effects_and_guards_on_break_only_paths(
    tmp_path: Path, body: str, stop: bool, after: str, native_value: int | str | type[Exception]
) -> None:
    source = (
        f"x = 0\nrepeat = True\nstop = {stop}\n"
        f"while repeat:\n    if stop:\n        {body}\n        break\n"
        f"    x = 0\n    repeat = False\n{after}"
    )
    output, units = _project(tmp_path, source)
    if isinstance(native_value, type):
        with pytest.raises(native_value):
            runpy.run_path(str(tmp_path / "main.py"))
    else:
        assert runpy.run_path(str(tmp_path / "main.py"))["x"] == native_value
    accepted, post, leaks, feedback = _check_break_exit(output, units["main"], stop)
    if body == "x = 'exit'":
        assert not accepted and post is None
        assert [(diff.obligation, diff.leaked_atoms) for diff in leaks] == [
            ("exit_entailment", ("'exit'",))
        ]
    elif native_value is ZeroDivisionError:
        assert not accepted and post is None and not leaks
        assert json.loads(feedback)["abstain"].startswith("unproved_integer_divisor:")
    else:
        assert accepted and post is not None and not leaks and feedback == "{}"


def test_break_exit_with_lexical_exception_handler_abstains(tmp_path: Path) -> None:
    source = (
        "x = 0\nrepeat = True\nstop = True\n"
        "while repeat:\n    try:\n        if stop:\n            x = 1 // 0\n            break\n"
        "    except ZeroDivisionError:\n        x = 'caught'\n        break\n    x = 0\n"
    )
    output, units = _project(tmp_path, source)
    assert runpy.run_path(str(tmp_path / "main.py"))["x"] == "caught"
    accepted, post, leaks, feedback = _check_break_exit(output, units["main"], True)
    assert not accepted and post is None and not leaks
    assert json.loads(feedback)["abstain"] == "unproved_exception_in_lexical_exit"


def _check_break_exit(output: SessionOutput, scope: ir.IRScopeUnit, stop: bool) -> runner._Outcome:
    graph = output.sym_index.get_cfg(scope.scope_id)
    header = next(block.block_id for block in graph.blocks if block.is_loop_header)
    env = _empty().env_map
    for name in scope.local_vars:
        if name.startswith("$"):
            env = env.put((scope.scope_id, name), _Val.from_exact_atom(ids.NONE_ATOM_ID))
    zero = output.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "0", const_val=0))
    env = env.put((scope.scope_id, "x"), _Val.from_exact_atom(zero))
    repeat, condition = (scope.scope_id, "repeat"), (scope.scope_id, "stop")
    true, false = _Val.from_exact_atom(ids.TRUE_ATOM_ID), _Val.from_exact_atom(ids.FALSE_ATOM_ID)
    entry = replace(_empty(), env_map=env.put(repeat, true).put(condition, true if stop else false))
    widened = replace(entry, env_map=entry.env_map.put(repeat, true.join(false, output.norm)))
    check = runner.build_trusted_loop_verify_callback(
        output.sym_index, output.intern, output.norm, InductiveProofGate().verify_proposal
    )
    formula = "TypeSub(x, {builtins.int})"
    return check(scope, header, entry, widened, RelInvProposal(formula, formula))


@pytest.mark.parametrize(
    ("operand", "expected"),
    (
        ("exact", None),
        ("zero", "unproved_integer_divisor"),
        ("open", "unproved_integer_effect"),
        ("custom", "unproved_integer_effect"),
    ),
)
@pytest.mark.parametrize(
    ("operator", "reflected", "native_result"), (("//", "__rfloordiv__", 4), ("%", "__rmod__", 0))
)
def test_loop_replay_omits_only_proven_builtin_division_exceptions(
    tmp_path: Path,
    operand: str,
    expected: str | None,
    operator: str,
    reflected: str,
    native_result: int,
) -> None:
    output, units = _project(
        tmp_path,
        "def halve(x, divisor, repeat):\n"
        f"    while repeat:\n        x = x {operator} divisor\n        repeat = False\n"
        "    return x\n"
        "class Custom:\n"
        f"    def {reflected}(self, other): raise LookupError('custom divisor')\n",
    )
    native = runpy.run_path(str(tmp_path / "main.py"))
    assert native["halve"](8, 2, True) == native_result
    if operand == "zero":
        with pytest.raises(ZeroDivisionError):
            native["halve"](8, 0, True)
    if operand == "custom":
        with pytest.raises(LookupError, match="custom divisor"):
            native["halve"](8, native["Custom"](), True)
    scope = units["main.halve"]
    symbols, intern = output.sym_index, output.intern
    graph = symbols.get_cfg(scope.scope_id)
    header = next(block.block_id for block in graph.blocks if block.is_loop_header)
    entry = _empty()
    eight = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "8", const_val=8))
    two = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "2", const_val=2))
    zero = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "0", const_val=0))
    divisor = _Val.from_exact_atom(two)
    if operand == "zero":
        divisor = divisor.join(_Val.from_exact_atom(zero), output.norm)
    elif operand == "open":
        opened = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, StmtId(0)))
        divisor = divisor.join(_Val.from_open_port(opened), output.norm)
    elif operand == "custom":
        custom = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "main.Custom"))
        divisor = _Val.from_exact_atom(custom)
    env = entry.env_map.put((scope.scope_id, "x"), _Val.from_exact_atom(eight))
    env = env.put((scope.scope_id, "divisor"), divisor)
    env = env.put((scope.scope_id, "repeat"), _Val.from_exact_atom(ids.TRUE_ATOM_ID))
    entry = replace(entry, env_map=env)
    members = runner._loop_members(graph, header, runner._exception_checked_blocks(scope, graph))
    replay = runner._Replay(scope, graph, header, members, symbols, output.norm, intern)
    if expected is not None:
        with pytest.raises(runner._CannotReplay, match=expected):
            replay.run(entry)
        return
    backedge, _ = replay.run(entry)
    result = backedge.env_map.get((scope.scope_id, "x"))
    assert result is not None and result.is_closed_exact()
    assert {intern.get_atom(ids.AtomId(atom)).const_val for atom in result.v_exact} == {
        native_result
    }


@pytest.mark.parametrize("case", ("closed", "missing", "custom", "open"))
def test_loop_replay_checks_real_subscript_exceptions(tmp_path: Path, case: str) -> None:
    table = {"closed": "{'key': 13}", "missing": "{'other': 13}", "custom": "external"}
    source = dedent(f"""
        class Custom:
            def __getitem__(self, key):
                raise LookupError('custom lookup')

        def inspect(repeat, external):
            table = {table.get(case, table["closed"])}
            result = 0
            while repeat:
                result = table['key']
                repeat = False
            return result
    """)
    output, units = _project(tmp_path, source)
    native = runpy.run_path(str(tmp_path / "main.py"))
    if case in {"missing", "custom"}:
        error = KeyError if case == "missing" else LookupError
        with pytest.raises(error):
            native["inspect"](True, native["Custom"]())
    else:
        assert native["inspect"](True, None) == 13
        assert native["inspect"](False, None) == 0

    scope = units["main.inspect"]
    symbols, intern, norm = output.sym_index, output.intern, output.norm
    graph = symbols.get_cfg(scope.scope_id)
    header = next(block for block in graph.blocks if block.is_loop_header)
    init = _empty()
    custom = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "main.Custom"))
    env = init.env_map.put((scope.scope_id, "repeat"), _Val.from_exact_atom(ids.TRUE_ATOM_ID))
    init = replace(
        init, env_map=env.put((scope.scope_id, "external"), _Val.from_exact_atom(custom))
    )
    for stmt in scope.stmts:
        if stmt.stmt_id == header.stmts[0]:
            break
        updated = replay_local_stmt(init, scope, stmt, symbols, norm)
        assert updated is not None
        init = updated
    if case == "open":
        port = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, StmtId(0)))
        key = scope.scope_id, "table"
        allocated = init.env_map.get(key)
        assert allocated is not None
        init = replace(
            init, env_map=init.env_map.put(key, allocated.join(_Val.from_open_port(port), norm))
        )

    members = runner._loop_members(
        graph, header.block_id, runner._exception_checked_blocks(scope, graph)
    )
    replay = runner._Replay(scope, graph, header.block_id, members, symbols, norm, intern)
    load = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadSubscr))
    load_block = next(block.block_id for block in graph.blocks if load.stmt_id in block.stmts)
    assert graph.succs(load_block, EdgeChannel.EXCEPTION)
    if case != "closed":
        with pytest.raises(runner._CannotReplay, match=f"unsupported_statement:{load.stmt_id}"):
            replay.run(init)
        return

    backedge, _ = replay.run(init)
    widened = join_local_states(init, backedge, norm)
    assert widened is not None
    check = runner.build_trusted_loop_verify_callback(
        symbols, intern, norm, InductiveProofGate().verify_proposal
    )
    formula = "TypeSub(result, {builtins.int})"
    passed, post, leaks, feedback = check(
        scope, header.block_id, init, widened, RelInvProposal(formula, formula)
    )
    assert passed and post is not None and not leaks and feedback == "{}"
    result = post.env_map.get((scope.scope_id, "result"))
    assert result is not None and result.is_closed_exact()
    assert {intern.get_atom(ids.AtomId(atom)).const_val for atom in result.v_exact} == {0, 13}


@pytest.mark.parametrize(
    "case", ("local", "unbound", "global", "cell", "open", "nonliteral", "partial", "deleted")
)
def test_loop_replay_checks_source_of_a_chained_assignment(tmp_path: Path, case: str) -> None:
    prefix = "class Token: pass\nsource = 13\n"
    arguments = {
        "unbound": "repeat",
        "global": "repeat",
        "partial": "repeat, initialize",
    }
    prelude = {
        "global": "    global source\n",
        "cell": "    def closed_over(): return source\n",
        "partial": "    if initialize: source = 13\n",
        "deleted": "    del source\n",
    }
    assignment = "        source = 13\n" if case == "unbound" else ""
    source = (
        prefix
        + f"def inspect({arguments.get(case, 'repeat, source')}):\n"
        + prelude.get(case, "")
        + "    first = second = 0\n"
        "    while repeat:\n"
        "        first = second = source\n"
        + assignment
        + "        repeat = False\n    return first\n"
    )
    output, units = _project(tmp_path, source)
    native = runpy.run_path(str(tmp_path / "main.py"))
    if case == "unbound":
        with pytest.raises(UnboundLocalError):
            native["inspect"](True)
    elif case in {"partial", "deleted"}:
        if case == "partial":
            assert native["inspect"](True, True) == 13
        with pytest.raises(UnboundLocalError):
            native["inspect"](True, False)
    elif case == "global":
        assert native["inspect"](True) == 13
    elif case == "nonliteral":
        value = native["Token"]()
        assert native["inspect"](True, value) is value
    else:
        assert native["inspect"](True, 13) == 13
        assert native["inspect"](False, 13) == 0

    scope = units["main.inspect"]
    symbols, norm, intern = output.sym_index, output.norm, output.intern
    graph = symbols.get_cfg(scope.scope_id)
    header = next(block.block_id for block in graph.blocks if block.is_loop_header)
    capture = next(
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCopyVar) and stmt.may_read_unbound
    )
    block = next(block for block in graph.blocks if capture.stmt_id in block.stmts)
    assert capture.source == "source" and graph.succs(block.block_id, EdgeChannel.EXCEPTION)

    zero = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "0", const_val=0))
    thirteen = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "13", const_val=13))
    entry = _empty()
    env = entry.env_map.put((scope.scope_id, "repeat"), _Val.from_exact_atom(ids.TRUE_ATOM_ID))
    for target in ("first", "second"):
        env = env.put((scope.scope_id, target), _Val.from_exact_atom(zero))
    operand = _Val.from_exact_atom(thirteen)
    if case == "open":
        port = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, StmtId(0)))
        operand = operand.join(_Val.from_open_port(port), norm)
    elif case == "nonliteral":
        atom = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "main.Token"))
        operand = _Val.from_exact_atom(atom)
    if case != "unbound":
        env = env.put((scope.scope_id, "source"), operand)
    entry = replace(entry, env_map=env)
    if case == "partial":
        absent = replace(entry, env_map=env.remove((scope.scope_id, "source")))
        joined = join_local_states(entry, absent, norm)
        assert joined is not None and joined.env_map.get((scope.scope_id, "source")) == operand
        entry = joined
    members = runner._loop_members(graph, header, runner._exception_checked_blocks(scope, graph))
    step = partial(replay_local_stmt, options=AbstractInterpOptions())
    replay = runner._Replay(scope, graph, header, members, symbols, norm, intern, step)
    if case != "local":
        with pytest.raises(runner._CannotReplay, match=f"unproved_local_capture:{capture.stmt_id}"):
            replay.run(entry)
        return

    backedge, _ = replay.run(entry)
    assert backedge.env_map.get((scope.scope_id, "second")) == _Val.from_exact_atom(thirteen)
    widened = join_local_states(entry, backedge, norm)
    assert widened is not None
    check = runner.build_trusted_loop_verify_callback(
        symbols, intern, norm, InductiveProofGate().verify_proposal, step_statement=step
    )
    formula = "TypeSub(first, {builtins.int})"
    passed, post, leaks, feedback = check(
        scope, header, entry, widened, RelInvProposal(formula, formula)
    )
    assert passed and post is not None and not leaks and feedback == "{}"
    value = post.env_map.get((scope.scope_id, "first"))
    assert value is not None and value.is_closed_exact()
    assert set(value.v_exact) == {zero, thirteen}


@pytest.mark.parametrize("outer_handler", (False, True))
def test_native_range_loop_certificate_routes_only_its_proved_stop_handler(
    tmp_path: Path, outer_handler: bool
) -> None:
    code = "for number in range(3):\n    result = number\n"
    if outer_handler:
        code = "try:\n" + indent(code, "    ") + "except ValueError:\n    result = -1\n"
    source = "def _entry():\n" + indent("result = 0\n" + code + "return result\n", "    ")
    path = tmp_path / "fixture.py"
    path.write_text(source + "answer = _entry()\n", encoding="utf-8")
    assert runpy.run_path(str(path))["answer"] == 2

    formula = "TypeSub(result, {builtins.int})"
    response = json.dumps({"header_inv": formula, "post_summary": formula})
    provider = DeterministicMockLLMClient({"for number in range(3)": response})
    cache = SQLiteResponseCache(":memory:")
    try:
        synth = CertSynthAgent(
            provider,
            PriorityTokenBudgetLedger(50_000),
            cache,
            "deterministic-mock",
            max_repairs=0,
        )
        output = DemandDrivenOrchestrator().run_project(
            str(tmp_path),
            loop_summarizer=synth,
            pointer_opts=PointerAnalysisOptions(max_const_quotient_k=64),
            ai_opts=AbstractInterpOptions(max_const_ints=32, range_enum_window=8),
        )
    finally:
        cache.close()
    counts = output.activation_counters
    assert counts.inductive_gate_checked == (0 if outer_handler else 1)
    assert counts.inductive_gate_accepted == (0 if outer_handler else 1)
    if outer_handler:
        symbols = output.sym_index
        scopes = map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        scope = next(unit for unit in scopes if unit.qualname == "fixture._entry")
        graph = symbols.get_cfg(scope.scope_id)
        header = next(block.block_id for block in graph.blocks if block.is_loop_header)
        members = runner._loop_members(
            graph, header, runner._exception_checked_blocks(scope, graph)
        )
        replay = runner._Replay(scope, graph, header, members, symbols, output.norm, output.intern)
        with pytest.raises(runner._CannotReplay, match="unproved_range_exhaustion_exit"):
            replay.run(_empty())


def test_certsynth_preset_widening_delay_and_ondemand_loop_selector_with_replay_fallbacks(
    tmp_path: Path,
) -> None:
    for preset in AblationPreset:
        cfg_p = build_preset_config(preset)
        assert cfg_p.ai.widening_delay == 1

    from pythonstan.tcb_core.local_refine.interproc_loop_bridge import _ProjectLoopSelector
    selector = _ProjectLoopSelector()
    for idx_s in range(30):
        assert selector.allows(ScopeId(100 + idx_s), BlockId(1))
    assert selector.allows(ScopeId(100), BlockId(1))
    assert not selector.allows(ScopeId(999), BlockId(1))

    dead_fns = "\n".join(
        f"def _dead_loop_{i}(xs):\n    acc = []\n    for v in xs:\n        acc.append(v)\n    return acc\n"
        for i in range(42)
    )
    active_src = (
        dead_fns
        + "class Item:\n    def ping(self):\n        return 7\n"
        + "def ingest(seq):\n"
        + "    items = []\n"
        + "    c = 0\n"
        + "    found = False\n"
        + "    stash = {'k': Item()}\n"
        + "    seed = Item()\n"
        + "    for raw in seq:\n"
        + "        empty = raw is None\n"
        + "        if not empty:\n"
        + "            c += raw.delta\n"
        + "            _ = raw.label\n"
        + "            stash.pop('k', None)\n"
        + "            items.append(seed)\n"
        + "            found = True\n"
        + "    return items[0].ping() if found else 0\n"
    )
    mod_path = tmp_path / "open_loop_mod.py"
    mod_path.write_text(active_src, encoding="utf-8")
    ns = runpy.run_path(str(mod_path))
    dummy = type("Raw", (), {"label": "ok", "delta": 2})()
    assert ns["ingest"]([dummy]) == 7

    cfg_2b = build_preset_config(AblationPreset.TARGET_2B_PLUS_CERTSYNTH)
    formula = "TypeSub(found, {builtins.bool})"
    resp = json.dumps({"header_inv": formula, "post_summary": formula})
    provider = DeterministicMockLLMClient({"for raw in seq": resp})
    cache = SQLiteResponseCache(":memory:")
    try:
        synth = CertSynthAgent(
            provider,
            PriorityTokenBudgetLedger(cfg_2b.llm_token_budget),
            cache,
            "deterministic-mock",
            max_repairs=0,
        )
        output = DemandDrivenOrchestrator().run_project(
            str(tmp_path),
            loop_summarizer=synth,
            pointer_opts=cfg_2b.pointer,
            ai_opts=cfg_2b.ai,
            max_refinement_queries=cfg_2b.max_refinement_queries,
        )
    finally:
        cache.close()
    assert output.activation_counters.inductive_gate_checked >= 1
    assert output.activation_counters.inductive_gate_accepted >= 1


def test_cb05_kwargs_items_helper_and_isolated_call_loop_proof(tmp_path):
    (tmp_path / "widget.py").write_text(
        "from ext_lib import esc\n"
        "def clean_attr(k):\n"
        "    k = k.rstrip('_')\n"
        "    if k.startswith('data_'):\n"
        "        k = k.replace('_', '-')\n"
        "    return k\n"
        "def fmt_attrs(**kwargs):\n"
        "    out = []\n"
        "    for k, v in sorted(kwargs.items()):\n"
        "        k = clean_attr(k)\n"
        "        if v is True:\n"
        "            out.append(k)\n"
        "        elif v is False:\n"
        "            pass\n"
        "        else:\n"
        "            out.append(f'{str(k)}=\"{esc(v)}\"')\n"
        "    return ' '.join(out)\n",
        encoding="utf-8",
    )
    from pythonstan.tcb_core.gates.inductive_proof_gate import InductiveProofGate
    from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
    from pythonstan.tcb_core.options import AbstractInterpOptions
    from pythonstan.tcb_core.protocols import GatedLoopSummarizer, RelInvProposal

    class _FixedCert(GatedLoopSummarizer):
        accepted = 0
        def synthesize_verified_loop(self, scope, header_block, snippet, check_fn):
            prop = RelInvProposal('SeqElemSub(out, {"builtins.str"})', 'SeqElemSub(out, {"builtins.str"})')
            ok, _, _ = check_fn(prop)
            if ok:
                self.accepted += 1
                return prop
            return None

    cert = _FixedCert()
    DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=True, loop_summarizer=cert, ai_opts=AbstractInterpOptions(widening_delay=1)
    )
    assert cert.accepted >= 1
