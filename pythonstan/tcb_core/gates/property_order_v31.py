"""Source and native base witnesses for a positive descriptor use.

Under ordinary builtins and standard abc / six decorators, an explicit, unbound
'object' denotes the root. An unrelated open namespace does not justify missing
an inherited declaration behind that root. This local order never closes a port.
"""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import property_families_v31 as families, property_guard_v31 as guard
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.global_base.constraint_builder import encode_tuple_index_key
from pythonstan.tcb_core.global_base.oop_mro_processor import compute_c3_mro
from pythonstan.tcb_core.lattice import intern_table as ids


def bound(ctx, module, label, name):
    return families.bound(ctx, module, label, name)


def _unmodified(ctx, name):
    return families.declaration(ctx, name)


def _class(ctx, name):
    atom = ctx.slots._atom_map.get(ids.AtomDescriptor(ids.AtomKind.CLASS, name))
    require(atom is not None)
    return atom


def _parent(ctx, module, expr, root, watch):
    if isinstance(expr, ast.Name) and expr.id == "object":
        require(not ctx.writers[module.scope_id, "object"] and "object" not in module.local_vars)
        return root
    name = families.resolve(ctx, module.qualname, expr, watch)
    require(ctx.signed(name))
    return _class(ctx, name)


def _input(ctx, module, node, key, is_meta, watch):
    """An unexpected positive decorator or metaclass target defeats identity."""
    row = ctx.read(families.existing_slot(ctx, module, key), watch)
    require(not row.v_heur and len(row.v_exact) <= 1)
    for index in row.omega_open:
        port = ctx.slots.get_port(index)
        require(port.kind in {ids.OpenPortKind.EXT_OPEN_TOP, ids.OpenPortKind.UNRESOLVED_CONFIG})
        require(port.site_stmt_id in ctx.by_stmt and ctx.by_stmt[port.site_stmt_id][0] is module)
    expr = node.keywords[0].value if is_meta else node.decorator_list[0]
    if isinstance(expr, ast.Name) and isinstance(ctx.single(module, expr.id), ir.IRFuncDef):
        require(row.is_closed_exact() and row.v_exact)
        expected = ids.AtomDescriptor(ids.AtomKind.FUNCTION, module.qualname + "." + expr.id)
        require(ctx.slots.get_atom(next(iter(row.v_exact))) == expected)
    elif row.v_exact:
        target = ctx.slots.get_atom(next(iter(row.v_exact)))
        require(target.kind in {ids.AtomKind.BUILTIN_FUNC, ids.AtomKind.CLASS})
        require(target.qualname == families.imported(ctx, module.qualname, expr))


def _binding(ctx, current, watch):
    name = ctx.slots.get_atom(current).qualname
    module, node = _unmodified(ctx, name)
    _, definition = ctx.class_nodes[ctx.signed(name).scope_id]
    value = ctx.read(families.existing_slot(ctx, module, node.name), watch)
    require(not value.v_heur and len(value.v_exact) == 1 and value.v_exact.contains(current))
    # A recognized external class decorator or ABCMeta may carry its own
    # conservative extension port. Its identity came from the signed binding.
    if value.omega_open:
        sites = {st.stmt_id for st in ctx.writers[module.scope_id, node.name]}
        require(node.decorator_list or node.keywords)
        for index in value.omega_open:
            port = ctx.slots.get_port(index)
            require(port.kind is ids.OpenPortKind.EXT_OPEN_TOP and port.site_stmt_id in sites)
    for key in definition.decorator_vars:
        _input(ctx, module, node, key, False, watch)
    if definition.metaclass_var:
        _input(ctx, module, node, definition.metaclass_var, True, watch)
    return module, node


def _slot(ctx, cls, index, watch, *, signed=False):
    desc = ids.SlotDescriptor(ids.SlotKind.TUPLE_IDX, cls, encode_tuple_index_key(index))
    slot = ctx.slots._slot_map.get(desc)
    if slot is None:
        require(not signed)
        return None
    require(slot not in ctx.s._suspended_coarse_edges)
    value = ctx.read(slot, watch)
    require(not value.v_heur and len(value.v_exact) <= 1)
    atom = ids.AtomId(next(iter(value.v_exact))) if value.v_exact else None
    if signed and atom is not None and value.omega_open:
        # Only the verified parent's own decoration can explain this open row.
        name = ctx.slots.get_atom(atom).qualname
        require(name in ctx.lens.classes)
        module, node = _unmodified(ctx, name)
        actual = ctx.read(families.existing_slot(ctx, module, node.name), watch)
        require(actual.omega_open == value.omega_open)
    return atom


def _declarations(ctx, origin, root, watch):
    """Rebuild from signed declarations and the live, ordered tuple of actual bases."""
    graph = {root: ()}
    todo = [origin]
    while todo:
        current = todo.pop()
        if current in graph:
            continue
        require(len(graph) <= 64)
        mod, node = _binding(ctx, current, watch)
        parents = []
        for i, expr in enumerate(node.bases):
            expected = _parent(ctx, mod, expr, root, watch)
            live = _slot(ctx, current, i, watch, signed=True)
            require(live == expected or (live is None and expected == root))
            parents.append(expected)
        require(len(set(parents)) == len(parents))
        graph[current] = tuple(parents) or (root,)
        todo.extend(parents)
    return graph


def _guarded(ctx, name):
    require("builtins" not in ctx.module)
    origin = _class(ctx, name)
    # A local sentinel suffices when the implicit root was never materialized.
    # A verifier must not intern an atom or slot while inspecting a publication.
    root = ids.AtomDescriptor(ids.AtomKind.CLASS, "builtins.object")
    return origin, ctx.slots._atom_map.get(root, ids.AtomId(-1))


def _finish(ctx, result, watch, *, strict=False):
    hooks = {"__bases__", "__code__", "__class__", "__mro__", "__getattribute__", "__getattr__",
             "__new__", "__setattr__", "__delattr__", "__dict__", "__init_subclass__",
             "__slots__", "__abstractmethods__"}
    require(ctx.s._attribute_writes.isdisjoint({None, "*"}))
    for label in sorted(hooks.intersection(ctx.s._attribute_writes)):
        require((strict or ctx.s._plan.independent_stages) and ctx.stores.get(label))
        for st in guard._stores(ctx, label):
            guard._separate(ctx, st, result, watch, strict=strict)
    guard.namespace(ctx, result, watch, strict=strict)
    return result


def linearized(ctx, name, watch):
    """Also used for disjointness, without recursively auditing other stores."""
    origin, root = _guarded(ctx, name)
    graph = _declarations(ctx, origin, root, watch)
    stable, opened = compute_c3_mro(origin, graph)
    require(not opened and stable and stable[-1] == root)
    return tuple(ctx.slots.get_atom(i).qualname for i in stable[:-1])


def order(ctx, name, watch, *, strict=False):
    return _finish(ctx, linearized(ctx, name, watch), watch, strict=strict)


def _base_source(ctx, mod, origin, expr, i, root, watch):
    live = _slot(ctx, origin, i, watch)
    name = families.spelling(expr)
    if name == "object":
        require(_parent(ctx, mod, expr, root, watch) == root)
        require(live is None or live == root)
        return "builtins.object"
    if ctx.lens.resolve(mod.qualname, name, ctx.lens.classes):
        parent = _parent(ctx, mod, expr, root, watch)
        require(live == parent and origin != parent)
        target = ctx.slots.get_atom(parent).qualname
        ancestors = order(ctx, target, watch)
        require(ctx.slots.get_atom(origin).qualname not in ancestors)
        return target
    target = families.imported(ctx, mod.qualname, expr)
    target = families.provider(ctx, target)
    require(live is None or ctx.slots.get_atom(live).qualname == target)
    return target


def local(ctx, name, label, watch):
    """Positive-only lookup on the most-derived class above an unresolved import.

    Do not continue into a partially known linearization. Never return this
    prefix to a caller that needs proof of an exclusive set or a strong read.
    """
    origin, root = _guarded(ctx, name)
    mod, node = _binding(ctx, origin, watch)
    require(node.bases and label in ctx.signed(name).local_vars)
    sources = tuple(_base_source(ctx, mod, origin, expr, i, root, watch)
                    for i, expr in enumerate(node.bases))
    require(len(set(sources)) == len(sources))
    external = any(x != "builtins.object" and x not in ctx.lens.classes for x in sources)
    require(external)
    return _finish(ctx, (name,), watch)


def member(ctx, seq, label, kind):
    for name in seq:
        if label not in ctx.s._descriptors.writes[name]:
            continue
        candidate = ctx.s._descriptors.direct(name, label)
        require(candidate and candidate.binding == kind)
        target = candidate.target
        require(target.qualname == name + "." + label and ctx.signed(target.qualname) is target)
        fn = ctx.lens.defs[target.qualname].node
        require(isinstance(fn, ast.FunctionDef) and fn in ctx.lens.classes[name].body)
        return candidate
    return None


def _abstract(ctx, mod, node):
    abstract = {"abc.abstractmethod", "abc.abstractproperty", "abc.abstractclassmethod",
                "abc.abstractstaticmethod"}
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    for item in node.decorator_list:
        if not isinstance(item, (ast.Name, ast.Attribute)):
            continue
        try:
            head, sep, tail = families.spelling(item).partition(".")
        except Refused:
            continue
        path = ctx.lens.imports.get(mod, {}).get(head, head) + sep + tail
        if path in abstract:
            return True
    return False


def concrete(ctx, seq):
    """An abstract member left unimplemented prevents a normal allocation."""
    seen = set()
    for name in seq:
        unit = ctx.signed(name)
        require(unit and "__abstractmethods__" not in unit.local_vars)
        for node in ctx.lens.classes[name].body:
            if getattr(node, "name", None) not in seen:
                require(not _abstract(ctx, unit.module_qualname, node))
        seen.update(unit.local_vars)
