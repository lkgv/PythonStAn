"""Tests for RelInv parsing and conservative loop frame materialization."""

from __future__ import annotations

from dataclasses import replace

import pytest
from tests.fixtures.contract_mocks import StubSymbolIndexView

from pythonstan.graph.cfg_model import ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.errors import GateRejectedProposalSignal
from pythonstan.tcb_core.gates.relinv_dsl import (
    DictClosedKeysClause,
    DictEntrySubClause,
    GuardedClause,
    IterProgressClause,
    TypeSubClause,
    VarSubClause,
    compute_syntactic_mod_set,
    materialize_dsl_state,
    parse_relinv_dsl,
)
from pythonstan.tcb_core.ir_nodes import IRCallStmt, IRStoreAttr, IRStoreSubscr, IRYieldStmt
from pythonstan.tcb_core.lattice.intern_table import (
    FALSE_ATOM_ID,
    TRUE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.local_state import AllocCount, FieldSlotKey, LocalExecState
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet

pytestmark = pytest.mark.tier0
SCOPE = ScopeId(0)


class _Scenario:
    def __init__(self) -> None:
        self.intern = SessionInternTable()
        self.norm = ConstantQuotientNormalizer(self.intern)
        self.dictionary = self.intern.intern_atom(
            AtomDescriptor(AtomKind.INSTANCE, "dict@1", class_qualname="builtins.dict")
        )
        self.source = self.intern.intern_atom(
            AtomDescriptor(AtomKind.INSTANCE, "src@0", class_qualname="pkg.Source")
        )
        self.items = self.intern.intern_atom(
            AtomDescriptor(AtomKind.INSTANCE, "tuple@2", class_qualname="builtins.tuple")
        )
        self.font = self.intern.intern_atom(
            AtomDescriptor(AtomKind.CONST_STR, "font", const_val="font")
        )
        self.cls = self.intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.Choice"))
        self.symbols = StubSymbolIndexView(qualnames={"pkg.Choice": self.cls})
        env = ImmutableMap.empty()
        for name, atom in (
            ("d", self.dictionary),
            ("src", self.source),
            ("items", self.items),
            ("flag", TRUE_ATOM_ID),
            ("stable", FALSE_ATOM_ID),
        ):
            env = env.put((SCOPE, name), ProductLatticeVal.from_exact_atom(atom))
        heap = ImmutableMap.empty()
        for key, atom in (
            (FieldSlotKey(self.source, "attr", "font"), self.cls),
            (FieldSlotKey(self.source, "attr", "items"), self.items),
            (FieldSlotKey(self.items, "tuple_idx", "tuple#0"), self.font),
            (FieldSlotKey(self.dictionary, "const_key", "'extra'"), self.cls),
        ):
            heap = heap.put(key, (ProductLatticeVal.from_exact_atom(atom), ImmutableSet.empty()))
        alloc = ImmutableMap.empty().put(self.dictionary, AllocCount.ONE)
        self.entry = LocalExecState(
            env, heap, ImmutableMap.empty(), ImmutableMap.empty(), alloc, ImmutableMap.empty()
        )
        widened_env = env.put((SCOPE, "stable"), ProductLatticeVal.from_exact_atom(TRUE_ATOM_ID))
        widened_env = widened_env.put(
            (SCOPE, "typed"), ProductLatticeVal.from_exact_atom(self.font)
        )
        self.widened = replace(self.entry, env_map=widened_env)
        self.mod = frozenset((SCOPE, name) for name in ("choice", "typed", "untouched", "missing"))

    def materialize(self, text: str, alloc: frozenset[AtomId] = frozenset()) -> LocalExecState:
        return materialize_dsl_state(
            parse_relinv_dsl(text),
            SCOPE,
            self.entry,
            self.widened,
            self.mod,
            alloc,
            self.symbols,
            self.intern,
            self.norm,
        )


def test_all_six_clauses_parse_and_materialize() -> None:
    scenario = _Scenario()
    text = (
        "VarSub(choice,{pkg.Choice}) && TypeSub(typed,{builtins.str});"
        "DictEntrySub(d,'font',GetAttr(src,'font'));"
        "IterProgress(key,src.items,d,getattr(src,key));"
        "Guarded(flag,VarSub(untouched,{pkg.Choice}));"
        "DictClosedKeys(d,{'font'})"
    )
    clauses = parse_relinv_dsl(text).clauses
    assert tuple(type(clause) for clause in clauses) == (
        VarSubClause,
        TypeSubClause,
        DictEntrySubClause,
        IterProgressClause,
        GuardedClause,
        DictClosedKeysClause,
    )
    result = scenario.materialize(text, frozenset({scenario.items}))
    expected = ProductLatticeVal.from_exact_atom(scenario.cls)
    assert result.env_map.get((SCOPE, "choice")) == expected
    assert result.env_map.get((SCOPE, "untouched")) == expected
    assert result.env_map.get((SCOPE, "stable")) == ProductLatticeVal.from_exact_atom(FALSE_ATOM_ID)
    assert result.env_map.get((SCOPE, "typed")) == ProductLatticeVal.from_exact_atom(scenario.font)
    assert result.alloc_counts.get(scenario.items) is AllocCount.OMEGA
    actual = result.heap_ver_map.get(FieldSlotKey(scenario.dictionary, "const_key", "'font'"))
    assert actual and actual[0] == expected
    for key in (
        FieldSlotKey(scenario.dictionary, "const_key", "'extra'"),
        FieldSlotKey(scenario.dictionary, "any_key", "*"),
    ):
        assert result.heap_ver_map.get(key) == (ProductLatticeVal.bottom(), ImmutableSet.empty())


@pytest.mark.parametrize(
    "text",
    [
        " ",
        "import json",
        "VarSub(choice,lambda: 1)",
        "VarSub(x,{abc}) garbage",
        "VarSub(!choice,{pkg.Choice})",
        "DictClosedKeys(d,{unquoted})",
        "Guarded(flag,Guarded(flag,VarSub(a,{})))",
        "Guarded(flag,DictClosedKeys(d,{}))",
        "DictEntrySub(d,'key',launch(src))",
        "IterProgress(x,keys,d,other(src,x))",
        "VarSub(x,{abc",
        "VarSub(x,{,})",
        "VarSub(x,{});",
    ],
)
def test_rejects_syntax_outside_the_dsl(text: str) -> None:
    with pytest.raises(GateRejectedProposalSignal) as caught:
        parse_relinv_dsl(text)
    assert caught.value.reason_code == "DSL_PARSE_ERROR"


def test_parser_bounds_and_string_escapes() -> None:
    with pytest.raises(GateRejectedProposalSignal, match="DSL_PARSE_ERROR"):
        parse_relinv_dsl("VarSub(x,{})", max_chars=3)
    formula = parse_relinv_dsl(r"""DictClosedKeys(d,{"a\nb", 'x\'y',})""")
    assert formula.clauses == (DictClosedKeysClause("d", frozenset({"a\nb", "x'y"})),)


def test_closed_keys_rejects_allocations_without_a_stable_unique_dict() -> None:
    scenario = _Scenario()
    with pytest.raises(GateRejectedProposalSignal, match="ILLEGAL_CLOSED_KEYS"):
        scenario.materialize("DictClosedKeys(d,{})", frozenset({scenario.dictionary}))
    with pytest.raises(GateRejectedProposalSignal, match="ILLEGAL_CLOSED_KEYS"):
        scenario.materialize("DictClosedKeys(absent,{})")
    with pytest.raises(GateRejectedProposalSignal, match="ILLEGAL_CLOSED_KEYS"):
        scenario.materialize("DictClosedKeys(src,{})")
    with pytest.raises(GateRejectedProposalSignal, match="DSL_UNKNOWN_SYMBOL"):
        scenario.materialize("VarSub(choice,{Unbound})")


def test_preserves_widened_fallbacks_and_checks_dict_value_sources() -> None:
    scenario = _Scenario()
    text = (
        "Guarded(!flag,VarSub(choice,{})); VarSub(stable,{});"
        "DictEntrySub(absent,'key',{});"
        "DictEntrySub(d,'a',{pkg.Choice});"
        "DictEntrySub(d,'b',Var(src));"
        "DictEntrySub(d,'c',DictGet(d,'a'));"
        "IterProgress(key,unknown,d,getattr(src,key))"
    )
    result = scenario.materialize(text)
    assert result.env_map.get((SCOPE, "choice")) is None
    assert result.env_map.get((SCOPE, "stable")) == ProductLatticeVal.from_exact_atom(FALSE_ATOM_ID)
    for key, atom in (("a", scenario.cls), ("b", scenario.source), ("c", scenario.cls)):
        entry = result.heap_ver_map.get(FieldSlotKey(scenario.dictionary, "const_key", repr(key)))
        assert entry and entry[0] == ProductLatticeVal.from_exact_atom(atom)


def test_syntactic_changes_detect_protocol_suspension() -> None:
    span = SourceSpan("project.py", 1, 0)
    writes = (
        IRStoreAttr(StmtId(0), span, "obj", "attr", "source"),
        IRStoreSubscr(StmtId(1), span, "d", "key", "source"),
    )
    expected_bases = frozenset({"obj", "d"})
    assert compute_syntactic_mod_set(writes, SCOPE) == (frozenset(), expected_bases, False)
    for st in (
        IRYieldStmt(StmtId(2), span, "value", "source"),
        IRCallStmt(StmtId(2), span, "value", "$opaque_await", (), ()),
    ):
        assert compute_syntactic_mod_set((*writes, st), SCOPE) == (
            frozenset({(SCOPE, "value")}),
            expected_bases,
            True,
        )
