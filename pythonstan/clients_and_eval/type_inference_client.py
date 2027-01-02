"""Project inferred types onto the normalized DyPyBench lexical coordinates."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import chain
from types import MappingProxyType
from typing import Final, TypeVar

from pythonstan.clients_and_eval.projection_guards_v31 import obligations
from pythonstan.clients_and_eval.scope_projections import ScopeProjections, _param_names
from pythonstan.tcb_core.gates.formal_closure_v31 import BoundFormals
from pythonstan.tcb_core.global_base.provenance_contexts import SPECULATIVE_VERSION
from pythonstan.clients_and_eval import exact_type_proj as _etp, local_refinement_proj as _lrp
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.backfill.producer_backfill import ModeACallOverlay
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor, AtomId, AtomKind, SlotId, SlotKind
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.orchestrator import SessionOutput

_SCALARS: Final = MappingProxyType({
    **dict.fromkeys((AtomKind.CONST_INT, AtomKind.INT_TOP), "builtins.int"),
    **dict.fromkeys((AtomKind.CONST_STR, AtomKind.STR_TOP), "builtins.str"),
    **dict.fromkeys((AtomKind.CONST_FLOAT, AtomKind.FLOAT_TOP), "builtins.float"),
    AtomKind.CONST_BOOL: "builtins.bool", AtomKind.CONST_BYTES: "builtins.bytes",
    AtomKind.CONST_NONE: "NoneType", AtomKind.MODULE: "builtins.module",
    AtomKind.GENERATOR: "builtins.generator", AtomKind.COROUTINE: "typing.Coroutine",
    AtomKind.DICT_VIEW: "collections.abc.MappingView",
})
_CALLABLES: Final = frozenset((AtomKind.FUNCTION, AtomKind.BOUND_METHOD, AtomKind.BUILTIN_FUNC))
_CONTAINERS: Final = frozenset(("dict", "list", "tuple", "set", "frozenset"))
_TRIVIAL: Final = frozenset(("Any", "typing.Any", "builtins.object", "object", "Top"))
_SCOPED: Final = frozenset((SlotKind.VAR, SlotKind.PARAM, SlotKind.RET))
_FIELDS: Final = frozenset((SlotKind.FIELD_CONST, SlotKind.FIELD_ANY, SlotKind.TUPLE_IDX))
_BOTTOM: Final = ProductLatticeVal.bottom()
_DICT_VIEWS: Final = frozenset(("builtins.dict_keys", "builtins.dict_values", "builtins.dict_items"))
_Projection = TypeVar("_Projection")

def project_session_output(
    output: SessionOutput, project: Callable[[SessionOutput], _Projection], *, current: bool
) -> _Projection:
    """Check an orchestrated live request while keeping independent views usable."""
    if current and isinstance(output, SessionOutput):
        proof = output._publication
        if proof is not None and proof.solver is output.pt_solver and proof.revision is not None:
            return output.read_current(project)
    return project(output)

@dataclass(frozen=True, slots=True, order=True)
class NormalizedTypeRecord:
    """One lexical query, ordered type names, and its unresolved boundary flag."""
    module: str
    lexical_scope: str
    var_location: str
    inferred_types: tuple[str, ...]
    has_open_boundary: bool

def _has_exact_support(value: ProductLatticeVal) -> bool:
    return bool(value.v_exact) and value.is_closed_exact()

def accepts_call_refinement(
    value: ProductLatticeVal, kinds: Iterable[AtomKind], *, verified_bound: bool = False
) -> bool:
    """Accept closed function targets and explicitly verified bound receivers."""
    allowed = (AtomKind.FUNCTION, AtomKind.BOUND_METHOD) if verified_bound else (AtomKind.FUNCTION,)
    return _has_exact_support(value) and all(kind in allowed for kind in kinds)

def _closed_atoms(output: SessionOutput, value: ProductLatticeVal) -> tuple[AtomDescriptor, ...]:
    return tuple(map(output.intern.get_atom, map(AtomId, value.v_exact))) if value.is_closed_exact() else ()

def native_dispatch_open(output: SessionOutput, slots: Sequence[SlotId]) -> bool:
    """Report whether a native operation has fully witnessed dispatch."""
    for slot in slots:
        targets = _closed_atoms(output, output.pt_solver.get_slot_val(slot))
        if not targets or any(atom.kind is not AtomKind.BUILTIN_FUNC for atom in targets):
            return True
    return not slots

def deletion_hook_changes(scope: ir.IRScopeUnit) -> bool:
    """Recognize explicit writes and resolved legacy attribute deletes."""
    hooks, literals = {"__delitem__", "__bases__", "__class__"}, set[str]()
    for stmt in scope.stmts:
        match stmt:
            case ir.IRStoreAttr(attr_name=name) if name in hooks:
                return True
            case ir.IRAssignConst(target=var, lit_val=name) if name in hooks:
                literals.add(var)
            case ir.IRCallStmt(func_var="$opaque_Delete", subscript_delete=None, target=None, pos_args=(( _, False), (key, False)), kw_args=()):
                if key.startswith("$ir_") and key in literals:
                    return True
    return False

def has_direct_method(output: SessionOutput, owner: ir.IRScopeUnit, name: str, values: Sequence[ProductLatticeVal]) -> bool:
    """Match an unadorned declaration against the materialized class binding."""
    match [stmt for stmt in owner.stmts if name in ir.stmt_write_vars(stmt)]:
        case [ir.IRFuncDef(decorator_vars=())] if owner.kind is ir.ScopeKind.CLASS:
            expected = AtomDescriptor(AtomKind.FUNCTION, f"{owner.qualname}.{name}")
            return bool(values) and all(_closed_atoms(output, v) == (expected,) for v in values)
    return False

def call_target_projection(
    output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], value: ProductLatticeVal,
    refined: Sequence[tuple[AtomDescriptor, str]], coarse: Sequence[tuple[AtomDescriptor, str]],
    canonical: Callable[[str], str], *,
    consumer_scope: ir.IRScopeUnit | None = None,
    method_lookup: Callable[[str, str], str | None] | None = None,
) -> tuple[frozenset[str], frozenset[str]] | None:
    """Project exact call evidence after validating refined bound receivers."""
    return _lrp.project_call_targets(
        output, scopes, value, refined, coarse, canonical,
        consumer_scope=consumer_scope, method_lookup=method_lookup,
    )

def mode_a_call_targets(
    output: SessionOutput, site: StmtId, anchors: Sequence[SlotId], record: ModeACallOverlay
) -> tuple[frozenset[str], frozenset[str]] | None:
    """Check snapshot identity before using a stored consumer-only replacement."""
    local, solver = output.call_target_refinements.get(site), output.pt_solver
    if tuple(anchors) != (record.anchor,) or not _has_exact_support(record.local):
        return None
    if (local is not None and local != record.local) or not record.matches_allocations(output.refined_queries):
        return None
    fresh = (solver.get_slot_val(record.anchor), output.tamper_indexer.current_epoch()) == (record.raw, record.tamper_epoch)
    return (record.selected, record.excluded) if fresh and record.matches_constructors(solver) else None

def _receiver_instance(output: SessionOutput, method: AtomDescriptor) -> tuple[AtomId, AtomDescriptor] | None:
    rid = method.receiver_atom
    if rid is None or not 0 <= rid < output.intern.atom_count():
        return None
    recv = output.intern.get_atom(rid)
    return (rid, recv) if recv.kind is AtomKind.INSTANCE and recv.alloc_stmt_id is not None else None

def _has_refined_bound_receiver(
    output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], method: AtomDescriptor,
    *, witness_scope: ir.IRScopeUnit | None = None,
) -> bool:
    """Verify the exact allocated instance behind a bound target and its lexical owner."""
    return _lrp.has_verified_bound_receiver(output, scopes, method, witness_scope=witness_scope)

def _has_synthetic_method_receiver(output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], method: AtomDescriptor) -> bool:
    if (pair := _receiver_instance(output, method)) is None or pair[1].alloc_stmt_id is None or pair[1].alloc_stmt_id > -2:
        return False
    owner, member = scopes.get(pair[1].class_qualname or ""), scopes.get(method.qualname)
    return bool(owner and member and owner.kind is ir.ScopeKind.CLASS and member.kind is ir.ScopeKind.FUNCTION)

def _is_witnessed_open_target(
    output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], scope: ir.IRScopeUnit,
    site: StmtId, target: AtomDescriptor, zero_coarse: bool,
) -> bool:
    if target.kind is AtomKind.FUNCTION and site not in output.mode_a_overlays:
        return target.qualname.replace(":", ".") in scopes
    if target.kind is not AtomKind.BOUND_METHOD:
        return False
    if _has_synthetic_method_receiver(output, scopes, target):
        return True
    return zero_coarse and _has_refined_bound_receiver(output, scopes, target, witness_scope=scope)

def witnessed_bound_targets(
    output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], scope: ir.IRScopeUnit, site: StmtId
) -> Iterable[str]:
    """Expose source-backed bound or breakthrough targets while leaving call contexts open."""
    value = output.call_target_refinements.get(site)
    if value is None or not value.omega_open or not value.v_exact:
        return
    coarse = output.pt_solver.get_slot_val(output.intern.intern_slot(ids.make_call_target_slot_desc(site)))
    zero_coarse = not coarse.v_exact and bool(coarse.omega_open)
    for atom in value.v_exact:
        target = output.intern.get_atom(AtomId(atom))
        if _is_witnessed_open_target(output, scopes, scope, site, target, zero_coarse):
            yield target.qualname

def format_atom_runtime_type(desc: AtomDescriptor, elem_types: tuple[str, ...] = ()) -> str:
    """Map an abstract atom or a one-level container to its runtime spelling."""
    if desc.kind is AtomKind.DICT_VIEW and desc.class_qualname in _DICT_VIEWS:
        return desc.class_qualname
    if (scalar := _SCALARS.get(desc.kind)) is not None:
        return scalar
    if desc.kind in _CALLABLES:
        return "typing.Callable"
    name = (desc.class_qualname or desc.qualname).replace(":", ".")
    if desc.kind is AtomKind.CLASS:
        return f"builtins.type[{name}]"
    if name in _CONTAINERS:
        name = f"builtins.{name}"
    if name.removeprefix("builtins.") in _CONTAINERS and elem_types and _TRIVIAL.isdisjoint(elem_types):
        sep = ", " if name in ("builtins.dict", "builtins.tuple") else " | "
        return f"{name}[{sep.join(elem_types)}]"
    return name

def canonical_runtime_type_name(name: str) -> str:
    """Normalize comparable runtime labels without changing the exported type names."""
    base = name.partition("[")[0].replace(":", ".")
    if base in ("None", "NoneType", "builtins.NoneType"):
        return "NoneType"
    if base in ("builtins.function", "builtins.method", "builtins.builtin_function_or_method"):
        return "typing.Callable"
    if base in _CONTAINERS or base in ("int", "float", "str", "bool", "bytes", "object", "type"):
        return f"builtins.{base}"
    return base

def compute_type_recall_and_coverage(
    static_records: Sequence[NormalizedTypeRecord], dyn_truth: Mapping[tuple[str, str, str], frozenset[str]],
) -> tuple[float, float]:
    """Compare observed type pairs and count nontrivial static queries at truth locations."""
    if not dyn_truth:
        return 1.0, 1.0
    index: dict[tuple[str, str, str], set[str]] = {}
    for rec in static_records:
        index.setdefault((rec.module, rec.lexical_scope, rec.var_location), set()).update(
            map(canonical_runtime_type_name, rec.inferred_types)
        )
    hits = total = covered = 0
    for key, names in dyn_truth.items():
        actual, inferred = {canonical_runtime_type_name(n) for n in names}, index.get(key, set())
        hits += len(actual & inferred)
        total += len(actual)
        covered += int(bool(inferred - _TRIVIAL))
    return (hits / total if total else 1.0), covered / len(dyn_truth)

class _TypeLookup:
    def __init__(self, output: SessionOutput) -> None:
        self.output = output
        self.projections = ScopeProjections()
        self.solved = any(e.stage == "Stage1_Global" and e.event_name == "solve" for e in output.telemetry_events)
        self.scoped: dict[ScopeId, dict[str, list[SlotId]]] = {}
        self.cells: dict[int, SlotId] = {}
        self.fields: dict[AtomId, dict[str, list[SlotId]]] = {}
        self.formatted: dict[AtomId, str] = {}
        self.scopes_by_name = _lrp.index_project_scopes(output)
        self.key_types = {
            repr(lit.const_val): format_atom_runtime_type(lit)
            for idx in range(output.intern.atom_count())
            if (lit := output.intern.get_atom(AtomId(idx))).kind.name.startswith("CONST_")
        }
        self._index_slots(output)
        self.formals = BoundFormals(output.pt_solver)
        self.aliases = output.pt_solver._descriptors.aliases if self.formals.active else {}
        self.open_keys: set[tuple[ScopeId, str]] = set()
        self.alias_targets = {(key, target) for names in self.aliases.values() for key, target in names.items()}

    def _index_slots(self, output: SessionOutput) -> None:
        for slot in map(SlotId, range(output.intern.slot_count())):
            desc = output.intern.get_slot(slot)
            if desc.kind in _SCOPED:
                # The canonical slot already joins every active provenance frame.
                if desc.version_tag == SPECULATIVE_VERSION:
                    continue
                name = "<return>" if desc.kind is SlotKind.RET else desc.key_label
                self.scoped.setdefault(ScopeId(desc.owner_id), {}).setdefault(name, []).append(slot)
            elif desc.kind is SlotKind.CELL and not (desc.key_label or desc.version_tag):
                self.cells[desc.owner_id] = slot
            elif desc.kind in _FIELDS:
                self.fields.setdefault(AtomId(desc.owner_id), {}).setdefault(desc.key_label, []).append(slot)

    def combine(self, values: Iterable[ProductLatticeVal]) -> ProductLatticeVal:
        exact = heuristic = opened = _BOTTOM.v_exact
        for value in values:
            exact, heuristic, opened = exact.union(value.v_exact), heuristic.union(value.v_heur), opened.union(value.omega_open)
        return ProductLatticeVal(exact, heuristic, opened)

    def value(self, slots: Iterable[SlotId]) -> ProductLatticeVal:
        return self.combine(self.output.pt_solver.get_slot_val(slot) for slot in slots)

    def atom_type(self, atom: AtomId) -> str:
        if atom not in self.formatted:
            desc = self.output.intern.get_atom(atom)
            base = format_atom_runtime_type(desc)
            if base.removeprefix("builtins.") in _CONTAINERS:
                fields = self.fields.get(atom, {})
                contents = self.value(chain.from_iterable(fields.values()))
                elems = {format_atom_runtime_type(self.output.intern.get_atom(AtomId(i))) for i in contents.all_known_atoms()}
                if contents.omega_open:
                    elems.add("typing.Any")
                if base == "builtins.dict":
                    keys = {self.key_types.get(k, "typing.Any") for k in fields if k != "*"}
                    args = tuple(" | ".join(sorted(g)) for g in (keys, elems)) if all(g and g.isdisjoint(_TRIVIAL) for g in (keys, elems)) else ()
                else:
                    args = tuple(sorted(elems))
                base = format_atom_runtime_type(desc, args)
            self.formatted[atom] = base
        return self.formatted[atom]

    def record(self, scope: ir.IRScopeUnit, name: str, value: ProductLatticeVal, incomplete: bool = False) -> NormalizedTypeRecord:
        local_scope = "<module>" if scope.kind is ir.ScopeKind.MODULE else scope.qualname.removeprefix(scope.module_qualname + ".")
        raw = {self.atom_type(AtomId(a)) for a in _etp.select_exact_first_atoms(self.output, value, self.atom_type, self.scopes_by_name)}
        possible = tuple(sorted(t for t in raw if "[" not in t or t.partition("[")[0] not in raw))
        closed = self.solved and self.output.pt_solver.is_all_callers_closed(scope.scope_id)
        # A heuristic argument can arrive without the dispatch site's own open port.
        # A nonempty set of known calls cannot close an escaping formal either.
        needs_callers = not possible or name in _param_names(scope)
        closed = closed or self.formals.proves(scope, name, value, self.solved)
        opened = incomplete or not value.is_closed_exact() or (needs_callers and not closed)
        opened |= (scope.scope_id, name) in self.open_keys
        return NormalizedTypeRecord(scope.module_qualname, local_scope, name, possible, opened)

def _merge_refined(lookup: _TypeLookup, base: ProductLatticeVal, refined: ProductLatticeVal | None) -> ProductLatticeVal:
    if refined is None or (not _has_exact_support(refined) and _has_exact_support(base)):
        return base
    return refined if _has_exact_support(refined) else lookup.combine((base, refined))

def _return_type(scope: ir.IRScopeUnit, lookup: _TypeLookup, values: Mapping[str, ProductLatticeVal]) -> tuple[ProductLatticeVal, bool]:
    output, graph = lookup.output, lookup.output.sym_index.get_cfg(scope.scope_id)
    dom = _etp.compute_dominating_guards(graph, scope)
    bmap = {sid: b.block_id for b in graph.blocks for sid in b.stmts}
    mro_fn = lambda c: _lrp.resolve_owner_mro(output, lookup.scopes_by_name, c)
    none, fallback = ProductLatticeVal.from_exact_atom(ids.NONE_ATOM_ID), values.get("<return>", _BOTTOM)
    explicit = {
        (s.stmt_id,): _merge_refined(
            lookup, none if s.value_var is None else _etp.narrow_by_dominating_guards(output, s.value_var, values.get(s.value_var, _BOTTOM), dom.get(bmap.get(s.stmt_id, graph.entry_block), ()), values, mro_fn),
            _etp.valid_value_query(output, s.stmt_id, fallback),
        )
        for s in scope.stmts if isinstance(s, ir.IRReturnStmt)
    }
    observed = [fallback if value == _BOTTOM else value for value in explicit.values()]
    incomplete = bool(output.syntax_residuals) or _BOTTOM in explicit.values()
    if _etp.should_append_implicit_none(graph, explicit, observed, lookup.atom_type):
        observed.append(none)
        if _etp.retain_yields(scope, explicit):
            observed.append(fallback)
    return (lookup.combine(observed) if observed else fallback), incomplete

def _scope_values(
    scope: ir.IRScopeUnit, lookup: _TypeLookup, rets: Mapping[ScopeId, ProductLatticeVal] = MappingProxyType({})
) -> dict[str, ProductLatticeVal]:
    return lookup.projections.get(scope.scope_id, rets, lambda ret: _project_values(scope, lookup, ret))

def _project_values(scope: ir.IRScopeUnit, lookup: _TypeLookup, rets: Mapping[ScopeId, ProductLatticeVal]) -> dict[str, ProductLatticeVal]:
    slots = lookup.scoped.get(scope.scope_id, {})
    values = {name: lookup.value(parts) for name, parts in slots.items()}
    for name, cell in (*scope.cell_bindings, *scope.free_bindings):
        if cell in lookup.cells:
            values[name] = lookup.value((*slots.get(name, ()), lookup.cells[cell]))
    params = _param_names(scope)
    observed: dict[str, list[ProductLatticeVal]] = {n: [values.get(n, _BOTTOM)] for n in params}
    writers: dict[str, list[ir.IRStmt]] = {}
    for stmt in scope.stmts:
        for name in ir.stmt_write_vars(stmt):
            writers.setdefault(name, []).append(stmt)
    shared = set(scope.global_vars | scope.cell_vars | scope.free_vars) | set(params)
    mro_fn = lambda c: _lrp.resolve_owner_mro(lookup.output, lookup.scopes_by_name, c)
    for stmt in scope.stmts:
        refined = _etp.resolve_stmt_refinement(lookup.output, scope, stmt, shared, writers, values, lookup.scopes_by_name, rets)
        for name in ir.stmt_write_vars(stmt):
            observed.setdefault(name, []).append(_merge_refined(lookup, values.get(name, _BOTTOM), refined))
    overrides = _etp.compute_local_overrides(lookup.output, scope, shared, writers, values, lookup.scopes_by_name, rets, lookup.combine, mro_fn)
    return values | {name: lookup.combine(parts) for name, parts in observed.items()} | overrides

def _method_alias(
    lookup: _TypeLookup, key: str, value: ProductLatticeVal, declared: str | None = None,
) -> bool:
    """Require a native load of the particular class-body alias, not a name-only match."""
    for atom in value.all_known_atoms():
        desc = lookup.output.intern.get_atom(AtomId(atom))
        if desc.kind not in (AtomKind.FUNCTION, AtomKind.BOUND_METHOD):
            continue
        if (key, desc.qualname) in lookup.alias_targets and declared in (None, desc.qualname):
            return True
    return False

def _alias_records(scope: ir.IRScopeUnit, lookup: _TypeLookup) -> Iterable[NormalizedTypeRecord]:
    # Retain the declaration's real code owner. An alias has no new lexical function scope.
    for key, target in lookup.aliases.get(scope.qualname, {}).items():
        value = lookup.value(lookup.scoped.get(scope.scope_id, {}).get(key, ()))
        if key.isidentifier() and _method_alias(lookup, key, value, target):
            yield lookup.record(scope, key, value, incomplete=True)

def _collect_attr_stmt(
    stmt: ir.IRLoadAttr | ir.IRStoreAttr, scope: ir.IRScopeUnit, lookup: _TypeLookup,
    values: Mapping[str, ProductLatticeVal], members: dict[tuple[str, str], list[ProductLatticeVal]],
    incomplete: set[tuple[str, str]],
) -> None:
    recv, name = values.get(stmt.base_var, _BOTTOM), (stmt.base_var, stmt.attr_name)
    if isinstance(stmt, ir.IRLoadAttr) and lookup.alias_targets:
        value = values.get(stmt.target, _BOTTOM)
        if _method_alias(lookup, stmt.attr_name, value):
            members.setdefault(name, []).append(value)
            incomplete.add(name)
    narrowed = _lrp.resolve_refined_field_load(
        lookup.output, scope, stmt, recv, lookup.fields, lookup.combine, lookup.value, lookup.scopes_by_name
    )
    if narrowed is not None:
        members.setdefault(name, []).append(narrowed)
        return
    complete = _has_exact_support(recv) and (not isinstance(stmt, ir.IRLoadAttr) or _has_exact_support(values[stmt.target]))
    for atom in map(AtomId, recv.all_known_atoms()):
        slots = lookup.fields.get(atom, {})
        field, wildcard = lookup.value(slots.get(stmt.attr_name, ())), lookup.value(slots.get("*", ()))
        if stmt.attr_name in slots:
            members.setdefault(name, []).append(field)
        complete &= _has_exact_support(field) and wildcard.is_closed_exact() and wildcard.v_exact.issubset(field.v_exact)
    if not complete:
        incomplete.add(name)

def _attribute_records(scope: ir.IRScopeUnit, lookup: _TypeLookup, values: Mapping[str, ProductLatticeVal]) -> Iterable[NormalizedTypeRecord]:
    members: dict[tuple[str, str], list[ProductLatticeVal]] = {}
    incomplete: set[tuple[str, str]] = set()
    for stmt in scope.stmts:
        if isinstance(stmt, (ir.IRLoadAttr, ir.IRStoreAttr)):
            _collect_attr_stmt(stmt, scope, lookup, values, members, incomplete)
    for name, fields in members.items():
        if all(map(str.isidentifier, name)):
            yield lookup.record(scope, ".".join(name), lookup.combine(fields), name in incomplete)

def _build_return_map(units: Sequence[ir.IRScopeUnit], lookup: _TypeLookup) -> dict[ScopeId, ProductLatticeVal]:
    rets: dict[ScopeId, ProductLatticeVal] = {}
    fns = [sc for sc in units if sc.kind is ir.ScopeKind.FUNCTION]
    for _ in range(3):
        rets = {
            sc.scope_id: rv for sc in fns
            if not (pair := _return_type(sc, lookup, _scope_values(sc, lookup, rets)))[1]
            and bool((rv := pair[0]).all_known_atoms())
        }
    return rets

class TypeInferenceClient:
    """Export lexical slots and statically identified instance attributes."""

    def extract_project_types(self, output: SessionOutput, *, current: bool = False) -> tuple[NormalizedTypeRecord, ...]:
        """Export captured types, or check the live graph when requested."""
        return project_session_output(output, self._extract, current=current)

    @staticmethod
    def _extract(output: SessionOutput) -> tuple[NormalizedTypeRecord, ...]:
        return TypeInferenceClient._project(_TypeLookup(output))

    @staticmethod
    def _project(lookup: _TypeLookup) -> tuple[NormalizedTypeRecord, ...]:
        output = lookup.output
        units = [output.sym_index.get_scope_unit(s) for s in output.sym_index.scope_ids_in_project()]
        rets = _build_return_map(units, lookup)
        lookup.open_keys = obligations(output, units, lookup.scopes_by_name, lookup.solved, lambda sc: _scope_values(sc, lookup, rets))
        records: list[NormalizedTypeRecord] = []
        for scope in units:
            if scope.kind is ir.ScopeKind.CLASS:
                records.extend(_alias_records(scope, lookup))
            if scope.kind not in (ir.ScopeKind.FUNCTION, ir.ScopeKind.MODULE):
                continue
            values = _scope_values(scope, lookup, rets)
            records.extend(_attribute_records(scope, lookup, values))
            if scope.kind is ir.ScopeKind.FUNCTION:
                return_value, incomplete = _return_type(scope, lookup, values)
                records.append(lookup.record(scope, "<return>", return_value, incomplete))
            records.extend(
                lookup.record(scope, name, values.get(name, _BOTTOM))
                for name in values.keys() | scope.local_vars if all(p.isidentifier() for p in name.split("."))
            )
        return tuple(sorted(records))
