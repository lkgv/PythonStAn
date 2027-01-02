"""Scope class escapes and receiver handoff before immutable dispatch.

Passing a class to an unbound method or aliased helper defeats a lexical
non-interference check. Only transparent class-object uses are admitted here.
The index is held by one revision's local registry, never by the solver.
"""

from __future__ import annotations

import ast
from collections import defaultdict

from pythonstan.tcb_core.gates.registry_guard_v31 import name, require

DANGEROUS = ("__dict__", "__setattr__", "__delattr__", "__getattribute__", "__class__")


def qualified(mod, aliases, n):
    tail = []
    while isinstance(n, ast.Attribute) and len(tail) < 8:
        tail.append(n.attr)
        n = n.value
    if not isinstance(n, ast.Name):
        return None
    return ".".join((aliases.get(n.id, mod + "." + n.id), *reversed(tail)))


def relevant(child, direct, shorts):
    if not isinstance(getattr(child, "ctx", None), ast.Load):
        return False
    return (isinstance(child, ast.Name) and child.id in direct) or (
        isinstance(child, ast.Attribute) and child.attr in shorts
    )


def class_uses(r):
    w = r.world
    refs = set(w.classes)
    groups = defaultdict(set)
    for q in refs:
        groups[q.rpartition(".")[0]].add(q.rpartition(".")[2])
    shorts = {q.rpartition(".")[2] for q in refs}
    local = {st for cls in w.lens.classes.values() for st in cls.body if isinstance(st, ast.Assign)}
    out = defaultdict(list)
    for mod, tree in w.lens.modules.items():
        aliases = w.lens.imports.get(mod, {})
        direct = groups[mod] | {k for k, v in aliases.items() if v in refs}
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                if not relevant(child, direct, shorts):
                    continue
                q = qualified(mod, aliases, child)
                if q not in refs:
                    continue
                if isinstance(parent, ast.Call) and parent.func is child:
                    continue
                if isinstance(parent, ast.Attribute) and parent.value is child:
                    out[q].append((mod, "member", parent.attr))
                    continue
                if isinstance(parent, ast.ClassDef) and child in parent.bases:
                    continue
                if (
                    parent in local
                    and len(parent.targets) == 1
                    and name(child)
                    and name(parent.targets[0]) == name(child)
                ):
                    continue
                out[q].append((mod, "escape", type(parent).__name__))
    return out


def retained(r, owner, keys):
    if not hasattr(r, "_class_uses"):
        r._class_uses = class_uses(r)
    for q in r.world.order(owner.qualname):
        for _, action, key in r._class_uses.get(q, ()):
            require(action == "member", "class_escape")
            require(key not in DANGEROUS and key not in keys, "member_escape")


def local_until(fn, raw, expr):
    # Function lookup happens before the constructor's arguments. A helper
    # that has already received the lookup object can replace the field.
    point = expr.lineno, expr.col_offset
    for stmt in fn.body:
        for head in ast.walk(stmt):
            if isinstance(head, ast.Attribute):
                continue
            for leaf in ast.iter_child_nodes(head):
                if name(leaf) != raw or not isinstance(leaf.ctx, ast.Load):
                    continue
                if (leaf.lineno, leaf.col_offset) < point:
                    require(False, "receiver_escape")
