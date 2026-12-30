"""Regression probes for the early transfer-engine gate repairs."""

import ast
import json
import runpy
import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from textwrap import indent
from types import SimpleNamespace
from typing import Literal, cast

import pytest
from tests.unit.local_refine.test_transfer_engine import (
    SID,
    SPAN,
    _edge,
    _empty,
    _query,
    _scope,
    _value,
    _view,
)

from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from pythonstan.frontend.ir_cfg_builder import build_three_channel_cfg
from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import (
    ir_nodes as ir,
    ir_ops as ops,
    orchestrator as m36,
    protocols as contracts,
    telemetry as tm,
)
from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.lattice.intern_table import (
    FALSE_ATOM_ID,
    INT_TOP_ID,
    NONE_ATOM_ID,
    TRUE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    PortId,
    SessionInternTable,
    SlotDescriptor,
    SlotId,
    SlotKind,
    make_anchor_slot_desc,
    make_call_target_slot_desc,
    make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine import (
    interproc_slice_runner as interproc,
    local_state as ls,
    transfer_engine as transfer,
)
from pythonstan.tcb_core.local_refine.backward_slicer import BackwardSlice, MethodSafeBackwardSlicer
from pythonstan.tcb_core.local_refine.domains.tuple_seq_domain import (
    TupleDisjVal,
    TupleExact,
    TupleSummary,
)
from pythonstan.tcb_core.local_refine.fixpoint_narrowing import (
    FixpointResult,
    PartitionedCFGWorklist,
)
from pythonstan.tcb_core.local_refine.transfer_engine import (
    AttributeObservations,
    DictReadArgumentOrigin,
    FrontendModuleSources,
    GuidedAttributeReuse,
    GuidedBranchCheck,
    GuidedBranchReplayUnavailable,
    LocalAbstractInterpreter,
    ObservedHeapRead,
    PartitionReplay,
    PartitionReplayUnavailable,
    SliceRefinementSummary,
    _entry_parameters,
    _Flow,
    _native_entry_frame,
    _Raised,
    _Raises,
    _Transfer,
    replay_local_range_next,
    replay_local_stmt,
    step_generator_protocol,
)
from pythonstan.tcb_core.options import (
    AbstractInterpOptions,
    ContainerDomainLevel,
    ExceptionPrecisionMode,
    InterprocSliceMode,
    PointerAnalysisOptions,
    ScalarDomainLevel,
    TracePartitionMode,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.tcb_core.smt_seal.multi_hop_encoder import (
    DeferredBranchState,
    MultiHopFeasibilityEncoder,
    _TimedPruner,
)
from pythonstan.tcb_core.smt_seal.qf_ufidl_native import NativeQFUFIDLSolver
from pythonstan.tcb_core.telemetry import InMemoryTelemetryRecorder
from pythonstan.untrusted_llm.budget_and_cache import (
    DeterministicMockLLMClient,
    LLMRequest,
    LLMResponse,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)
from pythonstan.untrusted_llm.cert_synth import CertSynthAgent
from pythonstan.untrusted_llm.galois_strat import GaloisStratAgent
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet


class _KeyAdvisor:
    def select_strategy(
        self, telemetry: contracts.SliceTelemetryDTO
    ) -> contracts.PartitionStrategy:
        assert telemetry.hotspot_qualname == "fixture.f"
        return contracts.PartitionStrategy.CONST_KEY


@pytest.fixture
def compiled_unpack(tmp_path: Path) -> tuple[SessionOutput, ir.IRScopeUnit]:
    path = tmp_path / "fixture.py"
    path.write_text(
        """class Row:
    def __init__(self, journal, count):
        self.journal, self.count = journal, count

    def __iter__(self):
        self.journal["step"] = 41
        yield from (13, 17, 19)[:self.count]

def custom(count):
    left, right = 5, 9
    journal = {"step": 0}
    try:
        left, right = Row(journal, count)
    except ValueError:
        return left, right, journal["step"]
    return left, right, journal["step"]

def forms():
    journal = {"step": 0}
    short = (13,)
    [] = ()
    left, right = (13, 17)
    return left, right

def catch_arity():
    left, right = 5, 9
    try:
        left, right = (13,)
    except ValueError:
        return left, right
""",
        encoding="utf-8",
    )
    native = runpy.run_path(str(path))
    assert native["forms"]() == (13, 17)
    assert native["catch_arity"]() == (5, 9)
    assert [native["custom"](count) for count in (2, 1, 3)] == [
        (13, 17, 41),
        (5, 9, 41),
        (5, 9, 41),
    ]
    session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols = session.sym_index
    (scope,) = (
        unit
        for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        if unit.qualname == "fixture.forms"
    )
    return session, scope


def test_typed_unpack_distinguishes_real_empty_wrong_arity_and_custom_protocol(
    compiled_unpack: tuple[SessionOutput, ir.IRScopeUnit],
) -> None:
    session, scope = compiled_unpack
    symbols, intern, norm = session.sym_index, session.intern, session.norm
    empty, pair = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRUnpackSeq))
    graph = symbols.get_cfg(scope.scope_id)
    (block,) = (block for block in graph.blocks if pair.stmt_id in block.stmts)
    assert {edge.channel for edge in graph.succs(block.block_id)} >= {
        cfg.EdgeChannel.NORMAL,
        cfg.EdgeChannel.EXCEPTION,
    }
    state = _empty()
    for stmt in scope.stmts:
        if stmt == pair:
            break
        replayed = replay_local_stmt(state, scope, stmt, symbols, norm)
        assert replayed is not None
        if stmt == empty:
            assert not empty.before_targets and replayed == state
        state = replayed
    exact = replay_local_stmt(state, scope, pair, symbols, norm)
    assert exact is not None
    exact_slots = dict(exact.env_map.items())
    left, right = (exact_slots[scope.scope_id, name] for name in pair.before_targets)
    assert [
        intern.get_atom(AtomId(next(iter(value.v_exact)))).const_val for value in (left, right)
    ] == [
        13,
        17,
    ]
    machine = _Transfer(intern, norm, symbols)
    slots = dict(state.env_map.items())
    source = slots[scope.scope_id, pair.source_var]
    wrong_arity = [
        slots[scope.scope_id, empty.source_var],
        slots[scope.scope_id, "short"],
    ]
    for value in wrong_arity:
        entry = machine.write(state, scope, pair.source_var, value)
        untouched, arity_failure = machine.transfer(entry, scope, pair)
        assert untouched == entry
        assert isinstance(arity_failure, _Raised) and not arity_failure.has_normal
        assert {intern.get_atom(AtomId(atom)).qualname for atom in arity_failure.value.v_exact} == {
            "builtins.ValueError"
        }
        assert replay_local_stmt(entry, scope, pair, symbols, norm) is None
    entry = machine.write(state, scope, pair.source_var, source.join(wrong_arity[1], norm))
    joined, mixed = machine.transfer(entry, scope, pair)
    assert isinstance(mixed, _Raised) and mixed.has_normal
    assert tuple(joined.env_map.get((scope.scope_id, name)) for name in pair.before_targets) == (
        left,
        right,
    )
    assert replay_local_stmt(entry, scope, pair, symbols, norm) is None

    custom = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "fixture.Row"))
    entry = machine.write(state, scope, pair.source_var, ProductLatticeVal.from_exact_atom(custom))
    opened, may_throw = machine.transfer(entry, scope, pair)
    assert may_throw is True and state.dict_map and not opened.dict_map
    assert ls.AllocCount.ONE not in dict(opened.alloc_counts.items()).values()
    open_slots = dict(opened.env_map.items())
    assert all(
        not open_slots[scope.scope_id, name].omega_open.is_empty() for name in pair.before_targets
    )
    assert replay_local_stmt(entry, scope, pair, symbols, norm) is None


def test_typed_unpack_checks_each_receiver_before_merging_support(
    compiled_unpack: tuple[SessionOutput, ir.IRScopeUnit],
) -> None:
    session, scope = compiled_unpack
    symbols, intern, norm = session.sym_index, session.intern, session.norm
    (_, unpack) = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRUnpackSeq))
    pair_atom = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "exact_pair"))
    incomplete_atom = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "incomplete_tuple"))
    pair_value = ProductLatticeVal.from_exact_atom(pair_atom)
    incomplete_value = ProductLatticeVal.from_exact_atom(incomplete_atom)
    first, second = (_value(intern, label) for label in ("first", "second"))
    pair_shape = TupleDisjVal((TupleExact((first, second)),))
    bottom = ProductLatticeVal.bottom()
    malformed = (
        TupleDisjVal(),
        TupleDisjVal((TupleExact((bottom, second)),)),
        TupleDisjVal(summary=TupleSummary((bottom, second), bottom, 0, 0)),
        TupleDisjVal(summary=TupleSummary((first,), bottom, 1, 1)),
    )
    machine = _Transfer(intern, norm, symbols)
    for shape in malformed:
        table = ImmutableMap.empty().put(pair_atom, pair_shape).put(incomplete_atom, shape)
        for receiver in (incomplete_value, incomplete_value.join(pair_value, norm)):
            entry = machine.write(
                replace(_empty(), tuple_map=table), scope, unpack.source_var, receiver
            )
            opened, effect = machine.transfer(entry, scope, unpack)
            assert effect is True and machine.incomplete
            for name in unpack.before_targets:
                value = opened.env_map.get((scope.scope_id, name))
                assert value is not None
                assert value.v_exact.is_empty() and not value.omega_open.is_empty()
            assert replay_local_stmt(entry, scope, unpack, symbols, norm) is None

    # An unused tail needs no value support for the actual fixed prefix.
    fixed = TupleDisjVal(summary=TupleSummary((first, second), bottom, 0, 0))
    table = ImmutableMap.empty().put(incomplete_atom, fixed)
    entry = machine.write(
        replace(_empty(), tuple_map=table), scope, unpack.source_var, incomplete_value
    )
    assert replay_local_stmt(entry, scope, unpack, symbols, norm) is not None


def test_tuple_allocation_keeps_missing_support_open_at_actual_ir(
    compiled_unpack: tuple[SessionOutput, ir.IRScopeUnit],
) -> None:
    session, scope = compiled_unpack
    symbols, intern, norm = session.sym_index, session.intern, session.norm
    (_, unpack) = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRUnpackSeq))
    (allocation,) = (
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRAllocObj) and stmt.target == unpack.source_var
    )
    first, second = allocation.elem_vars
    machine = _Transfer(intern, norm, symbols)
    base = machine.write(_empty(), scope, second, _value(intern, "second"))
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.UNRESOLVED_PARAM, allocation.stmt_id))
    for unsupported in (ProductLatticeVal.bottom(), ProductLatticeVal.from_open_port(port)):
        entry = machine.write(base, scope, first, unsupported)
        opened, effect = machine.transfer(entry, scope, allocation)
        assert effect is True and not opened.tuple_map
        target = opened.env_map.get((scope.scope_id, allocation.target))
        assert target is not None
        assert target.v_exact.is_empty() and not target.omega_open.is_empty()
        assert replay_local_stmt(entry, scope, allocation, symbols, norm) is None


def test_readonly_parameter_can_supply_open_payload_to_builtin_tuple(tmp_path: Path) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        """def payload_read(payload):
    return (payload, 13)[0]

def literal_read(payload):
    return (payload, 13)[1]

def reassigned(payload, replacement):
    payload = replacement
    return (payload, 13)[1]

def deleted(payload):
    del payload
    return (payload, 13)[1]
""",
        encoding="utf-8",
    )
    payload, replacement = object(), object()
    native = runpy.run_path(str(path))
    assert native["payload_read"](payload) is payload
    assert native["literal_read"](payload) == native["reassigned"](payload, replacement) == 13
    with pytest.raises(UnboundLocalError):
        native["deleted"](payload)
    session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, view, intern, norm = session.sym_index, session.pt_solver, session.intern, session.norm
    scopes = {
        scope.qualname: scope
        for scope in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
    }
    for name in ("payload_read", "literal_read", "reassigned", "deleted"):
        scope = scopes[f"fixture.{name}"]
        (ret,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRReturnStmt))
        assert ret.value_var is not None
        slot = intern.intern_slot(make_var_slot_desc(scope.scope_id, ret.value_var))
        cut = MethodSafeBackwardSlicer().extract_slice(
            scope.scope_id, ret.stmt_id, slot, symbols, view, intern, max_stmts=4000
        )
        result = LocalAbstractInterpreter().interpret_slice(cut, slot, symbols, view, intern, norm)
        normal = [branch for branch in result.branch_summaries if branch.return_val is not None]
        if name in {"reassigned", "deleted"}:
            assert normal and all(not branch.out_state.tuple_map for branch in normal)
            assert not result.target_slot_val.omega_open.is_empty()
            continue
        (branch,) = normal
        ((owner, shape),) = branch.out_state.tuple_map.items()
        assert intern.get_atom(owner).class_qualname == "builtins.tuple"
        (row,) = shape.exact_alts
        argument, literal = row.elems
        assert argument.v_exact.is_empty() and not argument.omega_open.is_empty()
        assert {intern.get_port(PortId(port)).kind for port in argument.omega_open} == {
            OpenPortKind.EXT_OPEN_TOP
        }
        assert branch.return_val == (argument if name == "payload_read" else literal)
        assert {intern.get_atom(AtomId(atom)).const_val for atom in literal.v_exact} == {13}

    scope = scopes["fixture.literal_read"]
    literal_stmt, allocation, *_ = scope.stmts
    assert isinstance(allocation, ir.IRAllocObj) and allocation.elem_vars[0] == "payload"
    bound = _entry_parameters(scope)
    assert (scope.scope_id, "payload") in bound
    machine = _Transfer(intern, norm, symbols, entry_parameters=bound)
    entry, effect = machine.transfer(_empty(), scope, literal_stmt)
    assert not effect
    unbound = intern.intern_port(OpenBoundaryPort(OpenPortKind.UNBOUND_LOCAL, allocation.stmt_id))
    entry = machine.write(entry, scope, "payload", ProductLatticeVal.from_open_port(unbound))
    opened, effect = machine.transfer(entry, scope, allocation)
    assert effect is True and not opened.tuple_map


def test_repeated_tuple_concat_preserves_bounded_and_lost_shapes() -> None:
    statements = (
        ir.IRAllocObj(cfg.StmtId(1), SPAN, "left", "tuple", ("first", "second", "third")),
        ir.IRAllocObj(cfg.StmtId(2), SPAN, "right", "tuple", ("fourth",)),
        ops.IRBinOp(cfg.StmtId(3), SPAN, "joined", ops.BinOpKind.ADD, "left", "right"),
    )
    scope = _scope(*statements)
    intern = SessionInternTable()
    machine = _Transfer(
        intern,
        ConstantQuotientNormalizer(intern),
        options=AbstractInterpOptions(max_tuple_len_exact=2),
    )
    state = _empty()
    for name in ("first", "second", "third", "fourth"):
        state = machine.write(state, scope, name, _value(intern, name))
    for statement in statements:
        state, raised = machine.transfer(state, scope, statement)
        assert not raised
    first = machine.read(state, scope, "joined", cfg.StmtId(4))
    assert first.is_closed_exact()
    (joined,) = map(AtomId, first.v_exact)
    shape = state.tuple_map.get(joined)
    assert shape is not None and shape.summary is not None
    assert shape.summary.prefix == (_value(intern, "first"), _value(intern, "second"))
    assert shape.summary.min_tail == shape.summary.max_tail == 2
    assert state.alloc_counts.get(joined) is ls.AllocCount.ONE

    repeated, raised = machine.transfer(state, scope, statements[-1])
    assert not raised and repeated.tuple_map.get(joined) == shape
    assert repeated.alloc_counts.get(joined) is ls.AllocCount.OMEGA
    lost = replace(repeated, tuple_map=repeated.tuple_map.remove(joined))
    advanced, raised = machine.transfer(lost, scope, statements[-1])
    assert not raised and advanced.tuple_map.get(joined) is None
    assert machine.read(advanced, scope, "joined", cfg.StmtId(4)) == first


def test_slice_entry_keeps_stable_atoms_single_without_promoting_external_instances() -> None:
    returned = ir.IRReturnStmt(cfg.StmtId(1), SPAN, "input")
    descriptors = {
        "input": AtomDescriptor(AtomKind.MODULE, "fixture"),
        "literal": AtomDescriptor(AtomKind.CONST_INT, "17", const_val=17),
        "instance": AtomDescriptor(AtomKind.INSTANCE, "shared", cfg.StmtId(8)),
        "class": AtomDescriptor(AtomKind.CLASS, "fixture.Reentered", cfg.StmtId(9)),
    }
    scope = replace(_scope(returned), local_vars=frozenset(descriptors))
    view = replace(_view(scope, ()), cfg=build_three_channel_cfg(scope, {}))
    intern = SessionInternTable()
    atoms = {name: intern.intern_atom(descriptor) for name, descriptor in descriptors.items()}
    for name, atom in atoms.items():
        view.values[intern.intern_slot(make_var_slot_desc(SID, name))] = (
            ProductLatticeVal.from_exact_atom(atom)
        )
    slot = intern.intern_slot(make_var_slot_desc(SID, "input"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(1, 1), slot, view, view, intern, ConstantQuotientNormalizer(intern)
    )
    (branch,) = result.branch_summaries
    assert branch.return_val == view.values[slot]
    counts = branch.out_state.alloc_counts
    assert counts.get(atoms["input"]) is ls.AllocCount.ONE
    assert counts.get(atoms["literal"]) is ls.AllocCount.ONE
    assert counts.get(atoms["instance"]) is ls.AllocCount.OMEGA
    assert counts.get(atoms["class"]) is ls.AllocCount.OMEGA


def _interpret_authored_dict_read(
    project: Path,
    query_line: str,
    *,
    max_states: int = 256,
    max_stmts: int = 4000,
) -> tuple[SessionOutput, ir.IRScopeUnit, ir.IRLoadSubscr, SliceRefinementSummary]:
    source = (project / "fixture.py").read_text(encoding="utf-8")
    session = DemandDrivenOrchestrator().run_project(str(project), enable_local_refine=False)
    symbols, solver, intern = session.sym_index, session.pt_solver, session.intern
    (scope,) = (
        unit
        for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        if unit.qualname == "fixture._entry"
    )
    lines = source.splitlines()
    (load,) = (
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRLoadSubscr) and query_line in lines[stmt.span.start_line - 1]
    )
    slot = intern.intern_slot(make_anchor_slot_desc(load.stmt_id))
    cut = MethodSafeBackwardSlicer().extract_slice(
        scope.scope_id, load.stmt_id, slot, symbols, solver, intern, max_stmts=max_stmts
    )
    assert cut.is_truncated is (max_stmts == 0) and scope.parent_scope_id is not None
    options = AbstractInterpOptions(
        interprocedural_slice_mode=InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES,
        max_inline_depth=2,
    )
    summary = LocalAbstractInterpreter().interpret_slice(
        cut,
        slot,
        symbols,
        solver,
        intern,
        session.norm,
        options=options,
        max_states=max_states,
        module_trees={scope.parent_scope_id: ast.parse(source)},
    )
    return session, scope, load, summary


@pytest.mark.parametrize(
    ("case", "writes", "key"),
    [
        ("linear", "registry['key'] = 11\n    registry['key'] = 29", "'key'"),
        ("repeated", "registry['key'] = 11\n    registry['key'] = 29", "'key'"),
        ("budget", "registry['key'] = 11\n    registry['key'] = 29", "'key'"),
        ("cutoff", "registry['key'] = 11\n    registry['key'] = 29", "'key'"),
        ("numeric_alias", "registry[1] = 11\n    registry[True] = 29", "1"),
        (
            "weak_alias",
            "registry['key'] = 11\n    other = {}\n    [registry, other][0]['key'] = 29",
            "'key'",
        ),
        ("branch", "registry['key'] = 11\n    if flag:\n        registry['key'] = 29", "'key'"),
        ("loop", "for _ in (1, 2):\n        registry['key'] = 29", "'key'"),
        (
            "exception",
            "try:\n        registry['missing']\n    except KeyError:\n        registry['key'] = 29",
            "'key'",
        ),
    ],
)
def test_settled_dictionary_store_observations_are_bound_to_one_normal_activation(
    tmp_path: Path, case: str, writes: str, key: str
) -> None:
    preceding = "previous = _entry()\n" if case == "repeated" else ""
    param, arg = ("flag", "True") if case == "branch" else ("", "")
    source = (
        "def leaf(value, /):\n    return value\n"
        f"def _entry({param}):\n    registry = {{}}\n"
        f"    {writes}\n"
        f"    return leaf(registry[{key}])\n"
        f"{preceding}observed = _entry({arg})\n"
    )
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    native = runpy.run_path(str(path))
    assert native["observed"] == 29
    if case == "branch":
        assert native["_entry"](False) == 11
    session, scope, load, summary = _interpret_authored_dict_read(
        tmp_path,
        "return leaf",
        max_states=2 if case == "budget" else 256,
        max_stmts=0 if case == "cutoff" else 4000,
    )
    if case != "linear":
        assert summary.dict_store_commits == ()
        assert summary.dict_read_argument is None
        return

    solver, intern = session.pt_solver, session.intern
    assert summary.target_slot_val.is_closed_exact() and not summary.hit_state_watchdog
    assert {
        intern.get_atom(AtomId(atom)).const_val for atom in summary.target_slot_val.v_exact
    } == {29}
    stores = tuple(stmt.stmt_id for stmt in scope.stmts if isinstance(stmt, ir.IRStoreSubscr))
    first, second = sorted(summary.dict_store_commits, key=lambda row: row.write_event)
    assert (int(first.write_event), int(second.write_event)) == tuple(map(int, stores))
    assert first.field == second.field
    assert (first.field.key_kind, first.field.key_name) == ("const_key", "'key'")
    ((_, activation),) = solver.callers_of_scope(scope.scope_id)
    for commit, value in ((first, 11), (second, 29)):
        assert (commit.scope_id, commit.activation_site, commit.read_site) == (
            scope.scope_id,
            activation,
            load.stmt_id,
        )
        assert commit.write_event in summary.visible_write_events and commit.value.is_closed_exact()
        assert {intern.get_atom(AtomId(atom)).const_val for atom in commit.value.v_exact} == {value}


@pytest.mark.parametrize(
    ("writes", "value", "origin_index"),
    [
        (("registry['key'] = 11", "registry['key'] = 29", "payload = registry['key']"), 29, 1),
        (("registry['key'] = 11", "payload = registry['key']", "registry['key'] = 29"), 11, 0),
        (
            (
                "registry['key'] = 11",
                "registry['key'] = 29",
                "payload = registry['key']",
                "payload = 29",
            ),
            29,
            None,
        ),
    ],
    ids=["direct-read", "captured-before-overwrite", "same-value-rebind"],
)
def test_dict_read_origin_reaches_the_observed_positional_binding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    writes: tuple[str, ...],
    value: int,
    origin_index: int | None,
) -> None:
    source = (
        "def leaf(item, /):\n    return item\n"
        "def _relay(item, /):\n    return leaf(item)\n"
        "def _entry():\n    registry = {}\n    "
        + "\n    ".join(writes)
        + "\n    return _relay(payload)\nobserved = _entry()\n"
    )
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    assert runpy.run_path(str(path))["observed"] == value
    before_resolve = _watch_dict_origin_at_resolver(monkeypatch)
    session, scope, load, summary = _interpret_authored_dict_read(tmp_path, "payload = registry")
    intern = session.intern
    assert summary.target_slot_val.is_closed_exact()
    assert {
        intern.get_atom(AtomId(atom)).const_val for atom in summary.target_slot_val.v_exact
    } == {value}
    evidence = summary.dict_read_argument
    if origin_index is None:
        assert evidence is None and len(summary.dict_store_commits) == 2 and not before_resolve
        return

    assert evidence is not None and evidence.source in summary.dict_store_commits
    (seen,) = before_resolve
    assert seen.origin is evidence
    assert evidence.source.read_site == load.stmt_id
    assert evidence.source.value == summary.target_slot_val
    writes_in_scope = [stmt.stmt_id for stmt in scope.stmts if isinstance(stmt, ir.IRStoreSubscr)]
    assert evidence.source.write_event == ls.WriteEventId(writes_in_scope[origin_index])
    assert seen.committed_writes == tuple(map(ls.WriteEventId, writes_in_scope[:origin_index + 1]))
    (call,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    assert evidence.call_site == call.stmt_id and evidence.operand_position == 0
    assert (evidence.operand_var, evidence.parameter) == ("payload", "item")
    assert session.sym_index.get_scope_unit(evidence.callee_scope).qualname == "fixture._relay"


def _watch_dict_origin_at_resolver(monkeypatch: pytest.MonkeyPatch) -> list[ObservedHeapRead]:
    construct = _Flow._dict_argument_origin
    dispatch = interproc._SliceRun.resolve_call
    formed: list[DictReadArgumentOrigin] = []
    seen: list[ObservedHeapRead] = []

    def observe(flow, trace, binding):
        result = construct(flow, trace, binding)
        if result is not None:
            formed.append(result)
        return result

    def resolve(run, hop, entry, active, path):
        if formed and (hop.call_stmt.stmt_id, hop.callee_scope.scope_id) == (
            formed[-1].call_site,
            formed[-1].callee_scope,
        ):
            witness = hop.heap_read
            assert witness is not None and witness.origin is formed[-1]
            assert witness.matches_binding(hop, entry)
            seen.append(witness)
        return dispatch(run, hop, entry, active, path)

    monkeypatch.setattr(_Flow, "_dict_argument_origin", observe)
    monkeypatch.setattr(interproc._SliceRun, "resolve_call", resolve)
    return seen


def test_origin_available_at_resolver_is_discarded_for_an_exceptional_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = """\
def leaf(item, /):
    return {}['missing']
def _relay(item, /):
    return leaf(item)
def _entry():
    registry = {}
    registry['key'] = 11
    registry['key'] = 29
    payload = registry['key']
    try:
        return _relay(payload)
    except KeyError:
        return 53
observed = _entry()
"""
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    assert runpy.run_path(str(path))["observed"] == 53
    before_resolve = _watch_dict_origin_at_resolver(monkeypatch)
    session, _, _, summary = _interpret_authored_dict_read(tmp_path, "payload = registry")
    (tentative,) = before_resolve
    assert tentative.origin.source in summary.dict_store_commits
    assert {
        session.intern.get_atom(AtomId(atom)).const_val
        for atom in tentative.origin.source.value.v_exact
    } == {29}
    assert summary.dict_read_argument is None


def test_advised_key_partitions_keep_both_correlated_writes_closed() -> None:
    allocation = ir.IRAllocObj(cfg.StmtId(1), SPAN, "obj", "dict")
    branch = ir.IRJumpCond(cfg.StmtId(2), SPAN, "cond", "truth", (), cfg.BlockId(3), cfg.BlockId(5))
    choices = (
        ir.IRAssignConst(cfg.StmtId(3), SPAN, "key", ir.LiteralKind.STR, "a"),
        ir.IRAssignConst(cfg.StmtId(4), SPAN, "item", ir.LiteralKind.STR, "first"),
        ir.IRAssignConst(cfg.StmtId(5), SPAN, "key", ir.LiteralKind.STR, "b"),
        ir.IRAssignConst(cfg.StmtId(6), SPAN, "item", ir.LiteralKind.STR, "second"),
    )
    write = ir.IRStoreSubscr(cfg.StmtId(7), SPAN, "obj", "key", "item")
    scope = _scope(allocation, branch, *choices, write)
    view = _view(
        scope,
        tuple(
            _edge(start, end)
            for start, end in (
                (0, 1),
                (1, 2),
                (2, 3),
                (2, 5),
                (3, 4),
                (4, 7),
                (5, 6),
                (6, 7),
                (7, 99),
            )
        ),
    )
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    slot = intern.intern_slot(make_var_slot_desc(SID, "item"))
    interpreter = LocalAbstractInterpreter()
    args = _query(7, 7), slot, view, view, intern, norm
    plain = interpreter.interpret_slice(*args)
    recorder = InMemoryTelemetryRecorder()
    partitioned = interpreter.interpret_slice(
        *args, partition_advisor=_KeyAdvisor(), telemetry=recorder
    )
    expected = ProductLatticeVal.bottom()
    for literal in ("first", "second"):
        atom = intern.intern_atom(
            AtomDescriptor(AtomKind.CONST_STR, repr(literal), const_val=literal)
        )
        expected = expected.join(ProductLatticeVal.from_exact_atom(atom), norm)
    assert partitioned.target_slot_val == expected
    assert not plain.target_slot_val.is_closed_exact()
    assert partitioned.visible_write_events == plain.visible_write_events == {write.stmt_id}
    assert partitioned.write_event_sources.items()[0][1] == expected
    (event,) = recorder.events()
    assert (event.stage, event.event_name, event.duration_ms) == (
        "Stage2_Local",
        "root_fixpoint",
        0.0,
    )
    counters = dict(event.counters)
    assert counters["widening_steps"] == counters["narrowing_passes_run"] == 0
    partitions = counters["galois_partitions_applied"]
    assert partitions > 0
    assert recorder.build_activation_counters().galois_partitions_applied == partitions
    assert recorder.build_activation_counters().sound_gate_merges == 0

    decision = partitioned.applied_partition
    assert decision is not None and plain.applied_partition is None
    with pytest.raises(PartitionReplayUnavailable, match="input has changed"):
        interpreter.interpret_slice(
            *args, partition_replay=PartitionReplay(decision, lambda: False)
        )
    replay = PartitionReplay(decision, lambda: True)
    result = interpreter.interpret_slice(*args, partition_replay=replay)
    assert result.target_slot_val == expected and result.applied_partition is None
    assert result.write_event_sources == partitioned.write_event_sources
    with pytest.raises(PartitionReplayUnavailable, match="input has changed"):
        interpreter.interpret_slice(*args, partition_replay=replay)

    merged_recorder = InMemoryTelemetryRecorder()
    merged = interpreter.interpret_slice(
        *args,
        partition_advisor=_KeyAdvisor(),
        telemetry=merged_recorder,
        options=AbstractInterpOptions(max_partitions_per_block=1),
    )
    assert expected.v_exact.issubset(merged.target_slot_val.all_known_atoms())
    assert merged.applied_partition is None
    fixpoint_event, merge_event = merged_recorder.events()
    assert dict(fixpoint_event.counters)["galois_partitions_applied"] == 0
    assert merge_event.event_name == "partition_merges"
    merges = dict(merge_event.counters)["sound_gate_merges"]
    assert merges > 0
    assert merged_recorder.build_activation_counters().sound_gate_merges == merges


def test_replay_accepts_a_local_binding_and_rejects_open_or_terminal_steps() -> None:
    copy = ir.IRCopyVar(cfg.StmtId(1), SPAN, "new", "old")
    scope = _scope(copy)
    view = _view(scope, ())
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    state = _empty()
    assert replay_local_stmt(state, scope, copy, view, norm) is None
    state = _Transfer(intern, norm).write(state, scope, "old", _value(intern, "initial"))
    result = replay_local_stmt(state, scope, copy, view, norm)
    assert result is not None and result.env_map.get((SID, "new")) == state.env_map.get(
        (SID, "old")
    )
    terminal = ir.IRReturnStmt(cfg.StmtId(2), SPAN, "new")
    assert replay_local_stmt(result, scope, terminal, view, norm) is None


def test_missing_lexical_augmentation_capture_raises_without_binding_a_target() -> None:
    copy = ir.IRCopyVar(cfg.StmtId(1), SPAN, "captured", "old", may_read_unbound=True)
    scope = replace(_scope(copy), local_vars=frozenset({"old", "captured"}))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    strict = _Transfer(intern, norm, strict_frame=True)
    state = strict.fresh_frame(_empty(), scope, cfg.StmtId(9))
    normal, effect = strict.transfer(state, scope, copy)
    assert normal == state and isinstance(effect, _Raised) and not effect.has_normal
    assert {intern.get_atom(AtomId(atom)).class_qualname for atom in effect.value.v_exact} == {
        "builtins.UnboundLocalError"
    }

    known = _value(intern, "value")
    bound = strict.write(state, scope, "old", known)
    normal, effect = strict.transfer(bound, scope, copy)
    assert effect is False
    assert normal.env_map.get((scope.scope_id, "captured")) == known

    missing = state.env_map.get((scope.scope_id, "old"))
    assert missing is not None
    uncertain_binding = strict.write(state, scope, "old", missing.join(known, norm))
    normal, effect = strict.transfer(uncertain_binding, scope, copy)
    assert isinstance(effect, _Raised) and effect.has_normal
    assert normal.env_map.get((scope.scope_id, "captured")) == known

    uncertain = replace(strict, strict_frame=False)
    normal, effect = uncertain.transfer(_empty(), scope, copy)
    assert isinstance(effect, _Raised) and effect.has_normal and effect.committed is None
    assert normal.env_map.get((scope.scope_id, "captured")) is not None


def test_checked_exit_does_not_replace_widened_loop_header() -> None:
    header = cfg.BlockId(1)
    scope = _scope(
        ir.IRAssignConst(cfg.StmtId(1), SPAN, "x", ir.LiteralKind.STR, "back"),
        ir.IRGoto(cfg.StmtId(2), SPAN, header),
    )
    view = _view(scope, (_edge(0, 1), _edge(1, 2), _edge(2, 1)), heads=(1,))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    opts = AbstractInterpOptions(widening_delay=1, enable_narrowing=False)
    machine = _Transfer(intern, norm, options=opts)
    flow = _Flow(
        machine, scope, view.cfg, _query(1, 2), SlotDescriptor(SlotKind.VAR, 1, "x"), None, 8
    )
    proposal = contracts.RelInvProposal("head", "exit")

    class _Summarizer:
        def synthesize_verified_loop(self, scope, header_block, snippet, check_fn):
            assert header_block == header
            assert check_fn(proposal)[0]
            return proposal

    state = machine.write(_empty(), scope, "x", _value(intern, "head"))
    exit_state = replace(state, env_map=state.env_map.remove((SID, "x")))
    flow.proof = _Summarizer(), lambda *args: (True, exit_state, (), "accepted")
    fixed = flow.solve(state, None)
    assert fixed.post_fixpoint and fixed.widening_steps > 0
    assert flow.verified_loops == 1
    entry = fixed.states.get((header, ""))
    assert entry is not None
    assert entry.env_map.get((SID, "x")) == _value(intern, "head").join(
        _value(intern, "back"), norm
    )


@pytest.mark.parametrize("kind", ["list", "tuple", "set", "slice"])
def test_invalid_builtin_write_does_not_mutate_its_exception_state(
    kind: Literal["list", "tuple", "set", "slice"],
) -> None:
    scope = _scope(
        ir.IRAllocObj(cfg.StmtId(1), SPAN, "previous", "dict"),
        ir.IRAssignConst(cfg.StmtId(2), SPAN, "key", ir.LiteralKind.INT, 0),
        ir.IRAssignConst(cfg.StmtId(3), SPAN, "item", ir.LiteralKind.STR, "committed"),
        ir.IRStoreSubscr(cfg.StmtId(4), SPAN, "previous", "key", "item"),
        ir.IRAllocObj(cfg.StmtId(5), SPAN, "object", kind),
        ir.IRStoreSubscr(cfg.StmtId(6), SPAN, "object", "key", "item"),
        ir.IRReturnStmt(cfg.StmtId(7), SPAN, "item"),
    )
    edges = tuple(_edge(i, i + 1) for i in range(7))
    view = _view(scope, (*edges, _edge(7, 99), _edge(6, 100, cfg.EdgeChannel.EXCEPTION)))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    target = intern.intern_slot(make_var_slot_desc(SID, "item"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(6, 7), target, view, view, intern, norm, partition_advisor=_KeyAdvisor()
    )
    assert result.visible_write_events == {ls.WriteEventId(cfg.StmtId(4))}
    assert len(result.branch_summaries) == 1
    branch = result.branch_summaries[0]
    assert branch.exit_channel == "Exc"
    ((slot, (value, events)),) = branch.out_state.heap_ver_map.items()
    assert slot.key_kind == "const_key" and slot.key_name == "0"
    assert value == _value(intern, "committed")
    assert events.to_tuple() == (ls.WriteEventId(cfg.StmtId(4)),)


def test_effectful_call_preserves_possible_normal_store_into_initially_empty_list() -> None:
    scope = _scope(
        ir.IRAllocObj(cfg.StmtId(1), SPAN, "object", "list"),
        ir.IRAssignConst(cfg.StmtId(2), SPAN, "index", ir.LiteralKind.INT, 0),
        ir.IRAssignConst(cfg.StmtId(3), SPAN, "item", ir.LiteralKind.STR, "written"),
        ir.IRCallStmt(cfg.StmtId(4), SPAN, None, "fill_externally", (("object", False),), ()),
        ir.IRStoreSubscr(cfg.StmtId(5), SPAN, "object", "index", "item"),
    )
    edges = tuple(_edge(i, i + 1) for i in range(5))
    view = _view(scope, (*edges, _edge(5, 99), _edge(5, 100, cfg.EdgeChannel.EXCEPTION)))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    target = intern.intern_slot(make_var_slot_desc(SID, "item"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(5, 5), target, view, view, intern, norm
    )
    assert result.visible_write_events == {ls.WriteEventId(cfg.StmtId(5))}
    assert {branch.exit_channel for branch in result.branch_summaries} == {"Exc", "Norm"}
    assert not result.target_slot_val.is_closed_exact()


def test_generator_stops_before_yield_after_guaranteed_subscript_failure() -> None:
    scope = _scope(
        ir.IRAllocObj(cfg.StmtId(1), SPAN, "object", "tuple"),
        ir.IRAssignConst(cfg.StmtId(2), SPAN, "index", ir.LiteralKind.INT, 0),
        ir.IRAssignConst(cfg.StmtId(3), SPAN, "item", ir.LiteralKind.STR, "unreachable"),
        ir.IRStoreSubscr(cfg.StmtId(4), SPAN, "object", "index", "item"),
        ir.IRYieldStmt(cfg.StmtId(5), SPAN, None, "item"),
    )
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    generator = intern.intern_atom(AtomDescriptor(AtomKind.GENERATOR, "fixture.f"))
    value, exits = step_generator_protocol(generator, "enter_or_next", _empty(), scope, norm)
    assert value.v_exact.is_empty() and not value.omega_open.is_empty()
    assert exits.exception is not None
    assert exits.normal is None and exits.suspended_yield is None
    assert not exits.exception.heap_ver_map.items()


@pytest.mark.parametrize(
    ("instruction", "expected"),
    (
        (ops.IRBinOp(cfg.StmtId(3), SPAN, "answer", ops.BinOpKind.ADD, "left", "right"), 15),
        (ops.IRAugAssign(cfg.StmtId(3), SPAN, "answer", ops.BinOpKind.MUL, "left", "right"), 36),
        (ops.IRUnaryOp(cfg.StmtId(3), SPAN, "answer", ops.UnaryOpKind.USUB, "left"), -12),
        (ops.IRUnaryOp(cfg.StmtId(3), SPAN, "answer", ops.UnaryOpKind.TRUTH, "left"), True),
    ),
)
def test_expanded_scalar_ir_runs_through_the_public_slice(
    instruction: ir.IRStmt, expected: int | bool
) -> None:
    scope = _scope(
        ir.IRAssignConst(cfg.StmtId(1), SPAN, "left", ir.LiteralKind.INT, 12),
        ir.IRAssignConst(cfg.StmtId(2), SPAN, "right", ir.LiteralKind.INT, 3),
        instruction,
    )
    view = replace(_view(scope, ()), cfg=build_three_channel_cfg(scope, {}))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    slot = intern.intern_slot(make_var_slot_desc(SID, "answer"))
    interpreter = LocalAbstractInterpreter()
    result = interpreter.interpret_slice(_query(3, 3), slot, view, view, intern, norm)
    value = result.target_slot_val
    assert value.is_closed_exact() and len(value.v_exact) == 1
    exact = intern.get_atom(AtomId(next(iter(value.v_exact)))).const_val
    assert exact == expected and type(exact) is type(expected)
    assert {branch.exit_channel for branch in result.branch_summaries} == {"Norm"}
    if isinstance(instruction, ops.IRBinOp):
        coarse = interpreter.interpret_slice(
            _query(3, 3),
            slot,
            view,
            view,
            intern,
            norm,
            options=AbstractInterpOptions(scalar_domain_level=ScalarDomainLevel.ATOMS_ONLY),
        )
        assert coarse.target_slot_val == ProductLatticeVal.from_exact_atom(INT_TOP_ID)


@pytest.mark.parametrize("denominators", [(0,), (0, 3)])
def test_arithmetic_error_keeps_the_preinstruction_binding(denominators: tuple[int, ...]) -> None:
    divide = ops.IRBinOp(cfg.StmtId(3), SPAN, "answer", ops.BinOpKind.FLOORDIV, "left", "input")
    scope = _scope(
        ir.IRAssignConst(cfg.StmtId(1), SPAN, "answer", ir.LiteralKind.INT, 99),
        ir.IRAssignConst(cfg.StmtId(2), SPAN, "left", ir.LiteralKind.INT, 12),
        divide,
        ir.IRReturnStmt(cfg.StmtId(4), SPAN, "answer"),
        ir.IRCatchExc(cfg.StmtId(5), SPAN, "error", ()),
        ir.IRReturnStmt(cfg.StmtId(6), SPAN, "error"),
    )
    graph = build_three_channel_cfg(scope, {divide.stmt_id: ((cfg.BlockId(5), ()),)})
    view = replace(_view(scope, ()), cfg=graph)
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    machine = _Transfer(intern, norm)
    input_slot = intern.intern_slot(make_var_slot_desc(SID, "input"))
    incoming = ProductLatticeVal.bottom()
    for item in denominators:
        incoming = incoming.join(machine._literal(item), norm)
    view.values[input_slot] = incoming
    slot = intern.intern_slot(make_var_slot_desc(SID, "answer"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(3, 6), slot, view, view, intern, norm
    )
    handlers = [
        branch for branch in result.branch_summaries if branch.out_state.env_map.get((SID, "error"))
    ]
    assert len(handlers) == 1
    handler = handlers[0]
    assert handler.out_state.env_map.get((SID, "answer")) == machine._literal(99)
    assert handler.return_val.is_closed_exact()
    assert {
        intern.get_atom(AtomId(atom)).class_qualname for atom in handler.return_val.v_exact
    } == {"builtins.ZeroDivisionError"}
    if 3 in denominators:
        assert result.target_slot_val == machine._literal(4)
        assert len(result.branch_summaries) == 2
    else:
        assert len(result.branch_summaries) == 1


def test_float_type_and_unbounded_decimal_label_do_not_crash() -> None:
    huge = 1 << 15000
    multiply = ops.IRBinOp(cfg.StmtId(2), SPAN, "answer", ops.BinOpKind.MUL, "large", "large")
    scope = _scope(
        ir.IRAssignConst(cfg.StmtId(1), SPAN, "large", ir.LiteralKind.INT, huge), multiply
    )
    view = replace(_view(scope, ()), cfg=build_three_channel_cfg(scope, {}))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    slot = intern.intern_slot(make_var_slot_desc(SID, "answer"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(2, 2), slot, view, view, intern, norm
    )
    assert result.target_slot_val.is_closed_exact()
    assert {intern.get_atom(AtomId(atom)).const_val for atom in result.target_slot_val.v_exact} == {
        huge * huge
    }
    floating = _Transfer(intern, norm)._literal(1.5)
    assert floating.is_closed_exact() and len(floating.v_exact) == 1
    assert intern.get_atom(AtomId(next(iter(floating.v_exact)))).kind is AtomKind.FLOAT_TOP


def test_closed_none_truth_uses_the_builtin_singleton_protocol() -> None:
    op = ops.IRUnaryOp(cfg.StmtId(2), SPAN, "answer", ops.UnaryOpKind.NOT, "value")
    scope = _scope(ir.IRAssignConst(cfg.StmtId(1), SPAN, "value", ir.LiteralKind.NONE, None), op)
    view = replace(_view(scope, ()), cfg=build_three_channel_cfg(scope, {}))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    slot = intern.intern_slot(make_var_slot_desc(SID, "answer"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(2, 2), slot, view, view, intern, norm
    )
    assert result.target_slot_val == _Transfer(intern, norm)._literal(True)


def test_generator_keeps_both_scalar_exception_and_suspension() -> None:
    scope = _scope(
        ir.IRAssignConst(cfg.StmtId(1), SPAN, "left", ir.LiteralKind.INT, 12),
        ops.IRBinOp(cfg.StmtId(2), SPAN, "answer", ops.BinOpKind.FLOORDIV, "left", "input"),
        ir.IRYieldStmt(cfg.StmtId(3), SPAN, None, "answer"),
    )
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    generator = intern.intern_atom(AtomDescriptor(AtomKind.GENERATOR, "fixture.f"))
    machine = _Transfer(intern, norm)
    incoming = machine._literal(0).join(machine._literal(3), norm)
    state = machine.write(ls.record_allocation(_empty(), generator), scope, "input", incoming)
    value, channels = step_generator_protocol(generator, "enter_or_next", state, scope, norm)
    assert channels.normal is None
    assert channels.exception is not None and channels.suspended_yield is not None
    assert channels.exception.env_map.get((SID, "answer")) is None
    assert channels.suspended_yield.env_map.get((SID, "answer")) == machine._literal(4)
    assert value.is_closed_exact()
    atoms = [intern.get_atom(AtomId(a)) for a in value.v_exact]
    assert {atom.const_val for atom in atoms} == {4, None}
    assert {atom.class_qualname for atom in atoms} == {"builtins.ZeroDivisionError", None}


def test_fixpoint_replay_leaves_write_evidence_to_the_final_projection() -> None:
    create = ir.IRAllocObj(cfg.StmtId(1), SPAN, "obj", "dict")
    write = ir.IRStoreSubscr(cfg.StmtId(2), SPAN, "obj", "key", "new")
    scope = _scope(create, write)
    view = replace(_view(scope, ()), cfg=build_three_channel_cfg(scope, {}))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    machine = _Transfer(intern, norm)
    flow = _Flow(machine, scope, view.cfg, _query(2, 2), make_var_slot_desc(SID, "new"), None, 8)
    initial = machine.write(_empty(), scope, "key", _value(intern, "k"))
    initial = machine.write(initial, scope, "new", _value(intern, "committed"))
    placed, _ = machine.transfer(initial, scope, create)
    statements = {stmt.stmt_id: stmt for stmt in scope.stmts}
    successors = flow.step(statements, cfg.BlockId(2), placed)
    assert len(successors) == 1 and machine.writes == {} and not flow.exits
    assert flow.target == ProductLatticeVal.bottom()
    fixed = flow.solve(initial, None)
    assert fixed.post_fixpoint
    event = ls.WriteEventId(write.stmt_id)
    assert machine.writes == {event: _value(intern, "committed")}
    assert flow.target == _value(intern, "committed")


@pytest.mark.parametrize("provide_telemetry", [False, True])
def test_fixpoint_telemetry_uses_measured_ratios_and_reuses_identical_guard_checks(
    provide_telemetry: bool,
) -> None:
    branch = ir.IRJumpCond(cfg.StmtId(1), SPAN, "flag", "truth", (), cfg.BlockId(2), cfg.BlockId(3))
    call = ir.IRCallStmt(cfg.StmtId(2), SPAN, None, "fn", (("key", False),), ())
    scope = _scope(branch, call, ir.IRReturnStmt(cfg.StmtId(3), SPAN, "key"))
    edges = (
        _edge(0, 1),
        cfg.CFGEdge(cfg.BlockId(1), cfg.BlockId(2), cfg.EdgeChannel.NORMAL, "flag", True),
        cfg.CFGEdge(cfg.BlockId(1), cfg.BlockId(3), cfg.EdgeChannel.NORMAL, "flag", False),
        _edge(2, 3),
    )
    view = _view(scope, edges)
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    machine = _Transfer(intern, norm)
    checks: list[bool] = []
    features: list[contracts.SliceTelemetryDTO] = []

    def prune(_jump: ir.IRJumpCond, side: bool, _state: ls.LocalExecState) -> bool:
        checks.append(side)
        return side

    class _Advisor:
        def select_strategy(
            self, telemetry: contracts.SliceTelemetryDTO
        ) -> contracts.PartitionStrategy:
            features.append(telemetry)
            return contracts.PartitionStrategy.ZERO_INSENSITIVE

    flow = _Flow(machine, scope, view.cfg, _query(3, 3), make_var_slot_desc(SID, "key"), prune, 8)
    initial = machine.write(_empty(), scope, "key", _value(intern, "literal"))
    supplied = (
        contracts.SliceTelemetryDTO("fixture.f", "external slice", 3, 0.75, 0.5, 1, 8)
        if provide_telemetry
        else None
    )
    assert flow.solve(initial, _Advisor(), supplied).post_fixpoint
    assert sorted(checks) == [False, True]
    (measured,) = features
    if supplied is None:
        assert measured.const_str_arg_ratio == 1.0 and measured.attr_dict_op_ratio == 0.0
        assert (
            measured.max_candidate_width == 1
            and "1 conditional branch" in measured.signature_snippet
        )
    else:
        assert measured is supplied


def test_pruning_cache_checks_whole_state_on_environment_hash_collision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "pythonstan.tcb_core.local_refine.transfer_engine.hash", lambda _: 0, raising=False
    )
    branch = ir.IRJumpCond(cfg.StmtId(1), SPAN, "flag", "truth", (), cfg.BlockId(2), cfg.BlockId(3))
    scope = _scope(branch)
    intern = SessionInternTable()
    machine = _Transfer(intern, ConstantQuotientNormalizer(intern))
    checks: list[ls.LocalExecState] = []

    def prune(_jump: ir.IRJumpCond, _side: bool, state: ls.LocalExecState) -> bool:
        checks.append(state)
        return bool(state.path_guards or len(state.heap_ver_map))

    flow = _Flow(
        machine,
        scope,
        _view(scope, ()).cfg,
        _query(1, 1),
        make_var_slot_desc(SID, "flag"),
        prune,
        8,
    )
    first = machine.write(_empty(), scope, "flag", _value(intern, "first"))
    other_env = machine.write(first, scope, "flag", _value(intern, "other"))
    other_path = replace(first, path_guards=(cfg.StmtId(2),))
    heap_key = ls.FieldSlotKey(TRUE_ATOM_ID, "attr", "field")
    provenance = ImmutableSet.singleton(ls.WriteEventId(cfg.StmtId(3)))
    other_heap = replace(
        first, heap_ver_map=first.heap_ver_map.put(heap_key, (_value(intern, "field"), provenance))
    )

    assert not flow._prune(branch, True, first)
    assert not flow._prune(branch, True, other_env)
    assert flow._prune(branch, True, other_path)
    assert flow._prune(branch, True, other_heap)
    assert not flow._prune(branch, True, replace(first))
    assert flow._prune(branch, True, replace(other_path))
    assert not flow._prune(branch, False, first)
    assert checks == [first, other_env, other_path, other_heap, first]


@pytest.mark.parametrize("native_map", [True, False])
def test_branch_reuses_only_native_environment_fingerprint_within_dispatch(
    monkeypatch: pytest.MonkeyPatch, native_map: bool
) -> None:
    class _InjectedMap(ImmutableMap[tuple[cfg.ScopeId, str], ProductLatticeVal]):
        pass

    branch = ir.IRJumpCond(cfg.StmtId(1), SPAN, "flag", "truth", (), cfg.BlockId(2), cfg.BlockId(3))
    scope = _scope(branch)
    edges = (
        cfg.CFGEdge(cfg.BlockId(1), cfg.BlockId(2), cfg.EdgeChannel.NORMAL, "flag", True),
        cfg.CFGEdge(cfg.BlockId(1), cfg.BlockId(3), cfg.EdgeChannel.NORMAL, "flag", False),
    )
    intern = SessionInternTable()
    machine = _Transfer(intern, ConstantQuotientNormalizer(intern))
    state = machine.write(_empty(), scope, "flag", _value(intern, "first"))
    if not native_map:
        env = state.env_map
        state = replace(state, env_map=_InjectedMap(env._backend, env._cow, env._hamt))
    checks: list[tuple[ir.IRJumpCond, bool, ls.LocalExecState]] = []
    hashed: list[object] = []

    def record_hash(items: object) -> int:
        hashed.append(items)
        return hash(items)

    def prune(jump: ir.IRJumpCond, side: bool, incoming: ls.LocalExecState) -> bool:
        checks.append((jump, side, incoming))
        return side

    monkeypatch.setattr(
        "pythonstan.tcb_core.local_refine.transfer_engine.hash", record_hash, raising=False
    )
    flow = _Flow(
        machine,
        scope,
        _view(scope, edges).cfg,
        _query(1, 1),
        make_var_slot_desc(SID, "flag"),
        prune,
        8,
    )
    expected = [(cfg.BlockId(3), replace(state, path_guards=(branch.stmt_id,)))]
    assert flow._finish_edges(machine, branch, state, edges, record=False) == expected
    expected_hashes = [state.env_map.items()] * (1 if native_map else 2)
    assert hashed == expected_hashes
    assert flow._finish_edges(machine, branch, state, edges, record=True) == expected
    assert hashed == expected_hashes * 2
    assert checks == [(branch, True, state), (branch, False, state)]


@pytest.mark.parametrize("asynchronous", [False, True])
def test_known_scalar_context_manager_fails_before_binding(asynchronous: bool) -> None:
    intern = SessionInternTable()
    machine = _Transfer(intern, ConstantQuotientNormalizer(intern))
    scope = _scope()
    state = machine.write(_empty(), scope, "obj", machine._literal(42))
    stmt = ops.IRWithEnter(cfg.StmtId(42), SPAN, "obj", "bound", is_async=asynchronous)
    result, raised = machine.transfer(state, scope, stmt)
    assert result == state and isinstance(raised, _Raised) and not raised.has_normal
    assert raised.value.is_closed_exact()
    (atom,) = raised.value.v_exact
    assert intern.get_atom(AtomId(atom)).class_qualname == "builtins.TypeError"


@pytest.mark.parametrize(
    ("predicate", "operand", "approved"),
    (
        ("n <= 0", "int", True),
        ("n <= limit", "int", False),
        ("n <= 0", "custom", False),
        ("n <= 0", "open", False),
    ),
)
def test_trusted_replay_consumes_only_signed_builtin_comparisons(
    tmp_path: Path, predicate: str, operand: str, approved: bool
) -> None:
    (tmp_path / "example.py").write_text(
        f"def choose(n, limit):\n    if {predicate}:\n        return 1\n    return 0\n",
        encoding="utf-8",
    )
    result = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, intern = result.sym_index, result.intern
    scope = next(
        unit
        for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        if unit.qualname == "example.choose"
    )
    (comparison,) = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRBinOp))
    one = ProductLatticeVal.from_exact_atom(
        intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "1", const_val=1))
    )
    zero = ProductLatticeVal.from_exact_atom(
        intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "0", const_val=0))
    )
    match operand:
        case "custom":
            one = ProductLatticeVal.from_exact_atom(
                intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "example.Custom"))
            )
        case "open":
            port = intern.intern_port(
                OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, comparison.stmt_id)
            )
            one = one.join(ProductLatticeVal.from_open_port(port), result.norm)
    entry = _empty()
    env = entry.env_map.put((scope.scope_id, comparison.left_var), one)
    env = env.put((scope.scope_id, comparison.right_var), zero)
    state = replay_local_stmt(
        replace(entry, env_map=env),
        scope,
        comparison,
        symbols,
        result.norm,
        options=AbstractInterpOptions(max_const_ints=32),
    )
    if approved:
        assert state is not None
        value = state.env_map.get((scope.scope_id, comparison.target))
        assert value is not None and value.is_closed_exact()
        assert set(value.v_exact) == {TRUE_ATOM_ID, FALSE_ATOM_ID}
    else:
        assert state is None


def test_trusted_replay_consumes_the_caller_scalar_budget(tmp_path: Path) -> None:
    (tmp_path / "example.py").write_text("def halve(n): return n // 2\n", encoding="utf-8")
    project = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, intern = project.sym_index, project.intern
    scope = next(
        unit
        for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        if unit.qualname == "example.halve"
    )
    (division,) = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRBinOp))
    values = ProductLatticeVal.bottom()
    for number in range(1, 11):
        atom = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, str(number), const_val=number))
        values = values.join(ProductLatticeVal.from_exact_atom(atom), project.norm)
    two = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "2", const_val=2))
    entry = _empty()
    env = entry.env_map.put((scope.scope_id, division.left_var), values)
    env = env.put((scope.scope_id, division.right_var), ProductLatticeVal.from_exact_atom(two))
    entry = replace(entry, env_map=env)
    arguments = entry, scope, division, symbols, project.norm
    coarse = replay_local_stmt(*arguments)
    assert coarse is not None
    result_slot = scope.scope_id, division.target
    assert coarse.env_map.get(result_slot) == ProductLatticeVal.from_exact_atom(INT_TOP_ID)
    replayed = replay_local_stmt(*arguments, options=AbstractInterpOptions(max_const_ints=32))
    assert replayed is not None
    result = replayed.env_map.get(result_slot)
    assert result is not None and result.is_closed_exact()
    assert {intern.get_atom(AtomId(atom)).const_val for atom in result.v_exact} == set(range(6))


_REFLECTION = """def _entry():
    class Record:
        do_get = "first"
        do_set = "second"
    test = 1
    if test <= 0:
        command = "get"
    else:
        command = "set"
    return getattr(Record, "do_" + command)
result = _entry()
"""


def _reflective_observation(
    folder: Path, source: str, window: int, *, local: bool = True
) -> tuple[set[object], bool]:
    (folder / "fixture.py").write_text(source, encoding="utf-8")
    options = AbstractInterpOptions(
        reflective_name_window=window,
        enable_branch_refinement=False,
        trace_partition_mode=TracePartitionMode.UNPARTITIONED,
    )
    output = DemandDrivenOrchestrator().run_project(
        str(folder),
        ai_opts=options,
        enable_local_refine=local,
        enable_smt=False,
        enable_backfill=False,
    )
    index, intern = output.sym_index, output.intern
    scope = next(
        unit
        for unit in map(index.get_scope_unit, index.scope_ids_in_project())
        if unit.qualname == "fixture._entry"
    )
    (site,) = (
        stmt.stmt_id
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "getattr"
    )
    value = output.refined_queries.get(site)
    if value is None:
        value = output.pt_solver.get_slot_val(intern.intern_slot(make_anchor_slot_desc(site)))
    return {intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact}, bool(
        value.omega_open
    )


@pytest.mark.parametrize(("window", "local"), ((1, True), (2, False), (2, True)))
def test_reflective_name_window_changes_real_call_results(
    tmp_path: Path, window: int, local: bool
) -> None:
    exact, opened = _reflective_observation(tmp_path, _REFLECTION, window, local=local)
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == "second"
    assert (exact, opened) == (
        ({"first", "second"}, False) if window == 2 and local else (set(), True)
    )


def test_reflective_window_retains_unknown_name_and_shadowed_binding(tmp_path: Path) -> None:
    unknown = _REFLECTION.replace('"do_" + command', "external_name")
    assert _reflective_observation(tmp_path, unknown, 32) == (set(), True)
    native = runpy.run_path(str(tmp_path / "fixture.py"), init_globals={"external_name": "do_get"})
    assert native["result"] == "first"
    shadowed = 'def getattr(receiver, name): return "shadow"\n' + _REFLECTION
    assert _reflective_observation(tmp_path, shadowed, 32) == ({"shadow"}, True)
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == "shadow"


def test_reflection_abstains_when_the_actual_builtin_namespace_is_replaced(tmp_path: Path) -> None:
    source = "__builtins__ = None\n" + _REFLECTION
    assert _reflective_observation(tmp_path, source, 32) == (set(), True)
    with pytest.raises(TypeError, match="NoneType"):
        runpy.run_path(str(tmp_path / "fixture.py"))


_RANGE_ALIASES = """def _entry():
    seq = range(2)
    first = iter(seq)
    alias = first
    separate = iter(seq)
    a = next(first)
    b = next(alias)
    c = next(separate)
    returned = iter(first)
    return next(returned, 77)
result = _entry()
"""
_RANGE_FOR = """def _entry():
    for value in range(3):
        empty = iter(range(0))
        return next(empty, value)
    return 71
result = _entry()
"""
_RANGE_HANDLER = """def _entry():
    empty = iter(range(0))
    try:
        next(empty)
    except StopIteration:
        return next(empty, 45)
    return 99
result = _entry()
"""


def _observe_range(
    project: Path, source: str, window: int
) -> list[tuple[str, tuple[AtomDescriptor, ...] | None, bool]]:
    path = project / "fixture.py"
    path.write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(
        str(project),
        enable_smt=False,
        enable_backfill=False,
        ai_opts=AbstractInterpOptions(range_enum_window=window),
    )
    index = output.sym_index
    root = next(
        scope
        for scope in map(index.get_scope_unit, index.scope_ids_in_project())
        if scope.qualname == "fixture._entry"
    )
    observations: list[tuple[str, tuple[AtomDescriptor, ...] | None, bool]] = []
    for stmt in root.stmts:
        if not isinstance(stmt, ir.IRCallStmt):
            continue
        value = output.refined_queries.get(stmt.stmt_id)
        if value is None:
            observations.append((stmt.func_var, None, False))
            continue
        atoms = tuple(output.intern.get_atom(AtomId(atom)) for atom in value.v_exact)
        observations.append((stmt.func_var, atoms, bool(value.omega_open)))
    return observations


def test_range_iterator_tracks_consumption_and_runtime_identity(tmp_path: Path) -> None:
    rows = _observe_range(tmp_path, _RANGE_ALIASES, 2)
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == 77
    assert len(rows) == 8 and all(atoms and not opened for _, atoms, opened in rows)
    next_values = [atoms[0].const_val for name, atoms, _ in rows if name == "next" and atoms]
    assert next_values == [0, 1, 0, 77]
    assert rows[0][1] and rows[0][1][0].class_qualname == "builtins.range"
    initial, separate, reused = (atoms for name, atoms, _ in rows if name == "iter")
    assert initial == reused and initial != separate
    assert initial and initial[0].class_qualname == "builtins.range_iterator"


@pytest.mark.parametrize(
    ("arguments", "values"),
    [
        ("2, 5", (2, 3, 4)),
        ("-3, 3, 2", (-3, -1, 1)),
        ("6, 1, -2", (6, 4, 2)),
    ],
)
def test_strided_range_iterators_preserve_aliases_and_independent_cursors(
    tmp_path: Path, arguments: str, values: tuple[int, int, int]
) -> None:
    source = _RANGE_ALIASES.replace("range(2)", f"range({arguments})")
    rows = _observe_range(tmp_path, source, 3)
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == values[2]
    assert all(atoms and not opened for _, atoms, opened in rows)
    observed = [atoms[0].const_val for name, atoms, _ in rows if name == "next" and atoms]
    assert observed == [values[0], values[1], values[0], values[2]]
    first, independent, reused = (atoms for name, atoms, _ in rows if name == "iter")
    assert first == reused and first != independent
    assert first and first[0].class_qualname == "builtins.range_iterator"


@pytest.mark.parametrize(
    ("arguments", "window", "default", "closed"),
    [
        ("5, 2", 1, 91, True),
        ("-4, -2, -2", 1, 91, True),
        ("20, 29, 4", 3, 20, True),
        ("20, 29, 4", 2, 20, False),
        ("True, 4", 16, 1, False),
        ("0, 10000000000000000000000000", 16, 0, False),
        ("10000000000000000000000000, 10000000000000000000000001", 16, 10**25, False),
    ],
)
def test_strided_range_obeys_cardinality_window_and_exact_integer_types(
    tmp_path: Path, arguments: str, window: int, default: int, closed: bool
) -> None:
    source = (
        f"def _entry():\n    iterator = iter(range({arguments}))\n"
        "    return next(iterator, 91)\nresult = _entry()\n"
    )
    rows = _observe_range(tmp_path, source, window)
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == default
    assert len(rows) == 3
    if closed:
        assert all(atoms and not opened for _, atoms, opened in rows)
        assert rows[-1][1] and rows[-1][1][0].const_val == default
    else:
        assert all(opened and not atoms for _, atoms, opened in rows[:2])
        assert rows[-1][2]
        assert not rows[-1][1] or {atom.const_val for atom in rows[-1][1]} <= {91}


@pytest.mark.parametrize("caught", [False, True])
@pytest.mark.parametrize(
    ("preamble", "arguments"),
    [
        ("", "2, 5, 0"),
        ("def _unused(): return 41\n", "-2, 5, 0"),
        ("def _unused(): return 41\n", "2, 5, -0"),
    ],
)
def test_zero_range_step_has_only_the_value_error_channel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caught: bool,
    preamble: str,
    arguments: str,
) -> None:
    source = tmp_path / "fixture.py"
    body = (
        f"    result = 73\n    try:\n        result = range({arguments})\n"
        "    except ValueError:\n        return result\n"
        if caught
        else f"    result = range({arguments})\n"
    )
    source.write_text(
        preamble + "def _entry():\n" + body + "    return 86\nanswer = _entry()\n", encoding="utf-8"
    )
    if caught:
        assert runpy.run_path(str(source))["answer"] == 73
    else:
        with pytest.raises(ValueError, match="must not be zero"):
            runpy.run_path(str(source))

    exits: set[tuple[str, str, bool]] = set()
    solve = _Flow.solve

    def observe(
        flow: _Flow,
        state: ls.LocalExecState,
        advisor: contracts.GatedPartitionAdvisor | None,
        telemetry: contracts.SliceTelemetryDTO | None = None,
    ) -> FixpointResult:
        fixed = solve(flow, state, advisor, telemetry)
        if flow.scope.qualname == "fixture._entry" and fixed.post_fixpoint:
            exits.update(
                (
                    outcome.exit_channel,
                    flow.machine.intern.get_atom(AtomId(atom)).qualname,
                    bool(outcome.return_val.omega_open),
                )
                for outcome in flow.exits
                for atom in outcome.return_val.v_exact
            )
            assert all(outcome.return_val.v_exact for outcome in flow.exits)
        return fixed

    monkeypatch.setattr(_Flow, "solve", observe)
    output = DemandDrivenOrchestrator().run_project(str(tmp_path))
    assert not output.syntax_residuals
    assert exits == ({("Norm", "73", False)} if caught else {("Exc", "builtins.ValueError", False)})


@pytest.mark.parametrize(
    ("preamble", "arguments", "expected", "events"),
    [
        ("def range(*args): return (120, 130)\n", "2, 5, 2", 120, None),
        (
            "def replacement(*args): return (120, 130)\nglobals()['range'] = replacement\n",
            "2, 5, 2",
            120,
            None,
        ),
        (
            "events = []\nclass Index:\n"
            "    def __index__(self):\n        events.append('index')\n        return 2\n",
            "Index(), 5, 2",
            2,
            ["index"],
        ),
    ],
)
def test_extended_range_preserves_real_rebinding_and_user_index_protocol(
    tmp_path: Path, preamble: str, arguments: str, expected: int, events: list[str] | None
) -> None:
    source = (
        preamble + f"def _entry():\n    iterator = iter(range({arguments}))\n"
        "    return next(iterator, 91)\nresult = _entry()\n"
    )
    rows = _observe_range(tmp_path, source, 16)
    observed = runpy.run_path(str(tmp_path / "fixture.py"))
    assert observed["result"] == expected and observed.get("events") == events
    (maker,) = ((atoms, opened) for name, atoms, opened in rows if name == "range")
    if maker[0]:
        assert all(atom.class_qualname != "builtins.range" for atom in maker[0])
    else:
        assert maker[1]


@pytest.mark.parametrize(
    ("arguments", "before", "after", "expected"),
    [
        ("2, 8, 2", "", "", 6),
        ("6", "    unused = range(8, 1, -2)\n", "", 5),
        ("6", "", "    unused = range(8, 1, -2)\n", 5),
    ],
)
def test_extended_range_certificate_declines_reentrant_external_iteration(
    tmp_path: Path, arguments: str, before: str, after: str, expected: int
) -> None:
    source = tmp_path / "fixture.py"
    source.write_text(
        "def _entry(value):\n    iter(value)\n    result = 0\n"
        f"{before}    for number in range({arguments}):\n        result = number\n"
        f"{after}    return result\n"
        'def public(value): return _entry(value)\nanswer = _entry("known")\n',
        encoding="utf-8",
    )
    native = runpy.run_path(str(source))
    assert native["answer"] == expected
    public = native["public"]

    class ExternalIterable:
        def __iter__(self) -> Iterator[None]:
            public.__globals__["range"] = lambda *args: ("rebound",)
            return iter(())

    assert public(ExternalIterable()) == "rebound"

    class LoopPrompt:
        def synthesize_verified_loop(
            self,
            scope: ir.IRScopeUnit,
            header_block: cfg.BlockId,
            loop_source_snippet: str,
            check_fn: Callable[
                [contracts.RelInvProposal],
                tuple[bool, tuple[contracts.LeakageSlotDiff, ...], str],
            ],
        ) -> contracts.RelInvProposal | None:
            formula = "TypeSub(result, {builtins.int})"
            proposal = contracts.RelInvProposal(formula, formula)
            return proposal if check_fn(proposal)[0] else None

    output = DemandDrivenOrchestrator().run_project(str(tmp_path), loop_summarizer=LoopPrompt())
    assert output.activation_counters.inductive_gate_checked == 0
    assert output.activation_counters.inductive_gate_accepted == 0
    scope = next(
        unit
        for sid in output.sym_index.scope_ids_in_project()
        if (unit := output.sym_index.get_scope_unit(sid)).qualname == "fixture._entry"
    )
    calls = [
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "range"
    ]
    assert len(calls) == (2 if before or after else 1)
    for call in calls:
        observed = output.refined_queries.get(call.stmt_id)
        assert observed is not None and not observed.v_exact and observed.omega_open


def test_tuple_iterator_models_native_aliases_and_defaults(tmp_path: Path) -> None:
    source = _RANGE_ALIASES.replace("range(2)", "(13, 17)")
    rows = _observe_range(tmp_path, source, 2)
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == 77
    initial, separate, reused = (atoms for name, atoms, _ in rows if name == "iter")
    assert initial == reused and initial != separate
    assert initial and initial[0].class_qualname == "builtins.tuple_iterator"
    assert all(atoms and not opened for _, atoms, opened in rows)
    next_values = [atoms[0].const_val for name, atoms, _ in rows if name == "next" and atoms]
    assert next_values == [13, 17, 13, 77]


@pytest.fixture
def compiled_tuple_iteration(tmp_path: Path) -> tuple[SessionOutput, ir.IRScopeUnit]:
    path = tmp_path / "fixture.py"
    path.write_text(
        """def _entry(consumer):
    result = 99
    for value in (13, 17):
        result = value
    return result

def empty():
    for value in ():
        return value
    return 91

def unknown(consumer, stream):
    return consumer(stream)
""",
        encoding="utf-8",
    )
    native = runpy.run_path(str(path))
    assert native["_entry"](None) == 17 and native["empty"]() == 91
    cursor = iter((13, 17))
    assert native["unknown"](next, cursor) == 13 and next(cursor) == 17
    session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols = session.sym_index
    (scope,) = (
        unit
        for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        if unit.qualname == "fixture._entry"
    )
    return session, scope


def test_compiler_tuple_cursor_preserves_normal_and_exhausted_channels(
    compiled_tuple_iteration: tuple[SessionOutput, ir.IRScopeUnit],
) -> None:
    session, scope = compiled_tuple_iteration
    symbols, intern, norm = session.sym_index, session.intern, session.norm
    enroll, advance = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRUnaryOp))
    assert (enroll.op, advance.op) == (ops.UnaryOpKind.ITER_INIT, ops.UnaryOpKind.ITER_NEXT)
    machine = _Transfer(intern, norm, symbols)
    state = _empty()
    for stmt in scope.stmts:
        state, effects = machine.transfer(state, scope, stmt)
        assert effects is False
        if stmt == enroll:
            break
    iterator = machine.read(state, scope, advance.operand_var, advance.stmt_id)
    owner = ls._unique_exact(iterator)
    assert owner is not None and intern.get_atom(owner).class_qualname == "builtins.tuple_iterator"
    replayed = replay_local_range_next(state, scope, advance, norm)
    assert replayed is not None and replayed[0] is not None and replayed[1] is None
    cursor = ls.FieldSlotKey(owner, "iterator", "position")
    started = state
    for index, expected in enumerate((13, 17), 1):
        state, effect = machine.transfer(state, scope, advance)
        assert not effect and machine.read(state, scope, advance.target, advance.stmt_id) == (
            machine._literal(expected)
        )
        entry = state.heap_ver_map.get(cursor)
        assert entry is not None and entry[0] == machine._literal(index)
    for _ in range(2):
        exhausted, effect = machine.transfer(state, scope, advance)
        assert exhausted == state and isinstance(effect, _Raised) and not effect.has_normal
        assert effect.committed == state and effect.compiler_exhaustion == advance
        assert {intern.get_atom(AtomId(atom)).qualname for atom in effect.value.v_exact} == {
            "builtins.StopIteration"
        }
    merged = ls.join_local_states(started, state, norm)
    assert merged is not None
    normal, effect = machine.transfer(merged, scope, advance)
    assert isinstance(effect, _Raised) and effect.has_normal and effect.committed is not None
    assert effect.committed.env_map == merged.env_map
    assert machine.read(normal, scope, advance.target, advance.stmt_id) == machine._literal(13)
    assert normal.heap_ver_map.get(cursor) != effect.committed.heap_ver_map.get(cursor)

    (ret,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRReturnStmt))
    assert ret.value_var is not None
    slot = intern.intern_slot(make_var_slot_desc(scope.scope_id, ret.value_var))
    cut = MethodSafeBackwardSlicer().extract_slice(
        scope.scope_id, ret.stmt_id, slot, symbols, session.pt_solver, intern
    )
    result = LocalAbstractInterpreter().interpret_slice(
        cut, slot, symbols, session.pt_solver, intern, norm
    )
    assert result.branch_summaries
    assert {branch.exit_channel for branch in result.branch_summaries} == {"Norm"}
    assert all(branch.return_val.is_closed_exact() for branch in result.branch_summaries)
    assert 17 in {
        intern.get_atom(AtomId(atom)).const_val
        for branch in result.branch_summaries
        for atom in branch.return_val.v_exact
    }


def test_compiler_empty_tuple_exhausts_before_binding_a_target(
    compiled_tuple_iteration: tuple[SessionOutput, ir.IRScopeUnit],
) -> None:
    session, _ = compiled_tuple_iteration
    symbols = session.sym_index
    scope = next(
        unit
        for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        if unit.qualname == "fixture.empty"
    )
    machine = _Transfer(session.intern, session.norm, symbols)
    state = _empty()
    for stmt in scope.stmts:
        before = state
        state, effect = machine.transfer(state, scope, stmt)
        if isinstance(stmt, ops.IRUnaryOp) and stmt.op is ops.UnaryOpKind.ITER_NEXT:
            assert state == before
            assert isinstance(effect, _Raised) and not effect.has_normal
            assert effect.committed == before and effect.compiler_exhaustion == stmt
            assert before.env_map.get((scope.scope_id, stmt.target)) is None
            break
        assert effect is False
    else:
        pytest.fail("the actual For had no typed iterator advance")


def test_tuple_cursor_refuses_stale_state_and_unproved_container_inputs(
    compiled_tuple_iteration: tuple[SessionOutput, ir.IRScopeUnit],
) -> None:
    session, scope = compiled_tuple_iteration
    symbols, intern, norm = session.sym_index, session.intern, session.norm
    create, advance = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRUnaryOp))
    machine = _Transfer(intern, norm, symbols)
    before = _empty()
    for stmt in scope.stmts:
        if stmt == create:
            break
        before, effect = machine.transfer(before, scope, stmt)
        assert effect is False
    source = machine.read(before, scope, create.operand_var, create.stmt_id)
    source_owner = ls._unique_exact(source)
    assert source_owner is not None
    shape = before.tuple_map.get(source_owner)
    assert shape is not None
    active, effect = machine.transfer(before, scope, create)
    assert effect is False
    stream = machine.read(active, scope, advance.operand_var, advance.stmt_id)
    owner = ls._unique_exact(stream)
    assert owner is not None
    position = ls.FieldSlotKey(owner, "iterator", "position")
    alias_scope = next(
        unit
        for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        if unit.qualname == "fixture.unknown"
    )
    (unknown,) = (stmt for stmt in alias_scope.stmts if isinstance(stmt, ir.IRCallStmt))
    aliased = machine.write(active, alias_scope, "stream", stream)
    interfered, effect = machine.transfer(aliased, alias_scope, unknown)
    assert effect is True and interfered.alloc_counts.get(owner) is ls.AllocCount.OMEGA
    restarted, effect = machine.transfer(active, scope, create)
    assert effect is True
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, advance.stmt_id))
    mixed_receiver = stream.join(ProductLatticeVal.from_open_port(port), norm)
    invalid = machine._write_iteration_field(
        active, owner, "position", machine._literal(-1), advance.stmt_id
    )
    variants = (
        interfered,
        restarted,
        replace(active, heap_ver_map=active.heap_ver_map.remove(position)),
        machine.write(active, scope, advance.operand_var, mixed_receiver),
        invalid,
    )
    for incoming in variants:
        after, effect = machine.transfer(incoming, scope, advance)
        assert (
            effect is True
            and not machine.read(
                after, scope, advance.target, advance.stmt_id
            ).omega_open.is_empty()
        )

    subclass = machine._instance_atom("fixture.TupleSubclass", create.stmt_id)
    forged = replace(before, tuple_map=before.tuple_map.put(subclass, shape))
    forged = machine.write(
        ls.record_allocation(forged, subclass),
        scope,
        create.operand_var,
        ProductLatticeVal.from_exact_atom(subclass),
    )
    counterfeit_rows = (
        TupleDisjVal(),
        TupleDisjVal((TupleExact((ProductLatticeVal.from_open_port(port),)),)),
        TupleDisjVal((TupleExact((ProductLatticeVal.bottom(),)),)),
        TupleDisjVal((TupleExact((ProductLatticeVal.from_exact_atom(subclass),)),)),
        TupleDisjVal(summary=TupleSummary((), machine._literal(13), 1, 2)),
    )
    unsupported = (
        forged,
        *(
            replace(before, tuple_map=before.tuple_map.put(source_owner, row))
            for row in counterfeit_rows
        ),
    )
    for incoming in unsupported:
        assert machine.transfer(incoming, scope, create)[1] is True
    restricted = replace(
        machine,
        options=replace(
            machine.options, container_domain_level=ContainerDomainLevel.EXACT_TUPLE_AND_DICT_PARTS
        ),
    )
    assert restricted.transfer(before, scope, create)[1] is True


def test_native_tuple_exhaustion_may_release_payload_with_finalizer() -> None:
    events: list[str] = []

    class Payload:
        def __del__(self) -> None:
            events.append("element released")

    native = iter((Payload(),))
    next(native)
    assert not events
    with pytest.raises(StopIteration):
        next(native)
    assert events == ["element released"]


def test_loop_range_replay_preserves_typed_exhaustion_separately() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    machine = _Transfer(intern, norm)
    step = ops.IRUnaryOp(cfg.StmtId(3), SPAN, "item", ops.UnaryOpKind.ITER_NEXT, "iterator")
    scope = _scope(step)
    handle = machine._instance_atom("builtins.range", cfg.StmtId(1))
    original = machine._write_iteration_field(
        ls.record_allocation(_empty(), handle), handle, "stop", machine._literal(2), cfg.StmtId(1)
    )
    created = machine._range_iteration(original, cfg.StmtId(2), handle, advance=False, default=None)
    assert created is not None
    prepared, receiver, effect = created
    assert receiver is not None and effect is False
    initial = machine.write(prepared, scope, "iterator", receiver)

    native = iter(range(2))
    latest = initial
    for expected in native:
        replay = replay_local_range_next(latest, scope, step, norm)
        assert replay is not None
        latest, exhausted = replay
        assert latest is not None and exhausted is None
        assert latest.env_map.get((SID, "item")) == machine._literal(expected)
    assert replay_local_range_next(latest, scope, step, norm) == (None, latest)
    assert next(native, "finished") == "finished"

    merged = ls.join_local_states(initial, latest, norm)
    assert merged is not None
    replay = replay_local_range_next(merged, scope, step, norm)
    assert replay is not None
    active, exhausted = replay
    assert active is not None and exhausted is not None
    assert active.env_map.get((SID, "item")) == machine._literal(0)
    assert exhausted.env_map.get((SID, "item")) == merged.env_map.get((SID, "item"))
    assert active.heap_ver_map != exhausted.heap_ver_map
    opened = receiver.join(machine.opened(step.stmt_id), norm)
    assert (
        replay_local_range_next(
            machine.write(initial, scope, "iterator", opened), scope, step, norm
        )
        is None
    )
    assert replay_local_range_next(prepared, scope, step, norm) is None


def test_replay_rejects_joined_or_incomplete_strided_iterator_layouts() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    machine = _Transfer(intern, norm)
    site = cfg.StmtId(1)
    stmt = ops.IRUnaryOp(cfg.StmtId(2), SPAN, "item", ops.UnaryOpKind.ITER_NEXT, "iterator")
    scope = _scope(stmt)
    owner = machine._instance_atom("builtins.range_iterator", site)
    state = ls.record_allocation(_empty(), owner)
    state = machine.write(state, scope, "iterator", ProductLatticeVal.from_exact_atom(owner))
    state = machine._write_iteration_field(state, owner, "position", machine._literal(0), site)
    old = machine._write_range_layout(state, owner, machine._literal(2), (0, 1), site)
    extended = machine._write_range_layout(state, owner, machine._literal(2), (6, -2), site)
    for prepared, first in ((old, 0), (extended, 6)):
        replay = replay_local_range_next(prepared, scope, stmt, norm)
        assert replay is not None and replay[0] is not None and replay[1] is None
        assert replay[0].env_map.get((SID, "item")) == machine._literal(first)

    combined = ls.join_local_states(old, extended, norm)
    assert combined is not None
    partial_heap = extended.heap_ver_map.remove(ls.FieldSlotKey(owner, "iterator", "step"))
    for uncertain in (combined, replace(extended, heap_ver_map=partial_heap)):
        assert replay_local_range_next(uncertain, scope, stmt, norm) is None


@pytest.mark.parametrize("count", (3, 8))
def test_range_exhaustion_uses_compiler_catch_with_or_without_a_proposal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    source = tmp_path / "fixture.py"
    source.write_text(
        f"def _entry():\n    result = 0\n    for number in range({count}):\n"
        "        result = number\n    return result\nanswer = _entry()\n",
        encoding="utf-8",
    )
    assert runpy.run_path(str(source))["answer"] == count - 1

    outcomes: set[tuple[str, tuple[AtomDescriptor, ...], bool]] = set()
    solve = _Flow.solve

    def observe(
        flow: _Flow,
        state: ls.LocalExecState,
        advisor: contracts.GatedPartitionAdvisor | None,
        telemetry: contracts.SliceTelemetryDTO | None = None,
    ) -> FixpointResult:
        fixed = solve(flow, state, advisor, telemetry)
        if flow.scope.qualname == "fixture._entry" and fixed.post_fixpoint:
            for exit in flow.exits:
                value = exit.return_val
                atoms = tuple(flow.machine.intern.get_atom(AtomId(atom)) for atom in value.v_exact)
                outcomes.add((exit.exit_channel, atoms, bool(value.omega_open)))
        return fixed

    monkeypatch.setattr(_Flow, "solve", observe)
    formula = "TypeSub(result, {builtins.int})"
    model = DeterministicMockLLMClient(
        {"for number": json.dumps({"header_inv": formula, "post_summary": formula})}
    )
    cache = SQLiteResponseCache(":memory:")
    try:
        agent = CertSynthAgent(model, PriorityTokenBudgetLedger(), cache, "deterministic-mock", 0)
        evidence = []
        for enabled in (False, True):
            outcomes.clear()
            output = DemandDrivenOrchestrator().run_project(
                str(tmp_path),
                loop_summarizer=agent if enabled else None,
                pointer_opts=PointerAnalysisOptions(max_const_quotient_k=64),
                ai_opts=AbstractInterpOptions(max_const_ints=32, range_enum_window=8),
            )
            assert output.activation_counters.inductive_gate_accepted == int(enabled)
            assert outcomes and {channel for channel, _, _ in outcomes} == {"Norm"}
            assert any(count - 1 in {atom.const_val for atom in atoms} for _, atoms, _ in outcomes)
            ordinary_counters = replace(
                output.activation_counters,
                inductive_gate_checked=0,
                inductive_gate_accepted=0,
            )
            evidence.append(
                (
                    frozenset(outcomes),
                    output.refined_queries,
                    output.call_target_refinements,
                    ordinary_counters,
                )
            )
        assert evidence[0] == evidence[1]
    finally:
        cache.close()


@pytest.mark.parametrize("window", [1, 3])
def test_range_option_changes_real_for_loop_element(tmp_path: Path, window: int) -> None:
    rows = _observe_range(tmp_path, _RANGE_FOR, window)
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == 0
    name, values, opened = rows[-1]
    assert name == "next" and values is not None
    assert ({atom.const_val for atom in values}, opened) == (
        ({0}, False) if window >= 3 else (set(), True)
    )


def test_range_refines_caught_exhaustion_only_with_authentic_handler(tmp_path: Path) -> None:
    rows = _observe_range(tmp_path, _RANGE_HANDLER, 1)
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == 45
    assert rows[-2][1] is None
    assert rows[-1][1] and rows[-1][1][0].const_val == 45 and not rows[-1][2]
    rows = _observe_range(tmp_path, "StopIteration = 7\n" + _RANGE_HANDLER, 1)
    with pytest.raises(TypeError):
        runpy.run_path(str(tmp_path / "fixture.py"))
    assert rows[-1][2]


_NESTED_EXCEPTION = """def _choose():
    answer = ("started",)
    try:
        try:
            zero = 0
            attempted = 7 // zero
        except ValueError:
            answer = ("inner",)
    except ZeroDivisionError:
        answer = ("outer",)
    return answer[0]
result = _choose()
"""


def _observe_typed_exception(
    project: Path, source: str, mode: ExceptionPrecisionMode
) -> tuple[set[object], bool]:
    path = project / "fixture.py"
    path.write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(
        str(project),
        enable_global_base=False,
        enable_smt=False,
        enable_backfill=False,
        ai_opts=AbstractInterpOptions(exception_precision_mode=mode),
    )
    index = output.sym_index
    scope = next(
        unit
        for unit in map(index.get_scope_unit, index.scope_ids_in_project())
        if unit.qualname == "fixture._choose"
    )
    (stmt,) = (item for item in scope.stmts if isinstance(item, ir.IRLoadSubscr))
    value = output.refined_queries.get(stmt.stmt_id)
    assert value is not None
    exact = {output.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact}
    return set(exact), bool(value.omega_open)


@pytest.mark.parametrize(
    ("handler", "expected"),
    [
        ("ValueError", "outer"),
        ("ArithmeticError", "inner"),
        ("(KeyError, ArithmeticError)", "inner"),
    ],
)
def test_typed_exception_routing_follows_actual_builtin_first_match(
    tmp_path: Path, handler: str, expected: str
) -> None:
    source = _NESTED_EXCEPTION.replace("except ValueError:", f"except {handler}:")
    typed = _observe_typed_exception(
        tmp_path, source, ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
    )
    coarse = _observe_typed_exception(tmp_path, source, ExceptionPrecisionMode.COARSE_CATCH_ALL)
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == expected
    assert typed == ({expected}, False)
    assert coarse == (set(), True)


@pytest.mark.parametrize("mode", tuple(ExceptionPrecisionMode))
def test_bare_exception_handler_preserves_known_result(
    tmp_path: Path, mode: ExceptionPrecisionMode
) -> None:
    source = _NESTED_EXCEPTION.replace("except ValueError:", "except:")
    assert _observe_typed_exception(tmp_path, source, mode) == ({"inner"}, False)
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == "inner"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _NESTED_EXCEPTION.replace(
                "    answer =", "    ValueError = ZeroDivisionError\n    answer =", 1
            ),
            "inner",
        ),
        (
            "Bad = 0\n"
            + _NESTED_EXCEPTION.replace(
                "except ValueError:", "except (ZeroDivisionError, Bad):"
            ).replace("except ZeroDivisionError:", "except TypeError:"),
            "outer",
        ),
        (
            _NESTED_EXCEPTION.replace("except ValueError:", "except ArithmeticError as failure:"),
            "inner",
        ),
        (_NESTED_EXCEPTION + "unrelated = 1\n", "outer"),
    ],
)
def test_typed_exception_routing_preserves_unverified_handler_alternatives(
    tmp_path: Path, source: str, expected: str
) -> None:
    _, opened = _observe_typed_exception(
        tmp_path, source, ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
    )
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == expected
    assert opened


_EXPLICIT_EXCEPTION = """\
def _choose():
    try:
        raise ValueError()
    except KeyError:
        answer = 11
    except LookupError:
        answer = 22
    except ValueError:
        answer = 33
    except ZeroDivisionError:
        answer = 44
    return (answer,)[0]
result = _choose()
"""


@pytest.mark.parametrize(
    ("body", "first", "second", "expected"),
    [
        ("ValueError()", "KeyError", "LookupError", 33),
        ("ValueError", "KeyError", "LookupError", 33),
        ("KeyError()", "LookupError", "KeyError", 11),
    ],
)
def test_explicit_builtin_exception_chooses_native_first_handler(
    tmp_path: Path, body: str, first: str, second: str, expected: int
) -> None:
    source = (
        _EXPLICIT_EXCEPTION.replace("raise ValueError()", f"raise {body}")
        .replace("except KeyError:", f"except {first}:")
        .replace(
            "except LookupError:\n        answer = 22", f"except {second}:\n        answer = 22"
        )
    )
    typed = _observe_typed_exception(
        tmp_path, source, ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
    )
    coarse = _observe_typed_exception(tmp_path, source, ExceptionPrecisionMode.COARSE_CATCH_ALL)
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == expected
    assert typed == ({expected}, False)
    assert coarse == ({11, 22, 33, 44}, True)


def test_explicit_raise_binds_the_exception_without_closing_opaque_alias_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _EXPLICIT_EXCEPTION.replace(
        "except ValueError:", "except ValueError as error:"
    ).replace("        answer = 33", "        saved = error\n        answer = 33")
    original = _Transfer.transfer
    types: set[str] = set()

    def observe(
        self: _Transfer, state: ls.LocalExecState, scope: ir.IRScopeUnit, stmt: ir.IRStmt
    ) -> tuple[ls.LocalExecState, _Raises]:
        updated, effect = original(self, state, scope, stmt)
        if isinstance(stmt, ir.IRCatchExc) and stmt.target_var == "error":
            value = updated.env_map.get((scope.scope_id, "error"))
            assert value is not None and value.is_closed_exact()
            types.update(self.intern.get_atom(AtomId(atom)).qualname for atom in value.v_exact)
        return updated, effect

    monkeypatch.setattr(_Transfer, "transfer", observe)
    result = _observe_typed_exception(
        tmp_path, source, ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
    )
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == 33
    assert types == {"builtins.ValueError"}
    assert result == ({33}, True)


def test_explicit_raise_requires_frontend_evidence_for_the_current_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = FrontendModuleSources._matches_index

    def different_units(
        self: FrontendModuleSources, units: Mapping[cfg.ScopeId, ir.IRScopeUnit]
    ) -> bool:
        assert original(self, units)
        changed = {key: replace(unit) for key, unit in units.items()}
        return original(self, changed)

    monkeypatch.setattr(FrontendModuleSources, "_matches_index", different_units)
    result = _observe_typed_exception(
        tmp_path, _EXPLICIT_EXCEPTION, ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
    )
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == 33
    assert result == ({11, 22, 33, 44}, True)


@pytest.mark.parametrize(
    ("source", "expected"),
    (
        ("def ValueError():\n    return KeyError()\n\n" + _EXPLICIT_EXCEPTION, 11),
        (
            _EXPLICIT_EXCEPTION.replace("def _choose():", "def _choose(ValueError):")
            .replace("result = _choose()", "result = _choose(1)")
            .replace("except KeyError:", "except TypeError:"),
            11,
        ),
        (
            "class Custom(Exception):\n    def __new__(cls):\n        raise KeyError()\n\n"
            + _EXPLICIT_EXCEPTION.replace("ValueError()", "Custom()"),
            11,
        ),
        (
            "def cause():\n    raise KeyError\n\n"
            + _EXPLICIT_EXCEPTION.replace("raise ValueError()", "raise ValueError() from cause()"),
            11,
        ),
        (_EXPLICIT_EXCEPTION.replace("raise ValueError()", "raise ValueError() from None"), 33),
        (
            _EXPLICIT_EXCEPTION.replace(
                "    return (answer,)", "    finally:\n        return 77\n    return (answer,)"
            ),
            77,
        ),
        (
            _EXPLICIT_EXCEPTION.replace("raise ValueError()", "raise").replace(
                "except KeyError:", "except RuntimeError:"
            ),
            11,
        ),
        (
            _EXPLICIT_EXCEPTION.replace("ValueError()", "UnicodeDecodeError()").replace(
                "except KeyError:", "except TypeError:"
            ),
            11,
        ),
    ),
)
def test_unproved_explicit_exception_preserves_the_existing_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str, expected: int
) -> None:
    calls: list[ExceptionPrecisionMode] = []
    original = ls.LocalExecState.read_typed_exception

    def observe(
        state: ls.LocalExecState,
        opts: AbstractInterpOptions,
        scope: cfg.ScopeId,
        capture: str,
    ) -> ProductLatticeVal | None:
        calls.append(opts.exception_precision_mode)
        return original(state, opts, scope, capture)

    monkeypatch.setattr(ls.LocalExecState, "read_typed_exception", observe)
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    result = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_global_base=False,
        enable_smt=False,
        enable_backfill=False,
        ai_opts=AbstractInterpOptions(
            exception_precision_mode=ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
        ),
    )
    assert runpy.run_path(str(path))["result"] == expected
    assert not result.syntax_residuals and not calls


_SAVED_RERAISE = """\
def _choose():
    answer = ('start',)
    try:
        try:
            zero = 0
            attempted = 7 // zero
        except ZeroDivisionError:
            raise
    except LookupError:
        answer = ('lookup',)
    except ZeroDivisionError:
        answer = ('reraised',)
    except RuntimeError:
        answer = ('runtime',)
    return answer[0]
result = _choose()
"""


def test_bare_reraise_uses_its_actual_lexical_capture(tmp_path: Path) -> None:
    typed = _observe_typed_exception(
        tmp_path, _SAVED_RERAISE, ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
    )
    coarse = _observe_typed_exception(
        tmp_path, _SAVED_RERAISE, ExceptionPrecisionMode.COARSE_CATCH_ALL
    )
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == "reraised"
    assert typed == ({"reraised"}, False)
    assert coarse[1]


def test_reraise_requires_the_current_frontend_and_capture_edge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FrontendModuleSources, "_matches_index", lambda *_: False)
    typed = _observe_typed_exception(
        tmp_path, _SAVED_RERAISE, ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
    )
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == "reraised"
    assert typed[1]


def test_reraise_rejects_a_second_entry_to_the_real_compiled_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = transfer._saved_capture_edge
    checked: set[cfg.StmtId] = set()

    def added_predecessor(
        graph: cfg.ControlFlowGraph, catch: ir.IRCatchExc, raised: ir.IRRaiseStmt
    ) -> bool:
        assert original(graph, catch, raised)
        destination = cfg.BlockId(raised.stmt_id)
        new_edge = cfg.CFGEdge(graph.entry_block, destination, cfg.EdgeChannel.NORMAL)
        altered = replace(
            graph,
            in_edges=graph.in_edges.put(destination, (*graph.preds(destination), new_edge)),
            out_edges=graph.out_edges.put(
                graph.entry_block, (*graph.succs(graph.entry_block), new_edge)
            ),
        )
        checked.add(raised.stmt_id)
        return original(altered, catch, raised)

    monkeypatch.setattr(transfer, "_saved_capture_edge", added_predecessor)
    typed = _observe_typed_exception(
        tmp_path, _SAVED_RERAISE, ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
    )
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == "reraised"
    assert len(checked) == 1 and typed[1]


_LOCAL_METHOD = """def _entry():
    class Service:
        def handle_ping(self): return 7
    service = Service()
    return service.handle_ping()
result = _entry()
"""


def _local_method_session(
    project: Path, source: str, *, refine_branches: bool = True
) -> tuple[SessionOutput, tuple[ir.IRCallStmt, ...]]:
    (project / "fixture.py").write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(
        str(project),
        enable_smt=False,
        enable_backfill=False,
        ai_opts=AbstractInterpOptions(enable_branch_refinement=refine_branches),
    )
    symbols = output.sym_index
    root = next(
        unit
        for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        if unit.qualname == "fixture._entry"
    )
    return output, tuple(stmt for stmt in root.stmts if isinstance(stmt, ir.IRCallStmt))


def test_plain_method_preserves_the_actual_constructor_receiver(tmp_path: Path) -> None:
    source = _LOCAL_METHOD.replace("return 7", "return self")
    output, (allocated, invoked) = _local_method_session(tmp_path, source)
    instance = output.refined_queries.get(allocated.stmt_id)
    result = output.refined_queries.get(invoked.stmt_id)
    assert result is not None and result == instance and result.is_closed_exact()
    (atom,) = result.v_exact
    descriptor = output.intern.get_atom(AtomId(atom))
    assert descriptor.kind is AtomKind.INSTANCE and descriptor.alloc_stmt_id == allocated.stmt_id
    assert type(runpy.run_path(str(tmp_path / "fixture.py"))["result"]).__name__ == "Service"


@pytest.mark.parametrize("refined", (True, False))
def test_literal_branch_preserves_the_real_bound_method_receiver(
    tmp_path: Path, refined: bool
) -> None:
    source = """def _entry():
    class A:
        def run(self): return 1
    class B:
        def run(self): return 2
    target = A() if True else B()
    return target.run()
result = _entry()
"""
    output, (alloc_a, _, called) = _local_method_session(tmp_path, source, refine_branches=refined)
    target = output.call_target_refinements.get(called.stmt_id)
    assert target is not None
    assert bool(target.omega_open) is not refined
    atoms = [output.intern.get_atom(AtomId(atom)) for atom in target.v_exact]
    assert all(atom.kind is AtomKind.BOUND_METHOD for atom in atoms)
    assert {atom.qualname.rsplit(".<locals>.", 1)[-1] for atom in atoms} == (
        {"A.run"} if refined else {"A.run", "B.run"}
    )
    if refined:
        receiver = atoms[0].receiver_atom
        assert receiver is not None
        assert output.intern.get_atom(receiver).alloc_stmt_id == alloc_a.stmt_id
        value = output.refined_queries.get(called.stmt_id)
        assert value is not None and value.is_closed_exact()
        assert {output.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact} == {1}
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == 1


def test_reflective_binding_retains_receiver_but_requires_a_target_slice_for_call(
    tmp_path: Path,
) -> None:
    source = _LOCAL_METHOD.replace(
        "return service.handle_ping()", 'tag = "ping"\n    return getattr(service, "handle_" + tag)'
    )
    output, (allocated, selected) = _local_method_session(tmp_path, source)
    value = output.refined_queries.get(selected.stmt_id)
    assert value is not None and value.is_closed_exact()
    (atom,) = value.v_exact
    target = output.intern.get_atom(AtomId(atom))
    receiver = target.receiver_atom
    assert target.kind is AtomKind.BOUND_METHOD and receiver is not None
    assert output.intern.get_atom(receiver).alloc_stmt_id == allocated.stmt_id
    method = runpy.run_path(str(tmp_path / "fixture.py"))["result"]
    assert method() == 7 and type(method.__self__).__name__ == "Service"

    source = source.replace(
        'getattr(service, "handle_" + tag)', 'getattr(service, "handle_" + tag)()'
    )
    output, (*_, invoked) = _local_method_session(tmp_path, source)
    unresolved = output.refined_queries.get(invoked.stmt_id)
    assert unresolved is not None and unresolved.omega_open
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == 7


@pytest.mark.parametrize(
    "overrides",
    [
        "        def __getattribute__(self, name): return lambda: 42\n",
        "        def __init__(self): self.handle_ping = lambda: 42\n",
    ],
)
def test_reflective_binding_does_not_certify_user_class_hooks(
    tmp_path: Path, overrides: str
) -> None:
    source = _LOCAL_METHOD.replace("        def handle_ping", overrides + "        def handle_ping")
    source = source.replace("service.handle_ping()", 'getattr(service, "handle_ping")()')
    output, (_, selected, invoked) = _local_method_session(tmp_path, source)
    for stmt in (selected, invoked):
        value = output.refined_queries.get(stmt.stmt_id)
        assert value is not None and value.omega_open and not value.v_exact
    assert runpy.run_path(str(tmp_path / "fixture.py"))["result"] == 42


def test_production_widening_sends_the_authentic_loop_source(tmp_path: Path) -> None:
    class LoopPrompt:
        def __init__(self) -> None:
            self.inputs: list[str] = []

        def synthesize_verified_loop(
            self,
            scope: ir.IRScopeUnit,
            header_block: cfg.BlockId,
            loop_source_snippet: str,
            check_fn: Callable[
                [contracts.RelInvProposal],
                tuple[bool, tuple[contracts.LeakageSlotDiff, ...], str],
            ],
        ) -> contracts.RelInvProposal | None:
            self.inputs.append(loop_source_snippet)
            proposal = contracts.RelInvProposal(
                "TypeSub(a, {builtins.int})", "TypeSub(a, {builtins.int})"
            )
            return proposal if check_fn(proposal)[0] else None

    loop = "while test:\n    a = b\n    b = c\n    c = d\n    d = 3\n    test = False"
    (tmp_path / "main.py").write_text(
        "a = 0\nb = 1\nc = 2\nd = 3\ntest = True\n" + loop + "\nconsumer = unresolved()\n",
        encoding="utf-8",
    )
    agent = LoopPrompt()
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_smt=False, loop_summarizer=agent
    )
    assert agent.inputs == [loop]
    assert output.activation_counters.inductive_gate_accepted == 1


@pytest.mark.parametrize(
    ("arguments", "final", "state_limit", "class_name", "expected"),
    [
        ("2", 1, 256, "int", []),
        ("3", 2, 256, "int", [True]),
        ("4", 3, 256, "int", [True]),
        ("6", 5, 256, "int", [True]),
        ("6", 5, 1, "int", []),
        ("6", 5, 256, "str", [False]),
        ("17", 16, 256, "int", []),
        ("2, 7", 6, 256, "int", [True]),
        ("9, 1, -2", 3, 256, "int", [True]),
        ("9, 1, -2", 3, 256, "str", [False]),
    ],
)
def test_widened_range_offers_one_proof_with_both_replay_paths(
    tmp_path: Path,
    arguments: str,
    final: int,
    state_limit: int,
    class_name: str,
    expected: list[bool],
) -> None:
    loop = f"for number in range({arguments}):\n    result = number"
    source = tmp_path / "fixture.py"
    source.write_text(
        f"def _entry():\n    result = 0\n{indent(loop, '    ')}\n"
        "    return result\nanswer = _entry()\n",
        encoding="utf-8",
    )

    class LoopPrompt:
        def __init__(self) -> None:
            self.acceptances: list[bool] = []

        def synthesize_verified_loop(
            self,
            scope: ir.IRScopeUnit,
            header_block: cfg.BlockId,
            loop_source_snippet: str,
            check_fn: Callable[
                [contracts.RelInvProposal],
                tuple[bool, tuple[contracts.LeakageSlotDiff, ...], str],
            ],
        ) -> contracts.RelInvProposal | None:
            assert scope.qualname == "fixture._entry" and loop_source_snippet == loop
            formula = f"TypeSub(result, {{builtins.{class_name}}})"
            proposal = contracts.RelInvProposal(formula, formula)
            accepted, diffs, _ = check_fn(proposal)
            if not accepted:
                assert diffs and diffs[0].obligation == "initiation"
            self.acceptances.append(accepted)
            return proposal if accepted else None

    assert runpy.run_path(str(source))["answer"] == final
    agent = LoopPrompt()
    counters = (
        DemandDrivenOrchestrator()
        .run_project(str(tmp_path), max_local_states=state_limit, loop_summarizer=agent)
        .activation_counters
    )
    assert agent.acceptances == expected
    assert counters.inductive_gate_checked == len(expected)
    assert counters.inductive_gate_accepted == sum(expected)


def _run_range_frame_certificate(root: Path, arguments: str = "6"):
    formula = "TypeSub(result, {builtins.int})"
    response = json.dumps({"header_inv": formula, "post_summary": formula})
    provider = DeterministicMockLLMClient({f"for number in range({arguments})": response})
    cache = SQLiteResponseCache(":memory:")
    try:
        agent = CertSynthAgent(
            provider, PriorityTokenBudgetLedger(), cache, "deterministic-mock", 0
        )
        return DemandDrivenOrchestrator().run_project(str(root), loop_summarizer=agent)
    finally:
        cache.close()


@pytest.mark.parametrize(
    ("preamble", "admitted"),
    [
        ("", True),
        ("def _unused(): return 41\n", True),
        ("def _unused(): return 41\ndef _unused2(): return 'inert'\n", True),
        ("def _unused(): return len(())\n", False),
        ("def unused(): return 41\n", False),
    ],
)
@pytest.mark.parametrize(("arguments", "expected"), [("6", 5), ("2, 7", 6), ("9, 1, -2", 3)])
def test_range_frame_authenticates_only_private_inert_siblings(
    tmp_path: Path,
    preamble: str,
    admitted: bool,
    arguments: str,
    expected: int,
) -> None:
    source = tmp_path / "fixture.py"
    source.write_text(
        preamble + "def _entry():\n    result = 0\n"
        f"    for number in range({arguments}):\n        result = number\n"
        "    return result\nanswer = _entry()\n",
        encoding="utf-8",
    )
    assert runpy.run_path(str(source))["answer"] == expected
    output = _run_range_frame_certificate(tmp_path, arguments)
    counters = output.activation_counters
    assert counters.inductive_gate_checked == counters.inductive_gate_accepted == int(admitted)
    assert bool(output.backfill_records) is admitted
    assert counters.mode_b_producer_redirects == int(admitted)


@pytest.mark.parametrize("entry_expr", ["_entry(value)", "globals()['_entry'](value)"])
@pytest.mark.parametrize(
    ("arguments", "bounds", "expected"),
    [("6", (6,), 5), ("9, 1, -2", (9, 1, -2), 3)],
)
def test_range_frame_declines_real_reentry_and_native_result_publication(
    tmp_path: Path,
    entry_expr: str,
    arguments: str,
    bounds: tuple[int, ...],
    expected: int,
) -> None:
    source = tmp_path / "fixture.py"
    source.write_text(
        "def _entry(value):\n    iter(value)\n    result = 0\n"
        f"    for number in range({arguments}):\n        result = number\n"
        "    return next(iter(range(0)), result)\n"
        f"def public(value):\n    return {entry_expr}\n"
        'answer = _entry("known")\n',
        encoding="utf-8",
    )
    native = runpy.run_path(str(source))
    assert native["answer"] == expected
    public = native["public"]
    effects: list[str] = []

    class Outside:
        def __iter__(self) -> Iterator[None]:
            effects.append("iter")
            public.__globals__["range"] = lambda *args: (
                ("rebound",) if args == bounds else range(*args)
            )
            return iter(())

    assert public(Outside()) == "rebound" and effects == ["iter"]
    output = _run_range_frame_certificate(tmp_path, arguments)
    counters = output.activation_counters
    assert counters.inductive_gate_checked == counters.inductive_gate_accepted == 0
    assert not output.backfill_records and not output.mode_a_overlays
    assert counters.mode_b_producer_redirects == 0
    scope = next(
        unit
        for sid in output.sym_index.scope_ids_in_project()
        if (unit := output.sym_index.get_scope_unit(sid)).qualname == "fixture._entry"
    )
    for stmt in scope.stmts:
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var in ("range", "next"):
            summary = output.refined_queries.get(stmt.stmt_id)
            assert summary is not None and summary.omega_open
            assert all(
                output.intern.get_atom(AtomId(atom)).const_val == 0 for atom in summary.v_exact
            )
    returned = [
        row
        for row in TypeInferenceClient().extract_project_types(output)
        if row.lexical_scope in ("_entry", "public") and row.var_location == "<return>"
    ]
    assert len(returned) == 2 and all(row.has_open_boundary for row in returned)


def _list_step_fixture(
    *,
    options: AbstractInterpOptions | None = None,
) -> tuple[_Transfer, ir.IRScopeUnit, ls.LocalExecState, ops.IRAugAssign, ir.IRStoreSubscr]:
    append = ops.IRAugAssign(
        cfg.StmtId(7), SPAN, "result", ops.BinOpKind.ADD, "accumulator", "payload"
    )
    overwrite = ir.IRStoreSubscr(cfg.StmtId(8), SPAN, "alias", "index", "replacement")
    scope = _scope(
        ir.IRAssignConst(cfg.StmtId(1), SPAN, "index", ir.LiteralKind.INT, 0),
        ir.IRAssignConst(cfg.StmtId(2), SPAN, "item", ir.LiteralKind.INT, 17),
        ir.IRAssignConst(cfg.StmtId(3), SPAN, "replacement", ir.LiteralKind.INT, 47),
        ir.IRAllocObj(cfg.StmtId(4), SPAN, "accumulator", "list"),
        ir.IRCopyVar(cfg.StmtId(5), SPAN, "alias", "accumulator"),
        ir.IRAllocObj(cfg.StmtId(6), SPAN, "payload", "tuple", ("item",)),
        append,
        overwrite,
    )
    intern = SessionInternTable()
    machine = _Transfer(
        intern, ConstantQuotientNormalizer(intern), options=options or AbstractInterpOptions()
    )
    state = _empty()
    for stmt in scope.stmts[:6]:
        state, effect = machine.transfer(state, scope, stmt)
        assert not effect
    return machine, scope, state, append, overwrite


def test_native_list_inplace_add_commits_in_order_to_the_original_owner() -> None:
    machine, scope, before, append, overwrite = _list_step_fixture()
    owner_value = machine.read(before, scope, "accumulator", append.stmt_id)
    owner = ls._unique_exact(owner_value)
    assert owner is not None
    once, effect = machine.transfer(before, scope, append)
    assert not effect and once.alloc_counts.get(owner) is ls.AllocCount.ONE
    assert machine.read(once, scope, "result", append.stmt_id) == owner_value
    assert machine.read(once, scope, "alias", append.stmt_id) == owner_value
    twice, effect = machine.transfer(once, scope, append)
    assert not effect and twice.alloc_counts.get(owner) is ls.AllocCount.ONE
    assert twice.tuple_map.get(owner) == TupleDisjVal((TupleExact((machine._literal(17),) * 2),))
    first = ls.FieldSlotKey(owner, "const_key", "0")
    second = ls.FieldSlotKey(owner, "const_key", "1")
    event = ImmutableSet.singleton(ls.WriteEventId(append.stmt_id))
    assert (
        twice.heap_ver_map.get(first)
        == twice.heap_ver_map.get(second)
        == (machine._literal(17), event)
    )
    replaced, effect = machine.transfer(twice, scope, overwrite)
    assert not effect
    changed = ImmutableSet.singleton(ls.WriteEventId(overwrite.stmt_id))
    assert replaced.heap_ver_map.get(first) == (machine._literal(47), changed)
    assert replaced.heap_ver_map.get(second) == (machine._literal(17), event)
    probe = ir.IRLoadSubscr(cfg.StmtId(9), SPAN, "probe", "alias", "index")
    loaded, effect = machine.transfer(replaced, scope, probe)
    assert not effect and machine.read(loaded, scope, "probe", probe.stmt_id) == machine._literal(
        47
    )


def test_native_list_empty_append_has_no_mutation_and_oob_store_is_typed() -> None:
    machine, scope, before, append, overwrite = _list_step_fixture()
    allocation = ir.IRAllocObj(cfg.StmtId(9), SPAN, "payload", "tuple")
    empty_payload, effect = machine.transfer(before, scope, allocation)
    assert not effect
    unchanged, effect = machine.transfer(empty_payload, scope, append)
    assert not effect
    assert unchanged.alloc_counts == empty_payload.alloc_counts
    assert unchanged.heap_ver_map == empty_payload.heap_ver_map and not machine.writes
    assert machine.read(unchanged, scope, "result", append.stmt_id) == machine.read(
        before, scope, "alias", append.stmt_id
    )
    failed, effect = machine.transfer(unchanged, scope, overwrite)
    assert failed == unchanged and isinstance(effect, _Raised)
    assert not effect.has_normal and effect.builtin and effect.committed is None
    assert effect.value == machine._error_value(frozenset({"IndexError"}), overwrite.stmt_id)
    assert not machine.writes


@pytest.mark.parametrize("lose_fact", [False, True])
def test_native_list_store_cannot_invent_presence_after_control_flow_merge(lose_fact: bool) -> None:
    machine, scope, before, append, overwrite = _list_step_fixture()
    owner = ls._unique_exact(machine.read(before, scope, "alias", append.stmt_id))
    assert owner is not None
    added, effect = machine.transfer(before, scope, append)
    assert not effect
    if lose_fact:
        before = replace(before, tuple_map=before.tuple_map.remove(owner))
    joined = ls.join_local_states(before, added, machine.norm, opts=machine.options)
    assert joined is not None
    changed, effect = machine.transfer(joined, scope, overwrite)
    assert ls.WriteEventId(overwrite.stmt_id) in machine.writes
    if lose_fact:
        assert effect is True and changed.alloc_counts.get(owner) is ls.AllocCount.OMEGA
        assert not changed.tuple_map.get(owner)
    else:
        assert isinstance(effect, _Raised) and effect.has_normal and effect.committed is None
        original = joined.tuple_map.get(owner)
        assert original == TupleDisjVal((TupleExact(()), TupleExact((machine._literal(17),))))
        assert changed.tuple_map.get(owner) == TupleDisjVal((TupleExact((machine._literal(47),)),))


def test_native_list_extent_is_not_reused_after_opaque_callback_or_narrowing() -> None:
    machine, scope, before, append, overwrite = _list_step_fixture()
    owner = ls._unique_exact(machine.read(before, scope, "alias", append.stmt_id))
    assert owner is not None
    added, effect = machine.transfer(before, scope, append)
    assert not effect
    call = ir.IRCallStmt(cfg.StmtId(9), SPAN, None, "unknown_callback", (("alias", False),), ())
    escaped, effect = machine.transfer(added, scope, call)
    assert effect is True and escaped.alloc_counts.get(owner) is ls.AllocCount.OMEGA
    narrowed = ls.narrow_local_states(escaped, added, machine.norm, opts=machine.options)
    assert narrowed.alloc_counts.get(owner) is ls.AllocCount.OMEGA
    probe = ir.IRLoadSubscr(cfg.StmtId(10), SPAN, "probe", "alias", "index")
    loaded, effect = machine.transfer(narrowed, scope, probe)
    assert (
        effect is True and not machine.read(loaded, scope, "probe", probe.stmt_id).is_closed_exact()
    )
    changed, effect = machine.transfer(narrowed, scope, overwrite)
    assert effect is True and changed.alloc_counts.get(owner) is ls.AllocCount.OMEGA


@pytest.mark.parametrize(
    ("expression", "expected", "committed"),
    [("box[0] += (17,)", 17, True), ("acc += (1 // 0,)", 71, False)],
)
def test_source_list_writes_follow_the_actual_exception_order(
    tmp_path: Path, expression: str, expected: int, committed: bool
) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "def _entry():\n"
        "    acc = []\n"
        "    alias = acc\n"
        "    box = (alias,)\n"
        "    try:\n"
        f"        {expression}\n"
        "    except (TypeError, ZeroDivisionError):\n"
        "        return alias[0] if alias else 71\n"
        "    return 999\n"
        "observed = _entry()\n",
        encoding="utf-8",
    )
    assert runpy.run_path(str(path))["observed"] == expected
    session, scope, _, summary = _interpret_authored_dict_read(tmp_path, "return alias[0]")
    (operation,) = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRAugAssign))
    write = ls.WriteEventId(operation.stmt_id)
    exceptions = [branch for branch in summary.branch_summaries if branch.exit_channel == "Exc"]
    assert exceptions
    if committed:
        assert summary.visible_write_events == {write}
        for branch in exceptions:
            alias = branch.out_state.env_map.get((scope.scope_id, "alias"))
            assert alias is not None
            owner = ls._unique_exact(alias)
            assert owner is not None
            field = ls.FieldSlotKey(owner, "const_key", "0")
            entry = branch.out_state.heap_ver_map.get(field)
            assert entry is not None and entry[1].contains(write)
            (atom,) = entry[0].v_exact
            assert session.intern.get_atom(AtomId(atom)).const_val == expected
    else:
        assert not summary.visible_write_events
        assert all(not branch.out_state.heap_ver_map for branch in exceptions)


def test_native_list_store_releases_an_unknown_old_item_on_the_weak_path() -> None:
    machine, scope, before, append, overwrite = _list_step_fixture()
    old = machine._instance_atom("fixture.PossiblyFinalizing", cfg.StmtId(21))
    before = machine.write(before, scope, "item", ProductLatticeVal.from_exact_atom(old))
    before, effect = machine.transfer(
        before, scope, ir.IRAllocObj(cfg.StmtId(22), SPAN, "payload", "tuple", ("item",))
    )
    assert not effect
    added, effect = machine.transfer(before, scope, append)
    assert not effect
    owner = ls._unique_exact(machine.read(added, scope, "alias", append.stmt_id))
    assert owner is not None and added.alloc_counts.get(owner) is ls.AllocCount.ONE
    overwritten, effect = machine.transfer(added, scope, overwrite)
    assert effect is True and overwritten.alloc_counts.get(owner) is ls.AllocCount.OMEGA
    wildcard = overwritten.heap_ver_map.get(ls.FieldSlotKey(owner, "any_key", "*"))
    assert wildcard is not None and not wildcard[0].is_closed_exact()


def test_source_list_extension_by_a_raising_iterator_keeps_partial_writes_open(
    tmp_path: Path,
) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "class Partial:\n"
        "    def __iter__(self):\n"
        "        yield 17\n"
        "        raise ValueError\n"
        "def _entry():\n"
        "    acc = []\n"
        "    alias = acc\n"
        "    try:\n"
        "        acc += Partial()\n"
        "    except ValueError:\n"
        "        return alias[0]\n"
        "observed = _entry()\n",
        encoding="utf-8",
    )
    assert runpy.run_path(str(path))["observed"] == 17
    _, scope, _, summary = _interpret_authored_dict_read(tmp_path, "return alias[0]")
    (operation,) = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRAugAssign))
    event = ls.WriteEventId(operation.stmt_id)
    assert event in summary.visible_write_events
    assert not summary.target_slot_val.is_closed_exact()
    assert any(
        field.key_kind == "any_key" and events.contains(event) and not value.is_closed_exact()
        for branch in summary.branch_summaries
        if branch.exit_channel == "Exc"
        for field, (value, events) in branch.out_state.heap_ver_map.items()
    )


@pytest.mark.parametrize("max_alts", [1, 4])
def test_native_list_negative_write_keeps_each_possible_position(max_alts: int) -> None:
    options = AbstractInterpOptions(max_tuple_alts=max_alts)
    machine, scope, before, append, overwrite = _list_step_fixture(options=options)
    before = machine.write(before, scope, "index", machine._literal(-1))
    once, effect = machine.transfer(before, scope, append)
    assert not effect
    twice, effect = machine.transfer(once, scope, append)
    assert not effect
    joined = ls.join_local_states(once, twice, machine.norm, opts=machine.options)
    assert joined is not None
    owner = ls._unique_exact(machine.read(joined, scope, "alias", append.stmt_id))
    assert owner is not None
    changed, effect = machine.transfer(joined, scope, overwrite)
    wildcard = changed.heap_ver_map.get(ls.FieldSlotKey(owner, "any_key", "*"))
    assert wildcard is not None and wildcard[1].contains(ls.WriteEventId(overwrite.stmt_id))
    if max_alts == 1:
        assert effect is True and changed.alloc_counts.get(owner) is ls.AllocCount.OMEGA
        assert not wildcard[0].is_closed_exact()
    else:
        assert not effect and changed.alloc_counts.get(owner) is ls.AllocCount.ONE
        assert wildcard[0] == machine._literal(47)
        probe = ir.IRLoadSubscr(cfg.StmtId(9), SPAN, "probe", "alias", "index")
        loaded, effect = machine.transfer(changed, scope, probe)
        assert not effect
        assert machine.read(loaded, scope, "probe", probe.stmt_id) == machine._literal(47)


@pytest.mark.parametrize(
    ("body", "expected", "mutated"),
    [
        ("result = acc.append(17)", 17, "alias"),
        ("method = acc.append\n    acc = [89]\n    result = method(17)", 17, "alias"),
        ("other = []\n    result = other.append(17)", 13, "other"),
    ],
)
def test_source_native_append_records_the_proved_bound_receiver(
    tmp_path: Path, body: str, expected: int, mutated: str
) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "def _entry():\n"
        "    acc = [13]\n"
        "    alias = acc\n"
        f"    {body}\n"
        f"    return alias[{0 if mutated == 'other' else 1}]\n"
        "observed = _entry()\n",
        encoding="utf-8",
    )
    assert runpy.run_path(str(path))["observed"] == expected
    session, scope, _, summary = _interpret_authored_dict_read(tmp_path, "return alias[")
    (call,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    assert summary.target_slot_val.is_closed_exact()
    (atom,) = summary.target_slot_val.v_exact
    assert session.intern.get_atom(AtomId(atom)).const_val == expected
    assert summary.visible_write_events == {ls.WriteEventId(call.stmt_id)}
    (branch,) = tuple(item for item in summary.branch_summaries if item.exit_channel == "Norm")
    env = branch.out_state.env_map
    assert env.get((scope.scope_id, "result")) == ProductLatticeVal.from_exact_atom(NONE_ATOM_ID)
    receiver = env.get((scope.scope_id, mutated))
    assert receiver is not None
    owner = ls._unique_exact(receiver)
    assert owner is not None and branch.out_state.alloc_counts.get(owner) is ls.AllocCount.ONE
    ((field, (value, events)),) = branch.out_state.heap_ver_map.items()
    assert field == ls.FieldSlotKey(owner, "const_key", "0" if mutated == "other" else "1")
    (item,) = value.v_exact
    assert session.intern.get_atom(AtomId(item)).const_val == 17
    assert value.is_closed_exact() and events.contains(ls.WriteEventId(call.stmt_id))


@pytest.mark.parametrize("arguments", ["", "17, 29", "item=17"])
def test_native_append_wrong_arity_leaves_its_receiver_unchanged(
    tmp_path: Path, arguments: str
) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "def _entry():\n"
        "    acc = [13]\n"
        "    alias = acc\n"
        "    try:\n"
        f"        acc.append({arguments})\n"
        "    except TypeError:\n"
        "        return alias[0]\n"
        "    return 71\n"
        "observed = _entry()\n",
        encoding="utf-8",
    )
    assert runpy.run_path(str(path))["observed"] == 13
    session, scope, _, summary = _interpret_authored_dict_read(tmp_path, "return alias[0]")
    assert not summary.visible_write_events
    assert all(not branch.out_state.heap_ver_map for branch in summary.branch_summaries)
    options = AbstractInterpOptions()
    machine = _Transfer(
        session.intern, session.norm, session.sym_index, session.pt_solver, options=options
    )
    state = _empty()
    for stmt in scope.stmts:
        if isinstance(stmt, ir.IRCatchExc):
            continue
        before = state
        state, effect = machine.transfer(state, scope, stmt)
        if isinstance(stmt, ir.IRCallStmt):
            assert isinstance(effect, _Raised) and effect.builtin and not effect.has_normal
            assert state == before
            assert effect.value == machine._error_value(frozenset({"TypeError"}), stmt.stmt_id)
            break
        assert not effect
    else:
        pytest.fail("native append call is missing from the compiled fixture")


def test_native_append_rejects_unproved_bound_method_descriptors(tmp_path: Path) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "def _entry():\n"
        "    acc = []\n"
        "    other = []\n"
        "    first = acc.append\n"
        "    second = other.append\n"
        "    first(17)\n"
        "    return acc[0]\n"
        "observed = _entry()\n",
        encoding="utf-8",
    )
    session, scope, _, _ = _interpret_authored_dict_read(tmp_path, "return acc[0]")
    machine = _Transfer(session.intern, session.norm, session.sym_index, session.pt_solver)
    (call,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    state = _empty()
    for stmt in scope.stmts:
        if stmt is call:
            break
        state, effect = machine.transfer(state, scope, stmt)
        assert not effect
    first, second = (machine.read(state, scope, name, call.stmt_id) for name in ("first", "second"))
    first_method, second_method = (
        machine.intern.get_atom(AtomId(next(iter(value.v_exact)))) for value in (first, second)
    )
    global_slot = session.intern.intern_slot(make_var_slot_desc(scope.scope_id, "first"))
    borrowed = session.pt_solver.get_slot_val(global_slot)
    wrong_site = replace(first_method, alloc_stmt_id=second_method.alloc_stmt_id)
    guessed = ProductLatticeVal.from_exact_atom(machine.intern.intern_atom(wrong_site))
    opened = first.join(machine.opened(call.stmt_id), machine.norm)
    for incoming in (borrowed, guessed, opened, first.join(second, machine.norm)):
        changed = machine.write(state, scope, call.func_var, incoming)
        after, effect = machine.transfer(changed, scope, call)
        assert effect is True and not after.heap_ver_map and not machine.writes
    ((argument, starred),) = call.pos_args
    assert not starred
    absent = machine.write(state, scope, argument, ProductLatticeVal.bottom())
    after, effect = machine.transfer(absent, scope, call)
    assert effect is True and not after.heap_ver_map and not machine.writes
    after, effect = machine.transfer(state, scope, call)
    assert not effect and ls.WriteEventId(call.stmt_id) in machine.writes


def test_native_append_declines_after_argument_evaluation_reenters_python(tmp_path: Path) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "def item(target):\n"
        "    target.append(99)\n"
        "    return 17\n"
        "def _entry():\n"
        "    acc = []\n"
        "    alias = acc\n"
        "    acc.append(item(acc))\n"
        "    return alias[1]\n"
        "observed = _entry()\n",
        encoding="utf-8",
    )
    assert runpy.run_path(str(path))["observed"] == 17
    session, scope, _, summary = _interpret_authored_dict_read(tmp_path, "return alias[1]")
    assert not summary.visible_write_events
    assert not summary.target_slot_val.is_closed_exact()
    machine = _Transfer(session.intern, session.norm, session.sym_index, session.pt_solver)
    (load,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadAttr))
    item, append = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    state = _empty()
    for stmt in scope.stmts:
        if stmt is item:
            break
        state, effect = machine.transfer(state, scope, stmt)
        assert not effect
    receiver = ls._unique_exact(machine.read(state, scope, load.base_var, load.stmt_id))
    assert receiver is not None and state.alloc_counts.get(receiver) is ls.AllocCount.ONE
    method = machine.read(state, scope, load.target, load.stmt_id)
    assert ls._unique_exact(method) is not None
    escaped, effect = machine.transfer(state, scope, item)
    assert effect is True and escaped.alloc_counts.get(receiver) is ls.AllocCount.OMEGA
    assert machine.read(escaped, scope, append.func_var, append.stmt_id) == method
    after, effect = machine.transfer(escaped, scope, append)
    assert effect is True and not after.heap_ver_map and not machine.writes


@pytest.mark.parametrize(
    ("override", "expected"),
    [(True, 29), (False, 17)],
)
def test_source_append_does_not_commit_an_open_or_overriding_receiver(
    tmp_path: Path, override: bool, expected: int
) -> None:
    prefix = "class Variant(list):\n    def append(self, value):\n        super().append(29)\n"
    receiver = "acc = Variant()" if override else "acc = eval('[]')"
    path = tmp_path / "fixture.py"
    path.write_text(
        prefix + "def _entry():\n"
        f"    {receiver}\n"
        "    acc.append(17)\n"
        "    return acc[0]\n"
        "observed = _entry()\n",
        encoding="utf-8",
    )
    assert runpy.run_path(str(path))["observed"] == expected
    session, scope, _, summary = _interpret_authored_dict_read(tmp_path, "return acc[0]")
    (call,) = (
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.target is None
    )
    assert ls.WriteEventId(call.stmt_id) not in summary.visible_write_events
    value = summary.target_slot_val
    observed = {session.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact}
    assert not value.is_closed_exact() or observed == {expected}


def test_string_format_requires_a_real_load_for_the_captured_receiver(tmp_path: Path) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "def _entry():\n"
        "    template = 'tag_{}'\n"
        "    saved = template.format\n"
        "    name = 'door'\n"
        "    out = saved(name)\n"
        "    return (out,)[0]\n"
        "observed = _entry()\n",
        encoding="utf-8",
    )
    assert runpy.run_path(str(path))["observed"] == "tag_door"
    session, scope, _, _ = _interpret_authored_dict_read(tmp_path, "return (out,)")
    machine = _Transfer(session.intern, session.norm, session.sym_index, session.pt_solver)
    (load,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadAttr))
    (call,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    blank = _empty()
    for stmt in scope.stmts:
        if stmt is call:
            break
        if stmt is not load:
            blank, effect = machine.transfer(blank, scope, stmt)
            assert not effect

    detached, effect = machine.transfer(blank, scope, replace(load))
    assert effect is True and not machine.read(detached, scope, load.target, load.stmt_id).v_exact
    owner = ls._unique_exact(machine._literal("tag_{}"))
    assert owner is not None
    descriptor = AtomDescriptor(
        AtomKind.BUILTIN_FUNC, "builtins.str.format", load.stmt_id, receiver_atom=owner
    )
    forged = ProductLatticeVal.from_exact_atom(machine.intern.intern_atom(descriptor))
    injected = machine.write(blank, scope, call.func_var, forged)
    after, effect = machine.transfer(injected, scope, call)
    assert effect is True and not machine.read(after, scope, call.target, call.stmt_id).v_exact

    loaded, effect = machine.transfer(blank, scope, load)
    assert not effect and machine.read(loaded, scope, call.func_var, call.stmt_id) == forged
    local, effect = machine.transfer(loaded, scope, call)
    assert not effect
    assert machine.read(local, scope, call.target, call.stmt_id) == machine._literal("tag_door")
    other = ls._unique_exact(machine._literal("unwitnessed_{}"))
    assert other is not None
    mixed = machine.write(
        loaded, scope, call.func_var, forged.join(machine.opened(call.stmt_id), machine.norm)
    )
    spoof = machine.intern.intern_atom(replace(descriptor, receiver_atom=other))
    wrong = machine.write(loaded, scope, call.func_var, ProductLatticeVal.from_exact_atom(spoof))
    for state in (wrong, mixed):
        after, effect = machine.transfer(state, scope, call)
        assert effect is True and not machine.read(after, scope, call.target, call.stmt_id).v_exact


def test_string_format_missing_operand_has_only_typed_exception_channel(tmp_path: Path) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "def _entry():\n"
        "    before = 'preserved'\n"
        "    try:\n"
        "        before = 'tag_{}'.format()\n"
        "    except IndexError:\n"
        "        return (before,)[0]\n"
        "    return 'unreachable'\n"
        "observed = _entry()\n",
        encoding="utf-8",
    )
    assert runpy.run_path(str(path))["observed"] == "preserved"
    session, scope, _, result = _interpret_authored_dict_read(tmp_path, "return (before,)")
    (call,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    options = AbstractInterpOptions()
    machine = _Transfer(
        session.intern,
        session.norm,
        session.sym_index,
        session.pt_solver,
        options=options,
        strict_frame=True,
    )
    state = _empty()
    for stmt in scope.stmts:
        if stmt is call:
            break
        state, effect = machine.transfer(state, scope, stmt)
        assert not effect
    after, effect = machine.transfer(state, scope, call)
    assert after == state and not machine.writes
    assert isinstance(effect, _Raised) and effect.builtin and not effect.has_normal
    assert effect.value == machine._error_value(frozenset({"IndexError"}), call.stmt_id)
    assert not result.visible_write_events
    (handled,) = (branch for branch in result.branch_summaries if branch.exit_channel == "Norm")
    assert handled.return_val == machine._literal("preserved")


def test_string_format_does_not_certify_a_rebound_global_receiver(tmp_path: Path) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "template = 'wrong_{}'\n"
        "def change():\n"
        "    global template\n"
        "    template = 'actual_{}'\n"
        "def _entry():\n"
        "    change()\n"
        "    saved = template.format\n"
        "    out = saved('door')\n"
        "    return (out,)[0]\n"
        "observed = _entry()\n",
        encoding="utf-8",
    )
    assert runpy.run_path(str(path))["observed"] == "actual_door"
    session, _, _, summary = _interpret_authored_dict_read(tmp_path, "return (out,)")
    inexact = summary.target_slot_val
    assert inexact.omega_open
    assert not any(
        session.intern.get_atom(AtomId(atom)).const_val == "wrong_door" for atom in inexact.v_exact
    )


@pytest.mark.parametrize("prefer_c_hamt", (False, True))
def test_native_entry_frame_keeps_order_ports_backends_and_foreign_fallback(
    prefer_c_hamt: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = cfg.StmtId(7)
    scope = replace(
        _scope(ir.IRReturnStmt(site, SPAN, None)),
        local_vars=frozenset({"b", "A", "global_name"}),
        global_vars=frozenset({"global_name"}),
    )
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    machine = _Transfer(intern, norm)
    graph = _view(scope, ()).cfg
    flow = _Flow(machine, scope, graph, _query(7, 1), make_var_slot_desc(SID, "b"), None, 8)
    blank = replace(_empty(), env_map=ImmutableMap.empty(prefer_c_hamt))

    seeded = _native_entry_frame(flow, blank)
    plain = machine.fresh_frame(blank, scope, site)
    assert seeded == plain and seeded is not None
    assert seeded.env_map.keys() == ((SID, "A"), (SID, "b"))
    assert seeded.env_map.backend_kind() is plain.env_map.backend_kind()
    first, second = (value for _, value in seeded.env_map.items())
    assert first is second
    assert {intern.get_port(PortId(port)) for port in first.omega_open} == {
        OpenBoundaryPort(OpenPortKind.UNBOUND_LOCAL, site)
    }
    assert not first.v_exact and not first.v_heur
    assert _native_entry_frame(flow, seeded) is None

    class ForeignName(str):
        pass

    foreign_scope = replace(scope, local_vars=frozenset({ForeignName("foreign")}))
    assert _native_entry_frame(replace(flow, scope=foreign_scope), blank) is None
    original = norm.normalize_atoms
    monkeypatch.setattr(norm, "normalize_atoms", lambda atoms: original(atoms))
    assert _native_entry_frame(flow, blank) is None


@pytest.mark.parametrize("signed", [False, True])
@pytest.mark.parametrize("supports_projection", [True, False])
def test_recorded_attribute_projection_preserves_exact_root_demands(
    tmp_path: Path, supports_projection: bool, signed: bool
) -> None:
    """Use actual compiled roots and a live provider, then reject stale authority."""
    source = """def _entry():
    alpha_text = 'alpha={}'
    beta_text = 'beta={}'
    alpha = alpha_text.format
    beta = beta_text.format
    return alpha, beta

first, second = _entry()
result = first(17), second(31)
"""
    if signed:
        branch = """    flag = None
    if flag is None:
        path = 31
    else:
        absent = 37
"""
        source = source.replace("    alpha_text =", branch + "    alpha_text =")
    module = tmp_path / "fixture.py"
    module.write_text(source)
    observed = runpy.run_path(str(module))
    assert observed["result"] == ("alpha=17", "beta=31")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    solver, symbols, intern = output.pt_solver, output.sym_index, output.intern
    scope = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == "fixture._entry"
    )
    one, two = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadAttr))
    slicer = MethodSafeBackwardSlicer(symbols, symbols.statement_owner_snapshot)
    anchors = tuple(intern.intern_slot(make_anchor_slot_desc(stmt.stmt_id)) for stmt in (one, two))
    cuts = tuple(
        slicer.extract_slice(scope.scope_id, stmt.stmt_id, anchor, symbols, solver, intern)
        for stmt, anchor in zip((one, two), anchors, strict=True)
    )
    revision = solver.settled_publication()
    checks: list[tuple[PortId, ...]] = []

    def verify(
        primary: contracts.PointsToGraphView,
        current: contracts.PointsToGraphView,
        markers: tuple[PortId, ...],
    ) -> bool:
        checks.append(markers)
        return (
            supports_projection
            and primary is current is solver
            and revision is not None
            and solver.settled_publication() is revision
        )

    engine = LocalAbstractInterpreter()
    observations = AttributeObservations(frozenset({two.stmt_id}), verify)
    primary_telemetry = InMemoryTelemetryRecorder()
    primary = engine.interpret_slice(
        cuts[0],
        anchors[0],
        symbols,
        solver,
        intern,
        output.norm,
        telemetry=primary_telemetry,
        attribute_observations=observations,
    )
    assert primary == engine.interpret_slice(
        cuts[0], anchors[0], symbols, solver, intern, output.norm
    )
    assert [event.event_name for event in primary_telemetry.events()] == ["root_fixpoint"]
    if signed and supports_projection:
        before_ports = tuple(intern._ports)

        def reject(summary: SliceRefinementSummary) -> bool:
            assert summary.target_slot_val.is_closed_exact()
            return False

        assert (
            engine.project_attribute_observation(
                observations, cuts[1], anchors[1], solver, accept=reject
            )
            is None
        )
        assert tuple(intern._ports) == before_ports
        assert len(checks) == 2
        checks.pop()

        def register_unrelated_port(summary: SliceRefinementSummary) -> bool:
            assert summary.target_slot_val.is_closed_exact()
            origin = OpenBoundaryPort(OpenPortKind.DYNAMIC_EVAL, two.stmt_id)
            assert intern.intern_port(origin) == len(before_ports)
            return True

        assert (
            engine.project_attribute_observation(
                observations, cuts[1], anchors[1], solver, accept=register_unrelated_port
            )
            is None
        )
        assert len(intern._ports) == len(before_ports) + 1
        assert OpenBoundaryPort(OpenPortKind.UNBOUND_LOCAL, two.stmt_id) not in intern._port_map
        del checks[1:]
    alternate = engine.project_attribute_observation(observations, cuts[1], anchors[1], solver)
    if signed:
        assert len(checks[0]) == 1
        old = checks[0][0]
        assert intern.get_port(old) == OpenBoundaryPort(OpenPortKind.UNBOUND_LOCAL, one.stmt_id)
    else:
        assert checks[0] == ()
    if not supports_projection:
        assert alternate is None and len(checks) == 1
        return
    if signed:
        assert len(checks) == 3 and checks[1] == checks[2]
        assert len(checks[2]) == 2 and checks[2][0] == old
        new = checks[2][1]
        assert intern.get_port(new) == OpenBoundaryPort(OpenPortKind.UNBOUND_LOCAL, two.stmt_id)
        assert alternate is not None
        assert any(
            value.omega_open.contains(new)
            for branch in alternate.branch_summaries
            for _, value in branch.out_state.env_map.items()
        )
    else:
        assert checks == [(), (), ()]
    assert alternate == engine.interpret_slice(
        cuts[1], anchors[1], symbols, solver, intern, output.norm
    )
    assert alternate is not None and alternate.target_slot_val.is_closed_exact()
    for summary, text in ((primary, "alpha={}"), (alternate, "beta={}")):
        (method_id,) = summary.target_slot_val.v_exact
        method = intern.get_atom(AtomId(method_id))
        assert method.receiver_atom is not None
        assert intern.get_atom(method.receiver_atom).const_val == text
    assert engine.project_attribute_observation(observations, cuts[1], anchors[0], solver) is None
    assert (
        engine.project_attribute_observation(
            observations,
            replace(cuts[1], truncated_boundary_slots=(anchors[1],)),
            anchors[1],
            solver,
        )
        is None
    )

    solver.add_base_fact(anchors[1], _value(intern, "new-public-fact"), intern.alloc_cert_id())
    solver.solve_to_fixpoint()
    assert solver.settled_publication() is not revision
    assert engine.project_attribute_observation(observations, cuts[1], anchors[1], solver) is None


@pytest.mark.parametrize(
    ("mode", "closed_receiver", "expected_projection"),
    [
        (TracePartitionMode.HEURISTIC_FIXED, False, True),
        (TracePartitionMode.HEURISTIC_FIXED, True, False),
        (TracePartitionMode.UNPARTITIONED, True, True),
        (TracePartitionMode.GALOIS_STRAT_GUIDED, True, False),
    ],
)
def test_subscript_projection_uses_the_effective_native_trace_key(
    tmp_path: Path, mode: TracePartitionMode, closed_receiver: bool, expected_projection: bool
) -> None:
    """A separate receiver may change the worklist key even within one CFG."""
    rows = "    rows = (17, 31)\n" if closed_receiver else ""
    source = (
        "def _entry(unrelated, rows):\n"
        "    template = '{}check'\n"
        "    render = template.format\n"
        f"{rows}"
        "    item = rows[0]\n"
        "    return item\n"
        "\n"
        "def authored():\n"
        "    return _entry(None, (17, 31))\n"
    )
    if closed_receiver:
        source = source.replace("def _entry(unrelated, rows):", "def _entry():").replace(
            "_entry(None, (17, 31))", "_entry()"
        )
    module = tmp_path / "fixture.py"
    module.write_text(source)
    native = runpy.run_path(str(module))["authored"]
    assert native() == 17
    session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, solver, intern = session.sym_index, session.pt_solver, session.intern
    scope = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == "fixture._entry"
    )
    (attr,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadAttr))
    (read,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadSubscr))
    slicer = MethodSafeBackwardSlicer(symbols, symbols.statement_owner_snapshot)
    anchors = tuple(
        intern.intern_slot(make_anchor_slot_desc(stmt.stmt_id)) for stmt in (attr, read)
    )
    cuts = tuple(
        slicer.extract_slice(scope.scope_id, stmt.stmt_id, anchor, symbols, solver, intern)
        for stmt, anchor in zip((attr, read), anchors, strict=True)
    )
    revision = solver.settled_publication()

    def verify(
        primary: contracts.PointsToGraphView,
        current: contracts.PointsToGraphView,
        markers: tuple[PortId, ...],
    ) -> bool:
        return (
            primary is current is solver
            and revision is not None
            and solver.settled_publication() is revision
            and not markers
        )

    engine = LocalAbstractInterpreter()
    options = AbstractInterpOptions(trace_partition_mode=mode)
    recorder = AttributeObservations(frozenset({read.stmt_id}), verify)
    primary = engine.interpret_slice(
        cuts[0],
        anchors[0],
        symbols,
        solver,
        intern,
        session.norm,
        options=options,
        attribute_observations=recorder,
    )
    (method,) = primary.target_slot_val.v_exact
    assert intern.get_atom(AtomId(method)).qualname == "builtins.str.format"
    assert primary == engine.interpret_slice(
        cuts[0], anchors[0], symbols, solver, intern, session.norm, options=options
    )
    projected = engine.project_attribute_observation(recorder, cuts[1], anchors[1], solver)
    stock = engine.interpret_slice(
        cuts[1], anchors[1], symbols, solver, intern, session.norm, options=options
    )
    values = {intern.get_atom(AtomId(atom)).const_val for atom in stock.target_slot_val.v_exact}
    if closed_receiver:
        assert values == {17} and stock.target_slot_val.is_closed_exact()
    else:
        assert stock.target_slot_val.omega_open
    assert (projected is not None) is expected_projection
    if projected is not None:
        assert projected == stock and not projected.dict_store_commits


@pytest.mark.parametrize("constructor_scope", [False, True])
def test_call_value_projection_preserves_real_operation_and_early_modes(
    tmp_path: Path, constructor_scope: bool
) -> None:
    """A callee anchor, failing call or class proof cannot stand for a normal result."""
    normal = """def _entry():
    template = 'answer={}'
    render = template.format
    number = '17'
    first = render(number)
    try:
        second = render()
    except:
        second = 'caught'
    return first, second

observed = _entry()
"""
    class_call = """class Widget:
    def value(self):
        return 17

obj = Widget()
observed = obj.value()
"""
    source = class_call if constructor_scope else normal
    path = tmp_path / "fixture.py"
    path.write_text(source)
    assert runpy.run_path(str(path))["observed"] == (
        17 if constructor_scope else ("answer=17", "caught")
    )
    session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, solver, intern = session.sym_index, session.pt_solver, session.intern
    qualified = "fixture" if constructor_scope else "fixture._entry"
    scope = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == qualified
    )
    (attr,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadAttr))
    first, second = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    slicer = MethodSafeBackwardSlicer(symbols, symbols.statement_owner_snapshot)

    def anchor(stmt: ir.IRStmt, *, callee: bool = False) -> tuple[BackwardSlice, SlotId]:
        descriptor = (
            make_call_target_slot_desc(stmt.stmt_id)
            if callee
            else make_anchor_slot_desc(stmt.stmt_id)
        )
        slot = intern.intern_slot(descriptor)
        return slicer.extract_slice(
            scope.scope_id, stmt.stmt_id, slot, symbols, solver, intern
        ), slot

    revision = solver.settled_publication()

    def verify(
        primary: contracts.PointsToGraphView,
        current: contracts.PointsToGraphView,
        markers: tuple[PortId, ...],
    ) -> bool:
        return (
            primary is current is solver
            and revision is not None
            and solver.settled_publication() is revision
            and not markers
        )

    engine = LocalAbstractInterpreter()
    observations = AttributeObservations(frozenset({first.stmt_id, second.stmt_id}), verify)
    trees = {scope.scope_id: ast.parse(source)} if constructor_scope else None
    engine.interpret_slice(
        *anchor(attr),
        symbols,
        solver,
        intern,
        session.norm,
        module_trees=trees,
        attribute_observations=observations,
    )
    projected = engine.project_attribute_observation(observations, *anchor(first), solver)
    stock = engine.interpret_slice(
        *anchor(first), symbols, solver, intern, session.norm, module_trees=trees
    )
    if constructor_scope:
        assert projected is None and not stock.branch_summaries
        (atom,) = stock.target_slot_val.v_exact
        assert intern.get_atom(AtomId(atom)).class_qualname == "fixture.Widget"
        return
    assert (
        projected == stock and projected is not None and projected.target_slot_val.is_closed_exact()
    )
    (atom,) = projected.target_slot_val.v_exact
    assert intern.get_atom(AtomId(atom)).const_val == "answer=17"
    assert engine.project_attribute_observation(observations, *anchor(second), solver) is None
    assert (
        engine.project_attribute_observation(observations, *anchor(first, callee=True), solver)
        is None
    )


_GUIDED_ATTRIBUTES = """def observe(receiver):
    ignored = 11
    spare = 17
    unused = 19
    extra = 23
    first = receiver.first
    second = receiver.second
    return first, second
"""


class _GuidedProvider:
    def __init__(self, choice: contracts.PartitionStrategy) -> None:
        self.choice = choice
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if len(self.requests) == 1:
            raise TimeoutError("The first actual request is unavailable")
        return LLMResponse(json.dumps({"strategy": self.choice.value}), 16, 4, False)


@pytest.mark.parametrize(
    "arm", ["accepted", "changed-advice", "refused-publication", "raw", "branch-observer"]
)
def test_guided_attribute_reuse_obeys_real_advice_and_owns_witnesses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arm: str
) -> None:
    """Use real IR and the native advisor/gate before authorizing a projection."""
    module = tmp_path / "fixture.py"
    source_text = _GUIDED_ATTRIBUTES
    if arm == "branch-observer":
        source_text = source_text.replace(
            "    first = receiver.first",
            "    if spare is None:\n        ignored = 29\n    first = receiver.first",
        )
    module.write_text(source_text)
    runtime = runpy.run_path(str(module))
    assert runtime["observe"](SimpleNamespace(first=3, second=5)) == (3, 5)
    compiled = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    intern, symbols, view = compiled.intern, compiled.sym_index, compiled.pt_solver
    scope = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == "fixture.observe"
    )
    primary, alternate = (stmt for stmt in scope.stmts if type(stmt) is ir.IRLoadAttr)
    slicer = MethodSafeBackwardSlicer(symbols, symbols.statement_owner_snapshot)
    engine = LocalAbstractInterpreter()
    clauses = contracts.PartitionStrategy
    choice = clauses.CONST_KEY if arm == "changed-advice" else clauses.ZERO_INSENSITIVE
    provider = _GuidedProvider(choice)
    cache = SQLiteResponseCache(":memory:")
    advisor = GaloisStratAgent(
        provider, PriorityTokenBudgetLedger(100_000), cache, SoundAbstractionGate(), "guide"
    )
    opts = AbstractInterpOptions(trace_partition_mode=TracePartitionMode.GALOIS_STRAT_GUIDED)
    token = view.settled_publication()
    assert token is not None
    used_choices: list[contracts.PartitionStrategy] = []
    select = PartitionedCFGWorklist._initial_strategy

    def actual_gate(
        worklist: PartitionedCFGWorklist, strategy: contracts.PartitionStrategy
    ) -> contracts.PartitionStrategy:
        effective = select(worklist, strategy)
        used_choices.append(effective)
        return effective

    monkeypatch.setattr(PartitionedCFGWorklist, "_initial_strategy", actual_gate)

    def verify_provider(
        source: contracts.PointsToGraphView,
        current: contracts.PointsToGraphView,
        markers: tuple[PortId, ...],
    ) -> bool:
        return (
            source is current is view
            and view.settled_publication() is token
            and all(
                not view.get_slot_val(SlotId(slot)).omega_open.contains(port)
                for slot in range(intern.slot_count())
                for port in markers
            )
        )

    def query(stmt: ir.IRLoadAttr) -> tuple[BackwardSlice, SlotId]:
        slot = intern.intern_slot(make_anchor_slot_desc(stmt.stmt_id))
        return slicer.extract_slice(scope.scope_id, stmt.stmt_id, slot, symbols, view, intern), slot

    source = AttributeObservations(frozenset({alternate.stmt_id}), verify_provider)
    primary_cut, primary_slot = query(primary)
    alternate_cut, alternate_slot = query(alternate)
    telemetry = InMemoryTelemetryRecorder()
    attempts: list[SliceRefinementSummary] = []

    def accept(summary: SliceRefinementSummary) -> bool:
        attempts.append(summary)
        assert summary.target_slot_val.omega_open
        assert summary.applied_partition is None and not summary.verified_loop_proposals
        return arm != "refused-publication"

    branch_checks: list[tuple[cfg.StmtId, bool]] = []

    def record_check(stmt: ir.IRJumpCond, side: bool, _: ls.LocalExecState) -> bool:
        branch_checks.append((stmt.stmt_id, side))
        return False

    pruner = record_check if arm == "branch-observer" else None
    reuse = GuidedAttributeReuse(source, accept)
    try:
        engine.interpret_slice(
            primary_cut,
            primary_slot,
            symbols,
            view,
            intern,
            compiled.norm,
            options=opts,
            partition_advisor=advisor,
            branch_pruner=pruner,
            telemetry=telemetry,
            attribute_observations=source,
        )
        if arm == "branch-observer":
            assert source._ready is None and branch_checks
        else:
            assert source._ready is not None and source._ready.guided is not None
        first_checks = tuple(branch_checks)
        assert (
            engine.project_attribute_observation(source, alternate_cut, alternate_slot, view)
            is None
        )
        if arm == "raw":
            reuse = GuidedAttributeReuse(
                AttributeObservations(source.candidate_sites, verify_provider), accept
            )
        second = engine.interpret_slice(
            alternate_cut,
            alternate_slot,
            symbols,
            view,
            intern,
            compiled.norm,
            options=opts,
            partition_advisor=advisor,
            branch_pruner=pruner,
            telemetry=telemetry,
            guided_attribute_reuse=reuse,
        )
        assert provider.requests[0] == provider.requests[1]
        assert used_choices == [clauses.ZERO_INSENSITIVE, choice]
        if arm == "branch-observer":
            assert tuple(branch_checks) == first_checks * 2
        assert len(provider.requests) == 2
        if arm == "accepted":
            assert reuse.source_site == primary.stmt_id
            assert attempts == [second]
            events = telemetry.events()
            assert [event.event_name for event in events] == [
                "root_fixpoint",
                "guided_attribute_projection",
            ]
            assert dict(events[1].counters) == {
                "source_stmt_id": primary.stmt_id,
                "target_stmt_id": alternate.stmt_id,
            }
            assert (
                engine.interpret_slice(
                    alternate_cut,
                    alternate_slot,
                    symbols,
                    view,
                    intern,
                    compiled.norm,
                    options=opts,
                    partition_advisor=advisor,
                    guided_attribute_reuse=reuse,
                )
                == second
            )
            assert reuse.source_site is None
            repeated = GuidedAttributeReuse(source, accept)
            assert (
                engine.interpret_slice(
                    alternate_cut,
                    alternate_slot,
                    symbols,
                    view,
                    intern,
                    compiled.norm,
                    options=opts,
                    partition_advisor=advisor,
                    guided_attribute_reuse=repeated,
                )
                == second
            )
            assert repeated.source_site is None and attempts == [second]
        else:
            assert reuse.source_site is None
            assert [event.event_name for event in telemetry.events()] == ["root_fixpoint"] * 2
            assert attempts == ([second] if arm == "refused-publication" else [])
        assert second == engine.interpret_slice(
            alternate_cut,
            alternate_slot,
            symbols,
            view,
            intern,
            compiled.norm,
            options=opts,
            partition_advisor=advisor,
            branch_pruner=pruner,
        )
        assert len(provider.requests) == 2
    finally:
        cache.close()


def _native_guided_branch_source(fixture: Path, demand: str) -> None:
    source_text = _GUIDED_ATTRIBUTES.replace(
        "    first = receiver.first",
        "    if spare is None:\n        ignored = 29\n    first = receiver.first",
    )
    if demand == "subscript":
        source_text = source_text.replace("receiver.second", 'receiver["second"]')
    if demand == "call-value":
        source_text = source_text.replace("receiver.second", "receiver.pick()")
    fixture.write_text(source_text)
    native = runpy.run_path(str(fixture))

    class Receiver(SimpleNamespace):
        def __getitem__(self, key: str) -> object:
            return vars(self)[key]

        def pick(self) -> object:
            return self["second"]

    assert native["observe"](Receiver(first=13, second=37)) == (13, 37)


def _replace_alternate_choice(
    advice: Callable[[contracts.SliceTelemetryDTO], contracts.PartitionStrategy],
) -> Callable[[contracts.SliceTelemetryDTO], contracts.PartitionStrategy]:
    choices = contracts.PartitionStrategy
    first = True

    def unknown(telemetry: contracts.SliceTelemetryDTO) -> contracts.PartitionStrategy:
        nonlocal first
        verified = advice(telemetry)
        assert verified is choices.ZERO_INSENSITIVE
        if first:
            first = False
            return verified
        return cast(contracts.PartitionStrategy, SimpleNamespace(value="unknown"))

    return unknown


def _late_guided_entry(cut: BackwardSlice, replacement: bool) -> BackwardSlice:
    if replacement:
        assert cut.entry_scopes
        return replace(cut, entry_scopes=())
    return cut


def _guided_demand_slot(intern: SessionInternTable, site: cfg.StmtId, callee: bool) -> SlotId:
    descriptor = make_call_target_slot_desc(site) if callee else make_anchor_slot_desc(site)
    return intern.intern_slot(descriptor)


@pytest.mark.parametrize(
    ("arm", "demand"),
    [
        (arm, demand)
        for demand in ("attribute", "subscript", "call-value")
        for arm in (
            "accept",
            "stage-refused",
            "late-provider",
            "reenter",
            "late-reentry",
            "bad-event",
            "no-sink",
            "different-entry",
            "different-choice",
            "unknown-raw-advice",
        )
    ]
    + [("callee-anchor", "call-value")],
)
def test_guided_branch_checks_publish_only_after_final_owner_acceptance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arm: str, demand: str
) -> None:
    """Run actual formula-free timed branches and keep every rejected trial private."""
    fixture = tmp_path / "fixture.py"
    _native_guided_branch_source(fixture, demand)
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, view, intern = output.sym_index, output.pt_solver, output.intern
    scope = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == "fixture.observe"
    )
    primary, alternate = (
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRLoadAttr | ir.IRLoadSubscr | ir.IRCallStmt)
        and stmt.target in {"first", "second"}
    )
    slicer = MethodSafeBackwardSlicer(symbols, symbols.statement_owner_snapshot)
    engine = LocalAbstractInterpreter()
    choices = contracts.PartitionStrategy
    choice = choices.CONST_KEY if arm == "different-choice" else choices.ZERO_INSENSITIVE
    provider = _GuidedProvider(choice)
    cache = SQLiteResponseCache(":memory:")
    adviser = GaloisStratAgent(
        provider,
        PriorityTokenBudgetLedger(100_000),
        cache,
        SoundAbstractionGate(),
        "g",
    )
    if arm == "unknown-raw-advice":
        monkeypatch.setattr(
            adviser, "select_strategy", _replace_alternate_choice(adviser.select_strategy)
        )
    options = AbstractInterpOptions(trace_partition_mode=TracePartitionMode.GALOIS_STRAT_GUIDED)
    stamp = view.settled_publication()
    assert stamp is not None
    published = InMemoryTelemetryRecorder()
    nested_events = InMemoryTelemetryRecorder()
    encoder = MultiHopFeasibilityEncoder(NativeQFUFIDLSolver(), intern)
    pruner, nested_pruner = (
        encoder.branch_pruner(published, 50),
        encoder.branch_pruner(nested_events, 50),
    )
    still_current = True
    enter_during_final_check = False
    observed_stages: list[tuple[tm.TelemetryEvent, ...]] = []

    def owns_provider(
        source: contracts.PointsToGraphView,
        current: contracts.PointsToGraphView,
        markers: tuple[PortId, ...],
    ) -> bool:
        nonlocal enter_during_final_check
        if enter_during_final_check:
            enter_during_final_check = False
            reenter()
        return (
            still_current
            and source is current is view
            and view.settled_publication() is stamp
            and all(
                not view.get_slot_val(SlotId(slot)).omega_open.contains(port)
                for slot in range(intern.slot_count())
                for port in markers
            )
        )

    def solve(
        stmt: ir.IRLoadAttr | ir.IRLoadSubscr | ir.IRCallStmt,
        *,
        telemetry: InMemoryTelemetryRecorder | None = published,
        observe: AttributeObservations | None = None,
        reuse: GuidedAttributeReuse | None = None,
        actual_pruner: _TimedPruner = pruner,
    ) -> SliceRefinementSummary:
        slot = _guided_demand_slot(
            intern, stmt.stmt_id, arm == "callee-anchor" and stmt is alternate
        )
        cut = slicer.extract_slice(scope.scope_id, stmt.stmt_id, slot, symbols, view, intern)
        return engine.interpret_slice(
            _late_guided_entry(cut, arm == "different-entry" and stmt is alternate),
            slot,
            symbols,
            view,
            intern,
            output.norm,
            options=options,
            partition_advisor=adviser,
            branch_pruner=actual_pruner,
            telemetry=telemetry,
            attribute_observations=observe,
            guided_attribute_reuse=reuse,
        )

    source = AttributeObservations(
        frozenset({alternate.stmt_id}), owns_provider, capture_guided_branches=True
    )

    def mark_accepted(_: SliceRefinementSummary) -> bool:
        nonlocal still_current, enter_during_final_check
        if arm == "late-provider":
            still_current = False
        if arm == "late-reentry":
            enter_during_final_check = True
        return True

    def reenter() -> None:
        inner = GuidedAttributeReuse(source, mark_accepted, stage_branches=stage)
        solve(alternate, telemetry=nested_events, actual_pruner=nested_pruner, reuse=inner)
        assert inner.source_site is None

    def stage(
        native: Callable[[ir.IRJumpCond, bool, ls.LocalExecState], bool],
        tape: tuple[GuidedBranchCheck, ...],
        sink: tm.TelemetrySink,
    ) -> tuple[tm.TelemetryEvent, ...]:
        assert type(native) is _TimedPruner and native.frame is not None
        assert native.metrics is sink is published
        assert published.events() == before
        private = InMemoryTelemetryRecorder()
        fresh = replace(native, metrics=private)

        def solver_needed() -> ls.LocalExecState:
            raise GuidedBranchReplayUnavailable("a trusted prefix needs an actual native state")

        deferred = DeferredBranchState(solver_needed)
        assert tape and all(fresh(check.jump, check.polarity, deferred) is False for check in tape)
        events = private.events()
        assert len(events) == len(tape) and published.events() == before
        observed_stages.append(events)
        if arm == "reenter":
            reenter()
        return _branch_trial_result(arm, events)

    try:
        solve(primary, observe=source)
        captured = source._ready
        assert captured is not None and captured.guided is not None
        assert captured.guided_branches
        assert captured.guided.effective_strategy is choices.ZERO_INSENSITIVE
        assert captured.guided.request.inputs.receiver_var is None
        assert alternate.stmt_id in captured.target_values
        before = published.events()
        original = tuple(event for event in before if event.event_name == "branch_check")
        count = len(captured.guided_branches)
        assert len(original) == count
        reuse = GuidedAttributeReuse(source, mark_accepted, stage_branches=stage)
        actual = solve(alternate, telemetry=None if arm == "no-sink" else published, reuse=reuse)
        emitted = published.events()[len(before) :]
        _check_guided_branch_publication(
            arm, emitted, count, primary.stmt_id, reuse, observed_stages
        )
        assert len(provider.requests) == 2
        assert actual == solve(alternate, telemetry=None, actual_pruner=nested_pruner)
    finally:
        cache.close()


def _check_guided_branch_publication(
    arm: str,
    emitted: tuple[tm.TelemetryEvent, ...],
    count: int,
    source_id: cfg.StmtId,
    reuse: GuidedAttributeReuse,
    observed_stages: list[tuple[tm.TelemetryEvent, ...]],
) -> None:
    if arm in {"different-entry", "different-choice", "unknown-raw-advice", "callee-anchor"}:
        assert reuse.source_site is None and not observed_stages
        assert emitted[-1].event_name == "root_fixpoint"
        return
    assert [event.event_name for event in emitted[:count]] == ["branch_check"] * count
    if arm == "accept":
        assert reuse.source_site == source_id
        assert len(observed_stages) == 1 and all(
            one is other for one, other in zip(emitted[:count], observed_stages[0], strict=True)
        )
        assert [event.event_name for event in emitted[count:]] == ["guided_attribute_projection"]
    else:
        assert reuse.source_site is None
        assert [event.event_name for event in emitted[count:]] == (
            [] if arm == "no-sink" else ["root_fixpoint"]
        )
        assert all(
            run is not trial for run in emitted for group in observed_stages for trial in group
        )
        assert len(observed_stages) == int(arm != "no-sink")


def _branch_trial_result(
    arm: str, events: tuple[tm.TelemetryEvent, ...]
) -> tuple[tm.TelemetryEvent, ...]:
    if arm == "stage-refused":
        raise GuidedBranchReplayUnavailable("a rejected private trial")
    if arm == "bad-event":
        return (*events[:-1], replace(events[-1], counters=(("smt_branches_pruned", 1),)))
    return events


class _FixedProofAgent:
    def __init__(self) -> None:
        self.calls: list[tuple[cfg.BlockId, str]] = []

    def synthesize_verified_loop(
        self,
        scope: ir.IRScopeUnit,
        header: cfg.BlockId,
        source: str,
        verify: Callable[
            [contracts.RelInvProposal], tuple[bool, tuple[contracts.LeakageSlotDiff, ...], str]
        ],
    ) -> contracts.RelInvProposal | None:
        self.calls.append((header, source))
        return None


_FIXED_CALL_CONTROLS = ("ordinary-call", "unauthorized-call", "callee-demand", "call-donor")
_FIXED_SUBSCRIPT_CONTROLS = (
    "subscript",
    "unauthorized-subscript",
    "subscript-key",
    "subscript-donor",
)


def _fixed_proof_source(arm: str) -> str:
    prelude = "    if spare is None:\n        ignored = 29\n"
    if arm == "partitioned":
        prelude += "    receiver = True\n"
    if arm == "widened":
        prelude += "    while receiver.more:\n        extra += 1\n"
    source = _GUIDED_ATTRIBUTES.replace("    first =", prelude + "    first =")
    if arm in _FIXED_CALL_CONTROLS:
        return source.replace("receiver.second", "receiver.pick()")
    if arm in _FIXED_SUBSCRIPT_CONTROLS:
        source = source.replace("observe(receiver):", "observe(receiver, sequence):")
        source = source.replace(
            "    second = receiver.second", "    third = receiver.first\n    second = sequence[1]"
        )
        if arm == "subscript-key":
            source = source.replace("    second =", "    sequence = (17, 37)\n    second =")
        return source
    return (
        source.replace("receiver.first", "receiver.real").replace(
            "receiver.second", "receiver.imag"
        )
        if arm == "partitioned"
        else source
    )


def _native_fixed_observation(fixture: Path, arm: str) -> None:
    value = runpy.run_path(str(fixture))["observe"]
    receiver = SimpleNamespace(first=13, second=37, more=False, pick=lambda: 37)
    if arm not in _FIXED_SUBSCRIPT_CONTROLS:
        assert value(receiver) == ((1, 0) if arm == "partitioned" else (13, 37))
        return
    accessed: list[int] = []

    class Sequence:
        def __init__(self, failed: bool) -> None:
            self.failed = failed

        def __getitem__(self, index: int) -> int:
            accessed.append(index)
            if self.failed:
                raise IndexError(index)
            return 37

    assert value(receiver, Sequence(False)) == (13, 37)
    if arm == "subscript-key":
        assert not accessed
    else:
        assert accessed == [1]
        with pytest.raises(IndexError, match="1"):
            value(receiver, Sequence(True))
        assert accessed == [1, 1]


@pytest.mark.parametrize(
    "arm",
    [
        "published",
        "unpublished",
        "partitioned",
        "widened",
        "new-proof",
        "late-unpublished",
        "missing-branch-authority",
        *_FIXED_CALL_CONTROLS,
        *_FIXED_SUBSCRIPT_CONTROLS,
    ],
)
def test_fixed_certificate_attributes_require_native_empty_keys_and_published_donor(
    tmp_path: Path, arm: str
) -> None:
    fixture = tmp_path / "fixture.py"
    contents = _fixed_proof_source(arm)
    fixture.write_text(contents)
    _native_fixed_observation(fixture, arm)
    compiled = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, view, intern = compiled.sym_index, compiled.pt_solver, compiled.intern
    module, scope = sorted(
        map(symbols.get_scope_unit, symbols.scope_ids_in_project()), key=lambda unit: unit.qualname
    )
    module_trees = {module.scope_id: ast.parse(contents)}
    primary, alternate = (
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRLoadAttr | ir.IRCallStmt | ir.IRLoadSubscr)
        and stmt.target in ("first", "second")
    )
    slices = MethodSafeBackwardSlicer(symbols, symbols.statement_owner_snapshot)
    engine = LocalAbstractInterpreter()
    events = InMemoryTelemetryRecorder()
    pruner = MultiHopFeasibilityEncoder(NativeQFUFIDLSolver(), intern).branch_pruner(events, 50)
    options = AbstractInterpOptions(
        trace_partition_mode=TracePartitionMode.HEURISTIC_FIXED, widening_delay=1
    )
    agent = _FixedProofAgent()

    def no_proposal(
        unit: ir.IRScopeUnit,
        header: cfg.BlockId,
        prior: ls.LocalExecState,
        widened: ls.LocalExecState,
        proposal: contracts.RelInvProposal,
    ) -> tuple[bool, ls.LocalExecState | None, tuple[contracts.LeakageSlotDiff, ...], str]:
        pytest.fail("The authored agent has no proposal")

    def owns_provider(
        prior: contracts.PointsToGraphView,
        current: contracts.PointsToGraphView,
        markers: tuple[PortId, ...],
    ) -> bool:
        assert prior is current is view
        return all(
            not view.get_slot_val(SlotId(slot)).omega_open.contains(marker)
            for slot in range(intern.slot_count())
            for marker in markers
        )

    def solve(
        stmt: ir.IRLoadAttr | ir.IRCallStmt | ir.IRLoadSubscr,
        *,
        capture: AttributeObservations | None = None,
        reuse: GuidedAttributeReuse | None = None,
        proxy: _FixedProofAgent = agent,
    ) -> SliceRefinementSummary:
        slot = _guided_demand_slot(
            intern, stmt.stmt_id, arm == "callee-demand" and stmt is alternate
        )
        cut = slices.extract_slice(scope.scope_id, stmt.stmt_id, slot, symbols, view, intern)
        return engine.interpret_slice(
            cut,
            slot,
            symbols,
            view,
            intern,
            compiled.norm,
            pruner,
            loop_summarizer=proxy,
            check_loop_inv_fn=no_proposal,
            options=options,
            module_trees=module_trees,
            telemetry=events,
            attribute_observations=capture,
            guided_attribute_reuse=reuse,
        )

    def stage(
        actual: Callable[[ir.IRJumpCond, bool, ls.LocalExecState], bool],
        checks: tuple[GuidedBranchCheck, ...],
        destination: tm.TelemetrySink,
    ) -> tuple[tm.TelemetryEvent, ...] | None:
        assert type(actual) is _TimedPruner and actual.metrics is destination is events
        assert actual.frame is not None and checks
        return m36._private_branch_events(actual, checks)

    is_demand_only = arm in {"call-donor", "subscript-donor"}
    witnessed = primary if is_demand_only else alternate
    peers = {
        read.stmt_id
        for read in scope.stmts
        if type(read) is ir.IRLoadAttr and read.target == "third"
    }
    donor = AttributeObservations(
        frozenset({witnessed.stmt_id} | peers),
        owns_provider,
        capture_guided_branches=arm != "missing-branch-authority",
        allow_fixed_proof_attribute=True,
        allow_fixed_proof_calls=arm in _FIXED_CALL_CONTROLS and arm != "unauthorized-call",
        allow_fixed_proof_subscripts=arm in _FIXED_SUBSCRIPT_CONTROLS
        and arm != "unauthorized-subscript",
    )
    if is_demand_only:
        solve(alternate, capture=donor)
        assert donor._ready is None
        return
    solve(primary, capture=donor)
    assert (donor._ready is not None) is (
        arm
        in {
            "published",
            "unpublished",
            "new-proof",
            "late-unpublished",
            "ordinary-call",
            "callee-demand",
            "subscript",
            "unauthorized-subscript",
            "subscript-key",
        }
    )
    if donor._ready is not None:
        witness = donor._ready.guided
        assert witness is not None and witness.advisor is None
        assert witness.effective_strategy is contracts.PartitionStrategy.ONE_RECV_CLS
        assert donor._ready.guided_branches
        if arm == "subscript":
            assert type(alternate) is ir.IRLoadSubscr
            assert (
                donor._ready.fixed_subscript_inputs[alternate.stmt_id].receiver_var
                == alternate.base_var
            )
            assert (
                donor._ready.fixed_subscript_inputs[alternate.stmt_id].key_var
                == alternate.index_var
            )
        if arm == "subscript-key":
            assert alternate.stmt_id in donor._rejected
            assert alternate.stmt_id not in donor._ready.fixed_subscript_inputs
    assert bool(agent.calls) is (arm == "widened")

    published = arm != "unpublished"

    def accept(summary: SliceRefinementSummary) -> bool:
        nonlocal published
        if arm == "late-unpublished":
            published = False
        return bool(summary.target_slot_val.omega_open)

    reuse = GuidedAttributeReuse(
        donor, accept, stage_branches=stage, donor_current=lambda: published
    )
    baseline = solve(alternate)
    marker = len(events.events())
    result = solve(
        alternate, reuse=reuse, proxy=_FixedProofAgent() if arm == "new-proof" else agent
    )
    after = events.events()[marker:]
    assert result == baseline
    projected = arm in {"published", "ordinary-call", "subscript"}
    assert (reuse.source_site == primary.stmt_id) is projected
    assert bool([event for event in after if event.event_name == "root_fixpoint"]) is not projected


@dataclass(frozen=True)
class _WideCallFixture:
    session: m36.AnalysisSession
    snapshot: m36.SourceSnapshot
    dependency: Path
    options: AbstractInterpOptions
    metrics: m36._Telemetry
    primary: BackwardSlice
    alternate: BackwardSlice
    primary_slot: SlotId
    alternate_slot: SlotId

    def finish_donor(
        self, native: SliceRefinementSummary
    ) -> tuple[tuple[m36.backfill.BackfillRecord, ...], object | None, bool]:
        query = m36.routing.QuerySpec(
            self.primary.root_query_stmt,
            self.primary.root_scope_id,
            self.primary_slot,
            m36.routing.QueryObsKind.RUNTIME_TYPE,
        )
        return m36._backfill(
            self.session,
            query,
            self.primary,
            native,
            tuple(map(self.session.sym_index.get_scope_unit, self.primary.included_scopes)),
            self.snapshot,
            self.metrics,
            None,
        )


@pytest.fixture
def wide_guided_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _WideCallFixture:
    dependency = tmp_path / "guided_wide_dep.py"
    dependency.write_text("def choose(value):\n    return value.first\n")
    script = tmp_path / "fixture.py"
    script.write_text(
        """from guided_wide_dep import choose

def observe(receiver):
    spare = 17
    if spare is None:
        spare = 23
    first = choose(receiver)
    second = choose(receiver)
    return first, second
"""
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        native = runpy.run_path(str(script))
        assert native["observe"](SimpleNamespace(first=19)) == (19, 19)
    finally:
        sys.modules.pop("guided_wide_dep", None)
    metrics = m36._Telemetry(InMemoryTelemetryRecorder(), m36._NOOP)
    options = AbstractInterpOptions(trace_partition_mode=TracePartitionMode.GALOIS_STRAT_GUIDED)
    settings = contracts.SessionConfiguration(ai_opts=options)
    session, _, snapshot, residuals = m36._frontend(
        str(tmp_path), metrics, settings.pointer_opts, options
    )
    view = m36._global(session, settings, metrics, residuals)
    symbols, intern = session.sym_index, session.intern
    scope = next(
        scope
        for ident in symbols.scope_ids_in_project()
        if (scope := symbols.get_scope_unit(ident)).qualname == "fixture.observe"
    )
    first, second = (stmt for stmt in scope.stmts if type(stmt) is ir.IRCallStmt)
    slicer = MethodSafeBackwardSlicer(symbols, symbols.statement_owner_snapshot)
    slots = tuple(
        intern.intern_slot(make_anchor_slot_desc(stmt.stmt_id)) for stmt in (first, second)
    )
    primary, alternate = (
        slicer.extract_slice(scope.scope_id, stmt.stmt_id, slot, symbols, view, intern)
        for stmt, slot in zip((first, second), slots, strict=True)
    )
    assert len(primary.included_scopes) > 1 and primary == replace(
        alternate, root_query_stmt=primary.root_query_stmt
    )
    return _WideCallFixture(
        session, snapshot, dependency, options, metrics, primary, alternate, *slots
    )


def _wide_native_branch_stage(
    pruner: Callable[[ir.IRJumpCond, bool, ls.LocalExecState], bool],
    tape: tuple[GuidedBranchCheck, ...],
    sink: tm.TelemetrySink,
) -> tuple[tm.TelemetryEvent, ...]:
    assert type(pruner) is _TimedPruner and pruner.metrics is sink and tape
    private = InMemoryTelemetryRecorder()
    timed = replace(pruner, metrics=private)

    def needs_actual_state() -> ls.LocalExecState:
        raise GuidedBranchReplayUnavailable("Native branch requires its original local state")

    context = DeferredBranchState(needs_actual_state)
    assert all(timed(check.jump, check.polarity, context) is False for check in tape)
    return private.events()


def _change_wide_donor_context(arm: str, fixture: _WideCallFixture, stamp: object) -> None:
    if arm == "changed-source":
        fixture.dependency.write_text("def choose(value):\n    return 29\n")
    if arm == "stale-solver":
        view, intern = fixture.session.pt_solver, fixture.session.intern
        view.add_base_fact(
            fixture.alternate_slot,
            ProductLatticeVal.from_exact_atom(NONE_ATOM_ID),
            intern.alloc_cert_id(),
        )
        view.solve_to_fixpoint()
        assert view.settled_publication() is not stamp


@pytest.mark.parametrize(
    "arm",
    [
        "accept",
        "unpublished",
        "different-cut",
        "changed-source",
        "late-source",
        "provider-alias",
        "stale-solver",
        "reentry",
    ],
)
def test_wide_guided_call_donor_requires_current_native_publication(
    wide_guided_calls: _WideCallFixture, arm: str
) -> None:
    fixture = wide_guided_calls
    session = fixture.session
    view, intern = session.pt_solver, session.intern
    if arm == "provider-alias":
        port = intern.intern_port(
            OpenBoundaryPort(OpenPortKind.UNBOUND_LOCAL, fixture.primary.root_query_stmt)
        )
        view.add_base_fact(
            fixture.alternate_slot, ProductLatticeVal.from_open_port(port), intern.alloc_cert_id()
        )
        view.solve_to_fixpoint()
    stamp = view.settled_publication()
    assert stamp is not None
    epoch = session.tamper_indexer.current_epoch()
    source = m36.slice_telemetry_collector.SliceSourceEvidence()
    source.add_cut(fixture.primary, session.sym_index, frozenset())
    published = False

    def donor_current() -> bool:
        return (
            published
            and view.settled_publication() is stamp
            and session.tamper_indexer.current_epoch() == epoch
            and source.changed_sources(session.sym_index, fixture.snapshot) is None
        )

    def verify_provider(original, current, markers):
        return (
            original is current is view
            and view.settled_publication() is stamp
            and all(
                not view.get_slot_val(SlotId(slot)).omega_open.contains(marker)
                for slot in range(intern.slot_count())
                for marker in markers
            )
        )

    engine = LocalAbstractInterpreter()
    events = fixture.metrics.output
    native = MultiHopFeasibilityEncoder(NativeQFUFIDLSolver(), intern).branch_pruner(events, 50)
    transport = _GuidedProvider(contracts.PartitionStrategy.ZERO_INSENSITIVE)
    observations = AttributeObservations(
        frozenset({fixture.alternate.root_query_stmt}),
        verify_provider,
        capture_guided_branches=True,
        allow_wide_call=True,
    )
    attempt_events: list[tm.TelemetryEvent] = []

    def stage(pruner, checks, sink):
        trial = _wide_native_branch_stage(pruner, checks, sink)
        attempt_events.extend(trial)
        if arm == "late-source":
            fixture.dependency.write_text("def choose(value):\n    return 31\n")
        if arm == "reentry":
            nested_sink = InMemoryTelemetryRecorder()
            nested_pruner = native.encoder.branch_pruner(nested_sink, 50)
            nested = GuidedAttributeReuse(
                observations,
                lambda _: True,
                donor_current=donor_current,
            )
            solve(
                fixture.alternate,
                fixture.alternate_slot,
                sink=nested_sink,
                pruner=nested_pruner,
                guided_attribute_reuse=nested,
            )
            assert nested.source_site is None
        return trial

    cache = SQLiteResponseCache(":memory:")
    adviser = GaloisStratAgent(
        transport, PriorityTokenBudgetLedger(100_000), cache, SoundAbstractionGate(), "wide"
    )

    def solve(cut, slot, *, sink=events, pruner=native, **hooks):
        return engine.interpret_slice(
            cut,
            slot,
            session.sym_index,
            view,
            intern,
            session.norm,
            options=fixture.options,
            module_trees=session.module_trees,
            partition_advisor=adviser,
            branch_pruner=pruner,
            telemetry=sink,
            **hooks,
        )

    try:
        before = solve(fixture.primary, fixture.primary_slot, attribute_observations=observations)
        assert (observations._ready is None) is (arm == "provider-alias")
        if arm != "unpublished":
            records, after, accepted = fixture.finish_donor(before)
            assert not records and accepted and after is stamp
            published = True
        freshness = fixture.dependency.read_text()
        _change_wide_donor_context(arm, fixture, stamp)
        target = fixture.alternate
        if arm == "different-cut":
            target = replace(target, entry_scopes=(target.root_scope_id,))
        reuse = GuidedAttributeReuse(
            observations,
            lambda summary: bool(summary.target_slot_val.omega_open),
            stage_branches=stage,
            donor_current=donor_current,
        )
        offset = len(events.events())
        projected = solve(target, fixture.alternate_slot, guided_attribute_reuse=reuse)
        emitted = events.events()[offset:]
        if arm in {"late-source", "changed-source"}:
            fixture.dependency.write_text(freshness)
        assert projected == solve(target, fixture.alternate_slot)
        assert projected.target_slot_val.omega_open
        _check_wide_call_transaction(
            arm, reuse, fixture.primary.root_query_stmt, emitted, attempt_events
        )
    finally:
        cache.close()


def _check_wide_call_transaction(arm, reuse, donor, emitted, attempted):
    if arm == "accept":
        assert reuse.source_site == donor and attempted
        assert emitted[-1].event_name == "guided_attribute_projection"
        assert all(left is right for left, right in zip(emitted[:-1], attempted, strict=True))
        return
    assert reuse.source_site is None
    assert emitted[-1].event_name == "root_fixpoint"
    assert bool(attempted) is (arm in {"late-source", "reentry"})
    assert all(event is not trial for event in emitted for trial in attempted)


def _evaluated_selector_fixture(*, extra_entry: int | None = None):
    site, block = cfg.StmtId, cfg.BlockId
    normal, exc = cfg.EdgeChannel.NORMAL, cfg.EdgeChannel.EXCEPTION
    pending, selector, matched, null, check = (
        "$ir_pending",
        "$ir_selector",
        "$ir_matched",
        "$ir_null",
        "$ir_check",
    )
    catch = ir.IRCatchExc(site(4), SPAN, matched, (), (selector,))
    jump = ir.IRJumpCond(site(7), SPAN, check, "truth", (check,), block(8), block(9))
    scope = _scope(
        ir.IRRaiseStmt(site(1), SPAN, "value"),
        ir.IRCatchExc(site(2), SPAN, pending, ()),
        ir.IRCopyVar(site(3), SPAN, "$exception", pending),
        catch,
        ir.IRAssignConst(site(5), SPAN, null, ir.LiteralKind.NONE, None),
        ops.IRBinOp(site(6), SPAN, check, ops.BinOpKind.IS, matched, null),
        jump,
        ir.IRReturnStmt(site(8), SPAN, None),
        ir.IRReturnStmt(site(9), SPAN, matched),
    )
    edges = [
        cfg.CFGEdge(block(a), block(b), channel)
        for a, b, channel in (
            (0, 1, normal),
            (1, 2, exc),
            (2, 3, normal),
            (3, 4, normal),
            (4, 5, normal),
            (4, 11, exc),
            (5, 6, normal),
            (6, 7, normal),
            (8, 10, normal),
            (9, 10, normal),
        )
    ]
    for polarity, dst in ((True, jump.true_target), (False, jump.false_target)):
        guard = cfg.EdgeGuardSpec(jump.stmt_id, cfg.GuardPredKind.IS_NONE, polarity, matched)
        edges.append(cfg.CFGEdge(block(7), dst, normal, check, polarity, guard_spec=guard))
    if extra_entry is not None:
        edges.append(cfg.CFGEdge(block(0), block(extra_entry), normal))
    graph = cfg.build_statement_cfg(
        SID, block(0), block(10), block(11), tuple(block(i) for i in range(1, 10)), edges
    )
    return scope, graph, catch


@pytest.mark.parametrize("branch_refinement", [False, True])
@pytest.mark.parametrize(
    "form", ["match", "miss", "tuple", "empty", "invalid", "nested", "open", "payload"]
)
def test_evaluated_exception_selector_checks_all_members(form, branch_refinement):
    scope, graph, catch = _evaluated_selector_fixture()
    session = m36.AnalysisSession((scope,), (graph,))
    intern, norm = session.intern, session.norm
    options = AbstractInterpOptions(enable_branch_refinement=branch_refinement)
    machine = _Transfer(intern, norm, session.sym_index, options=options)
    flow = _Flow(
        machine, scope, graph, _query(7, 9), make_var_slot_desc(SID, "$ir_matched"), None, 32
    )
    assert machine.evaluated_catches == {catch.stmt_id}

    def exception_class(name: str) -> ProductLatticeVal:
        return ProductLatticeVal.from_exact_atom(
            intern.intern_atom(AtomDescriptor(AtomKind.CLASS, f"builtins.{name}"))
        )

    error_site = cfg.StmtId(1)
    match = exception_class("ValueError")
    miss = exception_class("KeyError")
    original = ProductLatticeVal.from_exact_atom(
        machine._instance_atom("builtins.ValueError", error_site)
    )
    tuple_atom = machine._instance_atom("builtins.tuple", cfg.StmtId(20))
    tuple_value = ProductLatticeVal.from_exact_atom(tuple_atom)
    unexpected = AtomDescriptor(AtomKind.CLASS, "builtins.ValueError", const_val=123)
    offered = {
        "match": match,
        "miss": miss,
        "open": machine.opened(catch.stmt_id),
        "payload": ProductLatticeVal.from_exact_atom(intern.intern_atom(unexpected)),
    }.get(form)
    state = _empty()
    if offered is None:
        items = {
            "tuple": (miss, match),
            "empty": (),
            "invalid": (match, machine._literal(42)),
            "nested": (
                match,
                ProductLatticeVal.from_exact_atom(
                    machine._instance_atom("builtins.tuple", cfg.StmtId(21))
                ),
            ),
        }[form]
        shape = TupleDisjVal.from_elems(items, options, norm)
        state = replace(state, tuple_map=state.tuple_map.put(tuple_atom, shape))
        offered = tuple_value
    state = replace(
        state,
        env_map=state.env_map.put((SID, "$exception"), original).put(
            (SID, "$ir_selector"), offered
        ),
    )
    statements = {stmt.stmt_id: stmt for stmt in scope.stmts}
    outgoing = flow.step(statements, cfg.BlockId(catch.stmt_id), state)
    if form in ("invalid", "nested"):
        ((destination, error),) = outgoing
        assert destination == graph.uncaught_exc_exit_block
        raised = error.env_map.get((SID, "$exception"))
        assert raised == ProductLatticeVal.from_exact_atom(
            machine._instance_atom("builtins.TypeError", catch.stmt_id)
        )
        assert error.env_map.get((SID, "$ir_matched")) is None
        return
    if form in ("open", "payload"):
        assert {block for block, _ in outgoing} == {cfg.BlockId(5), graph.uncaught_exc_exit_block}
        state = next(value for block, value in outgoing if block == cfg.BlockId(5))
        observed = state.env_map.get((SID, "$ir_matched"))
        assert observed is not None and observed.omega_open
    else:
        ((normal, state),) = outgoing
        assert normal == cfg.BlockId(5)
        assert state.env_map.get((SID, "$ir_matched")) == (
            original if form in ("match", "tuple") else machine._literal(None)
        )
    for site in (5, 6):
        ((_, state),) = flow.step(statements, cfg.BlockId(site), state)
    destinations = {block for block, _ in flow.step(statements, cfg.BlockId(7), state)}
    if form in ("open", "payload"):
        assert destinations == {cfg.BlockId(8), cfg.BlockId(9)}
    else:
        assert destinations == {cfg.BlockId(9) if form in ("match", "tuple") else cfg.BlockId(8)}


@pytest.mark.parametrize("extra_entry", [3, 5])
def test_evaluated_selector_with_an_unrelated_split_predecessor_keeps_both_outcomes(extra_entry):
    scope, graph, catch = _evaluated_selector_fixture(extra_entry=extra_entry)
    session = m36.AnalysisSession((scope,), (graph,))
    machine = _Transfer(session.intern, session.norm, session.sym_index)
    flow = _Flow(
        machine, scope, graph, _query(7, 9), make_var_slot_desc(SID, "$ir_matched"), None, 32
    )
    assert not machine.evaluated_catches
    statements = {stmt.stmt_id: stmt for stmt in scope.stmts}
    outgoing = flow.step(statements, cfg.BlockId(catch.stmt_id), _empty())
    assert {destination for destination, _ in outgoing} == {
        cfg.BlockId(5),
        graph.uncaught_exc_exit_block,
    }


def _async_iteration_fixture(*, authenticated: bool = True):
    iterator = ops.IRUnaryOp(
        cfg.StmtId(1), SPAN, "$ir_iter", ops.UnaryOpKind.ITER_INIT,
        "source", is_async_iteration=True,
    )
    header = ir.IRAssignConst(cfg.StmtId(10), SPAN, "$block_10", ir.LiteralKind.NONE, None)
    advance = ops.IRUnaryOp(
        cfg.StmtId(2), SPAN, "$ir_raw", ops.UnaryOpKind.ITER_NEXT,
        "$ir_iter", is_async_iteration=True,
    )
    awaiting = ops.IRYieldFromStmt(cfg.StmtId(3), SPAN, "$ir_item", "$ir_raw", is_await=True)
    store = ir.IRCopyVar(cfg.StmtId(4), SPAN, "item", "$ir_item")
    actual = ir.IRReturnStmt(cfg.StmtId(5), SPAN, "item")
    stop_names = ("builtins.StopAsyncIteration",)
    stop = ir.IRCatchExc(cfg.StmtId(6), SPAN, None, stop_names)
    exhausted = ir.IRReturnStmt(cfg.StmtId(7), SPAN, "prior")
    cleanup = ir.IRCatchExc(cfg.StmtId(8), SPAN, "pending", ())
    observed = ir.IRRaiseStmt(cfg.StmtId(9), SPAN, "pending")
    scope = _scope(
        iterator, header, advance, awaiting, store, actual, stop, exhausted, cleanup, observed
    )
    handlers = {
        cfg.StmtId(1): ((cfg.BlockId(8), ()),),
        cfg.StmtId(2): ((cfg.BlockId(6), stop_names), (cfg.BlockId(8), ())),
        cfg.StmtId(3): ((cfg.BlockId(6), stop_names), (cfg.BlockId(8), ())),
    }
    if not authenticated:
        handlers[cfg.StmtId(3)] = ((cfg.BlockId(8), ()),)
    return scope, build_three_channel_cfg(scope, handlers), iterator, advance, awaiting


@pytest.mark.parametrize("kind", ["tuple", "range", "generator"])
@pytest.mark.parametrize("op", [ops.UnaryOpKind.ITER_INIT, ops.UnaryOpKind.ITER_NEXT])
def test_flagged_async_iteration_never_uses_a_synchronous_receiver(
    kind: str, op: ops.UnaryOpKind, monkeypatch: pytest.MonkeyPatch,
) -> None:
    stmt = ops.IRUnaryOp(
        cfg.StmtId(1), SPAN, "receiver", op, "receiver", is_async_iteration=True
    )
    scope = _scope(stmt)
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    machine = _Transfer(intern, norm, strict_frame=True)

    def wrong_dispatch(*args: object, **kwargs: object) -> None:
        pytest.fail("flagged asynchronous operation reached synchronous iteration")

    monkeypatch.setattr(_Transfer, "_iterate", wrong_dispatch)
    atom_kind = AtomKind.GENERATOR if kind == "generator" else AtomKind.INSTANCE
    descriptor = AtomDescriptor(atom_kind, kind, cfg.StmtId(20), f"builtins.{kind}")
    receiver = intern.intern_atom(descriptor)
    state = ls.record_allocation(_empty(), receiver)
    state = machine.write(state, scope, "receiver", ProductLatticeVal.from_exact_atom(receiver))
    normal, effect = machine.transfer(state, scope, stmt)
    raw = machine.opened(stmt.stmt_id)
    assert normal.env_map.get((SID, "receiver")) == raw
    assert isinstance(effect, _Raised) and effect.has_normal and not effect.builtin
    assert effect.value == raw and effect.committed is not None
    previous = effect.committed.env_map.get((SID, "receiver"))
    assert previous is not None and receiver in previous.v_exact
    assert not previous.omega_open.is_empty()
    assert effect.committed.alloc_counts.get(receiver) is ls.AllocCount.OMEGA
    assert machine.incomplete
    assert replay_local_range_next(state, scope, stmt, norm) is None


def test_guarded_async_await_preserves_distinct_result_effect_and_cleanup() -> None:
    scope, graph, iterator, advance, awaiting = _async_iteration_fixture()
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    machine = _Transfer(intern, norm, graph=_view(scope, ()))
    flow = _Flow(machine, scope, graph, _query(4, 9), make_var_slot_desc(SID, "item"), None, 32)
    descriptor = AtomDescriptor(AtomKind.FUNCTION, "fixture.action", cfg.StmtId(20))
    function = intern.intern_atom(descriptor)
    callback = ProductLatticeVal.from_exact_atom(function)
    state = machine.write(ls.record_allocation(_empty(), function), scope, "action", callback)
    prior = machine._literal("prior")
    state = machine.write(state, scope, "item", prior)
    assert not machine._code_may_change(state, function)
    terms = {stmt.stmt_id: stmt for stmt in scope.stmts}
    states = dict(flow.step(terms, cfg.BlockId(iterator.stmt_id), state))
    header = cfg.BlockId(10)
    states = dict(flow.step(terms, header, states[header]))
    advance_block = cfg.BlockId(advance.stmt_id)
    states = dict(flow.step(terms, advance_block, states[advance_block]))
    before_await = states[cfg.BlockId(awaiting.stmt_id)]
    assert before_await.env_map.get((SID, "$ir_raw")) == machine.opened(advance.stmt_id)
    unknown_write = ls.FieldSlotKey(function, "any_key", "*")
    mutated = before_await.heap_ver_map.get(unknown_write)
    assert mutated is not None
    source_port, = machine.opened(advance.stmt_id, OpenPortKind.EXTERNAL_MUT).omega_open
    assert source_port in mutated[0].omega_open
    assert machine._code_may_change(before_await, function)

    states = dict(flow.step(terms, cfg.BlockId(awaiting.stmt_id), before_await, record=True))
    assert set(states) == {cfg.BlockId(4), cfg.BlockId(6), cfg.BlockId(8)}
    answer = machine.opened(awaiting.stmt_id)
    assert answer != machine.opened(advance.stmt_id)
    normal = states[cfg.BlockId(4)]
    assert normal.env_map.get((SID, "$ir_item")) == answer
    for destination in (6, 8):
        failed = states[cfg.BlockId(destination)]
        assert failed.env_map.get((SID, "$ir_item")) is None
        assert failed.env_map.get((SID, "$exception")) == answer
        original = failed.env_map.get((SID, "item"))
        previous_atom, = prior.v_exact
        assert original is not None and previous_atom in original.v_exact
        assert machine._code_may_change(failed, function)
    suspended, = [branch for branch in flow.exits if branch.exit_channel == "Yield"]
    assert suspended.out_state.env_map.get((SID, "$ir_item")) is None
    assert suspended.return_val == answer
    committed, = flow.step(terms, cfg.BlockId(4), normal)
    assert committed[1].env_map.get((SID, "item")) == answer
    cleanup, = flow.step(terms, cfg.BlockId(8), states[cfg.BlockId(8)])
    assert cleanup[1].env_map.get((SID, "pending")) == answer


def test_async_await_guard_rejects_wrong_source_alias_and_incomplete_exhaustion() -> None:
    scope, graph, _, advance, awaiting = _async_iteration_fixture()
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    machine = _Transfer(intern, norm, compiled_cfg=graph)
    assert machine._is_async_iteration_await(scope, awaiting)
    assert not machine._is_async_iteration_await(scope, replace(awaiting, is_await=False))
    assert not machine._is_async_iteration_await(scope, replace(awaiting, subiter_var="foreign"))

    for altered in (
        replace(advance, is_async_iteration=False),
        replace(advance, target=advance.operand_var),
        replace(advance, span=replace(SPAN, start_col=1)),
    ):
        changed = tuple(altered if stmt is advance else stmt for stmt in scope.stmts)
        patched = replace(scope, stmts=changed)
        new_machine = _Transfer(intern, norm, compiled_cfg=graph)
        assert not new_machine._is_async_iteration_await(patched, awaiting)
        assert not machine._is_async_iteration_await(patched, awaiting)

    scope, graph, _, _, awaiting = _async_iteration_fixture(authenticated=False)
    unauthenticated = _Transfer(intern, norm, compiled_cfg=graph)
    assert not unauthenticated._is_async_iteration_await(scope, awaiting)


@pytest.mark.parametrize("mutation", ["skip-store", "reenter-next", "store-ingress", "initializer"])
def test_async_await_refuses_a_changed_compiler_continuation(mutation: str) -> None:
    scope, graph, iterator, advance, awaiting = _async_iteration_fixture()
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    machine = _Transfer(intern, norm, compiled_cfg=graph)
    assert machine._is_async_iteration_await(scope, awaiting)
    if mutation == "initializer":
        forged = ir.IRAssignConst(iterator.stmt_id, iterator.span, iterator.target,
                                  ir.LiteralKind.INT, 7)
        changed = (forged, *scope.stmts[1:])
        assert not machine._is_async_iteration_await(replace(scope, stmts=changed), awaiting)
        return
    edges = [edge for block in graph.blocks for edge in graph.succs(block.block_id)]
    if mutation == "store-ingress":
        edges.append(cfg.CFGEdge(cfg.BlockId(5), cfg.BlockId(4), cfg.EdgeChannel.NORMAL))
    else:
        target = cfg.BlockId(5) if mutation == "skip-store" else cfg.BlockId(advance.stmt_id)
        edges = [
            replace(edge, dst=target)
            if edge.src == cfg.BlockId(awaiting.stmt_id)
            and edge.channel in (cfg.EdgeChannel.NORMAL, cfg.EdgeChannel.YIELD_SUSPEND)
            else edge for edge in edges
        ]
    forged_graph = cfg.build_statement_cfg(
        graph.scope_id, graph.entry_block, graph.normal_exit_block, graph.uncaught_exc_exit_block,
        tuple(block.block_id for block in graph.blocks if block.stmts), edges,
    )
    machine.compiled_cfg = forged_graph
    assert not machine._is_async_iteration_await(scope, awaiting)
