"""Authenticate the first, immediate application of a fresh decorator class.

Only a module-local, inert prefix and a plain class body qualify. The factory
returns the unaliased result of type(name, (base,), namespace). Its namespace
contains direct function definitions. No class object or mutable namespace is
published before the application. Native values are checked separately.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from sys import stdlib_module_names

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import demand_sites_v31 as sites
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import require


@dataclass(frozen=True, slots=True)
class Recipe:
    module: ir.IRScopeUnit
    host: ir.IRScopeUnit
    creation: ir.IRClassDef
    invoke: ir.IRCallStmt
    getter: ir.IRScopeUnit
    definition: ir.IRFuncDef
    apply: ir.IRCallStmt
    factory: ir.IRScopeUnit
    methods: tuple
    build: ir.IRCallStmt
    bases: ir.IRAllocObj
    namespace: ir.IRAllocObj
    name: str


def _function(node, decorated=False):
    require(isinstance(node, ast.FunctionDef))
    require(len(node.decorator_list) == int(decorated))
    require(node.returns is None and not getattr(node, "type_params", ()))
    a = node.args
    require(not any(isinstance(v, ast.arg) and v.annotation for v in ast.walk(a)))
    require(all(isinstance(x, ast.Constant) for x in (*a.defaults, *filter(None, a.kw_defaults))))


def _plain(node, n):
    _function(node)
    a = node.args
    require(not a.defaults and not a.kwonlyargs and not a.kwarg and not a.vararg)
    keys = tuple(arg.arg for arg in (*a.posonlyargs, *a.args))
    require(len(set(keys)) == len(keys) == n)
    return keys


def _prefix(ctx, node, module):
    if isinstance(node, ast.Pass) or (
        isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    ):
        return
    if isinstance(node, ast.FunctionDef):
        _function(node)
        return
    if module and isinstance(node, (ast.Import, ast.ImportFrom)):
        for alias in node.names:
            require(alias.name != "*")
            if isinstance(node, ast.ImportFrom):
                require(not node.level)
                root = node.module
            else:
                root = alias.name
            require(root in stdlib_module_names and root not in ctx.module)
            require(
                root not in {"builtins", "site", "__main__", "__future__"}
                and not root.startswith("_")
            )
        return
    require(
        isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
    )
    value = node.value
    if module and isinstance(value, ast.Name) and value.id == "__name__":
        return
    require(
        isinstance(value, ast.Constant)
        or (isinstance(value, ast.Tuple) and all(isinstance(t, ast.Constant) for t in value.elts))
    )


def _child(ctx, unit, node, nested=False):
    stmt = ctx.statement(unit, _span(node), ir.IRFuncDef)
    require(stmt and stmt.target_var == node.name and not stmt.is_async and not stmt.is_generator)
    require(stmt.span.file_path == unit.file_path)
    sites.position(ctx, unit, stmt)
    owner = unit.qualname + (".<locals>." if nested else ".")
    child = ctx.signed(owner + node.name)
    sites.signed(ctx, child)
    require(child.kind is ir.ScopeKind.FUNCTION and child.scope_id == stmt.child_scope_id)
    require(child.parent_scope_id == unit.scope_id and child.file_path == unit.file_path)
    require(child.module_qualname == unit.module_qualname and child.param_sig)
    sites._signature(child.param_sig, node.args)
    return child, stmt


def _ordering(ctx, host, call):
    require(host.kind is ir.ScopeKind.CLASS and host.scope_id in ctx.class_nodes)
    module, decl = ctx.class_nodes[host.scope_id]
    sites.clean(ctx, module)
    sites.clean(ctx, host)
    require(module.kind is ir.ScopeKind.MODULE and host.parent_scope_id == module.scope_id)
    require(host.file_path == module.file_path == call.span.file_path == decl.span.file_path)
    require(not host.free_vars and not host.cell_vars and not decl.keyword_vars)
    require(not decl.base_vars and not decl.metaclass_var and not decl.decorator_vars)
    require(not decl.is_dataclass and not decl.is_enum)
    tree = ctx.lens.modules.get(module.qualname)
    cls = ctx.lens.classes.get(host.qualname)
    require(tree and cls in tree.body and host.qualname == module.qualname + "." + cls.name)
    require(
        not cls.bases
        and not cls.keywords
        and not cls.decorator_list
        and not getattr(cls, "type_params", ())
    )
    require(
        ctx.single(module, cls.name) is decl
        and ctx.statement(module, _span(cls), ir.IRClassDef) is decl
    )
    sites.position(ctx, module, decl)
    pos = sites.position(ctx, host, call)
    require(pos >= 2)
    invoke, definition = host.stmts[pos - 2 : pos]
    require(isinstance(invoke, ir.IRCallStmt) and isinstance(definition, ir.IRFuncDef))
    require(call.func_var == invoke.target and definition.decorator_vars == (invoke.target,))
    require(call.target == definition.target_var and call.pos_args == ((call.target, False),))
    require(not call.kw_args and not invoke.kw_args and invoke.target)
    require(ctx.single(host, invoke.target) is invoke and _span(invoke) == _span(call))
    require(invoke.span.file_path == host.file_path)
    require(tuple(ctx.writers.get((host.scope_id, call.target), ())) == (definition, call))
    return module, decl, tree, cls, invoke, definition


def _decorator(ctx, host, cls, invoke, definition):
    getter = next(
        (x for x in cls.body if isinstance(x, ast.FunctionDef) and _span(x) == _span(definition)),
        None,
    )
    _function(getter, True)
    child, issue = _child(ctx, host, getter)
    require(issue is definition)
    expr = getter.decorator_list[0]
    require(isinstance(expr, ast.Call) and _span(expr) == _span(invoke))
    require(isinstance(expr.func, ast.Name) and expr.func.id == invoke.func_var)
    require(len(expr.args) == len(invoke.pos_args) == 3 and not expr.keywords)
    name, base, other = expr.args
    require(
        isinstance(name, ast.Constant) and type(name.value) is str and name.value.isidentifier()
    )
    require(isinstance(base, ast.Name) and base.id == "str")
    require(isinstance(other, ast.Name) and other.id == "__name__")
    require(
        invoke.pos_args[1:] == (("str", False), ("__name__", False)) and not invoke.pos_args[0][1]
    )
    require(not ctx.writers.get((host.scope_id, invoke.func_var)))
    require(invoke.func_var in host.global_vars and "str" in host.global_vars)
    _literal(ctx, host, invoke.pos_args[0][0], name, invoke)
    for node in cls.body[: cls.body.index(getter)]:
        _prefix(ctx, node, False)
        require(
            not any(
                isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id == "__name__"
                for n in ast.walk(node)
            )
        )
        require(getattr(node, "name", None) != "__name__")
    return child, name.value


def _literal(ctx, unit, key, node, consumer):
    op = ctx.single(unit, key)
    require(isinstance(op, ir.IRAssignConst) and _span(op) == _span(node))
    require(op.span.file_path == unit.file_path)
    require(type(op.lit_val) is str and op.lit_val == node.value)
    sites.before(ctx, unit, op, consumer)


def _factory(ctx, module, tree, cls, invoke):
    for node in tree.body[: tree.body.index(cls)]:
        _prefix(ctx, node, True)
    for label in ("str", "type", "__builtins__", "__name__"):
        require(not ctx.writers.get((module.scope_id, label)))
    ref = ctx.lens.defs.get(module.qualname + "." + invoke.func_var)
    require(ref)
    fn = ref.node
    require(fn in tree.body[: tree.body.index(cls)])
    keys = _plain(fn, 3)
    require(not {"type", "__new__", "__get__"}.intersection(keys))
    require(invoke.func_var not in ("str", "type", "__name__"))
    factory, issued = _child(ctx, module, fn)
    require(ctx.single(module, fn.name) is issued and not issued.decorator_vars)
    require(not factory.free_vars and "type" in factory.global_vars)
    require(not any(isinstance(n, ast.Nonlocal) for n in ast.walk(fn)))
    sites.clean(ctx, factory, invoke.stmt_id)
    require(len(fn.body) in (2, 3))
    result = fn.body[-1]
    require(isinstance(result, ast.Return) and isinstance(result.value, ast.Call))
    expr = result.value
    require(
        isinstance(expr.func, ast.Name)
        and expr.func.id == "type"
        and len(expr.args) == 3
        and not expr.keywords
    )
    name, base, ns = expr.args
    require(isinstance(name, ast.Name) and name.id == keys[0])
    require(
        isinstance(base, ast.Tuple)
        and len(base.elts) == 1
        and isinstance(base.elts[0], ast.Name)
        and base.elts[0].id == keys[1]
    )
    require(isinstance(ns, ast.Dict) and len(ns.values) == len(fn.body) - 1)
    return factory, fn, keys, expr


def _methods(ctx, factory, fn, ns, namespace, base):
    methods = []
    require(len(namespace.elem_vars) == len(namespace.key_vars) == len(ns.values) == len(ns.keys))
    for i, node in enumerate(fn.body[:-1]):
        _function(node)
        label = node.name
        require(label == ("__new__", "__get__")[i])
        require(isinstance(ns.keys[i], ast.Constant) and ns.keys[i].value == label)
        require(isinstance(ns.values[i], ast.Name) and ns.values[i].id == label)
        child, stmt = _child(ctx, factory, node, True)
        require(ctx.single(factory, label) is stmt and not stmt.decorator_vars)
        require(namespace.elem_vars[i] == label)
        _literal(ctx, factory, namespace.key_vars[i], ns.keys[i], namespace)
        sites.before(ctx, factory, stmt, namespace)
        if not i:
            _plain(node, 2)
            cell = dict(factory.cell_bindings).get(base)
            require(cell is not None and dict(child.free_bindings).get(base) == cell)
        methods.append((child, stmt))
    require(methods)
    return tuple(methods)


def authenticate(ctx, host, call):
    module, decl, tree, cls, invoke, definition = _ordering(ctx, host, call)
    getter, label = _decorator(ctx, host, cls, invoke, definition)
    factory, fn, keys, expr = _factory(ctx, module, tree, cls, invoke)
    build = ctx.statement(factory, _span(expr), ir.IRCallStmt)
    require(build and build.func_var == "type" and not build.kw_args and build.target)
    require(len(build.pos_args) == 3 and not any(star for _, star in build.pos_args))
    require(build.pos_args[0][0] == keys[0])
    bases = ctx.single(factory, build.pos_args[1][0])
    namespace = ctx.single(factory, build.pos_args[2][0])
    require(isinstance(bases, ir.IRAllocObj) and _span(bases) == _span(expr.args[1]))
    require(bases.alloc_kind == "tuple" and bases.elem_vars == (keys[1],))
    require(isinstance(namespace, ir.IRAllocObj) and _span(namespace) == _span(expr.args[2]))
    require(namespace.alloc_kind == "dict")
    methods = _methods(ctx, factory, fn, expr.args[2], namespace, keys[1])
    ret = factory.stmts[-1]
    require(
        isinstance(ret, ir.IRReturnStmt)
        and ret.value_var == build.target
        and _span(ret) == _span(fn.body[-1])
    )
    require(factory.stmts[-2] is build and ctx.single(factory, build.target) is build)
    require(all(st.span.file_path == factory.file_path for st in factory.stmts))
    sites.before(ctx, factory, bases, namespace)
    sites.before(ctx, factory, namespace, build)
    sites.before(ctx, factory, build, ret)
    require(
        all(
            isinstance(st, (ir.IRFuncDef, ir.IRAssignConst)) or st in (bases, namespace, build, ret)
            for st in factory.stmts
        )
    )
    return Recipe(
        module,
        host,
        decl,
        invoke,
        getter,
        definition,
        call,
        factory,
        methods,
        build,
        bases,
        namespace,
        label,
    )
