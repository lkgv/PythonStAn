"""Verifier utilities for unambiguous source occurrences and positive support."""
from __future__ import annotations

import ast
from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import ProofIndex, Unit, Watch, _span
from pythonstan.tcb_core.lattice import intern_table as ids


def requested(ctx: ProofIndex, kind):
    """Return only unambiguous in-session declarations for this family."""
    for u in ctx.s._scopes.values():
        queries = ctx.requests(u, kind)
        if queries and ctx.signed(u.qualname) is u:
            for query in queries:
                yield u, query


def source(ctx: ProofIndex, u: Unit):
    if u.kind is ir.ScopeKind.MODULE:
        return ctx.lens.modules.get(u.module_qualname)
    fn = ctx.lens.defs.get(u.qualname)
    return fn.node if fn is not None else None


def canonical(ctx: ProofIndex, u: Unit, node: ast.Call, key: str, watch: Watch):
    if not isinstance(node.func, ast.Name) or node.func.id != key or node.keywords:
        return None
    mod = u.module_qualname
    if not ctx.s._builtin_blocks.isdisjoint(((mod, "*"), (mod, key), ("*", key))):
        return None
    if key in u.local_vars or key in u.free_vars:
        return None
    call = ctx.statement(u, _span(node), ir.IRCallStmt)
    if call is None or any(star for _, star in call.pos_args):
        return None
    target = ctx.callee(call, watch)
    expected = ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, "builtins." + key)
    return call if target == expected else None


def accepts(members: tuple[str, ...], expected: set[str]) -> bool:
    """Names refer to whole repository symbols. No suffix or fuzzy binding."""
    return bool(expected) and {v.removeprefix("src.") for v in members} == {
        q.removeprefix("src.") for q in expected
    }


def positive(ctx, u, family, st, value, watch, *, narrow=False):
    """Never weaken a joined frame, copy a method proof between peers, or activate a body."""
    if ctx.signed(u.qualname) is not u:
        return None
    frames = ctx.s._frames
    uid = u.scope_id
    if uid not in frames.scopes:
        return ctx.commit_at(family, st, value, watch, narrow=narrow)
    spec, clean = uid in frames.active, uid in frames.clean
    if spec == clean or (spec and uid not in frames.supported):
        return None
    result = ctx.commit_at(family, st, value, watch)
    if result is None:
        return None
    return replace(result, slot=frames.version(result.slot, int(spec)))


def unmodified(ctx, u, node):
    """Require the declared binding to be unique and in a plain module."""
    if u.scope_id not in ctx.class_nodes or ctx.signed(u.qualname) is not u:
        return False
    parent, definition = ctx.class_nodes[u.scope_id]
    return (
        parent.kind is ir.ScopeKind.MODULE and not node.keywords and not node.decorator_list
        and ctx.single(parent, node.name) is definition and not ctx._custom_lookup(u)
        and ctx._intact(u) and not u.free_vars
    )


def linear_ancestry(ctx, name):
    """Follow one static parent per class. Reject unknown bases, cycles and live rebinding."""
    order = []
    while name:
        if name in order or len(order) >= 32:
            return ()
        cls = ctx.signed(name)
        tree = ctx.lens.classes.get(name)
        if cls is None or tree is None or not unmodified(ctx, cls, tree):
            return ()
        order.append(name)
        if not tree.bases:
            break
        if len(tree.bases) != 1 or not isinstance(tree.bases[0], ast.Name):
            return ()
        base = tree.bases[0].id
        name = ctx.lens.resolve(cls.module_qualname, base, ctx.lens.classes)
        if name is None or ctx.single(ctx.module[cls.module_qualname], base) is None:
            return ()
    return tuple(order)


def dynamic_writes(ctx, modules):
    for mod in modules:
        tree = ctx.lens.modules.get(mod)
        if tree is None or mod in ctx.tampered:
            return True
        # Module trees belong to one signed snapshot. Live tamper state is checked above.
        if mod not in ctx.dynamic_syntax:
            ctx.dynamic_syntax[mod] = any(_dangerous(n) for n in ast.walk(tree))
        if ctx.dynamic_syntax[mod]:
            return True
    return False


def _dangerous(node):
    if isinstance(node, ast.Name):
        return node.id in {"setattr", "delattr", "vars", "globals", "locals"}
    if isinstance(node, ast.Attribute):
        return node.attr in {"__dict__", "__setattr__", "__delattr__", "__code__", "__bases__"}
    return False
