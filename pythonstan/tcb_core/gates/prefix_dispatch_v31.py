"""Positive method lookup from an authenticated getattr and a bounded ordinary MRO."""
from __future__ import annotations

import ast

from pythonstan.frontend.semantic_index_v31 import members
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates.value_origins_v31 import constructor, only_read
from pythonstan.tcb_core.global_base.solver_descriptors import method
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import ContractKind as Kind


def _suffix(ctx, u, expr, watch):
    if isinstance(expr, ast.Constant) and type(expr.value) is str:
        return expr.value
    if not isinstance(expr, ast.Name) or ctx.single(u, expr.id) is None:
        return None
    atom = ctx.sole(ctx.source(u, expr.id), watch)
    if atom is None:
        return None
    result = ctx.slots.get_atom(atom).const_val
    return result if type(result) is str else None


def _local_key(ctx, u, key, st):
    if not isinstance(key, ast.Name):
        return key
    if key.id in (u.free_vars | u.cell_vars) or key.id not in u.local_vars:
        return None
    if ctx.single(u, key.id, st.stmt_id) is None:
        return None
    owner = ck.source(ctx, u)
    for stmt in getattr(owner, "body", ()):
        if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            continue
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        if len(targets) == 1 and isinstance(targets[0], ast.Name) and targets[0].id == key.id:
            if (stmt.end_lineno, stmt.end_col_offset) <= (key.lineno, key.col_offset):
                return stmt.value
    return None


def _composed(ctx, u, key, pattern, watch):
    if not isinstance(key.left, ast.Constant) or not isinstance(key.right, (ast.Name, ast.Constant)):
        return None
    suffix = _suffix(ctx, u, key.right, watch)
    if isinstance(key.op, ast.Add) and key.left.value == pattern:
        # Refuse arbitrary reflected __radd__. A string prefix alone cannot establish its result.
        return None if suffix is None else (pattern + suffix, False)
    if isinstance(key.op, ast.Mod) and key.left.value == pattern + "%s":
        return ("", False) if suffix is None else (pattern + suffix, False)
    return None


def _label(ctx, u, key, pattern, watch):
    if isinstance(key, ast.BinOp):
        return _composed(ctx, u, key, pattern, watch)
    match key:
        case ast.Constant(value=str(value)) if value == pattern:
            return (value, True)
        case ast.JoinedStr(values=[
            ast.Constant(value=str(prefix)), ast.FormattedValue(value=tail, conversion=-1, format_spec=None)
        ]) if prefix == pattern and isinstance(tail, (ast.Name, ast.Constant)):
            suffix = _suffix(ctx, u, tail, watch)
            return ("", False) if suffix is None else (prefix + suffix, False)
    return None


def _declarations(ctx, order, prefix, literal):
    """The first assignment on the verified search path wins, including non-methods."""
    table = {}
    for cls in order:
        host = ctx.signed(cls)
        for label in sorted(host.local_vars):
            if not label.startswith(prefix) or label in table or (literal and label != prefix):
                continue
            member = ctx.s._descriptors.direct(cls, label)
            if member is None or not _ordinary(ctx, host, member, label):
                return {}
            table[label] = member
    return table


def _ordinary(ctx, cls, member, label):
    if member.binding not in {"method", "classmethod", "staticmethod"}:
        return False
    if label in ctx.s._attribute_writes or label.startswith("__"):
        return False
    decl = ctx.single(cls, label)
    return (
        isinstance(decl, ir.IRFuncDef) and decl.child_scope_id == member.target.scope_id
        and ctx.signed(member.target.qualname) is member.target
    )


def _owners(ctx, u, var, prefix, literal, watch):
    receiver = ctx.read(ctx.source(u, var), watch)
    if not receiver.v_exact or receiver.v_heur:
        return
    for owner in sorted(receiver.v_exact):
        desc = ctx.slots.get_atom(ids.AtomId(owner))
        if desc.kind is not ids.AtomKind.INSTANCE or not desc.class_qualname:
            continue
        order = ck.linear_ancestry(ctx, desc.class_qualname)
        if not order:
            continue
        mods = {ctx.signed(q).module_qualname for q in order}
        if ck.dynamic_writes(ctx, mods | {u.module_qualname}):
            continue
        table = _declarations(ctx, order, prefix, literal)
        if table:
            yield ids.AtomId(owner), table


def _fresh(ctx, u, st, var, watch):
    producer = ctx.single(u, var, st.stmt_id)
    if not isinstance(producer, ir.IRCallStmt) or not only_read(ctx, u, var, st):
        return False
    owner = constructor(ctx, producer, watch)
    return owner is not None and "__init__" not in ctx.signed(ctx.slots.get_atom(owner).class_qualname).local_vars


def _bind(ctx, name, choices, st):
    current = Value.bottom()
    for owner, row in choices:
        for key, desc in row.items():
            if name and key != name:
                continue
            value = method(ctx.s, desc, owner, st.stmt_id)
            current = current.join(value, ctx.s._norm)
    return current


def _resolve(ctx, u, st, query, label, watch):
    name, literal = label
    var = st.pos_args[0][0]
    choices = list(_owners(ctx, u, var, query.subject, literal, watch))
    expected = {d.target.qualname for _, row in choices for d in row.values()}
    if not ck.accepts(query.members, expected):
        return None
    current = _bind(ctx, name, choices, st)
    if not current.v_exact or current.omega_open:
        return None
    narrow = literal and len(st.pos_args) == 2 and len(choices) == 1 and _fresh(ctx, u, st, var, watch)
    return ck.positive(ctx, u, Kind.PREFIX.value, st, current, watch, narrow=narrow)


def _lookup(ctx, u, node, query):
    watch = {}
    st = ck.canonical(ctx, u, node, "getattr", watch)
    if st is None or len(node.args) not in (2, 3) or len(node.args) != len(st.pos_args):
        return None
    key = _local_key(ctx, u, node.args[1], st)
    label = _label(ctx, u, key, query.subject, watch)
    if label and key is not node.args[1] and label[1]:
        return None
    if label is None:
        return None
    return _resolve(ctx, u, st, query, label, watch)


def writes(ctx):
    for u, query in ck.requested(ctx, Kind.PREFIX):
        node = ck.source(ctx, u)
        if not node or not query.subject.isidentifier():
            continue
        for expr in members(node):
            if isinstance(expr, ast.Call) and (write := _lookup(ctx, u, expr, query)):
                yield write
