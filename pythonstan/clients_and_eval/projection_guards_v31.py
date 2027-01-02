"""Publication obligations for late bindings, captured variables and partial joins.

This pass only adds open flags. Edges in this dependency graph relate
published coordinates, never solver atoms. In particular a heuristic fact is
never lifted to close an unresolved coordinate.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence

from pythonstan.clients_and_eval import exact_type_proj as etp, local_refinement_proj as lrp
from pythonstan.clients_and_eval.scope_projections import _param_names
from pythonstan.graph.cfg_model import CellId, ScopeId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice.intern_table import AtomId, AtomKind
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.orchestrator import SessionOutput

_Key = tuple[ScopeId, str]
_Facts = Mapping[str, Value]
_Scopes = Mapping[str, ir.IRScopeUnit]
_Arcs = dict[_Key, list[_Key]]


def _covered(value: Value | None) -> bool:
    return value is not None and bool(value.v_exact) and value.is_closed_exact()


def _plain_class(
    out: SessionOutput, scopes: _Scopes, owner: ir.IRScopeUnit, stmt: ir.IRClassDef, facts: _Facts,
) -> bool:
    # type[C] is a positive class identity. Its use as an exhaustive runtime
    # type also requires a plain metaclass throughout the resolved hierarchy.
    child = out.sym_index.get_scope_unit(stmt.child_scope_id)
    name = child.qualname.replace(":", ".")
    if child != scopes.get(name) or stmt.metaclass_var or stmt.decorator_vars or stmt.keyword_vars:
        return False
    for key in stmt.base_vars:
        if key in owner.local_vars or key in owner.free_vars:
            value = facts.get(key)
            if value is None or not _covered(value) or len(value.v_exact) != 1:
                return False
            base = out.intern.get_atom(AtomId(next(iter(value.v_exact))))
            if base.kind is not AtomKind.CLASS:
                return False
    return bool(lrp.resolve_owner_mro(out, scopes, name))


def _dependencies(
    arcs: _Arcs, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt,
    out: SessionOutput, scopes: _Scopes, facts: _Facts,
) -> None:
    if (target := stmt.target) is None:
        return
    # A return projected as open cannot be a closed certificate at its caller.
    arcs[scope.scope_id, stmt.func_var].append((scope.scope_id, target))
    anchor = etp._call_anchor_val(out, stmt.stmt_id).v_exact
    # Direct calls need not have a local-refinement anchor at all.
    exact = facts.get(stmt.func_var, Value.bottom()).v_exact
    for i in anchor.union(exact):
        a = out.intern.get_atom(AtomId(i))
        if a.kind not in (AtomKind.FUNCTION, AtomKind.BOUND_METHOD):
            continue
        callee = scopes.get(a.qualname.replace(":", "."))
        if callee is not None:
            arcs[callee.scope_id, "<return>"].append((scope.scope_id, target))


def _cell_arcs(
    units: Sequence[ir.IRScopeUnit], out: SessionOutput, solved: bool,
    arcs: _Arcs, opened: set[_Key],
) -> None:
    members: dict[CellId, list[_Key]] = defaultdict(list)
    escaped: set[CellId] = set()
    for scope in units:
        for name, cell in (*scope.cell_bindings, *scope.free_bindings):
            members[cell].append((scope.scope_id, name))
        for name, cell in scope.cell_bindings:
            closed = solved and out.pt_solver.is_all_callers_closed(scope.scope_id)
            if name in _param_names(scope) and not closed:
                escaped.add(cell)
    for cell, bindings in members.items():
        head = bindings[0]
        for key in bindings[1:]:
            arcs[head].append(key)
            arcs[key].append(head)
        if cell in escaped:
            opened.update(bindings)


def _source(stmt: ir.IRStmt) -> str | None:
    if isinstance(stmt, ir.IRCopyVar):
        return stmt.source
    if isinstance(stmt, (ir.IRLoadAttr, ir.IRLoadSubscr)):
        return stmt.base_var
    return None


def _index_scope(
    out: SessionOutput, scope: ir.IRScopeUnit, facts: _Facts, scopes: _Scopes,
    arcs: _Arcs, opened: set[_Key],
) -> None:
    sid = scope.scope_id
    counts = Counter(name for stmt in scope.stmts for name in ir.stmt_write_vars(stmt))
    counts.update(_param_names(scope))
    for st in scope.stmts:
        if isinstance(st, ir.IRReturnStmt) and st.value_var:
            arcs[sid, st.value_var].append((sid, "<return>"))
        elif isinstance(st, ir.IRImportStmt) and scope.kind is ir.ScopeKind.FUNCTION:
            # Import-time facts precede arbitrary calls. Neither sys.modules
            # nor an imported attribute has a stability proof at function entry.
            opened.add((sid, st.target_var))
        elif isinstance(st, ir.IRClassDef) and not _plain_class(out, scopes, scope, st, facts):
            opened.add((sid, st.target_var))
        elif isinstance(st, ir.IRCallStmt):
            _dependencies(arcs, scope, st, out, scopes, facts)
        elif (source := _source(st)) is not None:
            _input(arcs, opened, counts, facts, sid, st, source, out)


def _input(
    arcs: _Arcs, opened: set[_Key], counts: Counter[str], facts: _Facts,
    sid: ScopeId, stmt: ir.IRStmt, source: str, out: SessionOutput,
) -> None:
    # Do not accept a merged destination's known arm as evidence for another
    # writer whose input is bottom, speculative, or unresolved.
    target, = ir.stmt_write_vars(stmt)
    arcs[sid, source].append((sid, target))
    if isinstance(stmt, ir.IRLoadAttr):
        arcs[sid, source].append((sid, source + "." + stmt.attr_name))
    if counts[target] < 2 or _covered(facts.get(source)):
        return
    query = etp.valid_value_query(out, stmt.stmt_id, facts.get(target, Value.bottom()))
    if not _covered(query):
        opened.add((sid, target))


def obligations(
    out: SessionOutput, units: Sequence[ir.IRScopeUnit], scopes: _Scopes, solved: bool,
    facts: Callable[[ir.IRScopeUnit], _Facts],
) -> set[_Key]:
    """Compute the transitive closure once per settled publication."""
    arcs: _Arcs = defaultdict(list)
    opened: set[_Key] = set()
    _cell_arcs(units, out, solved, arcs, opened)
    for unit in units:
        if unit.kind in (ir.ScopeKind.FUNCTION, ir.ScopeKind.MODULE):
            _index_scope(out, unit, facts(unit), scopes, arcs, opened)
    todo = list(opened)
    while todo:
        for key in arcs.get(todo.pop(), ()):
            if key not in opened:
                opened.add(key)
                todo.append(key)
    return opened
