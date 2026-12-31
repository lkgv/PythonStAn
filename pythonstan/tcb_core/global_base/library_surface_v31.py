"""Assume clients use exported, conventional and protocol entry points.

A leading underscore is an API convention. It cannot protect a leaked callable.
Leave a module inclusive when its namespace can be inspected dynamically, and
leave the entire input inclusive when the source/index correspondence is absent.
"""
from __future__ import annotations

import ast
from collections import defaultdict

from pythonstan.tcb_core import ir_nodes as ir


def _private(name: str) -> bool:
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _attribute(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _subject(node: ast.AST) -> ast.AST | None:
    if isinstance(node, ast.Attribute) and node.attr in ("__dict__", "__globals__", "f_globals"):
        return node.value
    if isinstance(node, ast.Call) and node.args and _attribute(node.func) in (
        "getattr", "setattr", "delattr", "hasattr", "getmembers", "vars", "dir",
    ):
        return node.args[0]
    return None


def _unbounded(node: ast.AST) -> bool:
    if isinstance(node, ast.alias):
        return node.name in ("globals", "locals", "eval", "exec", "vars", "dir")
    if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load):
        return _attribute(node) in (
            "globals", "locals", "eval", "exec", "vars", "dir", "f_globals",
            "__globals__", "__dict__", "modules",
        )
    return False


def _escapes(nodes, called):
    """A name referenced as a value may be returned, registered or republished."""
    for node in nodes:
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
            if node.decorator_list:
                yield node.name
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node not in called:
            yield node.id


def _refs(nodes, called):
    """Private import bindings and attribute extractions may cross module boundaries."""
    for node in nodes:
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if _private(alias.name):
                    yield alias.name
        if isinstance(node, ast.Attribute) and node not in called and _private(node.attr):
            yield node.attr


def _aliases(nodes, index):
    aliases = defaultdict(set)
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.asname or alias.name.partition(".")[0]
                aliases[name].update(index.get(alias.name, ()))
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                name = alias.asname or alias.name
                aliases[name].update(index.get(alias.name, ()))
    return _assignments(nodes, aliases)


def _assignments(nodes, aliases):
    # Order-independent, monotonically propagate imported module aliases only.
    edges = defaultdict(set)
    for node in nodes:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name):
            edges[node.value.id].update(lhs.id for lhs in node.targets if isinstance(lhs, ast.Name))
    pending = list(aliases)
    while pending:
        src = pending.pop()
        for dst in edges.get(src, ()):
            if aliases[src] - aliases[dst]:
                aliases[dst].update(aliases[src])
                pending.append(dst)
    return aliases


def _reflected(subject, aliases, index):
    if isinstance(subject, ast.Name):
        return aliases.get(subject.id, ())
    if isinstance(subject, ast.Attribute):
        return index.get(subject.attr, ())
    if isinstance(subject, ast.Subscript) and _attribute(subject.value) == "modules":
        name = subject.slice
        if isinstance(name, ast.Constant) and type(name.value) is str:
            return index.get(name.value, ())
        return index.get("*", ())
    return ()


def _dynamic(tree, nodes, table):
    dynamic = any(_unbounded(n) for n in nodes)
    dynamic |= any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and n.name in ("__getattr__", "__dir__") for n in tree.body)
    dynamic |= any(isinstance(n, ast.Name) and n.id == "__all__" for n in nodes) and (
        table is None or table.explicit_all is None
    )
    return dynamic


def _local(tree, table, index, broad, exposed):
    nodes = list(ast.walk(tree))
    aliases = _aliases(nodes, index)
    subjects = [obj for n in nodes if (obj := _subject(n)) is not None]
    for obj in subjects:
        broad.update(_reflected(obj, aliases, index))
    called = {n.func for n in nodes if isinstance(n, ast.Call)}
    exposed.update(_refs(nodes, called))
    if table is None or subjects or _dynamic(tree, nodes, table):
        return None
    return set(table.explicit_all or ()) | set(_escapes(nodes, called))


def _module_index(modules):
    index = defaultdict(set)
    for module in modules:
        name = module.module_qualname
        index["*"].add(name)
        index[name].add(name)
        index[name.rsplit(".", 1)[-1]].add(name)
    return index


def install(s, trees):
    if not s.open_library_scopes or not trees._matches_index(s._scopes):
        return
    s.library_convention = restricted(s, trees)
    if not s._options.include_private_library_callers:
        s.open_library_scopes = s.library_convention


def restricted(s, trees):
    """Return the native input scopes. Uncertain units retain their original ports."""
    original = s.open_library_scopes
    if not original:
        return original
    modules = [u for u in s._scopes.values() if u.kind is ir.ScopeKind.MODULE]
    if any(m.scope_id not in trees for m in modules):
        return original
    index = _module_index(modules)
    broad, exposed, exports = set(), set(), {}
    for module in modules:
        name = module.module_qualname
        table = s._sym_index.get_module_export_table(name)
        if s._mro_module_tampered(name) or s._tamper_indexer.has_pep562_hook(name):
            broad.add(name)
        exports[name] = _local(trees[module.scope_id], table, index, broad, exposed)
    return _select(s._scopes, original, broad, exposed, exports)


def _select(scopes, original, broad, exposed, exports):
    keep = set()
    for sid in original:
        unit = scopes[sid]
        member = unit.qualname.rsplit(".", 1)[-1]
        names = exports.get(unit.module_qualname)
        if (not _private(member) or names is None or member in names or member in exposed
                or unit.module_qualname in broad):
            keep.add(sid)
    return frozenset(keep)
