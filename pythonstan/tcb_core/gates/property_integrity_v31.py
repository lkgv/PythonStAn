"""Reject interfering source writes on a positive property-dispatch path.

These guards concern ordinary project definitions. They do not assert absence of
external reflection or justify removing any alternative from a receiver slot.
"""
from __future__ import annotations

import ast
from contextlib import suppress

from pythonstan.tcb_core.gates import property_families_v31 as families, property_guard_v31 as guard
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require


def _loop(decorator, kwargs):
    """A function-attribute decorator assigning only its keyword arguments."""
    match decorator.body:
        case [ast.For(target=ast.Tuple(elts=[ast.Name(id=key), ast.Name(id=value)]),
                      iter=ast.Call(func=ast.Attribute(value=ast.Name(id="six"), attr="iteritems"),
                                    args=[ast.Name(id=source)], keywords=[]),
                      body=[ast.Expr(value=ast.Call(func=ast.Name(id="setattr") as fun,
                           args=[ast.Name(id=target), ast.Name(id=k), ast.Name(id=v)],
                           keywords=[]))], orelse=[]), ast.Return(value=ast.Name(id=result))]:
            require(source == kwargs and len(decorator.args.args) == 1)
            require(target == result == decorator.args.args[0].arg and (key, value) == (k, v))
            require(len({key, value, target, source}) == 4)
            return fun
    return None


def _decorator(tree, factory):
    """No escaping reference or application to a class within this source."""
    match factory.body:
        case [ast.FunctionDef() as inner, ast.Return(value=ast.Name(id=output))]:
            if output != inner.name or not factory.args.kwarg:
                return None
            fun = _loop(inner, factory.args.kwarg.arg)
            if not fun:
                return None
            require(not inner.decorator_list and not factory.decorator_list)
            return fun if _isolated(tree, factory) else None
    return None


def _isolated(tree, factory):
    allowed = set()
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and len(n.decorator_list) == 1:
            use = n.decorator_list[0]
            if (isinstance(use, ast.Call) and not use.args
                    and all(k.arg and not k.arg.startswith("__") for k in use.keywords)):
                allowed.add(use.func)
    return all(n in allowed for n in ast.walk(tree)
               if isinstance(n, ast.Name) and n.id == factory.name)


def _local_dictionary(method):
    """A setter may implement one literal name by writing to its own dictionary."""
    args = method.args.args
    if method.name != "__setattr__" or len(args) != 3:
        return None
    who, key, value = (e.arg for e in args)
    for node in method.body:
        match node:
            case ast.If(test=ast.Compare(left=ast.Name(id=a), ops=[ast.Eq()],
                                         comparators=[ast.Constant(value=label)]),
                        body=[ast.Assign(targets=[ast.Subscript(
                            value=ast.Attribute(value=ast.Name(id=b), attr="__dict__") as d,
                            slice=ast.Name(id=k))], value=ast.Name(id=v)), *_]):
                if type(label) is str and (b, a, k, v) == (who, key, key, value):
                    return d
    return None


def _names(actual, args):
    return len(actual) == 3 and all(isinstance(t, ast.Name) and t.id == f.arg
                                    for t, f in zip(actual, args, strict=True))


def _forwarded(fn):
    args = fn.args.args
    if fn.name != "__setattr__" or len(args) != 3:
        return
    for n in ast.walk(fn):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and not n.keywords and _names(n.args, args)):
            yield n.func


def _ordinary(node, allowed, getters):
    if isinstance(node, ast.Global):
        return False
    if isinstance(node, ast.Name):
        denied = {"setattr", "delattr", "globals", "vars", "locals", "exec", "eval", "__builtins__"}
        return node.id not in denied or node in allowed
    if isinstance(node, ast.Attribute):
        denied = {"__dict__", "__setattr__", "__delattr__", "setattr", "delattr", "__builtins__"}
        return node.attr not in denied or node in allowed
    if isinstance(node, ast.alias) and node.asname and node.asname != node.name:
        return node.name not in {"setattr", "delattr", "vars", "globals", "locals", "exec", "eval"}
    if (isinstance(node, ast.Call) and len(node.args) >= 2
            and (getattr(node.func, "id", None) in getters
                 or getattr(node.func, "attr", None) == "getattr")):
        key = node.args[1]
        return not (isinstance(key, ast.Constant) and key.value in {
            "__dict__", "__setattr__", "__delattr__", "setattr", "delattr",
        })
    return True


def _contexts(tree):
    # Cache the lexical context of possible mutations, never a verdict for the
    # whole module. Native values and aliasing are rechecked on every pass.
    allowed = set()
    for n in tree.body:
        if isinstance(n, ast.FunctionDef):
            # An unproven helper remains in the ordinary mutation audit.
            with suppress(Refused):
                allowed.add(_decorator(tree, n))
    owner = {}
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for fn in cls.body:
            if isinstance(fn, ast.FunctionDef):
                allowed.add(_local_dictionary(fn))
                allowed.update(_forwarded(fn))
                for item in families.owned(fn):
                    owner[item] = (cls.name, fn)
    return allowed, owner


def _hazards(tree):
    allowed, owner = _contexts(tree)
    parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    getters = {"getattr"}
    for n in parent:
        if isinstance(n, ast.alias) and n.name == "getattr" and n.asname:
            getters.add(n.asname)
        elif isinstance(n, ast.Assign) and (getattr(n.value, "id", None) in getters
                                          or getattr(n.value, "attr", None) == "getattr"):
            getters.update(t.id for t in n.targets if isinstance(t, ast.Name))
    for n in parent:
        if isinstance(n, ast.Name) and n.id == "vars":
            call = parent[n]
            access = parent.get(call)
            if (isinstance(call, ast.Call) and call.func is n and len(call.args) == 1
                    and isinstance(access, ast.Subscript) and access.value is call
                    and isinstance(access.ctx, ast.Load)):
                continue
        deletion = isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Del)
        if deletion or not _ordinary(n, allowed, getters):
            yield n, parent[n], owner.get(n)


def _sensitive(ctx, seq, label):
    keys = {"__getattribute__", "__getattr__", "__new__", "__setattr__", "__delattr__",
            "__class__", "__bases__", "__code__", "__dict__", "__init__", "__mro__",
            "__init_subclass__", "__abstractmethods__", "__slots__", "__defaults__",
            "__kwdefaults__"}
    keys.update(guard._dependencies(ctx, seq))
    if label:
        keys.add(label)
    for cls in seq:
        if cls not in ctx.lens.classes:
            continue
        node = ctx.lens.classes[cls]
        for expr in (*node.bases, *node.decorator_list, *(kw.value for kw in node.keywords)):
            keys.update(n.id for n in ast.walk(expr) if isinstance(n, ast.Name))
            keys.update(n.attr for n in ast.walk(expr) if isinstance(n, ast.Attribute))
    return keys


def _subject(node, parent, keys):
    if isinstance(node, ast.Global):
        return None, keys.isdisjoint(node.names)
    if isinstance(node, (ast.alias, ast.Call)):
        return None, False
    if isinstance(node, ast.Attribute):
        if isinstance(node.ctx, ast.Del):
            return node.value, node.attr not in keys
        if node.attr == "__dict__":
            if isinstance(parent, ast.Subscript) and isinstance(parent.ctx, ast.Load):
                return node.value, True
            if isinstance(parent, ast.Subscript) and isinstance(parent.slice, ast.Constant):
                return node.value, parent.slice.value not in keys
            return node.value, False
    return _call_subject(node, parent, keys)


def _static_operands(parent):
    return not parent.keywords and not any(isinstance(arg, ast.Starred) for arg in parent.args)


def _special(node, parent, keys):
    size = 2 if node.attr == "__setattr__" else 1
    if not _static_operands(parent):
        return None, False
    if len(parent.args) == size:
        base, field = node.value, parent.args[0]
    elif (len(parent.args) == size + 1 and isinstance(node.value, ast.Name)
          and node.value.id == "object"):
        base, field = parent.args[:2]
    else:
        return None, False
    return base, isinstance(field, ast.Constant) and field.value not in keys


def _call_subject(node, parent, keys):
    if not isinstance(parent, ast.Call) or parent.func is not node:
        return None, False
    label = node.id if isinstance(node, ast.Name) else node.attr
    if label in {"__setattr__", "__delattr__"} and isinstance(node, ast.Attribute):
        # Bound calls put the key first. The unbound object operation takes
        # an explicit receiver. Reject a starred or ambiguous spelling.
        return _special(node, parent, keys)
    if label in {"setattr", "delattr"} and len(parent.args) >= 2:
        if not _static_operands(parent):
            return None, False
        field = parent.args[1]
        return parent.args[0], isinstance(field, ast.Constant) and field.value not in keys
    if label == "vars" and len(parent.args) == 1:
        return parent.args[0], False
    return None, False


def _may_reassign(node, parent):
    """A reflective class or dictionary replacement can invalidate disjointness."""
    if not isinstance(parent, ast.Call) or parent.func is not node or len(parent.args) < 2:
        return False
    if getattr(node, "id", getattr(node, "attr", None)) not in {"setattr", "__setattr__"}:
        return False
    field, value = parent.args[-2:]
    if isinstance(value, ast.Constant):
        return False
    structural = {"__class__", "__dict__", "__bases__", "__mro__"}
    return not isinstance(field, ast.Constant) or field.value in structural


def _clone(ctx, mod, fn, unit, subject):
    """A fresh shallow copy can only alias the dictionary of its own family."""
    module = ctx.module[mod]
    key = subject.id
    require(not ctx.writers[module.scope_id, "object"] and "object" not in module.local_vars)
    require("object" not in unit.local_vars and "object" not in unit.free_vars)
    require(len(ctx.writers[unit.scope_id, key]) == 1)
    for st, successor in zip(fn.body, fn.body[1:], strict=False):
        match st, successor:
            case (ast.Assign(targets=[ast.Name(id=var)], value=ast.Call(
                    func=ast.Attribute(value=ast.Name(id="object"), attr="__new__"),
                    args=[ast.Attribute(value=ast.Name(id=who), attr="__class__")], keywords=[])),
                  ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Attribute(
                    value=ast.Name(id=alias) as fresh, attr="__dict__"), attr="update"),
                    args=[ast.Attribute(value=ast.Name(id=source), attr="__dict__")],
                    keywords=[]))):
                if fresh is subject and var == key == alias and who == source:
                    require({"__new__", "__class__"}.isdisjoint(ctx.s._attribute_writes))
                    return who
    return None


def _other(ctx, seq, mod, owner, subject, watch, strict):
    if not owner or not isinstance(subject, ast.Name):
        return False
    name, fn = owner
    cls = mod + "." + name
    unit = ctx.signed(cls + "." + fn.name)
    if not unit:
        return False
    key = subject.id
    if families.method_owner(ctx, unit, key) != cls:
        key = _clone(ctx, mod, fn, unit, subject)
        if not key or families.method_owner(ctx, unit, key) != cls:
            return False
    families.audit_receivers(ctx, unit, key, seq, watch, strict=strict)
    return True


def _mutation_sites(ctx):
    if not hasattr(ctx, "property_mutation_sites"):
        sites = {}
        for mod, tree in ctx.lens.modules.items():
            if mod not in ctx.property_writes:
                ctx.property_writes[mod] = tuple(_hazards(tree))
            if ctx.property_writes[mod]:
                sites[mod] = ctx.property_writes[mod]
        ctx.property_mutation_sites = sites
    return ctx.property_mutation_sites


def _mutations(ctx, modules, keys, seq, watch, strict):
    require(modules.issubset(ctx.lens.modules))
    for mod, sites in _mutation_sites(ctx).items():
        for node, parent, owner in sites:
            if mod not in modules:
                # A global declaration addresses only that module's namespace.
                # A write through a receiver can cross any module boundary.
                if isinstance(node, ast.Global):
                    continue
                if isinstance(node, ast.Name) and node.id in {"globals", "locals"}:
                    continue
            subject, safe = _subject(node, parent, keys)
            if not safe:
                require(watch is not None and not _may_reassign(node, parent))
                require(_other(ctx, seq, mod, owner, subject, watch, strict))


def validate(ctx, seq, label, watch=None, *, field=False, module=None, strict=False):
    """Check dynamic mutations against the actual lookup and its hierarchy.

    The unique field checker separately accounts for all ordinary field stores.
    Class and method replacements require a disjoint receiver at each store.
    """
    keys = _sensitive(ctx, seq, label)
    modules = {module} if module else set()
    for name in seq:
        unit = ctx.signed(name)
        require(unit is not None)
        modules.add(unit.module_qualname)
    _mutations(ctx, modules, keys, seq, watch, strict)
    guard.intact(ctx, label, seq, watch, strict=strict)
    if label is not None and (label in ctx.s._attribute_writes
                              or label in guard.source_stores(ctx)):
        require(label in ctx.s._attribute_writes)
        stores = guard._stores(ctx, label)
        if not field:
            require((strict or ctx.s._plan.independent_stages) and watch is not None)
            for store in stores:
                guard._separate(ctx, store, seq, watch, strict=strict)


def unique_store(ctx, field):
    require(len(ctx.stores.get(field, ())) == 1)
