"""Translate typed IR to conservative, session-local inclusion constraints."""

from __future__ import annotations

import ast
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import assert_never

from pythonstan.graph.cfg_model import BlockId, ControlFlowGraph, ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.global_base import (
    builtin_summaries as bs,
    class_lifecycle_hooks as clh,
    constraints_decorators as cd,
    constraints_entries as ce,
    constraints_imports as ci,
    constraints_initializers as cz,
    constraints_stmts,
)
from pythonstan.tcb_core.global_base.constraints_entries import (
    _EntryRoot,
    encode_tuple_index_key as encode_tuple_index_key,
)
from pythonstan.tcb_core.global_base.constraints_stmts import (
    ConstraintKind as ConstraintKind,
    DictionaryLiteralLayout as DictionaryLiteralLayout,
    InclusionConstraint as InclusionConstraint,
    _constant_keys,
    _FlowStmt,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.options import ContainerSensitivityMode, PointerAnalysisOptions
from pythonstan.tcb_core.protocols import SymbolIndexView

_DEFAULT_POINTER_OPTIONS = PointerAnalysisOptions()


@dataclass(frozen=True, slots=True)
class _SourceEvidence:
    """Project-wide evidence shared by each scope's constraint translation."""

    builtin_object: bool
    native_keys: frozenset[StmtId] = frozenset()
    literal_typeerrors: frozenset[StmtId] = frozenset()
    inert_iterators: bool = False
    passive_namespaces: Mapping[ScopeId, bool] = field(default_factory=dict)
    class_calls: Mapping[ScopeId, tuple[StmtId, ...]] = field(default_factory=dict)
    functools: cd.FunctoolsSnapshot | None = None


class _ScopeConstraints:
    """Accumulate the fixed and deferred constraints for one scope."""

    def __init__(
        self,
        scope: ir.IRScopeUnit,
        index: SymbolIndexView,
        intern: ids.SessionInternTable,
        evidence: _SourceEvidence,
        pointer_opts: PointerAnalysisOptions,
    ) -> None:
        self.scope, self.evidence, self.options = scope, evidence, pointer_opts
        self.index, self.intern = index, intern
        self.constraints, self.allocs = list[InclusionConstraint](), dict[str, list[ids.AtomId]]()
        self.keys, self.locals = _constant_keys(scope), cz._scope_bindings(scope)
        self.cells = dict((*scope.cell_bindings, *scope.free_bindings))
        self.unemitted_free_vars = scope.free_vars.difference(self.cells)
        self.module = ci._module_unit(scope, index)
        self.dec_plan = cd.plan_scope_decorators(scope, self.module, index, intern, snapshot=evidence.functools)
        self.starred_elements = {
            s.target for s in scope.stmts if isinstance(s, ir.IRCallStmt) and s.func_var == "$opaque_Starred"
        }
        self.builtin_facts, self.checked_stars = set[ids.SlotId](), dict[str, bool]()
        self.import_index = index if isinstance(index, ci._ImportIndex) else None
        self.has_stars = any(
            isinstance(s, ir.IRImportStmt) and s.imported_symbol == "*" for s in self.module.stmts
        )
        self.builtins, self.params = bs.BuiltinSummaryRegistry(), set[str | None]()
        if sig := scope.param_sig:
            self.params.update((*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params))
            self.params.update((sig.vararg_name, sig.kwarg_name))

    def _var(self, name: str) -> ids.SlotId:
        cell = self.cells.get(name)
        if cell is not None:
            return self.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.CELL, cell, ""))
        if name in self.params:
            return self.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.PARAM, self.scope.scope_id, name))
        owner = self.module.scope_id if name in self.scope.global_vars else self.scope.scope_id
        return self.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.VAR, owner, name))

    def _read(self, stmt_id: StmtId, name: str) -> ids.SlotId:
        slot = self._var(name)
        if name in self.unemitted_free_vars:
            self._open(stmt_id, slot)
            return slot
        star_bound = self._star_binding(stmt_id, name, slot)
        if name == "object" and self.scope.kind is ir.ScopeKind.MODULE:
            self._read_object_builtin(stmt_id, slot)
            return slot
        if star_bound or name in self.locals or name in self.params or name in self.cells:
            return slot
        if slot not in self.builtin_facts:
            opaque = name.startswith("$opaque_")
            qualname = name if opaque else f"builtins.{name}"
            rule = self.builtins.lookup(qualname)
            if opaque or rule.kind is not bs.BuiltinTransferKind.UNMODELED_NATIVE_EXT:
                self._atom(stmt_id, slot, ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, qualname))
                self.builtin_facts.add(slot)
        return slot

    def _tuple_elements(self, stmt: ir.IRAllocObj, atom: ids.AtomId) -> tuple[ids.SlotId, ...] | None:
        fixed_shape = self.starred_elements.isdisjoint(stmt.elem_vars)
        eager_slots = fixed_shape and not (
            self.options.container_sensitivity is ContainerSensitivityMode.COARSE_ELEM
            or len(stmt.elem_vars) > self.options.max_tuple_exact_slots
        )
        if not fixed_shape:
            self._open(stmt.stmt_id, self._field(atom, ids.SlotKind.FIELD_ANY, "*"))
        elements = []
        for position, element in enumerate(stmt.elem_vars):
            value = self._read(stmt.stmt_id, element)
            elements.append(value)
            if eager_slots:
                field_slot = self._field(atom, ids.SlotKind.TUPLE_IDX, encode_tuple_index_key(position))
                self._emit(stmt.stmt_id, ConstraintKind.COPY, value, field_slot)
            self._store_field(stmt.stmt_id, atom, value, "*")
        return tuple(elements) if fixed_shape else None

    def _heap(self, stmt: ir.IRLoadAttr | ir.IRLoadSubscr | ir.IRStoreAttr | ir.IRStoreSubscr) -> None:
        if isinstance(stmt, ir.IRLoadAttr) and (ft_q := self.dec_plan.ft_attr_atoms.get(stmt.stmt_id)) is not None:
            self._read(stmt.stmt_id, stmt.base_var)
            anchor = self._anchor(stmt.stmt_id, stmt.target)
            self._atom(stmt.stmt_id, anchor, ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, ft_q))
            return
        base = self._read(stmt.stmt_id, stmt.base_var)
        member = (
            stmt.attr_name if isinstance(stmt, ir.IRLoadAttr | ir.IRStoreAttr) else self.keys.get(stmt.index_var, "*")
        )
        if isinstance(stmt, ir.IRLoadAttr | ir.IRLoadSubscr):
            sid, anchor = stmt.stmt_id, self._anchor(stmt.stmt_id, stmt.target)
            kind = ConstraintKind.LOAD_ATTR if isinstance(stmt, ir.IRLoadAttr) else ConstraintKind.LOAD_SUBSCR
            idx = self._read(sid, stmt.index_var) if isinstance(stmt, ir.IRLoadSubscr) else None
            self._emit(sid, kind, base, anchor, member_name=member, anchor_slot=anchor, index_slot=idx)
            return
        value = self._read(stmt.stmt_id, stmt.value_var)
        kind = ConstraintKind.STORE_ATTR if isinstance(stmt, ir.IRStoreAttr) else ConstraintKind.STORE_SUBSCR
        self._emit(stmt.stmt_id, kind, value, base, member_name=member)
        if isinstance(stmt, ir.IRStoreSubscr):
            for atom in self.allocs.get(stmt.base_var, ()):
                self._store_field(stmt.stmt_id, atom, value, member)

    def _metaclass_calls(self, site: StmtId, meta: ids.SlotId, target: ids.SlotId) -> None:
        for member in ("__new__", "__init__"):
            callee = self._var(f"@meta:{site}:{member}")
            self._emit(site, ConstraintKind.LOAD_ATTR, meta, callee, member_name=member)
            receiver = meta if member == "__new__" else target
            result = target if member == "__new__" else None
            self._emit(site, ConstraintKind.CALL, callee, result, member_name=member, pos_arg_slots=((receiver, False),))

    def _return(self, stmt: ir.IRReturnStmt) -> None:
        ret = self._result_slot("return")
        if stmt.value_var is None:
            self._atom(stmt.stmt_id, ret, ids.AtomDescriptor(ids.AtomKind.CONST_NONE, "None"))
        else:
            self._emit(stmt.stmt_id, ConstraintKind.COPY, self._read(stmt.stmt_id, stmt.value_var), ret)

    def _literal_or_copy(self, stmt: ir.IRAssignConst | ir.IRCopyVar) -> None:
        target = self._var(stmt.target)
        if isinstance(stmt, ir.IRCopyVar):
            self._emit(stmt.stmt_id, ConstraintKind.COPY, self._read(stmt.stmt_id, stmt.source), target)
            return
        kind, value = ids.AtomKind[f"CONST_{stmt.lit_kind.name}"], stmt.lit_val
        if isinstance(value, float):
            descriptor = ids.AtomDescriptor(kind, repr(value), class_qualname="builtins.float")
        else:
            descriptor = ids.AtomDescriptor(kind, repr(value), const_val=value)
        self._atom(stmt.stmt_id, target, descriptor)

    def _flow(self, stmt: _FlowStmt) -> None:
        match stmt:
            case ir.IRReturnStmt():
                return self._return(stmt)
            case ir.IRYieldStmt(target=target) | ir.IRCatchExc(target_var=target):
                if target is not None:
                    self._open(stmt.stmt_id, self._var(target))
                if isinstance(stmt, ir.IRYieldStmt):
                    yielded = self._read(stmt.stmt_id, stmt.yielded_var)
                    self._emit(stmt.stmt_id, ConstraintKind.COPY, yielded, self._result_slot("yield"))
                return
            case ir.IRGoto() | ir.IRRaiseStmt() | ir.IRJumpCond():
                for name in ir.stmt_read_vars(stmt):
                    self._read(stmt.stmt_id, name)
                return
        assert_never(stmt)

    _read_object_builtin = ci._read_object_builtin
    _record_import = ci._record_import
    _lexical_import = ci._lexical_import
    _bind_import_atoms = ci._bind_import_atoms
    _import_atom = ci._import_atom
    _star_binding = ci._star_binding
    _load_star_candidates = ci._load_star_candidates

    _emit = constraints_stmts._emit
    _fact = constraints_stmts._fact
    _atom = constraints_stmts._atom
    _open = constraints_stmts._open
    _field = constraints_stmts._field
    _store_field = constraints_stmts._store_field
    _allocation_atom = constraints_stmts._allocation_atom
    _allocate = constraints_stmts._allocate
    _anchor = constraints_stmts._anchor
    _call = constraints_stmts._call
    _result_slot = constraints_stmts._result_slot
    _operation = constraints_stmts._operation

    def _translate(self, stmt: ir.IRStmt) -> None:
        if isinstance(stmt, ops.IROpStmt):
            return self._operation(stmt)
        if isinstance(stmt, _FlowStmt):
            return self._flow(stmt)
        match stmt:
            case ir.IRAssignConst() | ir.IRCopyVar():
                return self._literal_or_copy(stmt)
            case ir.IRAllocObj():
                return self._allocate(stmt)
            case ir.IRLoadAttr() | ir.IRLoadSubscr() | ir.IRStoreAttr() | ir.IRStoreSubscr():
                return self._heap(stmt)
            case ir.IRCallStmt():
                return self._call(stmt)
            case ir.IRImportStmt():
                return self._record_import(stmt)
            case ir.IRFuncDef() | ir.IRClassDef():
                return ce._record_definition(self, stmt)
        assert_never(stmt)

    def build(self) -> list[InclusionConstraint]:
        for stmt in self.scope.stmts:
            if isinstance(stmt, ir.IRAllocObj):
                self.allocs.setdefault(stmt.target, []).append(self._allocation_atom(stmt))
        for stmt in self.scope.stmts:
            self._translate(stmt)
        return self.constraints


def build_module_constraints(
    scope: ir.IRScopeUnit,
    sym_index: SymbolIndexView,
    intern: ids.SessionInternTable,
    norm: ConstantQuotientNormalizer,
    *,
    evidence: _SourceEvidence | None = None,
    pointer_opts: PointerAnalysisOptions = _DEFAULT_POINTER_OPTIONS,
) -> list[InclusionConstraint]:
    """Translate a scope into base facts and deferred inclusion constraints."""
    if evidence is None:
        units = tuple(map(sym_index.get_scope_unit, sym_index.scope_ids_in_project()))
        evidence = _SourceEvidence(ci._object_binding_available((*units, scope)))
    return _ScopeConstraints(scope, sym_index, intern, evidence, pointer_opts).build()


def emit_entry_root_constraints(
    roots: Sequence[_EntryRoot],
    sym_index: SymbolIndexView,
    intern: ids.SessionInternTable,
    *,
    object_based: frozenset[ScopeId] = frozenset(),
) -> tuple[InclusionConstraint, ...]:
    """Activate external roots with unknown arguments and no observed caller."""
    return tuple(
        constraint
        for root in sorted(roots, key=lambda entry: entry.target_scope_id)
        if root.open_caller
        for constraint in ce._entry_call_constraints(root, sym_index, intern, object_based)
    )


class ConservativeConstraintBuilder:
    """Build all project inclusion constraints in stable scope order."""

    def build_project_constraints(
        self,
        scopes: Sequence[ir.IRScopeUnit],
        sym_index: SymbolIndexView,
        intern: ids.SessionInternTable,
        norm: ConstantQuotientNormalizer,
        *,
        entry_roots: Sequence[_EntryRoot] = (),
        module_trees: Mapping[ScopeId, ast.Module] | None = None,
        pointer_opts: PointerAnalysisOptions = _DEFAULT_POINTER_OPTIONS,
    ) -> tuple[InclusionConstraint, ...]:
        """Translate all registered scope units, sharing session identities."""
        avail = ci._object_binding_available(scopes)
        inits = cz._literal_typeerror_initializers(scopes, module_trees, avail)
        evidence = _SourceEvidence(
            avail,
            ce._native_key_definitions(scopes, module_trees, avail),
            inits,
            ce._iterator_declarations_inert(scopes, module_trees, avail),
            cz._passive_source_namespaces(scopes, module_trees, inits),
            cz._declared_source_class_calls(scopes, module_trees) if avail else {},
            functools=cd.FunctoolsSnapshot(sym_index) if scopes else None,
        )
        raw_source = tuple(
            constraint
            for scope in sorted(scopes, key=lambda unit: unit.scope_id)
            for constraint in build_module_constraints(
                scope, sym_index, intern, norm, evidence=evidence, pointer_opts=pointer_opts
            )
        )
        source = clh.apply_lifecycle_and_protocol_hooks(raw_source, scopes, sym_index, intern)
        object_based = (
            frozenset(owner for scope in scopes for owner in ce._object_base_snapshots(scope))
            if avail and entry_roots
            else frozenset()
        )
        extra = _emit_subtracted_open_ports(scopes, sym_index, intern, evidence.functools)
        roots = emit_entry_root_constraints(entry_roots, sym_index, intern, object_based=object_based)
        return source + roots + extra


def _open_port_fact(
    stmt_id: StmtId, scope_id: ScopeId, slot: ids.SlotId, port: ids.PortId
) -> InclusionConstraint:
    val = ProductLatticeVal.from_open_port(port)
    return InclusionConstraint(ConstraintKind.BASE_FACT, stmt_id, scope_id, None, slot, val)


def _collect_backedge_cone(
    cfg: ControlFlowGraph,
    header_bid: BlockId,
    hdr_stmt: StmtId,
    rpo: Mapping[BlockId, int],
    loop_blocks: dict[BlockId, StmtId],
) -> None:
    hdr_rpo = rpo.get(header_bid, 0)
    queue = [e.src for e in cfg.preds(header_bid) if rpo.get(e.src, -1) >= hdr_rpo]
    seen = {header_bid}
    loop_blocks[header_bid] = hdr_stmt
    while queue:
        cur = queue.pop()
        if cur not in seen:
            seen.add(cur)
            loop_blocks.setdefault(cur, hdr_stmt)
            queue.extend(
                pe.src for pe in cfg.preds(cur) if pe.src not in seen and rpo.get(pe.src, -1) >= hdr_rpo
            )


def _loop_header_by_block(cfg: ControlFlowGraph) -> dict[BlockId, StmtId]:
    rpo = {b: i for i, b in enumerate(cfg.reverse_postorder())}
    loop_blocks: dict[BlockId, StmtId] = {}
    for blk in cfg.blocks:
        if blk.is_loop_header:
            hdr = blk.stmts[0] if blk.stmts else StmtId(0)
            _collect_backedge_cone(cfg, blk.block_id, hdr, rpo, loop_blocks)
    return loop_blocks


def _loop_accum_open_ports(
    unit: ir.IRScopeUnit, sym_index: SymbolIndexView, intern: ids.SessionInternTable
) -> Iterator[InclusionConstraint]:
    try:
        cfg = sym_index.get_cfg(unit.scope_id)
    except LookupError:
        return
    stmt_by_id = {s.stmt_id: s for s in unit.stmts}
    const_vars = {s.target for s in unit.stmts if isinstance(s, ir.IRAssignConst)}
    for bid, hdr_stmt in _loop_header_by_block(cfg).items():
        for sid in cfg.get_block(bid).stmts:
            st = stmt_by_id.get(sid)
            if isinstance(st, ir.IRStoreSubscr) and st.index_var not in const_vars:
                slot = intern.intern_slot(ids.make_var_slot_desc(unit.scope_id, st.base_var))
                port = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.OPEN_LOOP_ACCUM, hdr_stmt, None))
                yield _open_port_fact(st.stmt_id, unit.scope_id, slot, port)


def _emit_subtracted_open_ports(
    scopes: Sequence[ir.IRScopeUnit],
    sym_index: SymbolIndexView,
    intern: ids.SessionInternTable,
    snapshot: cd.FunctoolsSnapshot | None = None,
) -> tuple[InclusionConstraint, ...]:
    """Emit typed OPEN_DECORATOR_CLOSURE and OPEN_LOOP_ACCUM ports without Stage-1 heuristics."""
    extra: list[InclusionConstraint] = []
    known_names = {u.qualname.rsplit(".", 1)[-1] for u in scopes}
    by_id = {u.scope_id: u for u in scopes}
    for unit in scopes:
        extra.extend(cd.decorator_open_ports(unit, by_id, known_names, intern, sym_index, snapshot=snapshot))
        extra.extend(_loop_accum_open_ports(unit, sym_index, intern))
    return tuple(extra)
