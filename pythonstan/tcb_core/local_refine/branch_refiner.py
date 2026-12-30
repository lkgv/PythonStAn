"""Meet trusted signed CFG guards with the local product state."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from types import MappingProxyType

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    FALSE_ATOM_ID, TRUE_ATOM_ID, AtomDescriptor, AtomId, AtomKind, SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer, ProductLatticeVal
from pythonstan.tcb_core.local_refine import local_state as ls
from pythonstan.tcb_core.local_refine.domains.dict_view_domain import (
    DictMapVal, DictSlotEntry, KeySig, Presence,
)
from pythonstan.tcb_core.local_refine.domains.scalar_domains import (
    IntLattice, ScalarFactBundle, StrLattice,
)
from pythonstan.tcb_core.local_refine.local_meta_ai import LocalMetaInterpreter
from pythonstan.tcb_core.options import AbstractInterpOptions, ScalarDomainLevel
from pythonstan.tcb_core.protocols import SymbolIndexView

_Guard = cfg.GuardPredKind
_Atom = AtomKind
_State = ls.LocalExecState
_Value = ProductLatticeVal
_Key = tuple[cfg.ScopeId, str]
_BOTTOM = _Value.bottom()

ModeledPredicate = Callable[[cfg.EdgeGuardSpec, tuple[_Value, ...], _State], bool]
TypeRelation = Callable[[cfg.GuardPredKind, AtomId, AtomId, _State], bool | None]
AttributeCheck = Callable[[AtomId, str, _State], bool | None]
_AtomCheck = Callable[[AtomId], bool | None]

_BOOL_ATOMS = frozenset((TRUE_ATOM_ID, FALSE_ATOM_ID))
_INTEGERS = frozenset((_Atom.CONST_INT, _Atom.INT_TOP))
_STRINGS = frozenset((_Atom.CONST_STR, _Atom.STR_TOP))
_BUILTIN_TYPES = MappingProxyType({
    _Atom.CONST_NONE: "builtins.NoneType", _Atom.CONST_BOOL: "builtins.bool",
    _Atom.CONST_INT: "builtins.int", _Atom.INT_TOP: "builtins.int",
    _Atom.CONST_STR: "builtins.str", _Atom.STR_TOP: "builtins.str",
    _Atom.CONST_BYTES: "builtins.bytes", _Atom.CONST_FLOAT: "builtins.float", _Atom.FLOAT_TOP: "builtins.float",
})
_TYPE_NAMES = frozenset((*_BUILTIN_TYPES.values(), "builtins.object"))
_PRIMITIVE_TRUTH = frozenset(_BUILTIN_TYPES) - {_Atom.FLOAT_TOP, _Atom.CONST_FLOAT}
_CALLABLES = frozenset(
    (_Atom.FUNCTION, _Atom.BOUND_METHOD, _Atom.BUILTIN_FUNC, _Atom.PARTIAL_CALLABLE, _Atom.OPERATOR_CALLABLE)
)
_TYPE_GUARDS = frozenset((_Guard.ISINSTANCE, _Guard.ISSUBCLASS, _Guard.TYPE_IS))
_COMPARISONS = frozenset((_Guard.EQ_CONST, _Guard.CMP_ORDER))
_NATIVE_INTROSPECTION = _TYPE_GUARDS | {_Guard.CALLABLE, _Guard.HASATTR}
_NEGATE = MappingProxyType({"==": "!=", "!=": "==", "<": ">=", "<=": ">", ">": "<=", ">=": "<"})
_GUARD_BUILTINS = MappingProxyType({
    _Guard.ISINSTANCE: "isinstance", _Guard.ISSUBCLASS: "issubclass",
    _Guard.TYPE_IS: "type", _Guard.CALLABLE: "callable",
})


def is_comparison_operator(operator: ops.BinOpKind) -> bool:
    """Recognize operations that use signed equality or ordering edges."""
    return isinstance(operator, ops.BinOpKind) and operator.value in _NEGATE


def signed_comparison_sites(
    scope: ir.IRScopeUnit, guards: tuple[cfg.EdgeGuardSpec, ...]
) -> frozenset[cfg.StmtId]:
    jumps = {guard.jump_stmt_id for guard in guards if guard.pred_kind in _COMPARISONS}
    conds = {s.cond_var for s in scope.stmts if isinstance(s, ir.IRJumpCond) and s.stmt_id in jumps}
    return frozenset(s.stmt_id for s in scope.stmts if isinstance(s, ops.IRBinOp) and is_comparison_operator(s.op) and s.target in conds)


def _operand(state: _State, scope_id: cfg.ScopeId, name: str | None) -> _Value:
    return (state.env_map.get((scope_id, name)) or _BOTTOM) if name is not None else _BOTTOM


def _keep(state: _State, key: _Key, value: _Value, polarity: bool, predict: _AtomCheck) -> _State | None:
    if value.relies_on_heuristic() and value.omega_open.is_empty():
        return state
    remaining = bitset_from_ints(
        atom for atom in value.all_known_atoms()
        if (outcome := predict(AtomId(atom))) is None or outcome == polarity
    )
    narrowed = replace(
        value, v_exact=value.v_exact.intersection(remaining), v_heur=value.v_heur.intersection(remaining),
    )
    if narrowed == _BOTTOM:
        return None
    return state if narrowed == value else replace(state, env_map=state.env_map.put(key, narrowed))


def _meet_int(
    facts: ScalarFactBundle, constants: frozenset[int], has_top: bool, op: str, rhs: int
) -> IntLattice:
    original = IntLattice() if has_top else IntLattice.finite(constants, len(constants))
    if not facts.int_val.is_bot:
        original = original.narrow(facts.int_val)
    return original.meet_cmp(op, IntLattice.finite((rhs,), 1))


def _meet_str(
    facts: ScalarFactBundle, constants: frozenset[str], has_top: bool, op: str, rhs: str
) -> StrLattice:
    original = StrLattice() if has_top else StrLattice.finite(constants, len(constants))
    if not facts.str_val.is_bot:
        original = original.narrow(facts.str_val)
    if op == "==":
        return original.narrow(StrLattice.finite((rhs,), 1))
    return original if original.consts is None else StrLattice.finite(original.consts - {rhs}, len(original.consts))


def _comparison_bound(desc: AtomDescriptor) -> int | str | None:
    value = desc.const_val
    if desc.kind in (_Atom.CONST_INT, _Atom.CONST_BOOL) and isinstance(value, int):
        return int(value)
    return value if desc.kind is _Atom.CONST_STR and isinstance(value, str) else None


def _signed_operator(guard: cfg.EdgeGuardSpec, value: _Value) -> str | None:
    if not value.is_closed_exact():
        return None
    equality = guard.pred_kind is _Guard.EQ_CONST
    op = guard.cmp_op or ("==" if equality else "")
    if equality and op in ("is", "is_not"):
        return "is" if guard.polarity == (op == "is") else "is_not"
    if op not in _NEGATE or (op in ("==", "!=")) != equality:
        return None
    return op if guard.polarity else _NEGATE[op]


def _comparison_domain(
    candidates: tuple[AtomDescriptor, ...], old: ScalarFactBundle, op: str, bound: int | str
) -> IntLattice | StrLattice | None:
    kinds = {desc.kind for desc in candidates}
    if isinstance(bound, int) and kinds <= _INTEGERS:
        ints = frozenset(desc.const_val for desc in candidates if isinstance(desc.const_val, int))
        return _meet_int(old, ints, _Atom.INT_TOP in kinds, op, bound)
    if isinstance(bound, str) and kinds <= _STRINGS and op in ("==", "!="):
        strings = frozenset(desc.const_val for desc in candidates if isinstance(desc.const_val, str))
        return _meet_str(old, strings, _Atom.STR_TOP in kinds, op, bound)
    return None


def _fits_domain(desc: AtomDescriptor, domain: IntLattice | StrLattice) -> bool:
    literal = desc.const_val
    if isinstance(domain, IntLattice):
        return not isinstance(literal, int) or domain.contains(literal)
    return not isinstance(literal, str) or domain.contains(literal)


@dataclass(frozen=True, slots=True)
class BranchStateRefiner:
    """Refine normal edges, leaving unknown effects to the caller's transfer."""

    intern: SessionInternTable
    norm: ConstantQuotientNormalizer
    modeled_predicate: ModeledPredicate | None = None
    type_relation: TypeRelation | None = None
    attribute_check: AttributeCheck | None = None
    symbols: SymbolIndexView | None = None

    def _module_unit(self, mod_qual: str) -> ir.IRScopeUnit | None:
        if self.symbols is None:
            return None
        units = (self.symbols.get_scope_unit(s) for s in self.symbols.scope_ids_in_project())
        return next((u for u in units if u.kind is ir.ScopeKind.MODULE and u.qualname == mod_qual), None)

    def _is_literal_or_pep562(self, scope_id: cfg.ScopeId, gv: str) -> bool:
        if self.symbols is None:
            return False
        sc = self.symbols.get_scope_unit(scope_id)
        if gv and any(isinstance(s, ir.IRAssignConst) and s.target == gv for s in sc.stmts):
            return True
        m = self._module_unit(sc.module_qualname)
        return m is not None and any(isinstance(s, ir.IRFuncDef) and s.target_var == "__getattr__" for s in m.stmts)

    def _unshadowed_builtin(self, scope_id: cfg.ScopeId, name: str) -> bool:
        if self.symbols is None or self._is_literal_or_pep562(scope_id, ""):
            return False
        sc = self.symbols.get_scope_unit(scope_id)
        if name in (sc.local_vars | sc.cell_vars | sc.free_vars):
            return False
        if self.symbols.resolve_qualname(f"{sc.module_qualname}.{name}") is not None:
            return False
        m = self._module_unit(sc.module_qualname)
        return m is None or not any(name in ir.stmt_write_vars(s) for s in m.stmts)

    def _native_introspection_ok(
        self, scope_id: cfg.ScopeId, guard: cfg.EdgeGuardSpec, value: _Value, rhs: _Value
    ) -> bool:
        bname = _GUARD_BUILTINS.get(guard.pred_kind)
        if bname is None or not value.is_closed_exact() or not value.v_exact:
            return False
        if not self._unshadowed_builtin(scope_id, bname):
            return False
        if guard.pred_kind is _Guard.CALLABLE:
            allowed = _CALLABLES | frozenset(_BUILTIN_TYPES)
            return all(self.intern.get_atom(AtomId(a)).kind in allowed for a in value.v_exact)
        right = ls._unique_exact(rhs)
        rdesc = self.intern.get_atom(right) if right is not None else None
        return rdesc is not None and rdesc.kind is _Atom.CLASS and rdesc.qualname in _TYPE_NAMES

    def _contradicts_type_guard_bool(
        self, state: _State, scope_id: cfg.ScopeId, edge: cfg.CFGEdge, guard: cfg.EdgeGuardSpec, opts: AbstractInterpOptions
    ) -> bool:
        gv = edge.guard_var
        if guard.pred_kind not in _TYPE_GUARDS or gv is None or not gv.startswith("$") or edge.guard_polarity is None:
            return False
        if not opts.enable_short_circuit_cofactoring or not self._unshadowed_builtin(scope_id, _GUARD_BUILTINS[guard.pred_kind]):
            return False
        ca = ls._unique_exact(_operand(state, scope_id, gv))
        return ca in _BOOL_ATOMS and (ca == TRUE_ATOM_ID) != edge.guard_polarity

    def _unsigned_truth(
        self, state: _State, scope_id: cfg.ScopeId, edge: cfg.CFGEdge, opts: AbstractInterpOptions
    ) -> _State | None:
        gv = edge.guard_var
        if gv is None or edge.guard_polarity is None or not opts.enable_short_circuit_cofactoring:
            return state
        val = _operand(state, scope_id, gv)
        if not (val.is_closed_exact() and bool(val.v_exact) and all(a in _BOOL_ATOMS for a in val.v_exact)):
            return state
        return state if self._is_literal_or_pep562(scope_id, gv) else _keep(state, (scope_id, gv), val, edge.guard_polarity, self._literal_truth)

    def refine_edge_state(
        self, state: _State, scope_id: cfg.ScopeId, edge: cfg.CFGEdge, opts: AbstractInterpOptions
    ) -> _State | None:
        """Return the edge's local facts, or None for a proved contradiction."""
        if not opts.enable_branch_refinement or edge.channel not in (cfg.EdgeChannel.NORMAL, cfg.EdgeChannel.LOOP_BACK):
            return state
        guard = edge.guard_spec
        if guard is None:
            return self._unsigned_truth(state, scope_id, edge, opts)
        if self._contradicts_type_guard_bool(state, scope_id, edge, guard, opts):
            return None
        key, value, rhs = (scope_id, guard.subject_var), _operand(state, scope_id, guard.subject_var), _operand(state, scope_id, guard.rhs_var)
        if value == _BOTTOM:
            return state
        kind = guard.pred_kind
        if kind in _NATIVE_INTROSPECTION and not self._modeled(guard, value, rhs, state, scope_id):
            return state
        if kind in _COMPARISONS:
            return self._comparison(state, key, guard, value, rhs, opts)
        if kind is _Guard.IN_CONTAINER:
            return self._membership(state, guard, value, rhs)
        predicate = self._atom_check(guard, value, rhs, state, opts)
        return state if predicate is None else _keep(state, key, value, guard.polarity, predicate)

    def _modeled(
        self, guard: cfg.EdgeGuardSpec, value: _Value, rhs: _Value, state: _State, scope_id: cfg.ScopeId = cfg.ScopeId(0)
    ) -> bool:
        if self.modeled_predicate is None:
            is_cmp = guard.pred_kind in _COMPARISONS and guard.cmp_op not in ("is", "is_not")
            return is_cmp or self._native_introspection_ok(scope_id, guard, value, rhs)
        operands = (value,) if guard.rhs_var is None else (value, rhs)
        return self.modeled_predicate(guard, operands, state)

    def _atom_check(
        self, guard: cfg.EdgeGuardSpec, value: _Value, rhs: _Value, state: _State, opts: AbstractInterpOptions
    ) -> _AtomCheck | None:
        kind = guard.pred_kind
        if kind in (_Guard.IS_NONE, _Guard.IS_NOT_NONE):
            return lambda atom: self._none_test(atom, kind is _Guard.IS_NONE)
        if kind is _Guard.TRUTH and opts.enable_short_circuit_cofactoring and self.safe_primitive_truth(value):
            return self._literal_truth
        if kind is _Guard.CALLABLE:
            return self._callable
        right = ls._unique_exact(rhs)
        if right is None:
            return None
        if kind in _TYPE_GUARDS:
            return lambda atom: self._type(kind, atom, right, state)
        label = self.intern.get_atom(right).const_val
        check = self.attribute_check
        return (lambda atom: check(atom, label, state)) if kind is _Guard.HASATTR and isinstance(label, str) and check is not None else None

    def _none_test(self, atom: AtomId, is_none: bool) -> bool | None:
        desc = self.intern.get_atom(atom)
        if desc.kind in (_Atom.CLASS_REP, _Atom.INSTANCE):
            return None if desc.class_qualname is None else (desc.class_qualname == "builtins.NoneType") == is_none
        return (desc.kind is _Atom.CONST_NONE) == is_none

    def safe_primitive_truth(self, value: _Value) -> bool:
        """Establish that normal truth testing needs no user protocol invocation."""
        return (
            value.is_closed_exact()
            and bool(value.v_exact)
            and all(self.intern.get_atom(AtomId(atom)).kind in _PRIMITIVE_TRUTH for atom in value.v_exact)
        )

    def _literal_truth(self, atom: AtomId) -> bool | None:
        desc = self.intern.get_atom(atom)
        return None if desc.kind in (_Atom.INT_TOP, _Atom.STR_TOP) else bool(desc.const_val)

    def _callable(self, atom: AtomId) -> bool | None:
        kind = self.intern.get_atom(atom).kind
        return True if kind in _CALLABLES else (False if kind in _BUILTIN_TYPES else None)

    def _type(self, kind: cfg.GuardPredKind, atom: AtomId, rhs: AtomId, state: _State) -> bool | None:
        target = self.intern.get_atom(rhs)
        if target.kind is not _Atom.CLASS:
            return None
        desc = self.intern.get_atom(atom)
        if kind is _Guard.ISSUBCLASS and desc.kind is not _Atom.CLASS:
            return None
        if self.type_relation is not None and (evidence := self.type_relation(kind, atom, rhs, state)) is not None:
            return evidence
        actual = desc.qualname if kind is _Guard.ISSUBCLASS else _BUILTIN_TYPES.get(desc.kind)
        builtin = _builtin_relation(kind, actual, target.qualname)
        return self._live_type(kind, atom, rhs, state) if builtin is None else builtin

    def _live_type(self, kind: cfg.GuardPredKind, atom: AtomId, target: AtomId, state: _State) -> bool | None:
        live = state.live_class_map.get(atom)
        classes = (atom,) if kind is _Guard.ISSUBCLASS else tuple(map(AtomId, live or ()))
        if not classes:
            return None
        if kind is _Guard.TYPE_IS:
            return _uniform(set(cls == target for cls in classes))
        if self.symbols is None:
            return None
        meta, outcomes = LocalMetaInterpreter(), set[bool]()
        for cls in classes:
            order = meta.linearize_class_mro(cls, state, self.symbols, self.intern)
            if not order.is_exact_closed:
                return None
            outcomes.add(target in order.mro_classes)
        return _uniform(outcomes)

    def _boolean_atom_matches(self, atom: AtomId, target: AtomId) -> bool | None:
        return (atom == target) if atom in _BOOL_ATOMS else (False if self.intern.get_atom(atom).kind in _INTEGERS else None)

    def _apply_scalar_domain(
        self, state: _State, key: _Key, value: _Value, old: ScalarFactBundle,
        domain: IntLattice | StrLattice, opts: AbstractInterpOptions,
    ) -> _State | None:
        if domain.is_bot:
            return None
        narrowed = _keep(state, key, value, True, lambda atom: _fits_domain(self.intern.get_atom(atom), domain))
        facts = replace(old, int_val=domain) if isinstance(domain, IntLattice) else replace(old, str_val=domain)
        return _update_scalar(narrowed, key, facts, opts)

    def _comparison(
        self, state: _State, key: _Key, guard: cfg.EdgeGuardSpec,
        value: _Value, rhs: _Value, opts: AbstractInterpOptions,
    ) -> _State | None:
        op, constant = _signed_operator(guard, value), ls._unique_exact(rhs)
        if op is None or constant is None or not self._modeled(guard, value, rhs, state, key[0]):
            return state
        if op in ("is", "is_not"):
            matches = partial(self._boolean_atom_matches, target=constant)
            return _keep(state, key, value, op == "is", matches) if constant in _BOOL_ATOMS else state
        bound = _comparison_bound(self.intern.get_atom(constant))
        if bound is None:
            return state
        atoms = tuple(self.intern.get_atom(AtomId(atom)) for atom in value.v_exact)
        old = state.scalar_map.get(key) or ScalarFactBundle()
        domain = _comparison_domain(atoms, old, op, bound)
        return state if domain is None else self._apply_scalar_domain(state, key, value, old, domain, opts)

    def _membership(
        self, state: _State, guard: cfg.EdgeGuardSpec, key_value: _Value, receiver: _Value
    ) -> _State | None:
        key, target = KeySig.from_builtin_value(key_value, self.intern), self._trusted_dict(receiver, state)
        if key is None or target is None or guard.cmp_op not in ("", "in", "not in"):
            return state
        atom, mapping = target
        value, old = mapping.lookup_getitem(key, self.norm)
        required = Presence.PRESENT if guard.polarity != (guard.cmp_op == "not in") else Presence.ABSENT
        found = old.meet(required)
        if found is Presence.BOT:
            return None
        if found is old:
            return state
        prior = mapping.entries.get(key)
        entry = DictSlotEntry(found, value, key_value if prior is None else prior.key_value)
        return replace(state, dict_map=state.dict_map.put(atom, replace(mapping, entries=mapping.entries.put(key, entry))))

    def _trusted_dict(self, receiver: _Value, state: _State) -> tuple[AtomId, DictMapVal] | None:
        atom = ls._unique_exact(receiver)
        if atom is None or state.alloc_counts.get(atom) is not ls.AllocCount.ONE:
            return None
        desc = self.intern.get_atom(atom)
        if (desc.kind, desc.class_qualname) != (_Atom.INSTANCE, "builtins.dict"):
            return None
        mapping = state.dict_map.get(atom)
        if mapping is None or ls.FieldSlotKey(atom, "any_key", "*") in state.heap_ver_map:
            return None
        if mapping.unknown_key_domain != _BOTTOM or mapping.unknown_key_val != _BOTTOM:
            return None
        return None if any(key.kind not in ("str", "int") for key, _ in mapping.entries.items()) else (atom, mapping)


def _uniform(outcomes: set[bool]) -> bool | None:
    return next(iter(outcomes)) if len(outcomes) == 1 else None


def _builtin_relation(kind: cfg.GuardPredKind, actual: str | None, expected: str | None) -> bool | None:
    if actual not in _TYPE_NAMES or expected not in _TYPE_NAMES:
        return None
    if kind is _Guard.TYPE_IS:
        return actual == expected
    return actual == expected or expected == "builtins.object" or (actual, expected) == ("builtins.bool", "builtins.int")


def _update_scalar(
    state: _State | None, key: _Key, facts: ScalarFactBundle, opts: AbstractInterpOptions
) -> _State | None:
    if state is None or opts.scalar_domain_level is ScalarDomainLevel.ATOMS_ONLY:
        return state
    if opts.scalar_domain_level is ScalarDomainLevel.BOUNDED_CONSTS and (
        facts.int_val.consts is None or facts.str_val.consts is None
    ):
        return state
    return state if state.scalar_map.get(key) == facts else replace(state, scalar_map=state.scalar_map.put(key, facts))
