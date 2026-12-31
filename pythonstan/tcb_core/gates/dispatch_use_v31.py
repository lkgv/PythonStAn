"""Link proved values to actual consumers. A source hypothesis alone owns no call."""

from __future__ import annotations

import ast
from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import ProofIndex
from pythonstan.tcb_core.gates.value_origins_v31 import unshared
from pythonstan.tcb_core.global_base.contract_store import Dispatch, Write
from pythonstan.tcb_core.global_base.solver_descriptors import method
from pythonstan.tcb_core.lattice import intern_table as ids


def _path(ctx, u, st, key="", depth=0):
    """A single definition and a single immediate path through copies and at most one load."""
    name = st.target
    if depth > 8 or not name or not unshared(ctx, u, name):
        return None
    uses = ctx.uses[u.scope_id, name]
    if len(uses) != 1 or uses[0].stmt_id <= st.stmt_id:
        return None
    return _follow(ctx, u, name, uses[0], key, depth)


def _follow(ctx, u, name, use, key, depth):
    if isinstance(use, ir.IRCallStmt) and use.func_var == name:
        return use, key
    if isinstance(use, ir.IRCopyVar) and not use.may_read_unbound and use.source == name:
        return _path(ctx, u, use, key, depth + 1)
    if not key and isinstance(use, ir.IRLoadAttr) and use.base_var == name:
        return _path(ctx, u, use, use.attr_name, depth + 1)
    return None


def _consumer(ctx, w):
    slot = ctx.slots.get_slot(w.slot)
    if slot.kind is not ids.SlotKind.PRODUCER_ANCHOR:
        return None
    row = ctx.by_stmt.get(slot.owner_id)
    if row is None:
        return None
    u, st = row
    if not isinstance(st, (ir.IRLoadAttr, ir.IRLoadSubscr, ir.IRCallStmt)):
        return None
    path = _path(ctx, u, st)
    if path is None or ctx.signed(u.qualname) is not u:
        return None
    use, label = path
    if use.stmt_id in u.compiler_only_dispatch_ids:
        return None
    if not _straight(u, st, use, label):
        return None
    return u, st, use, label, slot.version_tag


def _straight(u, first, last, label):
    """Exclude side effects, branches and unrelated descriptor or argument evaluations."""
    steps = [
        st for st in u.stmts if first.stmt_id < st.stmt_id < last.stmt_id
        and not isinstance(st, (ir.IRAssignConst, ir.IRCopyVar))
    ]
    if not label:
        return not steps
    return len(steps) == 1 and isinstance(steps[0], ir.IRLoadAttr) and steps[0].attr_name == label


def _declaration(ctx, cls, key):
    if key in ctx.s._attribute_writes or not cls:
        return None
    order = ck.linear_ancestry(ctx, cls)
    if not order or ck.dynamic_writes(ctx, {ctx.signed(q).module_qualname for q in order}):
        return None
    for q in order:
        unit = ctx.signed(q)
        if key not in ctx.s._descriptors.writes[q]:
            continue
        return _ordinary(ctx, unit, key)
    return None


def _ordinary(ctx, unit, key):
    member = ctx.s._descriptors.direct(unit.qualname, key)
    if member is None or member.binding != "method":
        return None
    origin = member.target.qualname.rsplit(".", 1)[-1]
    if origin != key and not _alias(ctx, unit, key, origin):
        return None
    decl = ctx.single(unit, origin)
    source = ck.source(ctx, member.target)
    if not isinstance(source, ast.FunctionDef) or source not in ctx.lens.classes[unit.qualname].body:
        return None
    if not isinstance(decl, ir.IRFuncDef) or decl.child_scope_id != member.target.scope_id:
        return None
    return member if ctx.signed(member.target.qualname) is member.target else None


def _alias(ctx, unit, key, origin):
    st = ctx.single(unit, key)
    if not isinstance(st, ir.IRCopyVar) or st.may_read_unbound or st.source != origin:
        return False
    return any(
        isinstance(node, ast.Assign) and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name) and node.targets[0].id == key
        and isinstance(node.value, ast.Name) and node.value.id == origin
        for node in ctx.lens.classes[unit.qualname].body
    )


def _callable(ctx, src, label, call):
    atom = ctx.slots.get_atom(src)
    if atom.kind is ids.AtomKind.INSTANCE:
        if atom.alloc_stmt_id not in ctx.by_stmt:
            return None
        decl = _declaration(ctx, atom.class_qualname, label or "__call__")
        if decl is None or not compatible(decl.target.param_sig, call, True):
            return None
        value = method(ctx.s, decl, src, call.stmt_id)
        if not value.is_closed_exact() or len(value.v_exact) != 1:
            return None
        return ids.AtomId(next(iter(value.v_exact))), not label
    if label or atom.kind not in {ids.AtomKind.FUNCTION, ids.AtomKind.BOUND_METHOD}:
        return None
    target = ctx.signed(atom.qualname)
    bound = atom.kind is ids.AtomKind.BOUND_METHOD
    if target is None or not compatible(target.param_sig, call, bound):
        return None
    return src, False


def _links(ctx: ProofIndex, w: Write, path) -> tuple[Dispatch, ...]:
    u, st, call, label, version = path
    base = ids.make_call_target_slot_desc(call.stmt_id)
    anchor = ctx.slots._slot_map.get(replace(base, version_tag=version))
    if anchor is None or ck.dynamic_writes(ctx, {u.module_qualname}):
        return ()
    variable = ctx.source(u, st.target)
    operand = ctx.s._frames.version(variable, int(bool(version)))
    checked = []
    for index in w.exact.v_exact:
        src = ids.AtomId(index)
        binding = _callable(ctx, src, label, call)
        if binding is None:
            return ()
        checked.append(Dispatch(call.stmt_id, anchor, operand, src, *binding))
    names = {ctx.slots.get_atom(x.target).qualname for x in checked}
    if len(names) > 1 and not w.narrow and any(x.implicit for x in checked):
        return ()
    return tuple(checked)


def link(ctx: ProofIndex, write: Write) -> Write:
    if write.use_only or write.uses:
        return write
    path = _consumer(ctx, write)
    if path is None:
        return write
    links = _links(ctx, write, path)
    if not links:
        return write
    same = ctx.s._slot(write.slot) == write.exact
    return replace(write, uses=links, narrow=write.narrow and not same)
