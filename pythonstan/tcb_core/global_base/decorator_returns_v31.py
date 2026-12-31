"""Per-application filtering of shared returns for argument-preserving decorators."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace

from pythonstan.graph.cfg_model import EdgeChannel
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.call_bind_processor import BindingPlan
from pythonstan.tcb_core.global_base.constraints_decorators import _matches_decorator_chain, decorator_stage
from pythonstan.tcb_core.lattice import intern_table as ids

_REFLECTIVE = frozenset({"$opaque_Delete", "locals", "globals", "exec", "eval", "vars"})


@dataclass(frozen=True, slots=True)
class Applications:
    """Unambiguous definitions and first applications of a raw function."""

    identities: dict[int, str]
    stages: dict[int, tuple[ids.SlotDescriptor, str]]


def _ordinary(statement):
    return not (statement.is_async or statement.is_generator or statement.is_coroutine)


def _parameter(scope):
    sig = scope.param_sig
    if scope.kind is not ir.ScopeKind.FUNCTION or not sig:
        return None
    args = sig.posonly_params + sig.pos_or_kw_params
    if len(args) != 1 or sig.kwonly_params or sig.vararg_name or sig.kwarg_name or sig.default_init_vars:
        return None
    name, = args
    if name in scope.cell_vars or name in scope.free_vars or name not in scope.local_vars:
        return None
    return name


def _preserves(stmt, name):
    if isinstance(stmt, ir.IRCallStmt) and stmt.func_var in _REFLECTIVE:
        return False
    if isinstance(stmt, ir.IRReturnStmt):
        return stmt.value_var == name
    return name not in ir.stmt_write_vars(stmt)


def _explicit(solver, scope):
    try:
        graph = solver._sym_index.get_cfg(scope.scope_id)
    except KeyError:
        return False
    reachable = set(graph.reverse_postorder())
    normal = [e.src for e in graph.preds(graph.normal_exit_block, EdgeChannel.NORMAL)
              if e.src in reachable]
    returns = {s.stmt_id for s in scope.stmts if isinstance(s, ir.IRReturnStmt)}
    if not returns or not normal:
        return False
    return all(graph.get_block(block).stmts and graph.get_block(block).stmts[-1] in returns
               for block in normal)


def _identity(solver, scope):
    name = _parameter(scope)
    if name and all(_preserves(stmt, name) for stmt in scope.stmts) and _explicit(solver, scope):
        return name
    return None


def _single(call, decl):
    key = decl.target_var
    return (isinstance(call, ir.IRCallStmt) and decl.decorator_vars == (call.func_var,)
            and call.target == key and call.pos_args == ((key, False),) and not call.kw_args)


def _stage(owner, scope, decl, i, stages, writers):
    # The first call receives the definition. A later call can receive a
    # replacement, even if the original spelling is reused by the frontend.
    if i + 1 >= len(owner.stmts):
        return
    call = owner.stmts[i + 1]
    if len(decl.decorator_vars) > 1:
        if not _matches_decorator_chain(owner.stmts, i, decl, writers):
            return
    elif not _single(call, decl):
        return
    raw = ids.make_var_slot_desc(owner.scope_id, decorator_stage(decl.stmt_id, 0))
    stages[call.stmt_id] = raw, scope.qualname


def _definitions(solver):
    counts = Counter(u.qualname for u in solver._scopes.values())
    for owner in solver._scopes.values():
        for i, decl in enumerate(owner.stmts):
            if not isinstance(decl, ir.IRFuncDef) or not _ordinary(decl):
                continue
            scope = solver._scopes.get(decl.child_scope_id)
            if scope and counts[scope.qualname] == 1 and scope.parent_scope_id == owner.scope_id:
                yield owner, scope, i, decl


def discover(solver):
    """Preserve private chain intermediates. Final bindings remain opt-in."""
    stages, candidates, writers = {}, [], {}
    single = solver._options.separate_decorator_returns
    for owner, scope, i, decl in _definitions(solver):
        if not decl.decorator_vars:
            candidates.append(scope)
        elif owner.kind is ir.ScopeKind.MODULE and (single or len(decl.decorator_vars) > 1):
            if len(decl.decorator_vars) > 1 and owner.scope_id not in writers:
                writers[owner.scope_id] = Counter(v for s in owner.stmts for v in ir.stmt_write_vars(s))
            _stage(owner, scope, decl, i, stages, writers.get(owner.scope_id, {}))
    return Applications(_identities(solver, candidates) if stages else {}, stages)


def _identities(solver, candidates):
    return {scope.scope_id: name for scope in candidates if (name := _identity(solver, scope))}


def _function(solver, value, label):
    if not value.is_closed_exact() or len(value.v_exact) != 1:
        return False
    atom = solver._intern.get_atom(ids.AtomId(next(iter(value.v_exact))))
    return atom.kind is ids.AtomKind.FUNCTION and atom.qualname == label


def _actual(solver, item, stage, plan, name):
    if item.kw_arg_slots or len(item.pos_arg_slots) != 1 or plan.has_open_args:
        return None
    index, star = item.pos_arg_slots[0]
    if star or solver._intern.get_slot(index) != stage[0] or item.scope_id != stage[0].owner_id:
        return None
    arg = dict(plan.named).get(name)
    if arg is None or arg.value != solver._slot(index) or not _function(solver, arg.value, stage[1]):
        return None
    return index, arg


def narrow(solver, item, target, plan, value, sources, final):
    """Intersect only the exact return component, preserving all non-exact evidence."""
    table = solver._return_stages
    name = table.identities.get(target.scope_id)
    stage = table.stages.get(item.stmt_id)
    if not name or not stage or not isinstance(plan, BindingPlan) or item.src_slot is None:
        return value, sources
    if not _function(solver, solver._slot(item.src_slot), target.qualname):
        return value, sources
    if solver._mro_module_tampered(target.module_qualname):
        return value, sources
    actual = _actual(solver, item, stage, plan, name)
    if actual is None:
        return value, sources
    index, arg = actual
    keep = value.v_exact.intersection(arg.value.v_exact)
    if final and keep:
        solver._decorator_projections[item.stmt_id] = (
            target.scope_id, stage[1], len(value.v_exact) - len(keep),
        )
    deps = (*sources, item.src_slot, index, *arg.producers, *plan.shape_producers)
    return replace(value, v_exact=keep), tuple(dict.fromkeys(deps))
