"""Collect source references to methods selected by a computed attribute name.

These references justify only a negative withdrawal. Neither a matching name nor a
source-level ancestor path establishes a callable value, a call edge or an exact type.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping
from typing import NamedTuple

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir

_Units = Mapping[ScopeId, ir.IRScopeUnit]
_Resolve = Callable[[str, bool, str | None, int], str | None]
_Method = ast.FunctionDef | ast.AsyncFunctionDef
_Pattern = tuple[str | None, ...]


class ReceiverMethodReference(NamedTuple):
    """Keep the exact IR sites behind a possible method selection."""

    host: ScopeId
    receiver: ScopeId
    target: ScopeId
    lookup: StmtId
    use: StmtId
    declaration: StmtId


class _Class(NamedTuple):
    unit: ir.IRScopeUnit
    node: ast.ClassDef
    module: ir.IRScopeUnit


class _Lookup(NamedTuple):
    host: ScopeId
    site: StmtId
    use: StmtId
    key: _Pattern


def _literal(node: ast.expr) -> str | None:
    return node.value if isinstance(node, ast.Constant) and type(node.value) is str else None


def _pattern(node: ast.expr, depth: int = 0) -> _Pattern:
    if depth > 6:
        return (None,)
    if isinstance(node, ast.JoinedStr):
        return tuple(_literal(part) for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _pattern(node.left, depth + 1) + _pattern(node.right, depth + 1)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        fmt = _literal(node.left)
        if fmt and fmt.count("%") == 1 and "%s" in fmt:
            start, end = fmt.split("%s")
            return start, None, end
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        fmt = _literal(node.func.value)
        if (
            node.func.attr == "format"
            and fmt
            and fmt.count("{") == fmt.count("}") == 1
            and "{}" in fmt
        ):
            start, end = fmt.split("{}")
            return start, None, end
    return (_literal(node),)


def _matches(parts: _Pattern, name: str) -> bool:
    # Preserve literal order, boundaries and length without compiling project strings.
    chunks = [""]
    for part in parts:
        if part is None:
            chunks.append("")
        else:
            chunks[-1] += part
    if len(chunks) == 1:
        return name == chunks[0]
    start, end = chunks[0], chunks[-1]
    if (not start and not end) or not name.startswith(start) or not name.endswith(end):
        return False
    pos = len(start)
    for item in chunks[1:-1]:
        at = name.find(item, pos)
        if at == -1:
            return False
        pos = at + len(item)
    return pos <= len(name) - len(end)


def _body(body: list[ast.stmt]) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(body)
    while pending:
        node = pending.pop()
        if not isinstance(
            node,
            (
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.ClassDef,
                ast.Lambda,
                ast.ListComp,
                ast.SetComp,
                ast.DictComp,
                ast.GeneratorExp,
            ),
        ):
            yield node
            pending.extend(ast.iter_child_nodes(node))


def _writes(unit: ir.IRScopeUnit) -> Counter[str]:
    return Counter(name for op in unit.stmts for name in ir.stmt_write_vars(op))


def _named(node: ast.expr, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def _receiver(node: ast.expr, first: str, bound_class: bool, shadowed: set[str]) -> bool:
    if _named(node, first):
        return True
    if bound_class:
        return False
    if isinstance(node, ast.Attribute) and node.attr == "__class__":
        return _named(node.value, first)
    return (
        isinstance(node, ast.Call)
        and _named(node.func, "type")
        and "type" not in shadowed
        and len(node.args) == 1
        and not node.keywords
        and _named(node.args[0], first)
    )


def _consumes(op: ir.IRStmt, tracked: set[str], unit: ir.IRScopeUnit) -> bool:
    if isinstance(op, ir.IRCallStmt):
        return (
            op.stmt_id not in unit.compiler_only_dispatch_ids
            and not op.func_var.startswith("$opaque_")
            and not tracked.isdisjoint(ir.stmt_read_vars(op))
        )
    return isinstance(op, (ir.IRReturnStmt, ir.IRYieldStmt)) and not tracked.isdisjoint(
        ir.stmt_read_vars(op)
    )


def _use(unit: ir.IRScopeUnit, call: ir.IRCallStmt) -> StmtId | None:
    """Require an invocation, call operand, return or yield along an IR copy chain."""
    if not call.target:
        return None
    tracked = {call.target}
    for op in unit.stmts[unit.stmts.index(call) + 1 :]:
        if _consumes(op, tracked, unit):
            return op.stmt_id
        copied = op.target if isinstance(op, ir.IRCopyVar) and op.source in tracked else None
        tracked.difference_update(ir.stmt_write_vars(op))
        if copied:
            tracked.add(copied)
        if not tracked:
            break
    return None


def _span(node: ast.expr | ast.stmt) -> tuple[int, int, int, int]:
    end = node.end_col_offset if node.end_col_offset is not None else -1
    return node.lineno, node.col_offset, node.end_lineno or -1, end


def _source(op: ir.IRStmt) -> tuple[int, int, int, int]:
    loc = op.span
    return loc.start_line, loc.start_col, loc.end_line, loc.end_col


def _calls(unit: ir.IRScopeUnit) -> dict[tuple[int, int, int, int], ir.IRCallStmt]:
    sites = [
        op
        for op in unit.stmts
        if isinstance(op, ir.IRCallStmt)
        and op.func_var == "getattr"
        and not op.kw_args
        and len(op.pos_args) in (2, 3)
        and not any(star for _, star in op.pos_args)
        and op.stmt_id not in unit.compiler_only_dispatch_ids
    ]
    counts = Counter(_source(st) for st in sites)
    return {_source(st): st for st in sites if counts[_source(st)] == 1}


def _key(node: ast.expr, assignments: Mapping[str, ast.expr]) -> _Pattern:
    if isinstance(node, ast.Name) and node.id in assignments:
        value = assignments[node.id]
        if value.lineno < node.lineno:
            node = value
    key = _pattern(node)
    if len(key) > 32 or not any(c.isalnum() for part in key if part for c in part):
        return ()
    return key


def _lookups(fn: _Method, unit: ir.IRScopeUnit, module: ir.IRScopeUnit) -> Iterator[_Lookup]:
    calls = _calls(unit)
    formals = fn.args.posonlyargs + fn.args.args
    if not calls or not formals or not unit.param_sig:
        return
    if any(isinstance(st, ir.IRImportStmt) and st.imported_symbol == "*" for st in module.stmts):
        return
    writes = _writes(unit)
    shadowed = set(_writes(module)) | unit.local_vars | unit.free_vars
    first = formals[0].arg
    args = unit.param_sig.posonly_params + unit.param_sig.pos_or_kw_params
    if not args or args[0] != first or writes[first] or "getattr" in shadowed:
        return
    cls = bool(fn.decorator_list)
    if cls and not (
        len(fn.decorator_list) == 1
        and _named(fn.decorator_list[0], "classmethod")
        and "classmethod" not in shadowed
    ):
        return
    nodes = tuple(_body(fn.body))
    assignments = {
        n.targets[0].id: n.value
        for n in nodes
        if isinstance(n, ast.Assign)
        and len(n.targets) == 1
        and isinstance(n.targets[0], ast.Name)
        and writes[n.targets[0].id] == 1
    }
    for node in nodes:
        if not isinstance(node, ast.Call) or not _named(node.func, "getattr"):
            continue
        st = calls.get(_span(node))
        if not st or node.keywords or len(st.pos_args) != len(node.args):
            continue
        if not _receiver(node.args[0], first, cls, shadowed):
            continue
        parts = _key(node.args[1], assignments)
        if parts and (sink := _use(unit, st)) is not None:
            yield _Lookup(unit.scope_id, st.stmt_id, sink, parts)


def _dotted(node: ast.expr) -> str:
    names = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    return ".".join([node.id, *reversed(names)]) if isinstance(node, ast.Name) else ""


def _imports(module: ir.IRScopeUnit, resolve: _Resolve) -> dict[str, str]:
    aliases = {}
    writes = _writes(module)
    package = module.file_path.replace("\\", "/").endswith("/__init__.py")
    for op in module.stmts:
        if not isinstance(op, ir.IRImportStmt) or writes[op.target_var] != 1:
            continue
        base = resolve(module.module_qualname, package, op.module_qualname, op.relative_level)
        if not base or op.imported_symbol == "*":
            continue
        if op.imported_symbol:
            base += "." + op.imported_symbol
        elif op.target_var == base.split(".")[0]:
            base = op.target_var
        aliases[op.target_var] = base
    return aliases


def _families(
    classes: Mapping[ScopeId, _Class], resolve: _Resolve
) -> Iterator[tuple[ScopeId, set[ScopeId]]]:
    """Use qualified class or import paths. A unique short class name is insufficient."""
    keys: dict[str, set[ScopeId]] = defaultdict(set)
    imports: dict[ScopeId, dict[str, str]] = {}
    for sid, entry in classes.items():
        keys[entry.unit.qualname.removeprefix("src.")].add(sid)
        mod = entry.module
        if mod.scope_id not in imports:
            imports[mod.scope_id] = _imports(mod, resolve)
    edges: dict[ScopeId, set[ScopeId]] = defaultdict(set)
    for sid, entry in classes.items():
        mod = entry.module
        for node in entry.node.bases:
            first, dot, rest = _dotted(node).partition(".")
            root = imports[mod.scope_id].get(first, mod.module_qualname + "." + first)
            choices = keys.get((root + dot + rest).removeprefix("src."), set())
            if len(choices) == 1:
                edges[sid].update(choices)
    for sid in classes:
        pending, seen = [sid], set[ScopeId]()
        while pending:
            current = pending.pop()
            if current not in seen:
                seen.add(current)
                pending.extend(edges[current] - seen)
        yield sid, seen


def _declarations(
    unit: ir.IRScopeUnit, body: list[ast.stmt]
) -> Iterator[tuple[ir.IRClassDef | ir.IRFuncDef, ast.ClassDef | _Method]]:
    nodes = {
        (n.name, _span(n)): n
        for n in body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    for st in unit.stmts:
        if isinstance(st, (ir.IRClassDef, ir.IRFuncDef)):
            node = nodes.get((st.target_var, _source(st)))
            if node:
                yield st, node


def _collect(
    units: _Units, trees: Mapping[ScopeId, ast.Module]
) -> tuple[dict[ScopeId, _Class], dict[ScopeId, list[ir.IRFuncDef]], dict[ScopeId, list[_Lookup]]]:
    classes: dict[ScopeId, _Class] = {}
    members: dict[ScopeId, list[ir.IRFuncDef]] = defaultdict(list)
    lookups: dict[ScopeId, list[_Lookup]] = defaultdict(list)
    for mod in units.values():
        if mod.kind is not ir.ScopeKind.MODULE or mod.scope_id not in trees:
            continue
        pending = [(mod, trees[mod.scope_id].body)]
        while pending:
            owner, body = pending.pop()
            for st, node in _declarations(owner, body):
                unit = units.get(st.child_scope_id)
                if not unit or unit.parent_scope_id != owner.scope_id:
                    continue
                if isinstance(st, ir.IRClassDef) and isinstance(node, ast.ClassDef):
                    classes[unit.scope_id] = _Class(unit, node, mod)
                    pending.append((unit, node.body))
                elif (
                    owner.kind is ir.ScopeKind.CLASS
                    and isinstance(st, ir.IRFuncDef)
                    and isinstance(node, _Method)
                ):
                    members[owner.scope_id].append(st)
                    for lookup in _lookups(node, unit, mod):
                        lookups[owner.scope_id].append(lookup)
    return classes, members, lookups


def receiver_method_references(
    units: _Units, trees: Mapping[ScopeId, ast.Module] | None, resolve: _Resolve
) -> tuple[ReceiverMethodReference, ...]:
    """Bind the references to one frontend generation. Keep only immutable IDs."""
    matcher = getattr(trees, "_matches_index", None)
    if trees is None or not callable(matcher) or not matcher(units):
        return ()
    classes, members, lookups = _collect(units, trees)
    if not lookups:
        return ()
    found: dict[ScopeId, ReceiverMethodReference] = {}
    # Prefer a direct receiver over a deeper subclass when both can select a member.
    families = sorted(_families(classes, resolve), key=lambda row: (len(row[1]), row[0]))
    for receiver, family in families:
        for owner in sorted(family.intersection(lookups)):
            for point in lookups[owner]:
                for cls in sorted(family):
                    for fn in members.get(cls, ()):
                        if _matches(point.key, fn.target_var):
                            found.setdefault(
                                fn.child_scope_id,
                                ReceiverMethodReference(
                                    point.host,
                                    receiver,
                                    fn.child_scope_id,
                                    point.site,
                                    point.use,
                                    fn.stmt_id,
                                ),
                            )
    return tuple(found[sid] for sid in sorted(found))
