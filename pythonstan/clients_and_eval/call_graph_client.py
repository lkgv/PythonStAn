"""Export explicit calls and Python data-model calls on normalized coordinates."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from functools import partial
from typing import Final, Literal, TypeAlias

from pythonstan.clients_and_eval.call_protocols_proj import (
    _class_name,
    _dispatch_stmts,
    _extract_edges,
    _lineage,
    _module_tampered,
    _site_is_open,
    expand_implicit_dunder_edges as expand_implicit_dunder_edges,
)
from pythonstan.clients_and_eval.type_inference_client import (
    accepts_call_refinement as accepts_call_refinement,
    deletion_hook_changes,
    has_direct_method,
    project_session_output,
)
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.intern_table import AtomKind
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.orchestrator import SessionOutput
from pythonstan.tcb_core.protocols import RawCallEdgeDTO
from pythonstan.untrusted_llm import non_pruning_triage

NormalizedCallEdge: TypeAlias = RawCallEdgeDTO
_Provenance: TypeAlias = Literal["Exact", "HeuristicSeed"]
_Candidate: TypeAlias = tuple[ids.AtomDescriptor, _Provenance]
_SlotKey: TypeAlias = tuple[ScopeId, str] | StmtId
_FUNCTION_ATOMS = frozenset((AtomKind.FUNCTION, AtomKind.BOUND_METHOD, AtomKind.BUILTIN_FUNC))
_BUILTIN_PROPERTY: Final = ids.AtomDescriptor(AtomKind.BUILTIN_FUNC, "builtins.property")
_BUILTIN_WRAPPERS: Final = frozenset((
    ids.AtomDescriptor(AtomKind.BUILTIN_FUNC, "builtins.classmethod"),
    ids.AtomDescriptor(AtomKind.BUILTIN_FUNC, "builtins.staticmethod"),
))
_BUILTIN_DELATTR: Final = ids.AtomDescriptor(AtomKind.BUILTIN_FUNC, "builtins.delattr")
_GENERATOR_SIGNATURE: Final = ir.ParamSigSpec((".0",), (), None, (), None, ())


def _dot(name: str) -> str:
    return name.replace(":", ".").removesuffix(".<module>")


def canonical_call_pair(caller: str, callee: str) -> tuple[str, str]:
    """Remove equivalent delimiter and module-entry spellings from a call edge."""
    return _dot(caller), _dot(callee)


def compute_cg_observed_recall(
    static_edges: frozenset[NormalizedCallEdge], dyn_edges: frozenset[tuple[str, str]]
) -> float:
    """Compare distinct call pairs independently of source line and provenance."""
    if not dyn_edges:
        return 1.0
    known = {canonical_call_pair(edge.caller_scope, edge.callee_qualname) for edge in static_edges}
    truth = {canonical_call_pair(caller, callee) for caller, callee in dyn_edges}
    return len(known & truth) / len(truth)


def _is_external_seed(atom: ids.AtomDescriptor) -> bool:
    if atom.kind is AtomKind.MODULE:
        return False
    return not (atom.kind is AtomKind.INSTANCE and atom.alloc_stmt_id is not None and atom.alloc_stmt_id <= -2)


def _has_heuristic_seeds(output: SessionOutput) -> bool:
    if output.activation_counters.open_seed_accepted > 0:
        return True
    get_atom = output.intern.get_atom
    base_facts = getattr(output.pt_solver, "_base_facts", None)
    if isinstance(base_facts, dict):
        return any(
            _is_external_seed(get_atom(ids.AtomId(aid)))
            for facts in base_facts.values() for val, _ in facts for aid in val.v_heur
        )
    get_val = output.pt_solver.get_slot_val
    return any(
        _is_external_seed(get_atom(ids.AtomId(aid)))
        for idx in range(output.intern.slot_count()) for aid in get_val(ids.SlotId(idx)).v_heur
    )


def _scope_params(scope: ir.IRScopeUnit) -> set[str]:
    if (sig := scope.param_sig) is None:
        return set()
    req = sig.posonly_params + sig.pos_or_kw_params + sig.kwonly_params
    return set((*req, *(n for n in (sig.vararg_name, sig.kwarg_name) if n is not None)))


class _Calls:
    def __init__(self, output: SessionOutput, *, allow_lexical_heuristics: bool | None = None) -> None:
        self.output = output
        self.allow_lexical_heuristics = _has_heuristic_seeds(output) if allow_lexical_heuristics is None else allow_lexical_heuristics
        symbols = output.sym_index
        self.scopes = tuple(map(symbols.get_scope_unit, symbols.scope_ids_in_project()))
        self.names = {scope.qualname: scope for scope in self.scopes}
        self.by_id = {scope.scope_id: scope for scope in self.scopes}
        self.slots: dict[_SlotKey, list[ids.SlotId]] = {}
        for slot in map(ids.SlotId, range(output.intern.slot_count())):
            desc = output.intern.get_slot(slot)
            if desc.kind in (ids.SlotKind.VAR, ids.SlotKind.PARAM):
                self.slots.setdefault((ScopeId(desc.owner_id), desc.key_label), []).append(slot)
            elif desc.kind is ids.SlotKind.CALL_TARGET_ANCHOR:
                self.slots.setdefault(StmtId(desc.owner_id), []).append(slot)
        self.bases: dict[str, tuple[str, ...]] = {}
        self.class_defs: dict[str, tuple[ir.IRScopeUnit, ir.IRClassDef]] = {}
        self.properties: dict[tuple[str, str], str] = {}
        self.wrapped_methods: dict[tuple[str, str], str] = {}
        self.constructed: dict[tuple[ScopeId, str], list[ids.AtomDescriptor]] = {}
        self.deferred_bodies: set[ScopeId] = set()
        self.deletion_hook_mutated = any(map(deletion_hook_changes, self.scopes))
        self.deleted_attrs: set[str] = set()
        self.rebound_class_attrs: set[str] = set()
        self.mro_cache: dict[str, tuple[str, ...] | None] = {}
        self.member_cache: dict[str, frozenset[str]] = {}
        self.stmt_scopes: dict[StmtId, ir.IRScopeUnit] = {}
        self.load_call_consumers: dict[StmtId, StmtId] = {}
        self.single_local_writers: dict[tuple[ScopeId, str], StmtId] = {}
        self.groups: dict[ScopeId, list[ir.IRScopeUnit]] = {}
        for scope in self.scopes:
            self._register_classes(scope)
            self._index_scope_flow(scope)
            self.groups.setdefault(self.host(scope).scope_id, []).append(scope)

    def _register_classes(self, scope: ir.IRScopeUnit) -> None:
        previous: ir.IRStmt | None = None
        decs: dict[str, str] = {}
        for stmt in scope.stmts:
            self.stmt_scopes[stmt.stmt_id] = scope
            match stmt:
                case ir.IRClassDef():
                    self._register_bases(scope, stmt)
                case ir.IRCallStmt(target=str() as target):
                    self._register_binding(scope, stmt, target, previous, decs.get(stmt.func_var, stmt.func_var))
                case ir.IRCopyVar(target=target, source=source) if target.startswith("$decorator_"):
                    decs[target] = source
                case ir.IRCopyVar(target=target, source=source) if target.startswith("$ir_"):
                    if captured := self.constructed.get((scope.scope_id, source)):
                        self.constructed[scope.scope_id, target] = captured.copy()
            previous = stmt

    def _observe_flow_stmt(self, scope: ir.IRScopeUnit, stmt: ir.IRStmt, consts: dict[str, str]) -> None:
        match stmt:
            case ir.IRAssignConst(target=target, lit_val=str() as lit):
                consts[target] = lit
            case ir.IRStoreAttr(base_var=base, attr_name=attr):
                if any(a.kind is AtomKind.CLASS for a, _ in self.candidates(scope, base)):
                    self.rebound_class_attrs.add(attr)
            case ir.IRCallStmt():
                self._record_delete_site(stmt, consts)

    def _index_scope_flow(self, scope: ir.IRScopeUnit) -> None:
        writes: dict[str, list[ir.IRStmt]] = {}
        reads: dict[str, list[ir.IRStmt]] = {}
        consts: dict[str, str] = {}
        for stmt in scope.stmts:
            for name in ir.stmt_write_vars(stmt):
                writes.setdefault(name, []).append(stmt)
            for name in ir.stmt_read_vars(stmt):
                reads.setdefault(name, []).append(stmt)
            self._observe_flow_stmt(scope, stmt, consts)
        shared = set(scope.global_vars | scope.cell_vars | scope.free_vars) | _scope_params(scope)
        for name, wlist in writes.items():
            if len(wlist) == 1 and name not in shared:
                self._record_single_writer(scope, name, wlist[0], reads.get(name, ()))

    def _record_delete_site(self, stmt: ir.IRCallStmt, consts: dict[str, str]) -> None:
        is_op_del = stmt.func_var == "$opaque_Delete" and stmt.subscript_delete is None
        is_delattr = stmt.func_var == "delattr" or any(
            a == _BUILTIN_DELATTR for a, _ in self._candidates(self._values(stmt.stmt_id))
        )
        if not (is_op_del or is_delattr):
            return
        if len(stmt.pos_args) == 2 and not stmt.kw_args and not any(s for _, s in stmt.pos_args):
            self.deleted_attrs.add(consts.get(stmt.pos_args[1][0], "*"))
        else:
            self.deleted_attrs.add("*")

    def _record_single_writer(
        self, scope: ir.IRScopeUnit, name: str, stmt: ir.IRStmt, rlist: Sequence[ir.IRStmt]
    ) -> None:
        is_temp = name.startswith(("$ir_", "$tmp_"))
        if is_temp or (scope.kind is ir.ScopeKind.FUNCTION and name in scope.local_vars):
            if isinstance(stmt, ir.IRCopyVar) and not stmt.may_read_unbound:
                if (src := self.single_local_writers.get((scope.scope_id, stmt.source))) is not None:
                    self.single_local_writers[scope.scope_id, name] = src
            else:
                self.single_local_writers[scope.scope_id, name] = stmt.stmt_id
        if is_temp and isinstance(stmt, ir.IRLoadAttr) and len(rlist) == 1:
            if isinstance(rlist[0], ir.IRCallStmt) and rlist[0].func_var == name:
                self.load_call_consumers[stmt.stmt_id] = rlist[0].stmt_id

    def _register_deferred_body(self, parent: ir.IRScopeUnit, child: ScopeId) -> None:
        body = self.by_id.get(child)
        if (
            body is not None and body.is_comprehension and body.eager_call_owner is None
            and (body.parent_scope_id, body.kind, body.param_sig) == (parent.scope_id, ir.ScopeKind.FUNCTION, _GENERATOR_SIGNATURE)
            and (body.module_qualname, body.file_path) == (parent.module_qualname, parent.file_path)
        ):
            self.deferred_bodies.add(child)

    def _register_bases(self, scope: ir.IRScopeUnit, stmt: ir.IRClassDef) -> None:
        clazz = self.output.sym_index.get_scope_unit(stmt.child_scope_id)
        self.class_defs[clazz.qualname] = (scope, stmt)
        self.bases[clazz.qualname] = tuple(
            name for base in stmt.base_vars for atom, _ in self.candidates(scope, base)
            if atom.kind is AtomKind.CLASS and (name := _class_name(atom)) is not None
        )

    def _register_binding(
        self, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, target: str, previous: ir.IRStmt | None, dec_name: str
    ) -> None:
        if stmt.generator_body is not None:
            self._register_deferred_body(scope, stmt.generator_body)
        for atom, _ in self.candidates(scope, stmt.func_var):
            if atom.kind is AtomKind.CLASS:
                receiver = replace(atom, kind=AtomKind.INSTANCE, class_qualname=_class_name(atom))
                self.constructed.setdefault((scope.scope_id, target), []).append(receiver)
        if scope.kind is ir.ScopeKind.CLASS and len(stmt.pos_args) == 1 and not stmt.kw_args and not stmt.pos_args[0][1]:
            name = stmt.pos_args[0][0]
            callee = self._closed_atom(self._values(stmt.stmt_id))
            if callee == _BUILTIN_PROPERTY and (getter := self._getter_argument(scope, stmt, previous, name)):
                self.properties[scope.qualname, target] = self.canonical_target(getter)
            elif self._is_builtin_wrapper(scope, stmt, callee, dec_name) and self._getter_argument(scope, stmt, previous, name):
                self.wrapped_methods[scope.qualname, target] = dec_name

    def _is_builtin_wrapper(self, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, callee: ids.AtomDescriptor | None, dec: str) -> bool:
        if callee in _BUILTIN_WRAPPERS:
            return True
        if dec not in ("classmethod", "staticmethod") or _module_tampered(self, scope.module_qualname, include_pep562=True):
            return False
        if any(v.all_known_atoms() for v in self._values(stmt.stmt_id)):
            return False
        cur: ir.IRScopeUnit | None = scope
        while cur is not None:
            if dec in cur.local_vars:
                return False
            cur = self.by_id.get(cur.parent_scope_id) if cur.parent_scope_id is not None else None
        return True

    def _getter_argument(
        self, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, previous: ir.IRStmt | None, name: str
    ) -> str | None:
        match previous:
            case ir.IRFuncDef(target_var=target, child_scope_id=child, decorator_vars=(decorator,)) if (
                target == name == stmt.target and decorator == stmt.func_var
            ):
                return self.output.sym_index.get_scope_unit(child).qualname
        atom = self._closed_atom(self._values((scope.scope_id, name)))
        return atom.qualname if atom is not None and atom.kind is AtomKind.FUNCTION else None

    def _closed_atom(self, values: Sequence[ProductLatticeVal]) -> ids.AtomDescriptor | None:
        if all(value.is_closed_exact() and value.v_exact for value in values):
            match self._candidates(values):
                case ((atom, "Exact"),):
                    return atom
        return None

    def _candidates(self, values: Iterable[ProductLatticeVal]) -> tuple[_Candidate, ...]:
        exact, heuristic = set[int](), set[int]()
        for value in values:
            exact.update(value.v_exact)
            heuristic.update(value.v_heur)
        atom = self.output.intern.get_atom
        return tuple(
            (atom(ids.AtomId(i)), "Exact" if i in exact else "HeuristicSeed") for i in sorted(exact | heuristic)
        )

    def _values(self, key: _SlotKey) -> tuple[ProductLatticeVal, ...]:
        return tuple(map(self.output.pt_solver.get_slot_val, self.slots.get(key, ())))

    def candidates(
        self, scope: ir.IRScopeUnit, name: str, on_lexical_function: Callable[[str], None] | None = None
    ) -> tuple[_Candidate, ...]:
        result = self._candidates(self._values((scope.scope_id, name)))
        if not result and name.isidentifier() and (name not in scope.local_vars or scope.kind is ir.ScopeKind.MODULE):
            if (static := self.output.sym_index.resolve_qualname(f"{scope.module_qualname}:{name}")) is not None:
                atom = self.output.intern.get_atom(static)
                if on_lexical_function is not None and atom.kind is AtomKind.FUNCTION:
                    on_lexical_function(atom.qualname)
                else:
                    result = ((atom, "Exact"),)
        if not self.allow_lexical_heuristics:
            return result
        return (*result, *((atom, "HeuristicSeed") for atom in self.constructed.get((scope.scope_id, name), ())))

    def _delete_method(self, class_name: str, name: str) -> str | None:
        if self.deletion_hook_mutated or (owner := self.names.get(_dot(class_name))) is None:
            return None
        if has_direct_method(self.output, owner, name, self._values((owner.scope_id, name))):
            return self.canonical_target(f"{owner.qualname}.{name}")
        return None

    def is_open(self, scope: ir.IRScopeUnit, name: str) -> bool:
        values = self._values((scope.scope_id, name))
        return name.startswith("$opaque_") or not (any(v.v_exact for v in values) and all(v.is_closed_exact() for v in values))

    def host(self, scope: ir.IRScopeUnit) -> ir.IRScopeUnit:
        owner = scope.eager_call_owner
        host = self.by_id.get(owner, scope) if owner is not None else scope
        return scope if (host.module_qualname, host.file_path) != (scope.module_qualname, scope.file_path) else host

    def with_entry_support(
        self, scope: ir.IRScopeUnit, projected: Iterable[NormalizedCallEdge],
    ) -> Iterable[NormalizedCallEdge]:
        # A local overlay can rediscover the target without proving the caller reachable.
        frames = getattr(self.output.pt_solver, "_frames", None)
        if frames is None or not frames.speculative_only(scope.scope_id):
            return projected
        return (replace(edge, provenance="HeuristicSeed") for edge in projected)

    def canonical_target(self, target: str) -> str:
        scope = self.names.get(_dot(target))
        if scope is None or scope.kind is ir.ScopeKind.MODULE:
            return target
        return f"{scope.module_qualname}:{scope.qualname.removeprefix(scope.module_qualname + '.')}"

    def lineage(self, class_name: str) -> Iterable[str]:
        return _lineage(self, class_name)

    def method(self, class_name: str, name: str) -> str | None:
        for base in self.lineage(class_name):
            if (symbol := self.output.sym_index.resolve_qualname(f"{base}.{name}")) is not None:
                atom = self.output.intern.get_atom(symbol)
                if atom.kind in _FUNCTION_ATOMS:
                    return self.canonical_target(atom.qualname)
        return None

    def openness(self, scopes: Sequence[ir.IRScopeUnit], *, rank: bool = False) -> Iterable[bool]:
        for scope in scopes:
            for stmt in _dispatch_stmts(scope):
                if (opened := _site_is_open(self, scope, stmt, rank=rank)) is not None:
                    yield opened


class CallGraphClient:
    """Combine solved call edges with IR-derived implicit data-model calls."""

    def __init__(self, *, allow_lexical_heuristics: bool | None = None) -> None:
        self._allow_lexical_heuristics = allow_lexical_heuristics

    def _effective_heuristics(self, override: bool | None) -> bool | None:
        return self._allow_lexical_heuristics if override is None else override

    def extract_call_graph(
        self, output: SessionOutput, *, current: bool = False, allow_lexical_heuristics: bool | None = None
    ) -> frozenset[NormalizedCallEdge]:
        """Export resolved call edges, optionally validating live graph evidence."""
        flag = self._effective_heuristics(allow_lexical_heuristics)
        return project_session_output(output, partial(self._extract, allow_lexical_heuristics=flag), current=current)

    @staticmethod
    def _extract(output: SessionOutput, *, allow_lexical_heuristics: bool | None = None) -> frozenset[NormalizedCallEdge]:
        return _extract_edges(_Calls(output, allow_lexical_heuristics=allow_lexical_heuristics))

    def extract_ranked_call_graph(
        self, output: SessionOutput, triage: non_pruning_triage.NonPruningTriageBypass,
        *, current: bool = False, allow_lexical_heuristics: bool | None = None,
    ) -> tuple[non_pruning_triage.TriageScoreRecord, ...]:
        """Rank all exported edges using each caller's observed open dispatch fraction."""
        flag = self._effective_heuristics(allow_lexical_heuristics)
        return project_session_output(
            output, partial(self._rank, triage=triage, allow_lexical_heuristics=flag), current=current
        )

    @staticmethod
    def _rank(
        output: SessionOutput, *, triage: non_pruning_triage.NonPruningTriageBypass,
        allow_lexical_heuristics: bool | None = None,
    ) -> tuple[non_pruning_triage.TriageScoreRecord, ...]:
        calls = _Calls(output, allow_lexical_heuristics=allow_lexical_heuristics)
        density = {
            calls.by_id[owner].qualname: sum(observed) / len(observed)
            for owner, scopes in calls.groups.items()
            if (observed := tuple(calls.openness(scopes, rank=True)))
        }
        return triage.rank_call_graph(_extract_edges(calls), density)

    def caller_open_boundaries(self, output: SessionOutput, *, current: bool = False) -> dict[str, bool]:
        """Index unresolved call sites and incomplete caller coverage by scope name."""
        return project_session_output(output, self._open_boundaries, current=current)

    @staticmethod
    def _open_boundaries(output: SessionOutput) -> dict[str, bool]:
        calls = _Calls(output)
        solved = any(e.stage == "Stage1_Global" and e.event_name == "solve" for e in output.telemetry_events)
        return {
            calls.by_id[owner].qualname: not solved
            or not all(output.pt_solver.is_all_callers_closed(scope.scope_id) for scope in scopes)
            or any(calls.openness(scopes))
            for owner, scopes in calls.groups.items()
        }
