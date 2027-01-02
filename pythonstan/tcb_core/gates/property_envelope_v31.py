"""Verify a bounded field initialized by an explicit tree of constructor choices."""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import property_guard_v31 as guard
from pythonstan.tcb_core.gates import callable_use_v31 as cb, initialized_member_v31 as init
from pythonstan.tcb_core.gates import property_order_v31 as mro, property_path_v31 as path
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids


def _alternatives(node):
    pending, leaves = [node], []
    while pending:
        item = pending.pop()
        if isinstance(item, ast.IfExp):
            pending.extend((item.body, item.orelse))
            require(len(pending) + len(leaves) <= 4)
        else:
            require(isinstance(item, ast.Call) and isinstance(item.func, ast.Name))
            leaves.append(item)
    require(2 <= len(leaves) <= 4)
    return leaves


def _producers(ctx, unit, name):
    pending, seen, calls = [name], set(), set()
    while pending:
        key = pending.pop()
        require(key not in seen and len(seen) < 4 and key.startswith("$"))
        seen.add(key)
        writers = ctx.writers[unit.scope_id, key]
        require(len(writers) == 2)
        for item in writers:
            if isinstance(item, ir.IRCopyVar) and not item.may_read_unbound:
                pending.append(item.source)
            else:
                require(isinstance(item, ir.IRCallStmt))
                calls.add(item.stmt_id)
    return calls


def _writes(ctx, unit, field, receiver, order, watch):
    """A conditional store is not a total initialization. Only its RHS may branch."""
    store = guard.unique(ctx, field, order, watch)
    require(ctx.by_stmt[store.stmt_id][0] is unit)
    require(store.base_var == receiver)
    fn = ctx.lens.defs[unit.qualname].node
    for node in fn.body:
        match node:
            case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=base), attr=key)], value=rhs):
                if (base, key) != (receiver, field):
                    continue
                leaves = _alternatives(rhs)
                calls = [ctx.statement(unit, _span(leaf), ir.IRCallStmt) for leaf in leaves]
                require(all(c and c.stmt_id < store.stmt_id for c in calls))
                require(_producers(ctx, unit, store.value_var) == {c.stmt_id for c in calls})
                return {c.stmt_id for c in calls}
    raise Refused


def _binding(ctx, seq, field, watch):
    declaration = mro.member(ctx, seq, "__init__", "method")
    require(declaration and declaration.owner in seq)
    unit = declaration.target
    sig = unit.param_sig
    require(sig and (params := sig.posonly_params + sig.pos_or_kw_params))
    require(cb._self(ctx, unit, params[0]) == declaration.owner)
    return unit, _writes(ctx, unit, field, params[0], seq, watch)


def _child_set(ctx, parent, field, constructor, sites, watch):
    slot = ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, parent, field)
    children = cb._live(ctx, ctx.slots._slot_map.get(slot), watch)
    require(len(children) == len(sites))
    covered, out = set(), []
    for atom in sorted(children):
        ident = ids.AtomId(atom)
        host, allocation, name = cb._origin(ctx, ident, watch)
        require(host is constructor and allocation.stmt_id in sites)
        covered.add(allocation.stmt_id)
        out.append((ident, name))
    require(covered == sites)
    return tuple(out)


def choices(ctx, u, load, watch, incoming):
    """A multi-target envelope requires all live leaves. There is no subset admission."""
    owner = cb._self(ctx, u, load.base_var, watch)
    seq = mro.order(ctx, owner, watch)
    field, kind = init._chain(ctx, seq, load.attr_name, watch)
    constructor, sites = _binding(ctx, seq, field, watch)
    values = guard.receivers(ctx, u, load.base_var, watch, incoming)
    for index in sorted(values):
        branch, instance = watch.copy(), ids.AtomId(index)
        try:
            _, initial, name = cb._origin(ctx, instance, branch)
            require(name == owner and compatible(constructor.param_sig, initial, True))
            path._participant(ctx, constructor, instance, branch)
            bound = _child_set(ctx, instance, field, constructor, sites, branch)
        except Refused:
            continue
        watch.update(branch)
        return bound, kind, False
    raise Refused
