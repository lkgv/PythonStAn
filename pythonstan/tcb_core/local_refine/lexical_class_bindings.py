"""Pure lexical AST/IR validation for untampered single- and multi-module class and function bindings."""

from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from pathlib import Path

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.local_refine.plain_class_ast_rules import (
    ModuleScan,
    assign_pair,
    has_extended_syntax,
    is_pure_type_expr,
    node_is_unsafe,
    parse_explicit_all,
    plain_class_ast,
    pure_init_expr,
)
from pythonstan.tcb_core.protocols import SymbolIndexView

_FORBIDDEN_MODULE_FUNCS = frozenset({"__getattr__", "__dir__"})
_TYPING_MODULES = frozenset({"__future__", "typing", "typing_extensions", "collections.abc"})
_FUNCTOOLS_HELPERS = frozenset({"wraps", "partial"})
_SAFE_BUILTIN_FUNCS = frozenset({"isinstance", "issubclass", "range", "len"})
_SAFE_BUILTIN_CLASSES = frozenset(
    {"int", "str", "bool", "float", "bytes", "list", "tuple", "dict", "set", "object"}
)


def _bind_once(name: str, bound: set[str], group: set[str] | None = None) -> bool:
    if name in bound:
        return False
    bound.add(name)
    if group is not None:
        group.add(name)
    return True


def _scope_mutates_global(unit: ir.IRScopeUnit, name: str, is_owner_mod: bool) -> tuple[int, bool]:
    writes = 0
    for st in unit.stmts:
        if name in ir.stmt_write_vars(st):
            if not is_owner_mod:
                return 0, True
            writes += 1
        if isinstance(st, ir.IRStoreSubscr) and st.base_var == name:
            return 0, True
    return writes, False


def _is_readonly_global(name: str, sym_index: SymbolIndexView, owner_mod: ir.IRScopeUnit) -> bool:
    mod_writes = 0
    for sid in sym_index.scope_ids_in_project():
        unit = sym_index.get_scope_unit(sid)
        is_owner = unit.scope_id == owner_mod.scope_id
        if not is_owner and (unit.module_qualname != owner_mod.qualname or name not in unit.global_vars):
            continue
        w, bad = _scope_mutates_global(unit, name, is_owner)
        if bad:
            return False
        mod_writes += w
    return mod_writes == 1


def _record_assign_decl(
    node: ast.stmt, scan: ModuleScan, local_dicts: set[str], sym_index: SymbolIndexView
) -> bool:
    exp = parse_explicit_all(node)
    if exp is not None:
        if not _bind_once("__all__", scan.bound):
            return False
        scan.has_explicit_all, scan.exported_all = True, exp
        return True
    if isinstance(node, ast.AnnAssign) and node.value is None and isinstance(node.target, ast.Name):
        return is_pure_type_expr(node.annotation)
    pair = assign_pair(node)
    if pair is None:
        return False
    name, val = pair
    if isinstance(val, ast.Constant):
        return _bind_once(name, scan.bound, scan.consts)
    if isinstance(val, ast.Dict) and pure_init_expr(val, set(), scan.consts, scan.classes):
        if _is_readonly_global(name, sym_index, scan.module) and _bind_once(name, scan.bound, scan.ro_dicts):
            local_dicts.add(name)
            return True
    return False


def _resolve_target_qualname(cur_mod: ir.IRScopeUnit, node: ast.ImportFrom) -> str | None:
    base = node.module or ""
    if node.level == 0:
        return base or None
    parts = cur_mod.qualname.split(".")
    drop = node.level - int(cur_mod.file_path.rsplit("/", 1)[-1] == "__init__.py")
    if drop > len(parts):
        return None
    prefix = ".".join(parts[: len(parts) - drop])
    return ".".join(p for p in (prefix, base) if p) or None


def _project_modules(sym_index: SymbolIndexView) -> dict[str, ir.IRScopeUnit]:
    return {
        u.qualname: u
        for sid in sym_index.scope_ids_in_project()
        if (u := sym_index.get_scope_unit(sid)).kind is ir.ScopeKind.MODULE
    }


def _load_sibling_tree(unit: ir.IRScopeUnit) -> ast.Module | None:
    path = Path(unit.file_path)
    if not path.is_file():
        return None
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=unit.file_path)
    except (OSError, SyntaxError):
        return None


def _bind_imported_symbol(scan: ModuleScan, sib: ModuleScan, src: str, local: str) -> bool:
    atom = sib.resolved.get((sib.module.qualname, src))
    if src in sib.consts:
        return _bind_once(local, scan.bound, scan.consts)
    if atom is None:
        return False
    if src in sib.funcs:
        group = scan.funcs
    elif src in sib.ro_dicts:
        group = scan.ro_dicts
    elif src in sib.classes:
        group = scan.classes
        scan.class_methods[local] = set(sib.class_methods.get(src, ()))
        scan.class_attrs[local] = set(sib.class_attrs.get(src, ()))
    else:
        return False
    if not _bind_once(local, scan.bound, group):
        return False
    scan.resolved[(scan.module.qualname, local)] = atom
    return True


def _import_from_project(
    node: ast.ImportFrom, scan: ModuleScan, target_qual: str,
    modules: Mapping[str, ir.IRScopeUnit], sym_index: SymbolIndexView,
    intern: ids.SessionInternTable, memo: dict[str, ModuleScan | None], visiting: frozenset[str],
) -> bool:
    sib = _scan_project_module(target_qual, modules, sym_index, intern, None, memo, visiting)
    if sib is None:
        return False
    scan.resolved.update(sib.resolved)
    for alias in node.names:
        if alias.name == "*" or not _bind_imported_symbol(scan, sib, alias.name, alias.asname or alias.name):
            return False
    return True


def _bind_top_imports(
    aliases: list[ast.alias], scan: ModuleScan, modules: Mapping[str, ir.IRScopeUnit], intern: ids.SessionInternTable,
) -> bool:
    for alias in aliases:
        local = (alias.asname or alias.name).split(".", 1)[0]
        if alias.name == "functools" and "functools" not in modules:
            if not _bind_once(local, scan.bound):
                return False
            scan.resolved[(scan.module.qualname, local)] = intern.intern_atom(
                ids.AtomDescriptor(ids.AtomKind.MODULE, "functools")
            )
            continue
        if alias.name not in _TYPING_MODULES or not _bind_once(local, scan.bound):
            return False
    return True


def _bind_functools_from(
    aliases: list[ast.alias], scan: ModuleScan, intern: ids.SessionInternTable,
) -> bool:
    for alias in aliases:
        if alias.name not in _FUNCTOOLS_HELPERS:
            return False
        local = alias.asname or alias.name
        if not _bind_once(local, scan.bound, scan.funcs):
            return False
        scan.resolved[(scan.module.qualname, local)] = intern.intern_atom(
            ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, f"functools.{alias.name}")
        )
    return True


def _bind_typing_from(aliases: list[ast.alias], bound: set[str]) -> bool:
    return all(alias.name != "*" and _bind_once(alias.asname or alias.name, bound) for alias in aliases)


def _record_import_decl(
    node: ast.Import | ast.ImportFrom, scan: ModuleScan,
    modules: Mapping[str, ir.IRScopeUnit], sym_index: SymbolIndexView,
    intern: ids.SessionInternTable, memo: dict[str, ModuleScan | None], visiting: frozenset[str],
) -> bool:
    if isinstance(node, ast.Import):
        return _bind_top_imports(node.names, scan, modules, intern)
    target_qual = _resolve_target_qualname(scan.module, node)
    if target_qual in _TYPING_MODULES:
        return _bind_typing_from(node.names, scan.bound)
    if target_qual == "functools" and "functools" not in modules:
        return _bind_functools_from(node.names, scan, intern)
    if target_qual is None or target_qual not in modules:
        return False
    return _import_from_project(node, scan, target_qual, modules, sym_index, intern, memo, visiting)


def _resolve_func_stmt(
    stmt: ir.IRFuncDef, mod: ir.IRScopeUnit, sym_index: SymbolIndexView, intern: ids.SessionInternTable
) -> ids.AtomId | None:
    if stmt.is_async or stmt.is_coroutine or stmt.decorator_vars:
        return None
    atom = sym_index.resolve_qualname(f"{mod.module_qualname}.{stmt.target_var}")
    return atom if atom is not None and intern.get_atom(atom).kind is ids.AtomKind.FUNCTION else None


def _resolve_class_stmt(
    stmt: ir.IRClassDef, mod: ir.IRScopeUnit, sym_index: SymbolIndexView, intern: ids.SessionInternTable
) -> ids.AtomId | None:
    if stmt.metaclass_var is not None or stmt.decorator_vars or stmt.keyword_vars:
        return None
    body = sym_index.get_scope_unit(stmt.child_scope_id)
    if body.qualname != f"{mod.module_qualname}.{stmt.target_var}":
        return None
    return intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, body.qualname))


def _resolve_local_ir(
    scan: ModuleScan, local_funcs: set[str], local_classes: set[str], local_dicts: set[str],
    sym_index: SymbolIndexView, intern: ids.SessionInternTable,
) -> bool:
    mod, found = scan.module, 0
    for stmt in mod.stmts:
        if isinstance(stmt, ir.IRFuncDef) and stmt.target_var in local_funcs:
            name, atom = stmt.target_var, _resolve_func_stmt(stmt, mod, sym_index, intern)
        elif isinstance(stmt, ir.IRClassDef) and stmt.target_var in local_classes:
            name, atom = stmt.target_var, _resolve_class_stmt(stmt, mod, sym_index, intern)
        elif isinstance(stmt, ir.IRAllocObj) and stmt.target in local_dicts:
            name = stmt.target
            atom = intern.intern_atom(
                ids.AtomDescriptor(ids.AtomKind.INSTANCE, "builtins.dict", stmt.stmt_id, "builtins.dict")
            )
        else:
            continue
        if atom is None:
            return False
        scan.resolved[(mod.qualname, name)] = atom
        found += 1
    _add_unshadowed_builtins(scan.resolved, mod.qualname, scan.bound, intern)
    return found == len(local_funcs) + len(local_classes) + len(local_dicts)


def _record_def_or_class(
    node: ast.FunctionDef | ast.ClassDef, scan: ModuleScan, local_funcs: set[str], local_classes: set[str]
) -> bool:
    if isinstance(node, ast.FunctionDef):
        if node.name in _FORBIDDEN_MODULE_FUNCS or not _bind_once(node.name, scan.bound, scan.funcs):
            return False
        local_funcs.add(node.name)
        return True
    if not plain_class_ast(node, scan) or not _bind_once(node.name, scan.bound, scan.classes):
        return False
    local_classes.add(node.name)
    return True


def _step_preamble_node(
    node: ast.stmt, scan: ModuleScan, locals_tuple: tuple[set[str], set[str], set[str]],
    modules: Mapping[str, ir.IRScopeUnit], sym_index: SymbolIndexView,
    intern: ids.SessionInternTable, memo: dict[str, ModuleScan | None], visiting: frozenset[str],
) -> bool:
    if isinstance(node, ast.Pass) or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
        return True
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return _record_import_decl(node, scan, modules, sym_index, intern, memo, visiting)
    if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        return _record_def_or_class(node, scan, locals_tuple[0], locals_tuple[1])
    return _record_assign_decl(node, scan, locals_tuple[2], sym_index)


def _scan_preamble_nodes(
    preamble: Sequence[ast.stmt], module: ir.IRScopeUnit,
    modules: Mapping[str, ir.IRScopeUnit], sym_index: SymbolIndexView,
    intern: ids.SessionInternTable, memo: dict[str, ModuleScan | None], visiting: frozenset[str],
) -> ModuleScan | None:
    scan = ModuleScan(module=module)
    locals_tuple = (set[str](), set[str](), set[str]())
    for node in preamble:
        if not _step_preamble_node(node, scan, locals_tuple, modules, sym_index, intern, memo, visiting):
            return None
    return scan if _resolve_local_ir(scan, *locals_tuple, sym_index, intern) else None


def _scan_project_module(
    qualname: str, modules: Mapping[str, ir.IRScopeUnit], sym_index: SymbolIndexView,
    intern: ids.SessionInternTable, known_tree: ast.Module | None,
    memo: dict[str, ModuleScan | None], visiting: frozenset[str],
) -> ModuleScan | None:
    if qualname in memo:
        return memo[qualname]
    if qualname in visiting or qualname not in modules:
        return None
    unit = modules[qualname]
    tree = known_tree if known_tree is not None else _load_sibling_tree(unit)
    if tree is None or any(node_is_unsafe(n) for n in ast.walk(tree)):
        memo[qualname] = None
        return None
    memo[qualname] = _scan_preamble_nodes(tree.body, unit, modules, sym_index, intern, memo, visiting | {qualname})
    return memo[qualname]


def _extract_trailing_call_exprs(stmt: ast.stmt) -> tuple[str | None, tuple[ast.Call, ...]] | None:
    if isinstance(stmt, ast.Expr):
        target_name, value = None, stmt.value
    elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
        target_name, value = stmt.targets[0].id, stmt.value
    else:
        return None
    if isinstance(value, ast.Call):
        return target_name, (value,)
    if isinstance(value, ast.Tuple) and value.elts and all(isinstance(e, ast.Call) for e in value.elts):
        return target_name, tuple(e for e in value.elts if isinstance(e, ast.Call))
    return None


def _split_module_body(
    body: Sequence[ast.stmt],
) -> tuple[Sequence[ast.stmt], list[tuple[str | None, tuple[ast.Call, ...]]]] | None:
    trailing: list[tuple[str | None, tuple[ast.Call, ...]]] = []
    idx = len(body)
    while idx > 0 and (parsed := _extract_trailing_call_exprs(body[idx - 1])) is not None:
        trailing.append(parsed)
        idx -= 1
    if not trailing or idx == 0:
        return None
    trailing.reverse()
    return body[:idx], trailing


def _validate_trailing_calls(
    trailing: Sequence[tuple[str | None, tuple[ast.Call, ...]]], scan: ModuleScan
) -> bool:
    for target_name, calls in trailing:
        if target_name is not None and not _bind_once(target_name, scan.bound):
            return False
        for call in calls:
            ok_fn = isinstance(call.func, ast.Name) and call.func.id in scan.funcs and not call.keywords
            if not ok_fn or not all(pure_init_expr(a, set(), scan.consts, scan.classes) for a in call.args):
                return False
    return True


def _add_unshadowed_builtins(
    out: dict[tuple[str, str], ids.AtomId], mod_qual: str, bound: set[str], intern: ids.SessionInternTable
) -> None:
    for name in _SAFE_BUILTIN_FUNCS - bound:
        out[(mod_qual, name)] = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, f"builtins.{name}"))
    for name in _SAFE_BUILTIN_CLASSES - bound:
        out[(mod_qual, name)] = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, f"builtins.{name}"))


def _root_has_params(root: ir.IRScopeUnit) -> bool:
    sig = root.param_sig
    if sig is None:
        return False
    parts = (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params, sig.vararg_name, sig.kwarg_name)
    return any(p is not None for p in parts)


def _validate_all_project_modules(
    root: ir.IRScopeUnit, root_name: str, cur_scan: ModuleScan,
    modules: Mapping[str, ir.IRScopeUnit], sym_index: SymbolIndexView,
    intern: ids.SessionInternTable, memo: dict[str, ModuleScan | None],
) -> bool:
    needs_all = _root_has_params(root)
    if needs_all and (not cur_scan.has_explicit_all or root_name in cur_scan.exported_all):
        return False
    for qname, unit in modules.items():
        sib = cur_scan if qname == cur_scan.module.qualname else _scan_project_module(
            qname, modules, sym_index, intern, None, memo, frozenset()
        )
        if sib is None:
            return False
        empty_init = unit.file_path.rsplit("/", 1)[-1] == "__init__.py" and not unit.stmts
        if needs_all and not empty_init and not sib.has_explicit_all:
            return False
        cur_scan.resolved.update(sib.resolved)
    return True


def _try_trailing_script(
    root_name: str, module: ir.IRScopeUnit, modules: Mapping[str, ir.IRScopeUnit],
    sym_index: SymbolIndexView, intern: ids.SessionInternTable,
    module_tree: ast.Module, memo: dict[str, ModuleScan | None],
) -> dict[tuple[str, str], ids.AtomId] | None:
    split = _split_module_body(module_tree.body)
    if split is None:
        return None
    scan = _scan_preamble_nodes(split[0], module, modules, sym_index, intern, memo, frozenset({module.qualname}))
    if scan is None or root_name not in scan.funcs or not _validate_trailing_calls(split[1], scan):
        return {}
    return scan.resolved


def extended_lexical_function_bindings(
    root: ir.IRScopeUnit, module: ir.IRScopeUnit, sym_index: SymbolIndexView,
    intern: ids.SessionInternTable, module_tree: ast.Module,
) -> dict[tuple[str, str], ids.AtomId]:
    """Validate untampered single- or multi-module plain class and function bindings."""
    root_name = root.qualname.removeprefix(root.module_qualname + ".")
    if root_name.startswith("_") or "." in root_name or not has_extended_syntax(module_tree):
        return {}
    if any(node_is_unsafe(n) for n in ast.walk(module_tree)):
        return {}
    modules, memo = _project_modules(sym_index), dict[str, ModuleScan | None]()
    script = _try_trailing_script(root_name, module, modules, sym_index, intern, module_tree, memo)
    if script is not None:
        return script
    scan = _scan_preamble_nodes(module_tree.body, module, modules, sym_index, intern, memo, frozenset({module.qualname}))
    if scan is None or root_name not in scan.funcs:
        return {}
    memo[module.qualname] = scan
    return scan.resolved if _validate_all_project_modules(root, root_name, scan, modules, sym_index, intern, memo) else {}
