"""Exclude interference on the concrete class lookup path of a positive call."""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.registry_guard_v31 import name, require
from pythonstan.tcb_core.gates.witness_receiver_escape_v31 import retained

HOOKS = (
    "__getattribute__",
    "__getattr__",
    "__new__",
    "__setattr__",
    "__delattr__",
    "__init_subclass__",
    "__class_getitem__",
)


def stable(r, owner, keys):
    # Early structural exclusions only. Disjoint ancestor lists can still
    # share a descendant, and the writer's actual receiver can be open.
    # Exact admission separately checks each receiver and the signed C3.
    w = r.world
    guards = r.guards
    guards.index()
    retained(r, owner, keys)
    for key in keys:
        require(("*", key) not in guards.impure, "indirect_mutation")
        for c in w.order(owner.qualname):
            require((c, key) not in guards.replacements, "class_replacement")
        for scope, st in guards.external.get(key, ()):
            if not isinstance(st, ir.IRStoreAttr):
                continue
            cls = w.units.get(scope.parent_scope_id)
            info = w.lens.defs.get(scope.qualname)
            require(
                cls and cls.kind is ir.ScopeKind.CLASS and info and info.owner == cls.qualname,
                "unscoped_replacement",
            )
            args = (*info.node.args.posonlyargs, *info.node.args.args)
            require(
                args
                and args[0].arg == st.base_var
                and not info.node.decorator_list
                and not w.binding.get((scope.scope_id, st.base_var))
                and w.lineage_ok(cls.qualname)
                and set(w.order(cls.qualname)).isdisjoint(w.order(owner.qualname)),
                "field_replacement",
            )


def header(node):
    """Expressions executed when a method or nested class definition is evaluated."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        yield from node.decorator_list
        yield node.args
        if node.returns is not None:
            yield node.returns
    elif isinstance(node, ast.ClassDef):
        yield from node.decorator_list
        yield from node.bases
        yield from node.keywords
    else:
        yield node


def selector(loop, fn):
    if len(loop.body) != 2:
        return
    # A fixed comparison can make later rows unreachable by construction.
    # This grammar handles only nominal input-dependent tests. Predicate
    # truth stays unknown and can never close or suppress the fallback.
    args = (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)
    free = {p.arg for p in args[1:]}
    probe = loop.body[0].value
    require(any(name(arg) in free for arg in probe.args), "constant_selector")


def primitive_selector(loop, index, expr):
    if len(loop.body) != 2 or not isinstance(expr, ast.Constant):
        return
    if type(expr.value) not in (int, float, bool, str, bytes):
        require(False, "literal_selector")
    f = loop.body[0].value.func
    require(
        isinstance(f, ast.Attribute)
        and name(f.value) == name(loop.target.elts[1 - index])
        and f.attr in ("__eq__", "__ne__", "__gt__", "__ge__", "__lt__", "__le__"),
        "unknown_selector",
    )
