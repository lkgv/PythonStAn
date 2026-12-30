"""Pure AST validation helpers for plain classes, __init__ methods, and module declarations."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice import intern_table as ids

_FORBIDDEN_CLASS_HOOKS = frozenset(
    {
        "__new__",
        "__call__",
        "__getattr__",
        "__getattribute__",
        "__setattr__",
        "__delattr__",
        "__init_subclass__",
        "__class_getitem__",
    }
)
_REFLECTION_CALLS = frozenset(
    {"setattr", "delattr", "globals", "locals", "vars", "eval", "exec", "compile", "__import__"}
)


@dataclass(slots=True)
class ModuleScan:
    """Validated lexical bindings and metadata for one untampered module."""

    module: ir.IRScopeUnit
    bound: set[str] = field(default_factory=set)
    consts: set[str] = field(default_factory=set)
    funcs: set[str] = field(default_factory=set)
    classes: set[str] = field(default_factory=set)
    ro_dicts: set[str] = field(default_factory=set)
    class_methods: dict[str, set[str]] = field(default_factory=dict)
    class_attrs: dict[str, set[str]] = field(default_factory=dict)
    resolved: dict[tuple[str, str], ids.AtomId] = field(default_factory=dict)
    has_explicit_all: bool = False
    exported_all: set[str] = field(default_factory=set)


def is_pure_type_expr(node: ast.AST | None) -> bool:
    """Return True if an annotation expression has no runtime evaluation effects."""
    if node is None or isinstance(node, (ast.Name, ast.Constant)):
        return True
    if isinstance(node, ast.Attribute):
        return is_pure_type_expr(node.value)
    if isinstance(node, ast.Subscript):
        return is_pure_type_expr(node.value) and is_pure_type_expr(node.slice)
    if isinstance(node, (ast.Tuple, ast.List)):
        return all(is_pure_type_expr(elt) for elt in node.elts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return is_pure_type_expr(node.left) and is_pure_type_expr(node.right)
    return False


def plain_fn_ast(node: ast.FunctionDef) -> bool:
    """Verify an undecorated function without defaults or side-effecting annotations."""
    if node.decorator_list or getattr(node, "type_params", ()):
        return False
    if node.args.defaults or any(node.args.kw_defaults):
        return False
    args = (
        *node.args.posonlyargs,
        *node.args.args,
        *node.args.kwonlyargs,
        *(a for a in (node.args.vararg, node.args.kwarg) if a is not None),
    )
    return is_pure_type_expr(node.returns) and all(is_pure_type_expr(a.annotation) for a in args)


def has_extended_syntax(tree: ast.Module) -> bool:
    """Check whether module AST uses classes, imports, or PEP-484 annotations."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.AnnAssign, ast.Import, ast.ImportFrom)):
            return True
        if isinstance(node, ast.arg) and node.annotation is not None:
            return True
        if isinstance(node, ast.FunctionDef) and node.returns is not None:
            return True
    return False


def _is_tamper_call_or_attr(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id in _REFLECTION_CALLS:
            return True
        if isinstance(node.func, ast.Attribute):
            return node.func.attr in {"__setattr__", "__delattr__"}
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
        return node.attr.startswith("__")
    return False


def node_is_unsafe(node: ast.AST) -> bool:
    """Reject async functions, global/nonlocal mutation, reflection calls, and dunder stores."""
    if isinstance(node, (ast.AsyncFunctionDef, ast.Global, ast.Nonlocal)):
        return True
    if _is_tamper_call_or_attr(node):
        return True
    if isinstance(node, ast.AnnAssign):
        if not isinstance(node.target, (ast.Name, ast.Attribute)):
            return True
        return not is_pure_type_expr(node.annotation)
    type_alias = getattr(ast, "TypeAlias", None)
    if type_alias is not None and isinstance(node, type_alias):
        return True
    return isinstance(node, ast.FunctionDef) and not plain_fn_ast(node)


def _pure_dict_expr(
    expr: ast.Dict, params: set[str], consts: set[str], classes: set[str]
) -> bool:
    for k in expr.keys:
        if k is None or not isinstance(k, ast.Constant):
            return False
    return all(pure_init_expr(v, params, consts, classes) for v in expr.values)


def _pure_ctor_call(
    expr: ast.Call, params: set[str], consts: set[str], classes: set[str]
) -> bool:
    if not isinstance(expr.func, ast.Name) or expr.func.id not in classes or expr.keywords:
        return False
    return all(pure_init_expr(a, params, consts, classes) for a in expr.args)


def pure_init_expr(
    expr: ast.expr, params: set[str], consts: set[str], classes: set[str]
) -> bool:
    """Check whether an expression in __init__ or static literals is side-effect-free."""
    if isinstance(expr, ast.Constant):
        return True
    if isinstance(expr, ast.Name):
        return expr.id in params or expr.id in consts
    if isinstance(expr, (ast.Tuple, ast.List)):
        return all(pure_init_expr(e, params, consts, classes) for e in expr.elts)
    if isinstance(expr, ast.Dict):
        return _pure_dict_expr(expr, params, consts, classes)
    if isinstance(expr, ast.Call):
        return _pure_ctor_call(expr, params, consts, classes)
    return False


def _is_noop_stmt(stmt: ast.stmt) -> bool:
    if isinstance(stmt, ast.Pass):
        return True
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)


def _init_attr_assignment(stmt: ast.stmt, self_name: str) -> tuple[str, ast.expr] | None:
    tgt: ast.expr | None = None
    val: ast.expr | None = None
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
        tgt, val = stmt.targets[0], stmt.value
    elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
        tgt, val = stmt.target, stmt.value
    if not isinstance(tgt, ast.Attribute) or val is None:
        return None
    if not isinstance(tgt.value, ast.Name) or tgt.value.id != self_name:
        return None
    return tgt.attr, val


def _init_self_and_params(fn: ast.FunctionDef) -> tuple[str, set[str]] | None:
    if fn.args.kwonlyargs or fn.args.vararg is not None or fn.args.kwarg is not None:
        return None
    pos = (*fn.args.posonlyargs, *fn.args.args)
    if not pos:
        return None
    self_name = pos[0].arg
    return self_name, ({a.arg for a in pos[1:]} - {self_name})


def _validate_plain_init(
    fn: ast.FunctionDef, blocked_methods: set[str], consts: set[str], classes: set[str]
) -> set[str] | None:
    sig = _init_self_and_params(fn)
    if sig is None:
        return None
    self_name, params = sig
    attrs: set[str] = set()
    for stmt in fn.body:
        if _is_noop_stmt(stmt):
            continue
        parsed = _init_attr_assignment(stmt, self_name)
        if parsed is None:
            return None
        attr, expr = parsed
        if attr.startswith("__") or attr in blocked_methods:
            return None
        if not pure_init_expr(expr, params, consts, classes):
            return None
        attrs.add(attr)
    return attrs


def _collect_inherited_members(
    bases: list[ast.expr], scan: ModuleScan
) -> tuple[set[str], set[str]] | None:
    methods: set[str] = set()
    attrs: set[str] = set()
    for base in bases:
        if not isinstance(base, ast.Name):
            return None
        if base.id == "object" and "object" not in scan.bound:
            continue
        if base.id not in scan.classes:
            return None
        methods.update(scan.class_methods.get(base.id, ()))
        attrs.update(scan.class_attrs.get(base.id, ()))
    return methods, attrs


def _scan_class_body(
    body: list[ast.stmt],
) -> tuple[set[str], ast.FunctionDef | None] | None:
    own_methods: set[str] = set()
    init_fn: ast.FunctionDef | None = None
    seen: set[str] = set()
    for item in body:
        if _is_noop_stmt(item):
            continue
        if not isinstance(item, ast.FunctionDef) or item.name in seen:
            return None
        seen.add(item.name)
        if item.name == "__init__":
            init_fn = item
        elif item.name in _FORBIDDEN_CLASS_HOOKS or item.name.startswith("__"):
            return None
        else:
            own_methods.add(item.name)
    return own_methods, init_fn


def plain_class_ast(node: ast.ClassDef, scan: ModuleScan) -> bool:
    """Validate a plain class definition and record its method and __init__ attribute sets."""
    if node.decorator_list or node.keywords or getattr(node, "type_params", ()):
        return False
    inherited = _collect_inherited_members(node.bases, scan)
    scanned = _scan_class_body(node.body) if inherited is not None else None
    if inherited is None or scanned is None:
        return False
    inh_methods, inh_attrs = inherited
    own_methods, init_fn = scanned
    all_methods = inh_methods | own_methods
    init_attrs = set(inh_attrs)
    if init_fn is not None:
        checked = _validate_plain_init(init_fn, all_methods, scan.consts, scan.classes)
        if checked is None:
            return False
        init_attrs.update(checked)
    if not all_methods.isdisjoint(init_attrs):
        return False
    scan.class_methods[node.name] = all_methods
    scan.class_attrs[node.name] = init_attrs
    return True


def assign_pair(node: ast.stmt) -> tuple[str, ast.expr] | None:
    """Extract (target_name, value_expr) from simple single-target assignments."""
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        tgt = node.targets[0]
        return (tgt.id, node.value) if isinstance(tgt, ast.Name) else None
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
        return node.target.id, node.value
    return None


def parse_explicit_all(node: ast.stmt) -> set[str] | None:
    """Parse __all__ = [...] or __all__ = (...) of string literals."""
    pair = assign_pair(node)
    if pair is None or pair[0] != "__all__":
        return None
    val = pair[1]
    if not isinstance(val, (ast.List, ast.Tuple)):
        return None
    out: set[str] = set()
    for elt in val.elts:
        if not isinstance(elt, ast.Constant) or not isinstance(elt.value, str):
            return None
        out.add(elt.value)
    return out
