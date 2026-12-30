"""Exercise real relational materialization and all three inductive obligations."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace

import pytest
from tests.fixtures.contract_mocks import StubSymbolIndexView

from pythonstan.graph.cfg_model import CellId, ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.gates.inductive_proof_gate import (
    InductiveProofGate,
    classify_gate_rejection,
    compute_state_leakage_diff,
)
from pythonstan.tcb_core.gates.leakage_diff_computer import (
    compute_state_leakage_diff as direct_compute_state_leakage_diff,
)
from pythonstan.tcb_core.gates.relinv_parser import (
    AttrElemSubClause,
    SeqElemSubClause,
    TypeSubClause,
    parse_relinv_dsl,
)
from pythonstan.tcb_core.ir_nodes import IRScopeUnit, IRStoreSubscr, IRYieldStmt, ScopeKind
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    INT_TOP_ID,
    STR_TOP_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.local_state import (
    AllocCount,
    FieldSlotKey,
    GenActivationPhase,
    GenPhaseKind,
    LocalExecState,
)
from pythonstan.tcb_core.protocols import RelInvProposal
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet


def _empty() -> LocalExecState:
    return LocalExecState(
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
    )


@dataclass(frozen=True, slots=True)
class _Loop:
    scope: IRScopeUnit
    entry: LocalExecState
    widened: LocalExecState
    dictionary: AtomId
    intern: SessionInternTable


def _loop() -> _Loop:
    intern = SessionInternTable()
    dictionary = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "d", class_qualname="dict"))
    source = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "src", class_qualname="Source"))
    stat = IRStoreSubscr(StmtId(1), SourceSpan("sample.py", 4, 4), "d", "attribute", "value")
    scope = IRScopeUnit(
        ScopeId(3),
        None,
        ScopeKind.FUNCTION,
        "transfer",
        "sample",
        "sample.py",
        None,
        (stat,),
        frozenset({"src", "d", "attribute", "value"}),
        frozenset(),
        (),
        (),
    )
    entry = _empty()
    env = entry.env_map.put((scope.scope_id, "d"), ProductLatticeVal.from_exact_atom(dictionary))
    env = env.put((scope.scope_id, "src"), ProductLatticeVal.from_exact_atom(source))
    value = (ProductLatticeVal.from_exact_atom(INT_TOP_ID), ImmutableSet.empty())
    attributes = entry.heap_ver_map
    for key in ("font", "fill", "size"):
        attributes = attributes.put(FieldSlotKey(source, "attr", key), value)
    entry = replace(
        entry,
        env_map=env,
        alloc_counts=entry.alloc_counts.put(dictionary, AllocCount.ONE),
        heap_ver_map=attributes,
    )
    heap = attributes
    for key in ("font", "fill", "size"):
        heap = heap.put(FieldSlotKey(dictionary, "const_key", repr(key)), value)
    return _Loop(scope, entry, replace(entry, heap_ver_map=heap), dictionary, intern)


def _clauses(*keys: str) -> str:
    entries = [f"DictEntrySub(d, {key!r}, getattr(src, {key!r}))" for key in keys]
    entries.append(f"DictClosedKeys(d, {{{', '.join(map(repr, keys))}}})")
    return "; ".join(entries)


@pytest.mark.parametrize(
    ("header", "post", "start_has_keys", "expected", "steps"),
    [
        ("narrow", "complete", False, "consecution", 1),
        ("complete", "narrow", False, "exit_entailment", 1),
        ("narrow", "complete", True, "initiation", 0),
        ("complete", "complete", False, None, 1),
    ],
)
def test_missing_size_reports_exact_failed_obligation(
    header: str,
    post: str,
    start_has_keys: bool,
    expected: str | None,
    steps: int,
) -> None:
    """A loop over font, fill, and size needs every key covered at each stage."""
    loop = _loop()
    certs = {"narrow": _clauses("font", "fill"), "complete": _clauses("font", "fill", "size")}
    calls: list[LocalExecState] = []

    def transfer(state: LocalExecState) -> tuple[LocalExecState, LocalExecState]:
        calls.append(state)
        return loop.widened, loop.widened

    gate = InductiveProofGate()
    outcome = gate.verify_proposal(
        RelInvProposal(certs[header], certs[post]),
        loop.scope,
        loop.scope.stmts,
        loop.widened if start_has_keys else loop.entry,
        loop.widened,
        frozenset(),
        transfer,
        StubSymbolIndexView(),
        loop.intern,
        ConstantQuotientNormalizer(loop.intern),
    )
    assert len(calls) == steps
    if expected is None:
        assert outcome.accepted and outcome.certified_post_state is not None
        assert outcome.feedback_json == "{}"
        assert gate.accepted_count == 1 and not gate.rejection_counts
        return
    assert not outcome.accepted and outcome.certified_post_state is None
    assert [diff.obligation for diff in outcome.leakage_diffs] == [expected]
    assert "size" in outcome.leakage_diffs[0].slot_label
    assert outcome.leakage_diffs[0].leaked_atoms == ("builtins.int",)
    assert json.loads(outcome.feedback_json)["leakage_diffs"][0]["obligation"] == expected


def test_yield_escape_and_invalid_proposal_never_step() -> None:
    """A mutable suspension or ill-formed formula safely declines certification."""
    loop = _loop()
    known = _clauses("font", "fill", "size")
    generator = (
        *loop.scope.stmts,
        IRYieldStmt(StmtId(2), SourceSpan("sample.py", 5, 4), None, "d"),
    )

    def never_step(state: LocalExecState) -> tuple[LocalExecState, LocalExecState]:
        raise AssertionError("invalid proposals must abstain before the body step")

    for stmts, proposal, key, message in (
        (generator, RelInvProposal(known, known), "abstain", "yield_escape"),
        (loop.scope.stmts, RelInvProposal(known, "invalid"), "rejected", "DSL_PARSE_ERROR"),
    ):
        outcome = InductiveProofGate().verify_proposal(
            proposal,
            loop.scope,
            stmts,
            loop.entry,
            loop.widened,
            frozenset(),
            never_step,
            StubSymbolIndexView(),
            loop.intern,
            ConstantQuotientNormalizer(loop.intern),
        )
        assert not outcome.accepted and not outcome.leakage_diffs
        feedback = json.loads(outcome.feedback_json)
        assert feedback[key] == message
        if key == "rejected":
            assert feedback["diagnostic_payload"] == "invalid"
        else:
            assert "diagnostic_payload" not in feedback


def test_leakage_ignores_covered_quotients_and_reports_cells_and_boundaries() -> None:
    """Constant tops and class representatives cover their concrete atoms by component."""
    assert compute_state_leakage_diff is direct_compute_state_leakage_diff
    intern = SessionInternTable()
    integer = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "7", const_val=7))
    string = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "s", const_val="s"))
    instance = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "C@1", class_qualname="C"))
    rep = intern.intern_atom(AtomDescriptor(AtomKind.CLASS_REP, "C", class_qualname="C"))
    extra = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "f"))
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(2)))
    targeted = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXTERNAL_MUT, StmtId(3), extra))
    left = ProductLatticeVal(
        bitset_from_ints((integer, string, instance, extra, rep)),
        bitset_from_ints((extra,)),
        bitset_from_ints((port, targeted)),
    )
    right = ProductLatticeVal(bitset_from_ints((rep, INT_TOP_ID, STR_TOP_ID)))
    bottom = _empty()
    lhs = replace(bottom, cell_map=bottom.cell_map.put(CellId(3), (left, ImmutableSet.empty())))
    rhs = replace(bottom, cell_map=bottom.cell_map.put(CellId(3), (right, ImmutableSet.empty())))
    diffs = compute_state_leakage_diff("initiation", lhs, rhs, intern)
    assert len(diffs) == 1 and diffs[0].slot_label == "cell:3"
    assert diffs[0].leaked_atoms == ("f",)
    assert set(diffs[0].leaked_open_ports) == {"ExtOpenTop@2", f"ExternalMut@3:{extra}"}
    assert compute_state_leakage_diff("initiation", lhs, lhs, intern) == ()


def test_other_state_losses_are_not_certified() -> None:
    """Counters, live classes, continuation evidence, and path assumptions remain covered."""
    base = _empty()
    atom = AtomId(0)
    state = replace(
        base,
        alloc_counts=base.alloc_counts.put(atom, AllocCount.OMEGA),
        live_class_map=base.live_class_map.put(atom, bitset_from_ints((1,))),
        gen_phase_map=base.gen_phase_map.put(
            atom, ImmutableSet.singleton(GenActivationPhase(GenPhaseKind.CREATED))
        ),
    )
    narrow = replace(base, path_guards=(StmtId(1),))
    assert compute_state_leakage_diff("consecution", state, state, SessionInternTable()) == ()
    assert {
        d.slot_label
        for d in compute_state_leakage_diff("consecution", state, narrow, SessionInternTable())
    } == {
        "allocation:0",
        "live_class:0",
        "generator:0",
        "path_guards",
    }


def test_first_rejection_taxonomy_and_extended_dsl_predicates() -> None:
    """Track first-rejection reason per loop site while parsing quoted and alias clauses."""
    parsed = parse_relinv_dsl(
        'TypeSub(x, {"builtins.int"}); DictValTypeSub(d, {"pkg:Item"}); '
        'AttrTypeSub(self, "items", {pkg.Item})'
    )
    assert parsed.clauses == (
        TypeSubClause("x", ("builtins.int",)),
        SeqElemSubClause("d", ("pkg:Item",)),
        AttrElemSubClause("self", "items", ("pkg.Item",)),
    )
    loop = _loop()
    gate = InductiveProofGate()
    norm = ConstantQuotientNormalizer(loop.intern)
    complete = _clauses("font", "fill", "size")
    narrow = _clauses("font", "fill")
    transfer = lambda _: (loop.widened, loop.widened)

    first = gate.verify_proposal(
        RelInvProposal("bad syntax", complete),
        loop.scope,
        loop.scope.stmts,
        loop.entry,
        loop.widened,
        frozenset(),
        transfer,
        StubSymbolIndexView(),
        loop.intern,
        norm,
    )
    assert classify_gate_rejection(first.leakage_diffs, first.feedback_json) == "DSL_PARSE_ERROR"
    second = gate.verify_proposal(
        RelInvProposal("VarSub(d, {pkg.Ghost})", complete),
        loop.scope,
        loop.scope.stmts,
        loop.entry,
        loop.widened,
        frozenset(),
        transfer,
        StubSymbolIndexView(),
        loop.intern,
        norm,
    )
    assert (
        classify_gate_rejection(second.leakage_diffs, second.feedback_json) == "DSL_UNKNOWN_SYMBOL"
    )
    third = gate.verify_proposal(
        RelInvProposal(narrow, complete),
        loop.scope,
        loop.scope.stmts,
        loop.entry,
        loop.widened,
        frozenset(),
        transfer,
        StubSymbolIndexView(),
        loop.intern,
        norm,
    )
    assert classify_gate_rejection(third.leakage_diffs, third.feedback_json) == "CONSECUTION_LEAKAGE"
    assert gate.first_rejection_counts == {"DSL_PARSE_ERROR": 1}
    assert gate.rejection_counts == {
        "DSL_PARSE_ERROR": 1,
        "DSL_UNKNOWN_SYMBOL": 1,
        "CONSECUTION_LEAKAGE": 1,
    }


def test_open_container_unpack_identity_and_preflight_verify_soundness(tmp_path) -> None:
    """Open container loops accept sound DictValTypeSub/TypeSub and reject hallucinated closed key bounds."""
    from pythonstan.tcb_core.local_refine.interproc_loop_bridge import (
        _Replay,
        _build_trusted_loop_verify_callback,
        _exception_checked_blocks,
        _loop_members,
    )
    from pythonstan.tcb_core.local_refine.local_state import join_local_states
    from pythonstan.tcb_core.local_refine.transfer_engine import replay_local_stmt
    from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

    src = (
        "class BoxVal:\n    pass\n"
        "pairs = [('a', 1), ('b', 2)]\n"
        "out = {}\n"
        "val = BoxVal()\n"
        "k = 'seed'\n"
        "for k, v in pairs:\n"
        "    if k is not None:\n"
        "        msg = f'tag:{k}'\n"
        "        out[k] = val\n"
        "res = out['a']\n"
    )
    (tmp_path / "sample_open.py").write_text(src, encoding="utf-8")
    session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_backfill=False)
    symbols, intern, norm = session.sym_index, session.intern, session.norm
    scope = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == "sample_open"
    )
    graph = symbols.get_cfg(scope.scope_id)
    header = next(b.block_id for b in graph.blocks if b.is_loop_header)
    members = _loop_members(graph, header, _exception_checked_blocks(scope, graph))
    member_stmts = {st for b in graph.blocks if b.block_id in members for st in b.stmts}

    entry = _empty()
    box_cls = symbols.resolve_qualname("sample_open.BoxVal")
    assert box_cls is not None
    box_inst = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "BoxVal@inst", class_qualname="sample_open.BoxVal")
    )
    for stmt in scope.stmts:
        if stmt.stmt_id in member_stmts:
            break
        if stmt.stmt_id == scope.stmts[0].stmt_id:
            entry = replace(
                entry, env_map=entry.env_map.put((scope.scope_id, "BoxVal"), ProductLatticeVal.from_exact_atom(box_cls))
            )
            continue
        stepped = replay_local_stmt(entry, scope, stmt, symbols, norm)
        entry = (
            replace(entry, env_map=entry.env_map.put((scope.scope_id, "val"), ProductLatticeVal.from_exact_atom(box_inst)))
            if stepped is None
            else stepped
        )

    replay = _Replay(scope, graph, header, members, symbols, norm, intern)
    backedge, _ = replay.run(entry)
    widened = join_local_states(entry, backedge, norm)
    assert widened is not None
    out_atom = next(iter(entry.env_map.get((scope.scope_id, "out")).v_exact))
    ext_mut = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXTERNAL_MUT, StmtId(99), AtomId(out_atom)))
    widened = replace(
        widened,
        heap_ver_map=widened.heap_ver_map.put(
            FieldSlotKey(AtomId(out_atom), "any_key", "*"),
            (ProductLatticeVal(bitset_from_ints((box_inst,)), omega_open=bitset_from_ints((ext_mut,))), ImmutableSet.empty()),
        ),
    )

    verify = _build_trusted_loop_verify_callback(
        symbols, intern, norm, InductiveProofGate().verify_proposal
    )
    preflight = getattr(verify, "preflight_loop")
    assert preflight(scope, header, entry, widened) == (True, "")

    valid = RelInvProposal(
        "DictValTypeSub(out, {sample_open:BoxVal})",
        "DictValTypeSub(out, {sample_open:BoxVal})",
    )
    ok, post, diffs, _ = verify(scope, header, entry, widened, valid)
    assert ok and post is not None and not diffs

    hallucinated_key = RelInvProposal(
        "TypeSub(k, {builtins.str}); DictValTypeSub(out, {sample_open:BoxVal})",
        "DictValTypeSub(out, {sample_open:BoxVal})",
    )
    ok_bad, post_bad, diffs_bad, feedback_bad = verify(scope, header, entry, widened, hallucinated_key)
    assert not ok_bad and post_bad is None
    assert any("OpenContainerLookup" in p for d in diffs_bad for p in d.leaked_open_ports)
    assert "OpenContainerLookup" in feedback_bad


def test_cb05_builtin_quotient_and_src_layout_resolution(tmp_path):
    pkg = tmp_path / "src" / "mypkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "mod.py").write_text(
        "class Node:\n"
        "    def __init__(self, parent=None):\n"
        "        self.parent = parent\n"
        "def walk(n: Node):\n"
        "    out = []\n"
        "    for x in ('a', 'b'):\n"
        "        out.append(x)\n"
        "    return out\n",
        encoding="utf-8",
    )
    from pythonstan.tcb_core.gates.relinv_dsl import _expand_allowed_classes, _resolve_builtin_atoms
    from pythonstan.tcb_core.lattice.intern_table import NONE_ATOM_ID, STR_TOP_ID, SessionInternTable
    intern = SessionInternTable()
    assert int(STR_TOP_ID) in _resolve_builtin_atoms("builtins.str", intern)
    assert int(NONE_ATOM_ID) in _resolve_builtin_atoms("builtins.NoneType", intern)
    expanded = _expand_allowed_classes(("mypkg.mod.Node", "NoneType"))
    assert "src.mypkg.mod.Node" in expanded and "builtins.none" in expanded
