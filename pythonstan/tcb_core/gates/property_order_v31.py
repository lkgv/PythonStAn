"""Source and native base witnesses for a positive descriptor use.

Under ordinary builtins and standard abc / six decorators, an explicit, unbound
'object' denotes the root. An unrelated open namespace does not justify missing
an inherited declaration behind that root. This local order never closes a port.
"""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import require
from pythonstan.tcb_core.global_base.oop_mro_processor import compute_c3_mro
from pythonstan.tcb_core.lattice import intern_table as ids


def _standard(ctx, module, name):
    require(name not in ctx.module)
    st = ctx.single(module, name)
    require(isinstance(st, ir.IRImportStmt) and st.module_qualname == name)
    require(st.relative_level == 0 and st.imported_symbol is None)


def _decorator(ctx, module, items):
    if not items:
        return
    match items:
        case [ast.Call(func=ast.Attribute(value=ast.Name(id="six"), attr="add_metaclass"),
                       args=[ast.Attribute(value=ast.Name(id="abc"), attr="ABCMeta")],
                       keywords=[])]:
            _standard(ctx, module, "abc")
            _standard(ctx, module, "six")
            return
    require(False)


def _class_binding(ctx, module, source, definition):
    if not source.decorator_list:
        require(ctx.single(module, source.name) is definition)
        return
    _decorator(ctx, module, source.decorator_list)
    writes = ctx.writers[module.scope_id, source.name]
    require(len(writes) == 2 and writes[0] is definition)
    call = writes[1]
    require(isinstance(call, ir.IRCallStmt) and call.target == source.name)
    require(call.pos_args == ((source.name, False),) and not call.kw_args)
    make = ctx.single(module, call.func_var, definition.stmt_id)
    span = _span(source.decorator_list[0])
    require(isinstance(make, ir.IRCallStmt) and _span(make) == span == _span(call))


def bound(ctx, module, label, name):
    if name == module.qualname + "." + label:
        unit = ctx.signed(name)
        require(unit and unit.scope_id in ctx.class_nodes)
        source = ctx.lens.classes.get(name)
        mod, definition = ctx.class_nodes[unit.scope_id]
        require(module is mod and source is not None)
        _class_binding(ctx, mod, source, definition)
        return
    require(isinstance(ctx.single(module, label), ir.IRImportStmt))


def _unmodified(ctx, name):
    unit = ctx.signed(name)
    require(unit and unit.scope_id in ctx.class_nodes)
    source = ctx.lens.classes.get(name)
    mod, definition = ctx.class_nodes[unit.scope_id]
    require(mod.kind is ir.ScopeKind.MODULE and ctx.signed(mod.qualname) is mod)
    require(source and source in ctx.lens.modules[mod.qualname].body)
    _class_binding(ctx, mod, source, definition)
    require(not source.keywords and not unit.free_vars)
    require(not ({"__getattribute__", "__getattr__", "__new__", "__delattr__", "__slots__",
                  "__init_subclass__"} & unit.local_vars))
    require(not any(isinstance(x, ir.IRImportStmt) and x.imported_symbol == "*" for x in mod.stmts))
    return mod, source


def _parents(ctx, name, bases, root):
    module, node = _unmodified(ctx, name)
    if not node.bases:
        require(bases == (root,))
        return bases
    require(len(node.bases) == len(bases))
    result = []
    for parent, atom in zip(node.bases, bases, strict=True):
        require(isinstance(parent, ast.Name))
        observed = ctx.slots.get_atom(atom)
        if parent.id == "object":
            require(not ctx.writers[module.scope_id, "object"] and "object" not in module.local_vars)
            require(atom == root or observed.qualname.startswith("$ext_base:" + name + ":"))
            result.append(root)
        else:
            target = ctx.lens.resolve(module.qualname, parent.id, ctx.lens.classes)
            require(target)
            bound(ctx, module, parent.id, target)
            require(observed == ids.AtomDescriptor(ids.AtomKind.CLASS, target))
            result.append(atom)
    return tuple(result)


def order(ctx, name, watch):
    require("builtins" not in ctx.module)
    hooks = {"__bases__", "__code__", "__class__", "__mro__", "__getattribute__", "__getattr__",
             "__new__", "__setattr__", "__delattr__", "__dict__", "object", "ABCMeta", "add_metaclass"}
    require(not hooks.intersection(ctx.s._attribute_writes))
    origin = ctx.slots.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, name))
    root = ctx.slots.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, "builtins.object"))
    bases, inputs = ctx.s._class_graph(origin)
    require(bases and len(bases) <= 64)
    for slot in inputs:
        row = ctx.read(slot, watch)
        require(not row.v_heur and len(row.v_exact) <= 1)
    graph = {root: ()}
    for cls, parents in bases.items():
        q = ctx.slots.get_atom(cls).qualname
        if cls != root and not q.startswith("$ext_base:"):
            graph[cls] = _parents(ctx, q, parents, root)
    stable, opened = compute_c3_mro(origin, graph)
    require(not opened and stable and stable[-1] == root)
    return tuple(ctx.slots.get_atom(i).qualname for i in stable[:-1])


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
