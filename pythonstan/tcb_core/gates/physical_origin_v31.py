"""Bounded class/nonclass exclusion for a write to a data-descriptor label.

This file does NOT prove a runtime target. It can exclude a class dictionary
replacement by a store whose receiver must be an instance if reached. It never
produces a receiver or turns a package or local class into an exact fact.
"""
from __future__ import annotations

import ast

from pythonstan.frontend.module_exports import inspect_module_exports
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates import package_class_v31 as package
from pythonstan.tcb_core.gates import property_families_v31 as families
from pythonstan.tcb_core.gates import property_order_v31 as mro
from pythonstan.tcb_core.gates import property_setter_v31 as setter
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids


def _read(ctx, slot, watch):
    require(slot is not None and slot not in ctx.s._frames.mapping)
    require(ctx.s._frames.public_peer(slot) is None)
    value = ctx.read(slot, watch)
    require(not value.v_heur)
    return value


def _star(ctx, unit, expr, watch):
    """One explicit, unique star source, with optional private literal metadata."""
    require(isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name))
    base, name = expr.value.id, expr.attr
    require(not name.startswith("_") and name not in ctx.s._attribute_writes)
    mod = ctx.module[unit.module_qualname]
    require(base not in unit.local_vars | unit.free_vars | unit.cell_vars)
    source = ctx.single(mod, base)
    require(isinstance(source, ir.IRImportStmt) and not source.relative_level and not source.imported_symbol)
    namespace = package._namespace(ctx, source.module_qualname)
    require(namespace and namespace.file_path.endswith("/__init__.py"))
    require(package._unreplaced(ctx, unit, base, namespace.qualname))
    module = ctx.sole(ctx.source(unit, base), watch)
    require(module is not None)
    obj = ctx.slots.get_atom(module)
    require(obj.kind is ids.AtomKind.MODULE and obj.qualname == namespace.qualname)
    body = [n for n in ck.source(ctx, namespace).body if not package._doc(n)]
    match body:
        case [ast.ImportFrom(module=child, level=1, names=[ast.alias(name="*")]), *tail]:
            require(child and "." not in child)
        case _:
            raise Refused
    origin = ctx.signed(namespace.qualname + "." + child)
    require(origin and origin.kind is ir.ScopeKind.MODULE and package._after(ctx, namespace, origin, tail))
    require(name in origin.local_vars and child not in ctx.s._attribute_writes)
    if not hasattr(ctx, "physical_exports"):
        ctx.physical_exports = {}
    if origin.qualname not in ctx.physical_exports:
        ctx.physical_exports[origin.qualname] = inspect_module_exports(ck.source(ctx, origin))
    exports, explicit = ctx.physical_exports[origin.qualname]
    require(not explicit or (exports is not None and name in exports))
    require("__getattr__" not in origin.local_vars)
    name = origin.qualname + "." + name
    require(ctx.signed(name) and name in ctx.lens.classes)
    return name


def _class(ctx, unit, expr, watch):
    """One signed class binding. Class syntax, not an opaque return type, is required."""
    name = families.spelling(expr)
    first = name.split(".", 1)[0]
    require(first not in unit.local_vars | unit.cell_vars | unit.free_vars)
    mod = ctx.module[unit.module_qualname]
    require(ctx.signed(mod.qualname) is mod)
    target = ctx.lens.resolve(mod.qualname, name, ctx.lens.classes)
    if target == mod.qualname + "." + first and isinstance(expr, ast.Name):
        mro.bound(ctx, mod, first, target)
    elif target and families.imported(ctx, mod.qualname, expr) == target:
        require(name.split(".")[-1] not in ctx.s._attribute_writes)
    else:
        target = _star(ctx, unit, expr, watch)
    require(target and ctx.signed(target) and target in ctx.lens.classes)
    true_name = target.rsplit(".", 1)[-1]
    require(true_name not in ctx.s._attribute_writes)
    owner, _ = families.declaration(ctx, target)
    value = _read(ctx, ctx.source(owner, true_name), watch)
    require(len(value.v_exact) == 1)
    atom = ctx.slots.get_atom(next(iter(value.v_exact)))
    if atom.kind is not ids.AtomKind.CLASS:
        # C's standard ABCMeta decorator can leave an open placeholder.
        # Its class nature follows from the guarded signed declaration above
        # only. This placeholder never becomes a class or receiver fact.
        node = ctx.lens.classes[target]
        require(value.omega_open and atom.kind is ids.AtomKind.INSTANCE and atom.class_qualname == target)
        match node.decorator_list:
            case [ast.Call(func=ast.Attribute(attr="add_metaclass"))]:
                pass
            case _:
                raise Refused
    else:
        require(atom.qualname == target)
    return target


def _unchanged(expr, name):
    for node in ast.walk(expr):
        if isinstance(node, (ast.Global, ast.Nonlocal, ast.NamedExpr, ast.Yield, ast.YieldFrom, ast.Await)):
            return False
        if isinstance(node, ast.Name):
            if node.id == name and isinstance(node.ctx, (ast.Store, ast.Del)):
                return False
            if node.id in ("exec", "eval", "locals", "globals", "setattr", "delattr", "vars"):
                return False
    return True


def _allocation(ctx, unit, store):
    """Domination by the closest uncaptured local constructor in this same suite."""
    fn = ck.source(ctx, unit)
    require(isinstance(fn, ast.FunctionDef))
    if not hasattr(ctx, "physical_store_sites"):
        ctx.physical_store_sites = {}
    if unit.scope_id not in ctx.physical_store_sites:
        sites = {}
        for parent in ast.walk(fn):
            for body in (getattr(parent, "body", ()), getattr(parent, "orelse", ())):
                if not isinstance(body, list):
                    continue
                for i, stmt in enumerate(body):
                    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                        target, = stmt.targets
                        if isinstance(target, ast.Attribute):
                            sites.setdefault(_span(target), []).append((body, i, target))
        ctx.physical_store_sites[unit.scope_id] = sites
    hits = ctx.physical_store_sites[unit.scope_id].get(_span(store), ())
    require(len(hits) == 1)
    suite, index, target = hits[0]
    require(target.attr == store.attr_name)
    nested = None
    match target.value:
        case ast.Name(id=key):
            require(store.base_var == key)
        case ast.Attribute(value=ast.Name(id=key), attr=extra):
            load = ctx.statement(unit, _span(target.value), ir.IRLoadAttr)
            require(load and load.target == store.base_var and load.base_var == key and load.attr_name == extra)
            nested = extra
        case _:
            raise Refused
    require(key in unit.local_vars and key not in unit.free_vars | unit.cell_vars | unit.global_vars)
    for stmt in reversed(suite[max(0, index-48):index+1]):
        match stmt:
            case ast.Assign(targets=[ast.Name(id=var)], value=ast.Call() as call) if var == key:
                require(_unchanged(call, key))
                step = ctx.statement(unit, _span(call), ir.IRCallStmt)
                require(step and step.target == key and step.stmt_id not in unit.compiler_only_dispatch_ids)
                return step, call, nested
        require(isinstance(stmt, (ast.Expr, ast.Assign, ast.Assert, ast.Pass)) and _unchanged(stmt, key))
    raise Refused


def _forward(node, base):
    """A local subclass may delegate its setter unchanged to its one parent."""
    names = setter.formals(node, 3)
    body = setter.statements(node)
    require(not node.decorator_list and "object" not in names)
    target = base
    match body:
        case [ast.Assign(targets=[ast.Name(id=alias)], value=source), *remaining]:
            require(alias not in names and alias != "object" and ast.dump(source) == ast.dump(base))
            target = ast.Name(id=alias, ctx=ast.Load())
            body = remaining
    match body:
        case [ast.If(test=ast.UnaryOp(op=ast.Not(), operand=ast.Call(
                func=ast.Attribute(value=receiver, attr="__setattr__"),
                args=args, keywords=[])), body=[fallback], orelse=[])]:
            require(ast.dump(receiver) == ast.dump(target) and setter._args(args, names))
            require(setter._directly_writes(fallback, names))
        case _:
            raise Refused


def _local(ctx, unit, expr, item, watch):
    """No local class body can manufacture an alternate class-valued result."""
    require(isinstance(expr, ast.Name) and expr.id in unit.local_vars)
    decl = ctx.single(unit, expr.id)
    require(isinstance(decl, ir.IRClassDef) and len(decl.base_vars) == 1)
    cls = ctx.s._scopes[decl.child_scope_id]
    require(ctx.signed(item.qualname) is cls and not cls.free_vars)
    fn = ck.source(ctx, unit)
    defs = [node for node in fn.body if isinstance(node, ast.ClassDef)
            and node.name == expr.id and _span(node) == _span(decl)]
    require(len(defs) == 1)
    node, = defs
    require(not node.decorator_list and not node.keywords and len(node.bases) == 1)
    base, = node.bases
    parent = _class(ctx, unit, base, watch)
    nominal = families.spelling(base).split(".", 1)[0]
    require(nominal not in unit.local_vars and "object" not in ctx.module[unit.module_qualname].local_vars)
    names = set()
    for child in node.body:
        require(isinstance(child, ast.FunctionDef) and child.name not in names and not child.decorator_list)
        names.add(child.name)
        if child.name == "__setattr__":
            require(nominal not in setter.formals(child, 3))
            _forward(child, base)
            continue
        require(child.name == "__init__")
        receiver, = setter.formals(child, 1)
        require(receiver != nominal)
        match setter.statements(child):
            case [ast.Expr(value=ast.Call(func=ast.Attribute(value=value, attr="__init__"),
                                         args=[ast.Name(id=who)], keywords=[]))]:
                require(who == receiver and ast.dump(base) == ast.dump(value))
            case _:
                raise Refused
    require(names == {"__init__", "__setattr__"})
    require(not {"__new__", "__class__", "__bases__", "__getattribute__", "__dict__"} & ctx.s._attribute_writes)
    return parent


def receiver(ctx, unit, store, watch):
    """Return the guaranteed ordinary lookup chain, never a class write."""
    require(unit.kind is ir.ScopeKind.FUNCTION and ctx.signed(unit.qualname) is unit)
    require(unit.scope_id not in ctx.s._frames.scopes and unit.scope_id not in ctx.s._suspending)
    if not hasattr(ctx, "physical_syntax"):
        ctx.physical_syntax = {}
    if store.stmt_id not in ctx.physical_syntax:
        ctx.physical_syntax[store.stmt_id] = _allocation(ctx, unit, store)
    step, call, nested = ctx.physical_syntax[store.stmt_id]
    target = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(step.stmt_id))
    values = _read(ctx, target, watch)
    require(len(values.v_exact) == 1)
    atom = ctx.slots.get_atom(next(iter(values.v_exact)))
    require(atom.kind is ids.AtomKind.CLASS)
    local = isinstance(call.func, ast.Name) and call.func.id in unit.local_vars
    if local:
        require(not values.omega_open and not call.args and not call.keywords)
        owner = _local(ctx, unit, call.func, atom, watch)
    else:
        owner = _class(ctx, unit, call.func, watch)
        require(atom.qualname == owner)
    made = _read(ctx, ctx.anchor(step), watch)
    require(made.v_exact or local)
    for i in made.v_exact:
        known = ctx.slots.get_atom(i)
        require(known.kind is ids.AtomKind.INSTANCE and known.alloc_stmt_id == step.stmt_id
                and known.class_qualname == atom.qualname)
    current = _read(ctx, ctx.source(unit, store.base_var), watch)
    require(all(ctx.slots.get_atom(i).kind is ids.AtomKind.INSTANCE for i in current.v_exact))
    return mro.order(ctx, owner, watch), nested, local
