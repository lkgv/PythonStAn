"""Check a local, single-base descendant in a shallow-copy interference audit.

The possible-child graph also includes lexical and dynamic classes. Only a
class with a unique signed Python declaration and matching IR can clear the
shallow-copy audit. It never serves as a dispatch or an allocation witness.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import property_families_v31 as families
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import require

_HOOKS = frozenset(
    {
        "__getattribute__",
        "__getattr__",
        "__dict__",
        "__class__",
        "__setattr__",
        "__delattr__",
        "__new__",
        "__init_subclass__",
        "__slots__",
        "__classcell__",
    }
)


def _plain(node):
    if isinstance(node, ast.Pass):
        return True
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
        return True
    if not isinstance(node, ast.FunctionDef) or node.decorator_list:
        return False
    return not (
        node.name in _HOOKS
        or node.args.defaults
        or any(node.args.kw_defaults)
        or node.returns
        or any(p.annotation for p in ast.walk(node.args) if isinstance(p, ast.arg))
    )


def _position(ctx, module, location):
    if not hasattr(ctx, "copy_descendant_locations"):
        ctx.copy_descendant_locations = {}
    if module not in ctx.copy_descendant_locations:
        rows = {}
        for fn in ctx.lens.modules[module].body:
            if not isinstance(fn, ast.FunctionDef):
                continue
            for cls in fn.body:
                if isinstance(cls, ast.ClassDef):
                    rows.setdefault(_span(cls), []).append((fn, cls))
        ctx.copy_descendant_locations[module] = rows
    rows = ctx.copy_descendant_locations[module].get(location, ())
    require(len(rows) == 1)
    return rows[0]


def _isolated(fn, cls):
    """Reject aliases, further subclassing and escape through a variable."""
    for node in ast.walk(fn):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            return False
        if isinstance(node, ast.Name) and node.id in {"exec", "eval", "vars", "locals", "globals"}:
            return False
        for ref in ast.iter_child_nodes(node):
            if not isinstance(ref, ast.Name) or ref.id != cls.name:
                continue
            if not isinstance(node, ast.Call) or node.func is not ref:
                return False
    return True


def local(ctx, child, root, watch):
    require(isinstance(child, tuple) and len(child) == 2)
    module, location = child
    require(module in ctx.lens.modules and module not in ctx.residuals)
    owner = ctx.module.get(module)
    require(owner and ctx.signed(module) is owner)
    fn, node = _position(ctx, module, location)
    require(not node.decorator_list and not node.keywords and len(node.bases) == 1)
    require(all(_plain(st) for st in node.body) and _isolated(fn, node))
    (base,) = node.bases
    require(isinstance(base, ast.Name) and base.id != node.name)
    host = ctx.signed(module + "." + fn.name)
    require(host and host.parent_scope_id == owner.scope_id and host.kind is ir.ScopeKind.FUNCTION)
    decl = ctx.single(owner, fn.name)
    require(isinstance(decl, ir.IRFuncDef) and decl.child_scope_id == host.scope_id)
    require(_span(decl) == _span(fn))
    require(base.id in host.global_vars and base.id not in host.local_vars | host.free_vars)
    require(
        not any(isinstance(st, ir.IRImportStmt) and st.imported_symbol == "*" for st in owner.stmts)
    )
    require(families.resolve(ctx, module, base, watch) == root)
    definition = ctx.single(host, node.name)
    require(isinstance(definition, ir.IRClassDef) and _span(definition) == location)
    require(
        len(definition.base_vars) == 1
        and not definition.decorator_vars
        and not definition.keyword_vars
        and not definition.metaclass_var
    )
    # Lowering may capture the base before evaluating the class body.
    (key,) = definition.base_vars
    if key != base.id:
        captured = ctx.single(host, key, definition.stmt_id)
        require(isinstance(captured, ir.IRCopyVar) and captured.source == base.id)
        require(captured.target == key and _span(captured) == _span(base))
        require(not captured.may_read_unbound and not key.isidentifier())
    unit = ctx.s._scopes.get(definition.child_scope_id)
    require(unit and unit.kind is ir.ScopeKind.CLASS and unit.parent_scope_id == host.scope_id)
    require(unit.module_qualname == module and ctx.signed(unit.qualname) is unit)
    require(unit.qualname == host.qualname + ".<locals>." + node.name)
    require(not _HOOKS.intersection(unit.local_vars))
    ctx.count("direct_audited_local_class")
    return unit
