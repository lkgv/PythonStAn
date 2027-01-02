"""Resolve a class through explicit, currently bound project imports.

Every hop consumes a unique signed source binding and its native slot. A
package re-export has to be established in the package itself. There is no
search by suffix, global short name or alternative module prefix.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import property_families_v31 as families
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids


def _hazards(tree):
    forbidden = {"globals", "locals", "vars", "eval", "exec", "__builtins__", "setattr", "delattr"}
    blocked = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in forbidden:
            return None
        if isinstance(node, ast.Attribute) and node.attr in {
            "__dict__",
            "__builtins__",
            "__globals__",
            "__closure__",
            "cell_contents",
            "__defaults__",
            "__kwdefaults__",
            "__code__",
        }:
            return None
        if isinstance(node, ast.Global):
            blocked.update(node.names)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Del):
            blocked.add(node.id)
        if isinstance(node, ast.Call):
            attr = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if attr in {"setattr", "delattr", "__setattr__", "__delattr__"}:
                return None
    return blocked


def _module(ctx, name):
    unit = ctx.module.get(name)
    require(unit and ctx.signed(name) is unit and name not in ctx.residuals)
    require(unit.kind is ir.ScopeKind.MODULE and unit.module_qualname == name)
    require(name in ctx.lens.modules and "__getattr__" not in unit.local_vars)
    require((name in ctx.lens.packages) == unit.file_path.endswith("/__init__.py"))
    require(
        not any(isinstance(st, ir.IRImportStmt) and st.imported_symbol == "*" for st in unit.stmts)
    )
    if not hasattr(ctx, "demand_namespace_hazards"):
        ctx.demand_namespace_hazards = {}
    if name not in ctx.demand_namespace_hazards:
        ctx.demand_namespace_hazards[name] = _hazards(ctx.lens.modules[name])
    blocked = ctx.demand_namespace_hazards[name]
    require(blocked is not None)
    return unit, blocked


def _read(ctx, descriptor, watch):
    slot = ctx.slots._slot_map.get(descriptor)
    require(slot is not None and slot not in ctx.s._suspended_coarse_edges)
    atom = ctx.sole(slot, watch)
    require(atom is not None)
    return atom


def _absolute(ctx, name, node):
    source = node.module or ""
    if not node.level:
        return source
    parts = name.split(".")
    offset = node.level - int(name in ctx.lens.packages)
    require(0 <= offset < len(parts))
    home = ".".join(parts[: len(parts) - offset])
    require(home in ctx.lens.packages)
    return home + "." + source if source else home


def _import(ctx, unit, op):
    name = unit.module_qualname
    nodes = [
        n
        for n in ctx.lens.modules[name].body
        if isinstance(n, (ast.Import, ast.ImportFrom)) and _span(n) == _span(op)
    ]
    require(len(nodes) == 1)
    node = nodes[0]
    if isinstance(node, ast.Import):
        matches = [a for a in node.names if (a.asname or a.name.partition(".")[0]) == op.target_var]
        require(len(matches) == 1 and not op.relative_level and op.imported_symbol is None)
        item = matches[0]
        require(item.name == op.module_qualname)
        bound = item.name if item.asname else item.name.partition(".")[0]
        require(ctx.lens.imports[name].get(op.target_var) == bound)
        return bound, None
    matches = [a for a in node.names if (a.asname or a.name) == op.target_var]
    require(len(matches) == 1 and matches[0].name == op.imported_symbol != "*")
    require(node.level == op.relative_level and (node.module or "") == op.module_qualname)
    home = _absolute(ctx, name, node)
    require(ctx.lens.imports[name].get(op.target_var) == home + "." + op.imported_symbol)
    return home, op.imported_symbol


def _class(ctx, unit, key, actual):
    name = unit.qualname + "." + key
    require(actual == ids.AtomDescriptor(ids.AtomKind.CLASS, name))
    target = ctx.signed(name)
    require(
        target and target.kind is ir.ScopeKind.CLASS and target.parent_scope_id == unit.scope_id
    )
    require(target.scope_id in ctx.class_nodes)
    parent, op = ctx.class_nodes[target.scope_id]
    node = ctx.lens.classes.get(name)
    require(
        parent is unit and op.target_var == key and node in ctx.lens.modules[unit.qualname].body
    )
    require(ctx.statement(unit, _span(node), ir.IRClassDef) is op)
    families.bound(ctx, unit, key, name)


def _alias(ctx, unit, op, watch, trail):
    require(not op.may_read_unbound)
    for node in ctx.lens.modules[unit.qualname].body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name) or target.id != op.target:
            continue
        require(isinstance(node.value, ast.Name) and node.value.id == op.source)
        require(_span(node.value) == _span(op))
        original = ctx.single(unit, op.source)
        require(original and unit.stmts.index(original) < unit.stmts.index(op))
        return _binding(ctx, unit.qualname, op.source, watch, trail)
    raise Refused


def _imported(ctx, unit, op, actual, watch, trail):
    mod, label = _import(ctx, unit, op)
    source, blocked = _module(ctx, mod)
    if label is None:
        require(actual == ids.AtomDescriptor(ids.AtomKind.MODULE, mod))
        return
    require(label not in blocked)
    if actual == ids.AtomDescriptor(ids.AtomKind.MODULE, mod + "." + label):
        # "from . import child" may be the package's only binding of child.
        items = ctx.writers.get((source.scope_id, label), ())
        if not items or (len(items) == 1 and items[0] is op):
            require(mod in ctx.lens.packages)
            _module(ctx, actual.qualname)
            return
    require(actual == _binding(ctx, mod, label, watch, trail))


def _binding(ctx, mod, key, watch, trail):
    require((mod, key) not in trail and len(trail) < 16)
    trail = (*trail, (mod, key))
    unit, blocked = _module(ctx, mod)
    require(not key.startswith("__") and key not in blocked)
    require(ctx.s._attribute_writes.isdisjoint({key, None, "*"}))
    ident = _read(ctx, ids.make_var_slot_desc(unit.scope_id, key), watch)
    actual = ctx.slots.get_atom(ident)
    require(actual.kind in (ids.AtomKind.CLASS, ids.AtomKind.MODULE))
    if mod + "." + key in ctx.lens.classes:
        _class(ctx, unit, key, actual)
        return actual
    op = ctx.single(unit, key)
    if isinstance(op, ir.IRImportStmt):
        _imported(ctx, unit, op, actual, watch, trail)
    elif isinstance(op, ir.IRCopyVar):
        require(actual == _alias(ctx, unit, op, watch, trail))
    else:
        raise Refused
    return actual


def _child(ctx, module, label, path, watch):
    """Require an actually imported dotted package component."""
    require(module in ctx.lens.packages and module + "." + label == path)
    parent = ctx.slots._atom_map.get(ids.AtomDescriptor(ids.AtomKind.MODULE, module))
    require(parent is not None)
    child = _read(ctx, ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, parent, label), watch)
    target = ctx.slots.get_atom(child)
    require(target == ids.AtomDescriptor(ids.AtomKind.MODULE, path))
    _module(ctx, path)
    return target


def resolve(ctx, module_qualname, expr_ast, watch):
    """Return the qualified class of a name or attribute path, or refuse it."""
    keys = families.spelling(expr_ast).split(".")
    require(1 <= len(keys) <= 16 and all(k.isidentifier() for k in keys))
    unit, _ = _module(ctx, module_qualname)
    value = _binding(ctx, module_qualname, keys[0], watch, ())
    op = ctx.single(unit, keys[0])
    direct = isinstance(op, ir.IRImportStmt) and op.imported_symbol is None
    for i, key in enumerate(keys[1:], 1):
        require(value.kind is ids.AtomKind.MODULE)
        mod = value.qualname
        parent, blocked = _module(ctx, mod)
        require(key not in blocked and key not in ctx.s._attribute_writes)
        if direct and not ctx.writers.get((parent.scope_id, key)):
            prefix = ".".join(op.module_qualname.split(".")[: i + 1])
            value = _child(ctx, mod, key, prefix, watch)
        else:
            value = _binding(ctx, mod, key, watch, ())
    require(value.kind is ids.AtomKind.CLASS and ctx.signed(value.qualname))
    return value.qualname
