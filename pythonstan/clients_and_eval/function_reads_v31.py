"""Resolve read hazards without equating unrelated lexical names across modules."""
from __future__ import annotations

from collections import defaultdict, deque
from pathlib import PurePosixPath

from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.frontend.symbol_index import resolve_relative_qualname
from pythonstan.tcb_core import ir_nodes as ir


def _canonical(unit):
    return canonical_call_pair("", unit.qualname)[1]


def _origins(unit, st, modules):
    package = PurePosixPath(unit.file_path).name == "__init__.py"
    target = resolve_relative_qualname(
        unit.module_qualname, package, st.module_qualname or None, st.relative_level
    ) or st.module_qualname
    if not target:
        return
    for base in (target, "src." + target):
        suffix = st.imported_symbol
        if suffix and suffix != "*":
            yield f"{base}.{suffix}"
        elif base in modules:
            yield base
        if not suffix and st.target_var == target.partition(".")[0]:
            yield base.removesuffix(target) + st.target_var


def _imports(units, modules):
    targets, paths, stars = set(), defaultdict(set), set()
    for unit in units:
        for st in unit.stmts:
            if not isinstance(st, ir.IRImportStmt):
                continue
            for origin in _origins(unit, st, modules):
                if st.imported_symbol == "*":
                    stars.add(origin)
                elif st.imported_symbol:
                    targets.add(origin)
                if origin in modules:
                    paths[unit.module_qualname, st.target_var].add(origin)
    return targets, paths, stars


def _reads(units):
    names, attributes, lexical = defaultdict(set), set(), defaultdict(set)
    paths = defaultdict(set)
    for unit in units:
        mod, scope = unit.module_qualname, _canonical(unit)
        for st in unit.stmts:
            if isinstance(st, (ir.IRFuncDef, ir.IRClassDef)):
                continue
            reads = ir.stmt_read_vars(st)
            names[mod].update(reads)
            lexical[scope].update(reads)
            if isinstance(st, ir.IRLoadAttr):
                attributes.add(st.attr_name)
                paths[mod, st.base_var].add((st.target, st.attr_name))
            elif isinstance(st, ir.IRCopyVar):
                paths[mod, st.source].add((st.target, ""))
    return names, attributes, lexical, paths


def _follow(aliases, paths, modules, targets):
    todo = deque((k, q) for k, origins in aliases.items() for q in origins)
    while todo:
        key, base = todo.popleft()
        for var, attr in paths.get(key, ()):
            q = base + "." + attr if attr else base
            if attr:
                targets.add(q)
            slot = key[0], var
            if q in modules and q not in aliases[slot]:
                aliases[slot].add(q)
                todo.append((slot, q))


def _parent_reads(lexical):
    # Free-variable reads in a child can capture a definition in the parent.
    scopes = defaultdict(set)
    for scope, used in lexical.items():
        while scope:
            scopes[scope].update(used)
            scope = scope.rpartition(".<locals>.")[0]
    return scopes


def hazards(units):
    modules = {u.module_qualname for u in units}
    targets, aliases, stars = _imports(units, modules)
    names, selected, lexical, paths = _reads(units)
    _follow(aliases, paths, modules, targets)
    nested = _parent_reads(lexical)
    for u in units:
        if u.kind is not ir.ScopeKind.FUNCTION:
            continue
        qualified = _canonical(u)
        short = qualified.rsplit(".", 1)[-1]
        if ".<locals>." in qualified:
            if short in nested[qualified.rpartition(".<locals>.")[0]]:
                targets.add(qualified)
        elif short in names[u.module_qualname] or u.module_qualname in stars:
            targets.add(qualified)
    return targets, selected, selected.union(*names.values())
