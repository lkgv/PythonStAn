"""Check source order for an immediately used module-local type declaration."""

from __future__ import annotations

import ast
from sys import stdlib_module_names

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_names_v31 as names,
    demand_sites_v31 as sites,
    package_class_v31 as packages,
    property_integrity_v31 as integrity,
    verified_callable_v31 as verify,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import require
from pythonstan.tcb_core.lattice import intern_table as ids


def _function(node):
    require(isinstance(node, ast.FunctionDef) and not node.decorator_list)
    require(node.returns is None and not getattr(node, "type_params", ()))
    args = node.args
    require(not args.defaults and not any(args.kw_defaults))
    require(not any(isinstance(n, ast.arg) and n.annotation for n in ast.walk(args)))


def _imports(ctx, node):
    require(isinstance(node, ast.Import))
    for item in node.names:
        root = item.name.partition(".")[0]
        require(root in stdlib_module_names and root not in ctx.module)
        require(item.name == root or item.name == "os.path")
        require(not root.startswith("_") and not (item.asname or root).startswith("__"))
        require(root not in {"builtins", "importlib"})


def _inert(node):
    return (
        packages._doc(node)
        or isinstance(node, ast.Pass)
        or (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and not node.targets[0].id.startswith("__")
            and isinstance(node.value, ast.Constant)
        )
    )


def prefix(ctx, host, node, call):
    """Only passive code from class creation up to this first literal application."""
    require(not node.decorator_list and not node.keywords and not getattr(node, "type_params", ()))
    require(
        len(node.bases) == 1 and isinstance(node.bases[0], ast.Name) and node.bases[0].id == "tuple"
    )
    for stmt in node.body:
        if packages._doc(stmt) or isinstance(stmt, ast.Pass):
            continue
        _function(stmt)
        require(
            stmt.name
            not in {
                "__classcell__",
                "__slots__",
                "__dict__",
                "__init_subclass__",
                "__qualname__",
                "__module__",
                "__doc__",
                "__weakref__",
                "__class__",
                "__abstractmethods__",
            }
        )
    declared = False
    for stmt in ctx.lens.modules[host.qualname].body:
        if stmt is node:
            declared = True
        elif isinstance(stmt, ast.Assign) and _span(stmt.value) == _span(call):
            require(declared and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name))
            require(stmt.targets[0].id == call.target and ctx.single(host, call.target) is call)
            return True
        elif not _inert(stmt):
            require(not declared)
            if isinstance(stmt, ast.FunctionDef):
                _function(stmt)
            else:
                _imports(ctx, stmt)
    return False


def _parent(ctx, host, call):
    home, _, leaf = host.qualname.rpartition(".")
    if not home:
        return None
    require("." not in home and home in ctx.lens.packages)
    pkg = ctx.module[home]
    require(ctx.signed(home) is pkg and leaf not in pkg.local_vars)
    first = next((n for n in ctx.lens.modules[home].body if not packages._doc(n)), None)
    require(isinstance(first, ast.ImportFrom) and first.level == 1 and first.module == leaf)
    # The result itself is an explicit prerequisite of completing this import.
    op = ctx.single(pkg, call.target)
    require(isinstance(op, ir.IRImportStmt) and _span(op) == _span(first))
    require(names._import(ctx, pkg, op) == (host.qualname, call.target))
    return pkg, op


def _after(ctx, unit, root, site):
    """The enclosing declaration must come after a direct, unguarded import."""
    top = next(
        (
            n
            for n in ctx.lens.modules[unit.qualname].body
            if n.lineno <= site.lineno <= n.end_lineno
        ),
        None,
    )
    require(isinstance(top, (ast.FunctionDef, ast.ClassDef)))
    for stmt in ctx.lens.modules[unit.qualname].body:
        if stmt is top:
            break
        if not isinstance(stmt, ast.Import):
            continue
        for alias in stmt.names:
            if alias.name != root:
                continue
            key = alias.asname or root
            op = ctx.single(unit, key)
            require(isinstance(op, ir.IRImportStmt) and _span(op) == _span(stmt))
            require(names._import(ctx, unit, op) == (root, None))
            return op
    return None


def mutation_order(ctx, host, call):
    """Refuse dynamic code. Account for every remaining mutation site by phase."""
    exports = _parent(ctx, host, call)
    root = host.qualname.partition(".")[0]
    links = {}
    if not hasattr(ctx, "fresh_no_hooks"):
        bad = {
            "__import__",
            "__builtins__",
            "__globals__",
            "__code__",
            "__dict__",
            "__build_class__",
            "modules",
            "path_hooks",
            "meta_path",
            "reload",
            "__bases__",
            "exec",
            "eval",
            "globals",
            "locals",
            "vars",
            "path_importer_cache",
            "__loader__",
            "__spec__",
            "__path__",
            "import_module",
            "run_module",
            "run_path",
            "settrace",
            "setprofile",
        }
        for tree in ctx.lens.modules.values():
            for item in ast.walk(tree):
                if isinstance(item, ast.Name):
                    require(item.id not in bad)
                if isinstance(item, ast.Attribute):
                    require(item.attr not in bad)
                if isinstance(item, ast.alias):
                    require(item.name not in bad and item.name != "builtins")
                if isinstance(item, ast.ImportFrom):
                    require(item.module != "builtins")
        ctx.fresh_no_hooks = True
    for mod, items in integrity._mutation_sites(ctx).items():
        for item, parent, _ in items:
            if isinstance(item, ast.Global) and mod != host.qualname:
                continue
            require(isinstance(item, ast.Name) and item.id in {"setattr", "delattr"})
            require(isinstance(parent, ast.Call) and parent.func is item)
            if mod == host.qualname:
                require(_span(item)[:2] > _span(call)[2:])
                continue
            unit = ctx.signed(mod)
            require(unit and unit.kind is ir.ScopeKind.MODULE)
            op = _after(ctx, unit, root, item)
            require(op is not None)
            links[op.stmt_id] = (unit, op)
    return exports, tuple(links.values())


def current(ctx, host, call, watch):
    """Check live import identities and the exact native copy of the unresolved value."""
    s = ctx.s
    key = call.func_var
    require(host.qualname not in ctx.lens.packages and "builtins" not in ctx.module)
    require(not {"__getattr__", "__builtins__", "__class__", "tuple"}.intersection(host.local_vars))
    require(not ctx.writers.get((host.scope_id, "tuple")))
    require(
        s._builtin_blocks.isdisjoint(
            {(host.qualname, "*"), (host.qualname, "tuple"), ("*", "tuple")}
        )
    )
    require(
        s._attribute_writes.isdisjoint(
            {
                None,
                "*",
                key,
                call.target,
                "tuple",
                "__class__",
                "__new__",
                "__builtins__",
                "__bases__",
                "__mro__",
                "__call__",
                "__code__",
                "__build_class__",
            }
        )
    )
    require(packages._namespace(ctx, host.qualname) is host)
    _, replaced = verify._imports(ctx)
    require(not replaced)
    exports, links = mutation_order(ctx, host, call)
    owners = []
    if exports is not None:
        package, op = exports
        sites.clean(ctx, package)
        sites.position(ctx, package, op)
        require(packages._namespace(ctx, package.qualname) is package)
        require(host.qualname.rpartition(".")[2] not in s._attribute_writes)
        owners.append(package)
        source = sites.variable(ctx, host, call.target)
        result = sites.variable(ctx, package, op.target_var)
        require(s._native_method_copy_source(result) == source)
        value = sites.read(ctx, result, watch)
        require(not value.v_exact and watch[source].omega_open.issubset(value.omega_open))
        for port in value.omega_open:
            if port not in watch[source].omega_open:
                desc = ctx.slots.get_port(port)
                require(
                    desc.site_stmt_id == op.stmt_id
                    and desc.kind
                    in {ids.OpenPortKind.UNRESOLVED_CONFIG, ids.OpenPortKind.EXT_OPEN_TOP}
                )
    root = host.qualname.partition(".")[0]
    for unit, decl in links:
        sites.clean(ctx, unit)
        sites.position(ctx, unit, decl)
        owners.append(unit)
        slot = sites.variable(ctx, unit, decl.target_var)
        token = sites.atom(ctx, slot, watch)
        require(ctx.slots.get_atom(token) == ids.AtomDescriptor(ids.AtomKind.MODULE, root))
    return tuple(owners)
