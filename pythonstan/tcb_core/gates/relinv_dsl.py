"""Materialize non-executable relational loop certificates into abstract states."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Final, TypeAlias

from pythonstan.graph.cfg_model import LoopReplayUnavailable, ScopeId
from pythonstan.tcb_core import ir_nodes, ir_ops
from pythonstan.tcb_core.gates.relinv_parser import (
    AttrElemSubClause as AttrElemSubClause, DictClosedKeysClause as DictClosedKeysClause,
    DictEntrySubClause as DictEntrySubClause, DSLClause as DSLClause,
    GuardedClause as GuardedClause, IterProgressClause as IterProgressClause,
    RelInvFormula as RelInvFormula, SeqElemSubClause as SeqElemSubClause,
    TypeSubClause as TypeSubClause, VarSubClause as VarSubClause,
    _rejected as _rejected, parse_relinv_dsl as parse_relinv_dsl,
)
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as lattice
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor, AtomId, AtomKind, SessionInternTable
from pythonstan.tcb_core.local_refine import local_state
from pythonstan.tcb_core.local_refine.local_state import AllocCount, FieldSlotKey, LocalExecState
from pythonstan.tcb_core.protocols import SymbolIndexView
from pythonstan.utils.immutable_map import ImmutableSet

_Location: TypeAlias = tuple[ScopeId, str]
_Val: TypeAlias = lattice.ProductLatticeVal
_NONE_SPELLINGS: Final = frozenset({"None", "NoneType", "builtins.NoneType", "builtins.none", "builtins.nonetype"})
_BUILTIN_TYPE_SHORTNAMES: Final = frozenset(
    {"int", "str", "float", "bool", "bytes", "dict", "list", "tuple", "set", "frozenset", "NoneType", "None"}
)
_NATIVE_CONTAINERS: Final = frozenset(
    {"dict", "builtins.dict", "list", "builtins.list", "tuple", "builtins.tuple", "set", "builtins.set", "frozenset", "builtins.frozenset", "str", "builtins.str"}
)
_CONTAINER_SHORTS: Final = frozenset({"dict", "list", "tuple", "set", "frozenset"})
_FIXED_BUILTIN_ATOMS: Final = MappingProxyType({
    "str": (int(ids.STR_TOP_ID),), "builtins.str": (int(ids.STR_TOP_ID),),
    "int": (int(ids.INT_TOP_ID),), "builtins.int": (int(ids.INT_TOP_ID),),
    "bool": (int(ids.TRUE_ATOM_ID), int(ids.FALSE_ATOM_ID)),
    "builtins.bool": (int(ids.TRUE_ATOM_ID), int(ids.FALSE_ATOM_ID)),
    **dict.fromkeys(_NONE_SPELLINGS, (int(ids.NONE_ATOM_ID),)),
})
_SYNC_EXACT_ATOMS: Final = bitset_from_ints(
    (ids.STR_TOP_ID, ids.INT_TOP_ID, ids.TRUE_ATOM_ID, ids.FALSE_ATOM_ID, ids.NONE_ATOM_ID)
)


def _stmt_suspends(stmt: ir_nodes.IRStmt) -> bool:
    if isinstance(stmt, (ir_nodes.IRYieldStmt, ir_ops.IRYieldFromStmt)):
        return True
    if isinstance(stmt, ir_ops.IRUnaryOp):
        return stmt.op is ir_ops.UnaryOpKind.AWAIT or stmt.is_async_iteration
    if isinstance(stmt, (ir_ops.IRWithEnter, ir_ops.IRWithExit)):
        return stmt.is_async
    if isinstance(stmt, ir_nodes.IRCallStmt):
        return stmt.func_var.lower().startswith(("$opaque_await", "$opaque_async"))
    return False


def compute_syntactic_mod_set(
    loop_stmts: Sequence[ir_nodes.IRStmt], scope_id: ScopeId
) -> tuple[frozenset[_Location], frozenset[str], bool]:
    """Collect written variables, mutated bases, and potential suspension."""
    variables, bases, suspends = set[_Location](), set[str](), False
    for stmt in loop_stmts:
        variables.update((scope_id, name) for name in ir_nodes.stmt_write_vars(stmt))
        if isinstance(stmt, (ir_nodes.IRStoreAttr, ir_nodes.IRStoreSubscr)):
            bases.add(stmt.base_var)
        else:
            suspends |= _stmt_suspends(stmt)
    return frozenset(variables), frozenset(bases), suspends


def _singleton(value: lattice.ProductLatticeVal) -> AtomId | None:
    if value.is_closed_exact() and len(value.v_exact) == 1:
        return AtomId(next(iter(value.v_exact)))
    return None


def _class_name(desc: AtomDescriptor) -> str:
    if desc.kind.name.startswith("CONST_"):
        return f"builtins.{desc.kind.name.removeprefix('CONST_').lower()}"
    if desc.kind is AtomKind.STR_TOP:
        return "builtins.str"
    if desc.kind is AtomKind.INT_TOP:
        return "builtins.int"
    if desc.kind is AtomKind.FLOAT_TOP:
        return "builtins.float"
    return desc.class_qualname or desc.qualname


def _expand_allowed_classes(raw_classes: tuple[str, ...]) -> frozenset[str]:
    expanded: set[str] = set()
    for item in raw_classes:
        dotted = item.replace(":", ".")
        stripped = dotted.removeprefix("src.")
        expanded.update((dotted, stripped, f"src.{stripped}"))
        if dotted in _NONE_SPELLINGS:
            expanded.update(_NONE_SPELLINGS)
        elif dotted in _BUILTIN_TYPE_SHORTNAMES or "." not in dotted:
            expanded.add(f"builtins.{dotted}")
        elif dotted.startswith("builtins."):
            expanded.add(dotted.removeprefix("builtins."))
    return frozenset(expanded)


def _resolve_builtin_atoms(label: str, intern: SessionInternTable) -> tuple[int, ...]:
    dotted = label.replace(":", ".")
    if (fixed := _FIXED_BUILTIN_ATOMS.get(dotted)) is not None:
        return fixed
    short = dotted.removeprefix("builtins.")
    if dotted in ("float", "builtins.float"):
        top = int(intern.intern_atom(AtomDescriptor(AtomKind.FLOAT_TOP, "builtins.float")))
        lits = tuple(i for i in range(intern.atom_count()) if intern.get_atom(AtomId(i)).kind is AtomKind.CONST_FLOAT)
        return (top, *lits)
    if dotted in ("bytes", "builtins.bytes"):
        rep = int(intern.intern_atom(AtomDescriptor(AtomKind.CLASS_REP, "builtins.bytes", class_qualname="builtins.bytes")))
        lits = tuple(i for i in range(intern.atom_count()) if intern.get_atom(AtomId(i)).kind is AtomKind.CONST_BYTES)
        return (rep, *lits)
    if short in _CONTAINER_SHORTS and dotted in (short, f"builtins.{short}"):
        r1 = int(intern.intern_atom(AtomDescriptor(AtomKind.CLASS_REP, f"builtins.{short}", class_qualname=f"builtins.{short}")))
        r2 = int(intern.intern_atom(AtomDescriptor(AtomKind.CLASS_REP, short, class_qualname=short)))
        return (r1, r2)
    return ()


def _resolve_project_symbol(symbols: SymbolIndexView, label: str) -> AtomId | None:
    dotted = label.replace(":", ".")
    stripped = dotted.removeprefix("src.")
    for cand in (label, dotted, f"src.{stripped}", stripped, *((f"src.{label}",) if ":" in label else ())):
        if (aid := symbols.resolve_qualname(cand)) is not None:
            return aid
    return None


@dataclass(slots=True)
class _Candidate:
    scope: ScopeId
    entry: LocalExecState
    state: LocalExecState
    mods: frozenset[_Location]
    allocs: frozenset[AtomId]
    symbols: SymbolIndexView
    intern: SessionInternTable
    norm: lattice.ConstantQuotientNormalizer

    def value(self, name: str, *, initial: bool = False) -> lattice.ProductLatticeVal:
        state = self.entry if initial else self.state
        return state.env_map.get((self.scope, name)) or lattice.ProductLatticeVal.bottom()

    def symbols_value(self, labels: tuple[str, ...]) -> lattice.ProductLatticeVal:
        atoms: list[int] = []
        for label in labels:
            if b_atoms := _resolve_builtin_atoms(label, self.intern):
                atoms.extend(b_atoms)
            elif (atom := _resolve_project_symbol(self.symbols, label)) is not None:
                atoms.append(int(atom))
            else:
                raise _rejected("DSL_UNKNOWN_SYMBOL", "Unknown static symbol", label)
        return lattice.ProductLatticeVal(self.norm.normalize_atoms(bitset_from_ints(atoms)))

    def _resolve_elem_atoms(self, labels: tuple[str, ...], suffix: str) -> lattice.ProductLatticeVal:
        atoms: list[int] = []
        for label in labels:
            if b_atoms := _resolve_builtin_atoms(label, self.intern):
                atoms.extend(b_atoms)
                continue
            if (aid := _resolve_project_symbol(self.symbols, label)) is None:
                raise _rejected("DSL_UNKNOWN_SYMBOL", "Unknown static symbol", label)
            desc = self.intern.get_atom(aid)
            if desc.kind is AtomKind.CLASS:
                inst = self.intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, f"{desc.qualname}@{suffix}", class_qualname=desc.qualname))
                rep = self.intern.intern_atom(AtomDescriptor(AtomKind.CLASS_REP, desc.qualname, class_qualname=desc.qualname))
                atoms.extend((int(inst), int(rep)))
            atoms.append(int(aid))
        return lattice.ProductLatticeVal.bottom() if not atoms else lattice.ProductLatticeVal(self.norm.normalize_atoms(bitset_from_ints(atoms)))

    def read(self, base: lattice.ProductLatticeVal, member: str, attr: bool) -> lattice.ProductLatticeVal:
        owner = _singleton(base)
        if owner is None:
            return lattice.ProductLatticeVal.bottom()
        entry = self.state.heap_ver_map.get(FieldSlotKey(owner, "attr" if attr else "const_key", member if attr else repr(member)))
        return entry[0] if entry else lattice.ProductLatticeVal.bottom()

    def write(self, key: FieldSlotKey, value: lattice.ProductLatticeVal) -> None:
        old = self.state.heap_ver_map.get(key)
        versions = old[1] if old else ImmutableSet.empty()
        self.state = replace(self.state, heap_ver_map=self.state.heap_ver_map.put(key, (value, versions)))

    def _join_slot(self, key: FieldSlotKey, add_val: lattice.ProductLatticeVal) -> lattice.ProductLatticeVal:
        old = self.state.heap_ver_map.get(key)
        cur = old[0] if old else lattice.ProductLatticeVal.bottom()
        self.write(key, cur.join(add_val, self.norm))
        return cur

    def narrow_seq(self, clause: SeqElemSubClause) -> None:
        loc = (self.scope, clause.seq_var)
        if loc not in self.entry.env_map and loc not in self.state.env_map:
            raise _rejected("DSL_UNKNOWN_SEQ", "Unknown container variable", clause.seq_var)
        owner = _singleton(self.value(clause.seq_var))
        if owner is not None and clause.allowed_symbols:
            self._join_slot(FieldSlotKey(owner, "any_key", "*"), self._resolve_elem_atoms(clause.allowed_symbols, "seq"))

    def narrow_attr_elem(self, clause: AttrElemSubClause) -> None:
        loc = (self.scope, clause.base_var)
        if loc not in self.entry.env_map and loc not in self.state.env_map:
            raise _rejected("DSL_UNKNOWN_ATTR_BASE", "Unknown base variable", clause.base_var)
        add_val = self._resolve_elem_atoms(clause.allowed_symbols, "attr_elem") if clause.allowed_symbols else lattice.ProductLatticeVal.bottom()
        base_v = self.value(clause.base_var)
        single = _singleton(base_v)
        owners = (single,) if single is not None else (tuple(AtomId(a) for a in base_v.v_exact) if 1 <= len(base_v.v_exact) <= 4 else ())
        for owner in owners:
            cur_a = self._join_slot(FieldSlotKey(owner, "attr", clause.attr_name), add_val)
            if (cont_owner := _singleton(cur_a)) is not None:
                self._join_slot(FieldSlotKey(cont_owner, "any_key", "*"), add_val)

    def narrow_entry(self, clause: DictEntrySubClause) -> None:
        atom = _singleton(self.value(clause.dict_var))
        if atom is None:
            return
        if clause.val_source_kind == "symbols":
            value = self.symbols_value(clause.symbols)
        else:
            value = self.value(clause.source_base)
            if clause.source_key is not None:
                value = self.read(value, clause.source_key, clause.val_source_kind == "getattr")
        self.write(FieldSlotKey(atom, "const_key", repr(clause.const_key)), value)

    def close_keys(self, clause: DictClosedKeysClause) -> None:
        atom = _singleton(self.value(clause.dict_var, initial=True))
        if (
            atom is None or atom in self.allocs
            or self.entry.alloc_counts.get(atom) is not AllocCount.ONE
            or self.intern.get_atom(atom).class_qualname not in {"dict", "builtins.dict"}
        ):
            raise _rejected("ILLEGAL_CLOSED_KEYS", "Unstable pre-loop dictionary", clause.dict_var)
        allowed, bottom = frozenset(map(repr, clause.closed_keys)), lattice.ProductLatticeVal.bottom()
        self.write(FieldSlotKey(atom, "any_key", "*"), bottom)
        for field_key, _ in self.state.heap_ver_map.items():
            if (field_key.owner_atom, field_key.key_kind) == (atom, "const_key") and field_key.key_name not in allowed:
                self.write(field_key, bottom)

    def progress(self, c: IterProgressClause) -> None:
        original = self.value(c.tuple_base_var, initial=True)
        source = self.read(original, c.tuple_attr, True) if c.tuple_attr is not None else original
        tuple_atom, owner = _singleton(source), _singleton(self.value(c.dict_var))
        if tuple_atom is None or owner is None:
            return
        names: list[str] = []
        for key, (value, _) in self.entry.heap_ver_map.items():
            if key.owner_atom != tuple_atom or key.key_kind != "tuple_idx":
                continue
            item = _singleton(value)
            name = self.intern.get_atom(item).const_val if item is not None else None
            if not isinstance(name, str):
                return
            names.append(name)
        if len(names) > lattice.K_CONST_MAX:
            return
        for name in names:
            key = FieldSlotKey(owner, "const_key", repr(name))
            old = self.entry.heap_ver_map.get(key)
            result = self.read(self.value(c.template_obj_var), name, c.template_kind == "getattr")
            self.write(key, result.join(old[0], self.norm) if old else result)

    def _apply_var_or_type(self, clause: VarSubClause | TypeSubClause) -> None:
        if (self.scope, clause.var_name) not in self.mods:
            return
        if isinstance(clause, VarSubClause):
            value = self.symbols_value(clause.allowed_symbols)
        else:
            allowed, previous = _expand_allowed_classes(clause.allowed_classes), self.value(clause.var_name)
            exact = bitset_from_ints(aid for aid in previous.v_exact if _class_name(self.intern.get_atom(AtomId(aid))) in allowed)
            value = replace(previous, v_exact=exact)
        self.state = replace(self.state, env_map=self.state.env_map.put((self.scope, clause.var_name), value))

    def apply(self, clause: DSLClause) -> None:
        if isinstance(clause, GuardedClause):
            atom = _singleton(self.value(clause.pred_var))
            if atom is not None and self.intern.get_atom(atom).const_val is clause.polarity:
                self.apply(clause.inner)
        elif isinstance(clause, DictEntrySubClause):
            self.narrow_entry(clause)
        elif isinstance(clause, DictClosedKeysClause):
            self.close_keys(clause)
        elif isinstance(clause, IterProgressClause):
            self.progress(clause)
        elif isinstance(clause, SeqElemSubClause):
            self.narrow_seq(clause)
        elif isinstance(clause, AttrElemSubClause):
            self.narrow_attr_elem(clause)
        else:
            self._apply_var_or_type(clause)


def _unwrap_clauses(clauses: Sequence[DSLClause]) -> list[DSLClause]:
    flat: list[DSLClause] = []
    for clause in clauses:
        while isinstance(clause, GuardedClause):
            clause = clause.inner
        flat.append(clause)
    return flat


def _clean_slot_for_classes(
    fkey: FieldSlotKey, allowed: frozenset[str], entry: LocalExecState, widened: LocalExecState,
    known: Sequence[int], intern: SessionInternTable, norm: lattice.ConstantQuotientNormalizer,
) -> LocalExecState:
    w_slot = widened.heap_ver_map.get(fkey)
    if w_slot is None or w_slot[0].omega_open.is_empty():
        return widened
    base_val = (entry.heap_ver_map.get(fkey) or (_Val.bottom(),))[0]
    matched = (a for a in (*w_slot[0].v_exact, *known) if _class_name(intern.get_atom(AtomId(a))) in allowed)
    cleaned = base_val.join(_Val(norm.normalize_atoms(bitset_from_ints(matched))), norm)
    return replace(widened, heap_ver_map=widened.heap_ver_map.put(fkey, (cleaned, w_slot[1])))


def _allowed_builtin_tops(allowed: frozenset[str], intern: SessionInternTable) -> list[int]:
    out: list[int] = []
    for key in ("builtins.int", "builtins.str", "builtins.bool", "builtins.none", "builtins.float"):
        if key in allowed:
            out.extend(_resolve_builtin_atoms(key, intern))
    return out


def _entry_unbound_ports(e_val: _Val, cur: _Val, intern: SessionInternTable) -> ids.AdaptiveBitSet:
    ports = [p for p in (*e_val.omega_open, *cur.omega_open) if intern.get_port(ids.PortId(p)).kind is ids.OpenPortKind.UNBOUND_LOCAL]
    if not ports and e_val == _Val.bottom():
        ports = [int(intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.UNBOUND_LOCAL, 0)))]
    return bitset_from_ints(ports) if (e_val == _Val.bottom() or any(intern.get_port(ids.PortId(p)).kind is ids.OpenPortKind.UNBOUND_LOCAL for p in e_val.omega_open)) else bitset_from_ints(())


def _prepare_type_clauses(
    flat: Sequence[DSLClause], sid: ScopeId, entry: LocalExecState, out: LocalExecState,
    intern: SessionInternTable, norm: lattice.ConstantQuotientNormalizer,
) -> tuple[set[str], LocalExecState, LocalExecState]:
    claimed, pilot = {c.var_name for c in flat if isinstance(c, (VarSubClause, TypeSubClause))}, out
    for c in flat:
        if not isinstance(c, TypeSubClause) or (cur := out.env_map.get((sid, c.var_name))) is None:
            continue
        allowed, e_val = _expand_allowed_classes(c.allowed_classes), entry.env_map.get((sid, c.var_name)) or _Val.bottom()
        pool, ub = (*cur.v_exact, *e_val.v_exact, *_allowed_builtin_tops(allowed, intern)), _entry_unbound_ports(e_val, cur, intern)
        if not cur.omega_open.is_empty() or not ub.is_empty():
            out = replace(out, env_map=out.env_map.put((sid, c.var_name), _Val(norm.normalize_atoms(bitset_from_ints(pool)), omega_open=ub)))
        matched = (a for a in pool if _class_name(intern.get_atom(AtomId(a))) in allowed)
        pilot = replace(pilot, env_map=pilot.env_map.put((sid, c.var_name), _Val(norm.normalize_atoms(bitset_from_ints(matched)), omega_open=ub)))
    return claimed, out, pilot


def _clean_attr_clause(
    c: AttrElemSubClause, sid: ScopeId, entry: LocalExecState, out: LocalExecState,
    known: Sequence[int], intern: SessionInternTable, norm: lattice.ConstantQuotientNormalizer,
) -> LocalExecState:
    allowed = _expand_allowed_classes(c.allowed_symbols)
    bv = entry.env_map.get((sid, c.base_var)) or out.env_map.get((sid, c.base_var)) or _Val.bottom()
    for aid in (bv.v_exact if 1 <= len(bv.v_exact) <= 4 else ()):
        akey = FieldSlotKey(AtomId(aid), "attr", c.attr_name)
        cont = local_state._unique_exact((entry.heap_ver_map.get(akey) or out.heap_ver_map.get(akey) or (_Val.bottom(),))[0])
        tkey = FieldSlotKey(cont, "any_key", "*") if (cont is not None and intern.get_atom(cont).class_qualname in _NATIVE_CONTAINERS) else akey
        out = _clean_slot_for_classes(tkey, allowed, entry, out, known, intern, norm)
    return out


def _should_sync_unclaimed(sid: ScopeId, unclaimed: set[str], writes: set[str], loop_stmts: Sequence[ir_nodes.IRStmt], adj: LocalExecState) -> bool:
    if not unclaimed:
        return False
    if any(isinstance(s, ir_ops.IRUnaryOp) and s.op is ir_ops.UnaryOpKind.ITER_NEXT for s in loop_stmts):
        return True
    return any(not (adj.env_map.get((sid, w)) or _Val.bottom()).omega_open.is_empty() for w in writes)


def _sync_unclaimed_vars(
    sid: ScopeId, claimed: set[str], loop_stmts: Sequence[ir_nodes.IRStmt], adj: LocalExecState, pilot_in: LocalExecState,
    step_fn: Callable[[LocalExecState], tuple[LocalExecState, LocalExecState]],
    intern: SessionInternTable, norm: lattice.ConstantQuotientNormalizer,
) -> LocalExecState:
    writes = set[str]().union(*(ir_nodes.stmt_write_vars(s) for s in loop_stmts))
    unclaimed = writes - claimed
    if not _should_sync_unclaimed(sid, unclaimed, writes, loop_stmts, adj):
        return adj
    try:
        pilot, _ = step_fn(pilot_in)
    except LoopReplayUnavailable:
        return adj
    for w in unclaimed:
        if (pv := pilot.env_map.get((sid, w))) is None:
            continue
        cur, is_tmp = adj.env_map.get((sid, w)) or _Val.bottom(), w.startswith(("$ir_", "$tmp_", "$block_"))
        lports = pv.omega_open if is_tmp else bitset_from_ints(p for p in pv.omega_open if intern.get_port(ids.PortId(p)).kind is ids.OpenPortKind.OPEN_CONTAINER_LOOKUP)
        exact = pv.v_exact if is_tmp else (bitset_from_ints(()) if cur.omega_open.is_empty() else pv.v_exact.intersection(_SYNC_EXACT_ATOMS))
        adj = replace(adj, env_map=adj.env_map.put((sid, w), cur.join(_Val(v_exact=exact, omega_open=lports), norm)))
    return adj


def prepare_widened_for_proposal(
    clauses: Sequence[DSLClause], scope_id: ScopeId, loop_stmts: Sequence[ir_nodes.IRStmt],
    entry: LocalExecState, widened: LocalExecState,
    step_body_once_fn: Callable[[LocalExecState], tuple[LocalExecState, LocalExecState]],
    intern: SessionInternTable, norm: lattice.ConstantQuotientNormalizer,
) -> LocalExecState:
    """Reconcile coarse widened open ports for explicit TypeSub/SeqElemSub/AttrElemSub claims."""
    flat = _unwrap_clauses(clauses)
    if not any(isinstance(c, (TypeSubClause, SeqElemSubClause, AttrElemSubClause)) for c in flat):
        return widened
    claimed, out, pilot_in = _prepare_type_clauses(flat, scope_id, entry, widened, intern, norm)
    known = [
        int(ids.NONE_ATOM_ID), int(ids.TRUE_ATOM_ID), int(ids.FALSE_ATOM_ID), int(ids.STR_TOP_ID), int(ids.INT_TOP_ID),
        *(a for _, v in (*entry.env_map.items(), *widened.env_map.items()) for a in v.v_exact),
    ]
    for c in flat:
        if isinstance(c, SeqElemSubClause):
            owner = local_state._unique_exact(entry.env_map.get((scope_id, c.seq_var)) or out.env_map.get((scope_id, c.seq_var)) or _Val.bottom())
            if owner is not None:
                out = _clean_slot_for_classes(FieldSlotKey(owner, "any_key", "*"), _expand_allowed_classes(c.allowed_symbols), entry, out, known, intern, norm)
        elif isinstance(c, AttrElemSubClause):
            out = _clean_attr_clause(c, scope_id, entry, out, known, intern, norm)
    return _sync_unclaimed_vars(scope_id, claimed, loop_stmts, out, replace(out, env_map=pilot_in.env_map), step_body_once_fn, intern, norm)


def materialize_dsl_state(
    formula: RelInvFormula, scope_id: ScopeId, entry_state: LocalExecState, widened_state: LocalExecState,
    mod_vars: frozenset[_Location], loop_alloc_atoms: frozenset[AtomId],
    sym_index: SymbolIndexView, intern: SessionInternTable, norm: lattice.ConstantQuotientNormalizer,
) -> LocalExecState:
    """Preserve entry frames, widen loop allocations, and materialize the candidate."""
    env = entry_state.env_map
    for location in sorted(mod_vars):
        upper = widened_state.env_map.get(location)
        env = env.put(location, upper) if upper is not None else env.remove(location)
    counts = widened_state.alloc_counts
    for atom in sorted(loop_alloc_atoms):
        counts = counts.put(atom, AllocCount.OMEGA)
    state = replace(widened_state, env_map=env, alloc_counts=counts)
    candidate = _Candidate(scope_id, entry_state, state, mod_vars, loop_alloc_atoms, sym_index, intern, norm)
    for clause in formula.clauses:
        candidate.apply(clause)
    return candidate.state
