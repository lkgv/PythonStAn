"""Reconstruct normal value producers and the write set of unescaped objects."""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import ProofIndex, Unit, Watch
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value


def _stable_global(ctx: ProofIndex, u: Unit, name: str) -> bool:
    if name not in u.global_vars or u.module_qualname not in ctx.module:
        return False
    mod = ctx.module[u.module_qualname]
    return (
        u.module_qualname not in ctx.tampered
        and ctx.single(mod, name) is not None
        and (mod.module_qualname, "*") not in ctx.s._builtin_blocks
    )


def unshared(ctx: ProofIndex, u: Unit, name: str) -> bool:
    if name in u.cell_vars or name in u.free_vars:
        return False
    if name in u.global_vars and u.kind is not ir.ScopeKind.MODULE:
        return False
    return ctx.single(u, name) is not None


def singleton(ctx: ProofIndex, u: Unit, name: str, watch: Watch):
    """Require a single origin, or a statically resolved project definition."""
    if not (unshared(ctx, u, name) or _stable_global(ctx, u, name)):
        return None
    return ctx.sole(ctx.source(u, name), watch)


def callable_body(ctx: ProofIndex, st: ir.IRCallStmt, watch: Watch):
    target = ctx.callee(st, watch)
    if target is None or target.kind not in {ids.AtomKind.FUNCTION, ids.AtomKind.BOUND_METHOD}:
        return None
    u = ctx.signed(target.qualname)
    if u is None or u.scope_id in ctx.s._suspending or u.free_vars or u.cell_vars:
        return None
    return _plain_body(ctx, u)


def _plain_body(ctx: ProofIndex, u: Unit):
    if not ctx.s._attribute_writes.isdisjoint({"__code__", "__defaults__", "__kwdefaults__"}):
        return None
    item = ctx.lens.defs.get(u.qualname)
    if item is None or item.node.decorator_list or not isinstance(item.node, ast.FunctionDef):
        return None
    if u.parent_scope_id is None:
        return None
    header = ctx.single(ctx.s._scopes[u.parent_scope_id], item.short)
    if not isinstance(header, ir.IRFuncDef) or header.child_scope_id != u.scope_id:
        return None
    return u


def _ordinary_init(ctx: ProofIndex, cls: Unit) -> bool:
    if "__init__" not in cls.local_vars:
        return True
    member = ctx.s._descriptors.direct(cls.qualname, "__init__")
    if member is None or member.binding != "method" or not member.target.param_sig:
        return False
    sig = member.target.param_sig
    args = sig.posonly_params + sig.pos_or_kw_params
    if not args or member.target.cell_vars:
        return False
    for st in member.target.stmts:
        if isinstance(st, ir.IRStoreAttr) and st.base_var == args[0] and not st.attr_name.startswith("__"):
            continue
        if not isinstance(st, (ir.IRReturnStmt, ir.IRAssignConst, ir.IRCopyVar)):
            return False
    return True


def constructor(
    ctx: ProofIndex, st: ir.IRCallStmt, watch: Watch, *, allow_init=False,
) -> ids.AtomId | None:
    """Normal result of an unmodified ordinary class call with native allocation evidence."""
    target = ctx.callee(st, watch)
    if target is None or target.kind is not ids.AtomKind.CLASS:
        return None
    cls = ctx.simple_class(target.qualname)
    slot = ctx.anchor(st)
    if cls is None or slot is None or not (allow_init or _ordinary_init(ctx, cls)):
        return None
    result = ctx.read(slot, watch)
    if result.v_heur or len(result.v_exact) != 1:
        return None
    atom = ids.AtomId(next(iter(result.v_exact)))
    desc = ctx.slots.get_atom(atom)
    if desc.kind is not ids.AtomKind.INSTANCE or desc.alloc_stmt_id != st.stmt_id:
        return None
    if desc.class_qualname != cls.qualname:
        return None
    return atom


def expression(ctx: ProofIndex, u: Unit, node: ast.expr, watch: Watch) -> Value | None:
    """Map only a checked source occurrence to an existing solver atom."""
    if isinstance(node, ast.Name):
        atom = singleton(ctx, u, node.id, watch)
    else:
        key = (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset)
        if isinstance(node, ast.Constant):
            literal = ctx.statement(u, key, ir.IRAssignConst)
            atom = None if literal is None else singleton(ctx, u, literal.target, watch)
        elif isinstance(node, ast.Call):
            call = ctx.statement(u, key, ir.IRCallStmt)
            atom = None if call is None else constructor(ctx, call, watch)
        else:
            return None
    return None if atom is None else Value.from_exact_atom(atom)


def read_const(ctx: ProofIndex, u: Unit, name: str, watch: Watch):
    atom = singleton(ctx, u, name, watch)
    return None if atom is None else ctx.slots.get_atom(atom).const_val


def only_read(ctx: ProofIndex, u: Unit, name: str, consumer: ir.IRStmt) -> bool:
    if not unshared(ctx, u, name) or ctx.uses.get((u.scope_id, name), ()) != [consumer]:
        return False
    origin = ctx.single(u, name, consumer.stmt_id)
    if origin is None:
        return False
    return all(
        isinstance(st, ir.IRAssignConst)
        for st in u.stmts if origin.stmt_id < st.stmt_id < consumer.stmt_id
    )
