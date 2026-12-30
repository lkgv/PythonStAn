"""Pure-AST symbol indexing and constructor companion folding for PyDySem cases."""

from __future__ import annotations

import ast
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.frontend.ast_loader import LoadedSourceFile, discover_project_py_files, load_python_ast
from pythonstan.frontend.symbol_index import module_qualname_from_path, resolve_relative_qualname

_COMP_NAMES: Final = frozenset(("<listcomp>", "<dictcomp>", "<setcomp>", "<genexpr>", "<lambda>"))


@dataclass(frozen=True, slots=True)
class CaseSymbolTable:
    """Static module, callable, class constructor, and import alias metadata for one case."""

    modules: frozenset[str]
    functions: frozenset[str]
    classes: frozenset[str]
    stripped_to_canonical: Mapping[str, str]
    import_aliases: Mapping[str, str]
    ctor_targets: Mapping[str, str | None]
    loaded_files: tuple[LoadedSourceFile, ...]
    total_loc: int


def _dotted(expr: ast.AST) -> str | None:
    parts: list[str] = []
    cur = expr
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        return ".".join(reversed((*parts, cur.id)))
    return None


def _collect_imports(tree: ast.Module, mod: str, is_pkg: bool) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for item in stmt.names:
                if item.asname:
                    aliases[f"{mod}.{item.asname}"] = item.name
        elif isinstance(stmt, ast.ImportFrom):
            base = resolve_relative_qualname(mod, is_pkg, stmt.module, stmt.level)
            for item in stmt.names if base else ():
                if item.name != "*":
                    bound = item.asname or item.name
                    aliases[f"{mod}.{bound}"] = f"{base}.{item.name}"
    return aliases


def _walk_module_defs(
    tree: ast.Module,
    mod: str,
    imports: Mapping[str, str],
    functions: set[str],
    classes: set[str],
    direct_bases: dict[str, tuple[str, ...]],
    class_members: dict[str, set[str]],
) -> None:
    stack: list[tuple[ast.AST, str, bool]] = [(tree, "", False)]
    while stack:
        node, prefix, in_fn = stack.pop()
        if isinstance(node, ast.Module):
            stack.extend((c, "", False) for c in reversed(node.body))
            continue
        if isinstance(node, ast.ClassDef):
            sep = ".<locals>." if (prefix and in_fn) else ("." if prefix else "")
            rel = f"{prefix}{sep}{node.name}"
            cqual = f"{mod}.{rel}"
            classes.add(cqual)
            raw_bases = tuple(filter(None, (_dotted(b) for b in node.bases)))
            resolved_bases: list[str] = []
            for rb in raw_bases:
                cand_local = f"{mod}.{rb}"
                resolved_bases.append(imports.get(cand_local, cand_local))
            direct_bases[cqual] = tuple(resolved_bases)
            members = {
                child.name
                for child in node.body
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            class_members[cqual] = members
            stack.extend((c, rel, False) for c in reversed(node.body))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            sep = ".<locals>." if (prefix and in_fn) else ("." if prefix else "")
            rel = f"{prefix}{sep}{node.name}"
            functions.add(f"{mod}.{rel}")
            stack.extend((c, rel, True) for c in reversed(node.body))


def _linearize_bases(
    cls_qual: str,
    classes: frozenset[str],
    direct_bases: Mapping[str, tuple[str, ...]],
) -> tuple[str, ...]:
    order: list[str] = []
    queue: list[str] = [cls_qual]
    seen: set[str] = set()
    while queue:
        cur = queue.pop(0)
        if cur in seen or cur not in classes:
            continue
        seen.add(cur)
        order.append(cur)
        queue.extend(b for b in direct_bases.get(cur, ()) if b in classes)
    return tuple(order)


def _compute_ctor_targets(
    classes: frozenset[str],
    direct_bases: Mapping[str, tuple[str, ...]],
    class_members: Mapping[str, set[str]],
) -> dict[str, str | None]:
    ctor_map: dict[str, str | None] = {}
    for cls_qual in sorted(classes):
        lineage = _linearize_bases(cls_qual, classes, direct_bases)
        init_owner = next((b for b in lineage if "__init__" in class_members.get(b, set())), None)
        if init_owner is not None:
            ctor_map[cls_qual] = f"{init_owner}.__init__"
        else:
            new_owner = next((b for b in lineage if "__new__" in class_members.get(b, set())), None)
            ctor_map[cls_qual] = f"{new_owner}.__new__" if new_owner is not None else None
        if "__init__" not in class_members.get(cls_qual, set()):
            ctor_map[f"{cls_qual}.__init__"] = ctor_map[cls_qual]
    return ctor_map


def build_case_symbol_table(case_dir: Path) -> CaseSymbolTable:
    """Parse all Python modules in a PyDySem case without importing or executing them."""
    root = case_dir.resolve()
    py_paths = discover_project_py_files(str(root))
    loaded_list: list[LoadedSourceFile] = []
    modules: set[str] = set()
    functions: set[str] = set()
    classes: set[str] = set()
    import_aliases: dict[str, str] = {}
    direct_bases: dict[str, tuple[str, ...]] = {}
    class_members: dict[str, set[str]] = {}
    total_loc = 0

    for fp in py_paths:
        mod = module_qualname_from_path(str(root), fp)
        loaded = load_python_ast(fp, mod)
        loaded_list.append(loaded)
        modules.add(mod)
        total_loc += len(loaded.source_code.splitlines())
        is_pkg = Path(fp).name == "__init__.py"
        mod_imports = _collect_imports(loaded.ast_tree, mod, is_pkg)
        import_aliases.update(mod_imports)
        _walk_module_defs(
            loaded.ast_tree, mod, mod_imports, functions, classes, direct_bases, class_members
        )

    frozen_classes = frozenset(classes)
    frozen_funcs = frozenset(functions)
    stripped: dict[str, str] = {}
    for sym in sorted(frozen_funcs | frozen_classes):
        plain = sym.replace(".<locals>.", ".")
        if plain != sym and plain not in frozen_funcs and plain not in frozen_classes:
            stripped[plain] = sym

    clean_aliases: dict[str, str] = {}
    for alias_key, target in import_aliases.items():
        if alias_key not in frozen_funcs and alias_key not in frozen_classes:
            clean_aliases[alias_key] = target

    return CaseSymbolTable(
        modules=frozenset(modules),
        functions=frozen_funcs,
        classes=frozen_classes,
        stripped_to_canonical=stripped,
        import_aliases=clean_aliases,
        ctor_targets=_compute_ctor_targets(frozen_classes, direct_bases, class_members),
        loaded_files=tuple(loaded_list),
        total_loc=total_loc,
    )


def _fold_comprehensions(qualname: str) -> tuple[str, bool]:
    parts = qualname.split(".")
    was_comp = bool(parts and parts[-1] in _COMP_NAMES)
    kept: list[str] = []
    for part in parts:
        if part in _COMP_NAMES:
            if kept and kept[-1] == "<locals>":
                kept.pop()
        else:
            kept.append(part)
    return ".".join(kept), was_comp


def _resolve_symbol(name: str, table: CaseSymbolTable) -> str:
    if name in table.stripped_to_canonical:
        return table.stripped_to_canonical[name]
    if name in table.import_aliases:
        return _resolve_symbol(table.import_aliases[name], table)
    for alias, target in table.import_aliases.items():
        prefix = f"{alias}."
        if name.startswith(prefix):
            resolved_base = _resolve_symbol(target, table)
            candidate = f"{resolved_base}.{name.removeprefix(prefix)}"
            return table.stripped_to_canonical.get(candidate, candidate)
    return name


def _in_project(name: str, modules: frozenset[str]) -> bool:
    return name in modules or any(name.startswith(f"{mod}.") for mod in modules)


def normalize_case_edge(
    table: CaseSymbolTable, raw_caller: str, raw_callee: str
) -> tuple[str, str] | None:
    """Normalize a call pair to project-internal canonical coordinates and fold constructors."""
    caller_dot, callee_dot = canonical_call_pair(raw_caller, raw_callee)
    if callee_dot.split(".")[-1] in _COMP_NAMES:
        return None
    caller_clean, _ = _fold_comprehensions(caller_dot)
    callee_clean, was_comp = _fold_comprehensions(callee_dot)
    if was_comp or not caller_clean or not callee_clean:
        return None
    caller = _resolve_symbol(caller_clean, table)
    callee = _resolve_symbol(callee_clean, table)
    if not _in_project(caller, table.modules) or not _in_project(callee, table.modules):
        return None
    if callee in table.modules:
        return None
    if callee in table.ctor_targets:
        mapped = table.ctor_targets[callee]
        if mapped is None:
            return None
        callee = mapped
    if caller == callee and caller in table.modules:
        return None
    return caller, callee
