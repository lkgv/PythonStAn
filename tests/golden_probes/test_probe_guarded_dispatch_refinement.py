"""Native dispatch oracles for the signed normal-edge transfer."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from runpy import run_path

import pytest

from pythonstan.graph.cfg_model import CFGEdge, ControlFlowGraph, EdgeGuardSpec, GuardPredKind
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    INT_TOP_ID,
    NONE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    SlotDescriptor,
    SlotKind,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine.backward_slicer import ASTDirectGraphView, BackwardSlice
from pythonstan.tcb_core.local_refine.branch_refiner import BranchStateRefiner
from pythonstan.tcb_core.local_refine.domains import literal_atom
from pythonstan.tcb_core.local_refine.domains.scalar_domains import (
    IntLattice,
    Parity,
    ScalarFactBundle,
)
from pythonstan.tcb_core.local_refine.local_meta_ai import LocalMetaInterpreter
from pythonstan.tcb_core.local_refine.local_state import LocalExecState
from pythonstan.tcb_core.local_refine.transfer_engine import LocalAbstractInterpreter
from pythonstan.tcb_core.options import AbstractInterpOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.tcb_core.smt_seal.safety_exemptions import check_predicate_safety_exemption
from pythonstan.utils.immutable_map import ImmutableMap

_V = ProductLatticeVal
_K = GuardPredKind
_OPTS = AbstractInterpOptions()


def _project(path: Path, source: str) -> tuple[SessionOutput, dict[str, ir.IRScopeUnit]]:
    (path / "sample.py").write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(path), enable_local_refine=False)
    index = output.sym_index
    return output, {
        unit.qualname: unit
        for sid in index.scope_ids_in_project()
        if (unit := index.get_scope_unit(sid))
    }


def _signed_pair(
    graph: ControlFlowGraph,
    jump: ir.IRJumpCond,
    kind: GuardPredKind,
    *,
    rhs: str | None = None,
    op: str = "",
) -> dict[bool, CFGEdge]:
    # This fixture supplies the source predicate metadata absent from the baseline frontend.
    block = next(block for block in graph.blocks if jump.stmt_id in block.stmts)
    return {
        sign: replace(edge, guard_spec=EdgeGuardSpec(jump.stmt_id, kind, sign, "x", rhs, op))
        for edge in graph.succs(block.block_id)
        if (sign := edge.guard_polarity) is not None
    }


def test_native_guarded_dispatch_uses_exact_nonoverlapping_class_states(tmp_path: Path) -> None:
    source = (
        "class HandlerA(object):\n    def a(self): return 'A'\n"
        "class HandlerB(object):\n    def b(self): return 'B'\n"
        "def dispatch(x):\n"
        "    if x is None: return 'None'\n"
        "    if isinstance(x, HandlerA): return x.a()\n"
        "    return x.b()\n"
        "observed = [dispatch(value) for value in (HandlerA(), HandlerB(), None)]\n"
    )
    output, units = _project(tmp_path, source)
    assert run_path(str(tmp_path / "sample.py"))["observed"] == ["A", "B", "None"]
    root, module = units["sample.dispatch"], units["sample"]
    symbols, intern = output.sym_index, output.intern
    graph = symbols.get_cfg(root.scope_id)
    none_jump, type_jump = (stmt for stmt in root.stmts if isinstance(stmt, ir.IRJumpCond))
    assert (none_jump.span.start_line, type_jump.span.start_line) == (6, 7)
    none_edges = _signed_pair(graph, none_jump, _K.IS_NONE)
    type_edges = _signed_pair(graph, type_jump, _K.ISINSTANCE, rhs="HandlerA")
    state = LocalExecState(*(ImmutableMap.empty(),) * 6)
    obj = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "builtins.object"))
    instances = []
    for definition in module.stmts:
        if not isinstance(definition, ir.IRClassDef):
            continue
        target = symbols.resolve_qualname(f"sample.{definition.target_var}")
        assert target is not None and len(definition.base_vars) == 1
        for base in definition.base_vars:
            state = replace(
                state, env_map=state.env_map.put((module.scope_id, base), _V.from_exact_atom(obj))
            )
        state = LocalMetaInterpreter().materialize_metaclass_effects(
            target,
            definition,
            state,
            symbols,
            intern,
            output.norm,
            namespace_metadata_complete=True,
        )
        instance = intern.intern_atom(
            AtomDescriptor(
                AtomKind.INSTANCE,
                f"native:{target}",
                class_qualname=intern.get_atom(target).qualname,
            )
        )
        instances.append(instance)
        state = replace(
            state, live_class_map=state.live_class_map.put(instance, bitset_from_ints((target,)))
        )
    left, right = instances
    target = symbols.resolve_qualname("sample.HandlerA")
    assert target is not None
    key, cls_key = (root.scope_id, "x"), (root.scope_id, "HandlerA")
    state = replace(
        state,
        env_map=state.env_map.put(
            key, _V(v_exact=bitset_from_ints((left, right, NONE_ATOM_ID)))
        ).put(cls_key, _V.from_exact_atom(target)),
    )

    def proof(guard: EdgeGuardSpec, values: tuple[_V, ...], current: LocalExecState) -> bool:
        if guard.jump_stmt_id != type_jump.stmt_id or values[1] != _V.from_exact_atom(target):
            return False
        # Both source classes have plain object ancestry and only their one named method.
        return not check_predicate_safety_exemption(
            guard.pred_kind.value, values, frozenset(), frozenset(), intern, current.alloc_counts
        ).exempted

    refiner = BranchStateRefiner(intern, output.norm, symbols=symbols, modeled_predicate=proof)
    nil = refiner.refine_edge_state(state, root.scope_id, none_edges[True], _OPTS)
    assert nil is not None and nil.env_map.get(key) == _V.from_exact_atom(NONE_ATOM_ID)
    nonnil = refiner.refine_edge_state(state, root.scope_id, none_edges[False], _OPTS)
    assert nonnil is not None
    for sign, instance in ((True, left), (False, right)):
        narrowed = refiner.refine_edge_state(nonnil, root.scope_id, type_edges[sign], _OPTS)
        assert narrowed is not None and narrowed.env_map.get(key) == _V.from_exact_atom(instance)
    disabled = replace(_OPTS, enable_branch_refinement=False)
    assert refiner.refine_edge_state(state, root.scope_id, none_edges[False], disabled) is state


def test_native_rich_comparison_truth_effect_is_never_excluded(tmp_path: Path) -> None:
    source = (
        "events = []\n"
        "class WeirdObj:\n"
        "    def __eq__(self, other):\n        events.append('eq')\n        return self\n"
        "    def __bool__(self):\n"
        "        events.append('bool')\n"
        "        raise ValueError('effect')\n"
        "def direct(x):\n    if x: return 'wrong'\n    return 'false'\n"
        "def compare(x):\n    if x == 0: return 'wrong'\n    return 'false'\n"
        "for action in (direct, compare):\n"
        "    try: action(WeirdObj())\n"
        "    except ValueError: events.append('raised')\n"
    )
    output, scopes = _project(tmp_path, source)
    assert run_path(str(tmp_path / "sample.py"))["events"] == [
        "bool",
        "raised",
        "eq",
        "bool",
        "raised",
    ]
    direct, compare, weird = (
        scopes[f"sample.{name}"] for name in ("direct", "compare", "WeirdObj")
    )
    hooks = frozenset(stmt.target_var for stmt in weird.stmts if isinstance(stmt, ir.IRFuncDef))
    assert hooks == frozenset({"__eq__", "__bool__"})
    intern = output.intern
    atom = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "subject", class_qualname="sample.WeirdObj")
    )
    zero = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "0", const_val=0))
    state = LocalExecState(*(ImmutableMap.empty(),) * 6)

    def proof(guard: EdgeGuardSpec, values: tuple[_V, ...], current: LocalExecState) -> bool:
        return not check_predicate_safety_exemption(
            guard.pred_kind.value, values, frozenset(), hooks, intern, current.alloc_counts
        ).exempted

    refiner = BranchStateRefiner(intern, output.norm, modeled_predicate=proof)
    for scope, kind in ((direct, _K.TRUTH), (compare, _K.EQ_CONST)):
        key = scope.scope_id, "x"
        bound = replace(
            state,
            env_map=state.env_map.put(key, _V.from_exact_atom(atom)).put(
                (scope.scope_id, "zero"), _V.from_exact_atom(zero)
            ),
        )
        graph = output.sym_index.get_cfg(scope.scope_id)
        (jump,) = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond)]
        edges = _signed_pair(graph, jump, kind, rhs="zero" if kind is _K.EQ_CONST else None)
        assert set(edges) == {False, True}
        for edge in edges.values():
            assert refiner.refine_edge_state(bound, scope.scope_id, edge, _OPTS) is bound
        value = bound.env_map.get(key)
        assert value is not None and not refiner.safe_primitive_truth(value)


def test_native_integer_interval_makes_only_one_signed_edge_possible(tmp_path: Path) -> None:
    source = (
        "def dispatch(x):\n    if x < 3: return 'below'\n    return 'above'\n"
        "observed = [dispatch(value) for value in (3, 4, 5)]\n"
    )
    output, scopes = _project(tmp_path, source)
    assert run_path(str(tmp_path / "sample.py"))["observed"] == ["above"] * 3
    root = scopes["sample.dispatch"]
    (jump,) = (stmt for stmt in root.stmts if isinstance(stmt, ir.IRJumpCond))
    graph = output.sym_index.get_cfg(root.scope_id)
    edges = _signed_pair(graph, jump, _K.CMP_ORDER, rhs="three", op="<")
    key = root.scope_id, "x"
    intern = output.intern
    three = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "3", const_val=3))
    empty = LocalExecState(*(ImmutableMap.empty(),) * 6)
    state = replace(
        empty,
        env_map=empty.env_map.put(key, _V.from_exact_atom(INT_TOP_ID)).put(
            (root.scope_id, "three"), _V.from_exact_atom(three)
        ),
        scalar_map=empty.scalar_map.put(
            key, ScalarFactBundle(int_val=IntLattice.interval(3, 5, Parity.TOP))
        ),
    )
    refiner = BranchStateRefiner(intern, output.norm)
    assert refiner.refine_edge_state(state, root.scope_id, edges[True], _OPTS) is None
    assert refiner.refine_edge_state(state, root.scope_id, edges[False], _OPTS) is state
    disabled = replace(_OPTS, enable_branch_refinement=False)
    assert refiner.refine_edge_state(state, root.scope_id, edges[True], disabled) is state


def test_source_boolean_identity_requires_live_operand_proof(tmp_path: Path) -> None:
    source = (
        "def _dispatch():\n"
        "    flag = 1\n"
        "    if True is flag: return 'value-equal'\n"
        "    if flag is not False: return 'live'\n"
        "    return 'wrong-identity'\n"
        "result = _dispatch()\n"
    )
    output, scopes = _project(tmp_path, source)
    assert run_path(str(tmp_path / "sample.py"))["result"] == "live"
    root = scopes["sample._dispatch"]
    scope_id = root.scope_id
    symbols, intern = output.sym_index, output.intern
    graph = symbols.get_cfg(scope_id)
    authored = {
        (guard.cmp_op, guard.polarity): edge
        for block in graph.blocks
        for edge in graph.succs(block.block_id)
        if (guard := edge.guard_spec) is not None
    }
    assert set(authored) == {("is", True), ("is", False), ("is_not", True), ("is_not", False)}
    ret = next(stmt.stmt_id for stmt in root.stmts if isinstance(stmt, ir.IRReturnStmt))
    slot = intern.intern_slot(SlotDescriptor(SlotKind.RET, scope_id, "$return"))
    cut = BackwardSlice(ret, scope_id, (scope_id,), (scope_id,), False, (), len(root.stmts))
    view = ASTDirectGraphView(symbols, intern)

    def exits(enabled: bool) -> tuple[set[int | str | bytes | None], int]:
        summary = LocalAbstractInterpreter().interpret_slice(
            cut,
            slot,
            symbols,
            view,
            intern,
            output.norm,
            options=replace(_OPTS, enable_branch_refinement=enabled),
        )
        values = {
            intern.get_atom(AtomId(atom)).const_val
            for branch in summary.branch_summaries
            if branch.exit_channel == "Norm"
            for atom in branch.return_val.v_exact
        }
        return values, summary.branch_refinements_applied

    assert exits(True) == exits(False) == ({"live", "value-equal", "wrong-identity"}, 0)

    (written,) = (stmt for stmt in root.stmts if "flag" in ir.stmt_write_vars(stmt))
    assert isinstance(written, ir.IRAssignConst) and type(written.lit_val) is int
    subject = _V.from_exact_atom(literal_atom(written.lit_val, intern))
    for (operator, side), edge in authored.items():
        guard = edge.guard_spec
        assert (
            guard is not None and guard.rhs_var is not None and guard.subject_var == written.target
        )
        (literal,) = (
            stmt
            for stmt in root.stmts
            if isinstance(stmt, ir.IRAssignConst) and stmt.target == guard.rhs_var
        )
        assert type(literal.lit_val) is bool
        expected = _V.from_exact_atom(literal_atom(literal.lit_val, intern))
        state = LocalExecState(*(ImmutableMap.empty() for _ in range(6)))
        state = replace(
            state,
            env_map=state.env_map.put((scope_id, written.target), subject).put(
                (scope_id, guard.rhs_var), expected
            ),
        )
        direct = BranchStateRefiner(intern, output.norm)
        assert direct.refine_edge_state(state, scope_id, edge, _OPTS) is state
        proof = guard, (subject, expected), state
        proven = replace(
            direct,
            modeled_predicate=lambda candidate, operands, live, witness=proof: (
                (candidate, operands) == witness[:2] and live is witness[2]
            ),
        )
        expected_side = operator == "is_not"
        assert proven.refine_edge_state(state, scope_id, edge, _OPTS) is (
            state if side == expected_side else None
        )


@pytest.mark.parametrize(
    ("predicate", "replacement", "native"),
    [
        ("flag is True", "1", "false-arm"),
        ("True is flag", "1", "false-arm"),
        ("flag is not True", "False", "true-arm"),
        ("True is not flag", "False", "true-arm"),
    ],
)
def test_opaque_frame_callback_preserves_the_native_identity_arm(
    tmp_path: Path, predicate: str, replacement: str, native: str
) -> None:
    source = f"""import sys

def edit():
    caller = sys._getframe(1)
    branch = caller.f_code.co_firstlineno + 3
    def trace(frame, event, arg):
        if frame is caller and event == "line" and frame.f_lineno == branch:
            frame.f_locals["flag"] = {replacement}
            frame.f_trace = None
            sys.settrace(None)
        return trace
    caller.f_trace = trace
    sys.settrace(trace)

def _dispatch(callback):
    flag = True
    callback()
    if {predicate}:
        return "true-arm"
    return "false-arm"

result = _dispatch(edit)
"""
    output, scopes = _project(tmp_path, source)
    observed = subprocess.run(
        [sys.executable, "-c", "import sample; print(sample.result)"],
        cwd=tmp_path,
        check=True,
        text=True,
        capture_output=True,
    )
    assert observed.stdout.strip() == native
    root = scopes["sample._dispatch"]
    owner = root.scope_id
    (jump,) = (stmt for stmt in root.stmts if isinstance(stmt, ir.IRJumpCond))
    graph = output.sym_index.get_cfg(owner)
    assert (
        sum(
            e.guard_spec is not None and e.guard_spec.jump_stmt_id == jump.stmt_id
            for block in graph.blocks
            for e in graph.succs(block.block_id)
        )
        == 2
    )
    slot = output.intern.intern_slot(SlotDescriptor(SlotKind.RET, owner, "$return"))
    cut = BackwardSlice(jump.stmt_id, owner, (owner,), (owner,), False, (), len(root.stmts))
    summary = LocalAbstractInterpreter().interpret_slice(
        cut,
        slot,
        output.sym_index,
        output.pt_solver,
        output.intern,
        output.norm,
        options=_OPTS,
    )
    exits = {
        output.intern.get_atom(AtomId(atom)).const_val
        for branch in summary.branch_summaries
        if branch.exit_channel == "Norm"
        for atom in branch.return_val.v_exact
    }
    assert exits == {"true-arm", "false-arm"}
