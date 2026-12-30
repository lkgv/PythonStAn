"""Associate ordered comprehensions with their lexical binding plans."""

import ast
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from pythonstan.frontend.closure_and_scope_binder import (
    LexicalBindingPlan,
    build_module_lexical_plans,
    resolve_cell_owner_scope,
)
from pythonstan.frontend.stmt_annotations import (
    LexicalScopeSite,
    ScopeClosureInfo,
    _PlannedClosure,
    _eager_expression,
    _eager_source_owner,
    _source_parents,
    qualified_scope_name,
)
from pythonstan.graph import cfg_model as cfg
from pythonstan.graph.cfg_model import SourceSpan
from pythonstan.tcb_core import ir_nodes as ir


@dataclass(frozen=True, slots=True)
class EagerComprehension:
    """Source operands and the compiler's lexical facts for one eager region."""

    statement: ast.Assign | ast.AugAssign
    region: ast.ListComp
    induction: ast.Name | ast.Tuple
    induction_names: frozenset[str]
    iterable: ast.expr
    host: LexicalScopeSite
    closure: ScopeClosureInfo


@dataclass(frozen=True, slots=True)
class _EagerSource:
    statement: ast.Assign | ast.AugAssign
    region: ast.ListComp
    induction: ast.Name | ast.Tuple
    induction_names: frozenset[str]
    iterable: ast.expr
    owner: ast.FunctionDef | ast.Module
    ordinal: int


def source_expression_scope(
    closures: Mapping[LexicalScopeSite, ScopeClosureInfo], host: LexicalScopeSite, line: int,
    source_name: Literal["lambda", "genexpr"],
) -> ScopeClosureInfo | None:
    owner = closures.get(host)
    if not isinstance(owner, _PlannedClosure) or host[2] not in (
        ir.ScopeKind.FUNCTION, ir.ScopeKind.MODULE,
    ):
        return None
    candidates = [
        scope for scope in closures.values()
        if isinstance(scope, _PlannedClosure)
        and (scope.plan.source_name, scope.source_line, scope.plan.source_parent_scope)
        == (source_name, line, owner.plan.scope_id)
    ]
    return candidates[0] if len(candidates) == 1 else None


def source_lambda_scope(
    closures: Mapping[LexicalScopeSite, ScopeClosureInfo], host: LexicalScopeSite, line: int,
    module_exports: frozenset[str],
) -> ScopeClosureInfo | None:
    closure = source_expression_scope(closures, host, line, "lambda")
    # Explicit star exports are allowed to name otherwise inaccessible attributes.
    if (
        closure is not None
        and host[2] is ir.ScopeKind.MODULE
        and closure.qualname in module_exports
    ):
        return None
    return closure


def _eager_rhs_region(node: ast.expr) -> tuple[ast.Call | None, ast.ListComp] | None:
    match node:
        case ast.ListComp() as region:
            return None, region
        case ast.Call(args=[ast.ListComp() as region], keywords=[]) as wrapper:
            if _eager_expression(wrapper.func):
                return wrapper, region
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            if _eager_expression(left):
                return _eager_rhs_region(right)
            if _eager_expression(right):
                return _eager_rhs_region(left)
    return None


def _eager_sources(tree: ast.Module, file_path: str) -> dict[SourceSpan, _EagerSource]:
    candidates = _eager_rhs_candidates(tree)
    if not candidates:
        return {}
    parents = _source_parents(tree)
    spans = {
        cfg.extract_ast_span(node, file_path): node
        for node in parents
        if isinstance(node, ast.ListComp)
    }
    ordinal: Counter[ast.FunctionDef | ast.Module] = Counter()
    sources = {}
    for span, region in sorted(spans.items()):
        owner = _eager_source_owner(region, parents)
        if owner is None:
            continue
        ordinal[owner] += 1
        if region in candidates:
            stmt, wrapper = candidates[region]
            if (
                source := _supported_eager_source(stmt, region, wrapper, owner, ordinal[owner])
            ) is not None:
                sources[span] = source
    return sources


def _eager_rhs_candidates(
    tree: ast.Module,
) -> dict[ast.ListComp, tuple[ast.Assign | ast.AugAssign, ast.Call | None]]:
    candidates: dict[ast.ListComp, tuple[ast.Assign | ast.AugAssign, ast.Call | None]] = {}
    for stmt in ast.walk(tree):
        match stmt:
            case ast.Assign(targets=[ast.Name()], value=ast.ListComp() as region):
                candidates[region] = stmt, None
            case ast.AugAssign(target=(ast.Name() | ast.Attribute()) as target, value=value):
                if _eager_expression(target) and (rhs := _eager_rhs_region(value)) is not None:
                    candidates[rhs[1]] = stmt, rhs[0]
    return candidates


def _supported_eager_source(
    stmt: ast.Assign | ast.AugAssign,
    region: ast.ListComp,
    wrapper: ast.Call | None,
    owner: ast.FunctionDef | ast.Module,
    ordinal: int,
) -> _EagerSource | None:
    if len(region.generators) != 1:
        return None
    (clause,) = region.generators
    induction = clause.target
    if clause.is_async or not isinstance(induction, ast.Name | ast.Tuple):
        return None
    names = _eager_induction_names(induction)
    if not names or not all(map(_eager_expression, (induction, clause.iter, region.elt))):
        return None
    if isinstance(owner, ast.Module) and isinstance(stmt, ast.AugAssign):
        if not _module_eager_shape(stmt, wrapper, clause):
            return None
    if not all(map(_eager_filter, clause.ifs)):
        return None
    return _EagerSource(stmt, region, induction, names, clause.iter, owner, ordinal)


def _module_eager_shape(
    stmt: ast.AugAssign, wrapper: ast.Call | None, clause: ast.comprehension
) -> bool:
    if isinstance(stmt.value, ast.BinOp):
        return False
    match stmt.target, wrapper, clause:
        case (
            ast.Name(),
            None | ast.Call(func=ast.Attribute(value=ast.Constant(value=str()))),
            ast.comprehension(target=ast.Tuple(), ifs=[]),
        ):
            return True
    return False


def _eager_induction_names(target: ast.Name | ast.Tuple) -> frozenset[str]:
    match target:
        case ast.Name(id=name):
            return frozenset((name,))
        case ast.Tuple(elts=[ast.Name(id=first), ast.Name(id=second)]) if first != second:
            return frozenset((first, second))
    return frozenset()


def _eager_filter(node: ast.expr) -> bool:
    if isinstance(node, ast.BoolOp):
        return all(map(_eager_filter, node.values))
    return _eager_expression(node)


def _project_eager_symbols(
    source: str, regions: Mapping[str, _EagerSource], file_path: str
) -> str | None:
    # Keep line numbers and CPython's byte columns when inserting symbol-only markers.
    raw = source.replace("\r\n", "\n").replace("\r", "\n").encode()
    lines = [0, *(index + 1 for index, byte in enumerate(raw) if byte == 10)]
    edits: list[tuple[int, int, bytes]] = []
    for marker, plan in regions.items():
        region = cfg.extract_ast_span(plan.region, file_path)
        payload = cfg.extract_ast_span(plan.region.elt, file_path)
        start, end = _projection_offsets(region, lines)
        left, right = _projection_offsets(payload, lines)
        if raw[start : start + 1] != b"[" or raw[end - 1 : end] != b"]":
            return None
        prefix = b"(" + marker.encode() + b", "
        first = (
            [(start, left, b"(" + prefix)]
            if left == start + 1
            else [(start, start + 1, b"("), (left, left, prefix)]
        )
        edits.extend((*first, (right, right, b")[1]"), (end - 1, end, b")")))
    for start, end, value in sorted(edits, reverse=True):
        raw = raw[:start] + value + raw[end:]
    return raw.decode()


def _projection_offsets(span: SourceSpan, lines: Sequence[int]) -> tuple[int, int]:
    return lines[span.start_line - 1] + span.start_col, lines[span.end_line - 1] + span.end_col


def _projected_source_key(name: str, plan: LexicalBindingPlan) -> LexicalScopeSite | None:
    parts = [part.partition("#")[0] for part in name.split(".")]
    if plan.source_kind not in ("module", "class", "function") or "<type_parameters>" in parts:
        return None
    return ".".join(parts[1:]) or "<module>", plan.source_line, ir.ScopeKind(plan.source_kind)


def _projected_eager_child(
    plan: LexicalBindingPlan,
    source: _EagerSource,
    marker: str,
    keys: Mapping[cfg.ScopeId | None, LexicalScopeSite | None],
    closures: Mapping[LexicalScopeSite, ScopeClosureInfo],
) -> EagerComprehension | None:
    host = keys.get(plan.source_parent_scope)
    owner = closures.get(host) if host is not None else None
    if not isinstance(owner, _PlannedClosure) or host is None:
        return None
    if not _matches_eager_owner(source, plan, owner.plan, host):
        return None
    expected_locals = source.induction_names | {".0"}
    if plan.local_vars != expected_locals or plan.symbol_free_vars != plan.free_vars:
        return None
    if not _projected_free_origins(plan, owner, host, keys, closures):
        return None
    name = qualified_scope_name(host[0], True, "<listcomp>")
    if source.ordinal > 1:
        name = f"{name}#{source.ordinal}"
    info = ScopeClosureInfo(
        name,
        plan.local_vars,
        plan.global_vars - {marker},
        plan.cell_vars,
        plan.free_vars,
        source.region.lineno,
    )
    return EagerComprehension(
        source.statement,
        source.region,
        source.induction,
        source.induction_names,
        source.iterable,
        host,
        info,
    )


def _matches_eager_owner(
    source: _EagerSource,
    child: LexicalBindingPlan,
    owner: LexicalBindingPlan,
    host: LexicalScopeSite,
) -> bool:
    if isinstance(source.owner, ast.Module):
        return (
            host == ("<module>", 0, ir.ScopeKind.MODULE)
            and owner.source_parent_scope is None
            and not (child.free_vars or child.cell_vars)
        )
    return (source.owner.name, source.owner.lineno) == (owner.source_name, host[1])


def _projected_free_origins(
    child: LexicalBindingPlan,
    owner: _PlannedClosure,
    host: LexicalScopeSite,
    keys: Mapping[cfg.ScopeId | None, LexicalScopeSite | None],
    closures: Mapping[LexicalScopeSite, ScopeClosureInfo],
) -> bool:
    for name in child.free_vars:
        key = keys.get(resolve_cell_owner_scope(child, name))
        if name in owner.local_vars:
            if key != host:
                return False
            continue
        original = closures.get(key) if key is not None else None
        if not isinstance(original, _PlannedClosure):
            return False
        if original.plan.scope_id != resolve_cell_owner_scope(owner.plan, name):
            return False
    return True


def source_eager_comprehensions(
    tree: ast.Module,
    tac: ast.Module,
    source: str,
    file_path: str,
    closures: dict[LexicalScopeSite, ScopeClosureInfo],
) -> dict[SourceSpan, EagerComprehension]:
    """Use M54 to recover logical comprehension bindings from the original source."""
    sources = _retained_eager_sources(_eager_sources(tree, file_path), tac, file_path)
    if not sources:
        return {}
    prefix = "_pythonstan_eager_binding_"
    while prefix in source:
        prefix += "x_"
    markers = {f"{prefix}{index}": site for index, site in enumerate(sources)}
    projection = _project_eager_symbols(
        source, {marker: sources[span] for marker, span in markers.items()}, file_path
    )
    if projection is None:
        return {}
    try:
        plans = build_module_lexical_plans(
            "<module>", None, source_text=projection, filename=file_path
        )
    except (SyntaxError, ValueError):
        return {}
    result = _collect_eager_plans(plans, markers, sources, closures, file_path)
    if len(result) != len(sources):
        return {}
    _restore_eager_host_symbols(closures, plans, result.values())
    return result


def _retained_eager_sources(
    sources: Mapping[SourceSpan, _EagerSource], tac: ast.Module, file_path: str
) -> dict[SourceSpan, _EagerSource]:
    if not sources:
        return {}
    preserved = {
        cfg.extract_ast_span(node, file_path): ast.dump(node, include_attributes=True)
        for node in ast.walk(tac)
        if isinstance(node, ast.AugAssign)
        or (isinstance(node, ast.Assign) and isinstance(node.value, ast.ListComp))
    }
    return {
        span: candidate
        for span, candidate in sources.items()
        if preserved.get(cfg.extract_ast_span(candidate.statement, file_path))
        == ast.dump(candidate.statement, include_attributes=True)
    }


def _collect_eager_plans(
    plans: Mapping[str, LexicalBindingPlan],
    markers: Mapping[str, SourceSpan],
    sources: Mapping[SourceSpan, _EagerSource],
    closures: dict[LexicalScopeSite, ScopeClosureInfo],
    file_path: str,
) -> dict[SourceSpan, EagerComprehension]:
    keys: dict[cfg.ScopeId | None, LexicalScopeSite | None] = {
        info.scope_id: _projected_source_key(name, info) for name, info in plans.items()
    }
    result = {}
    for child in plans.values():
        names = child.global_vars & markers.keys()
        if child.source_name != "genexpr" or len(names) != 1:
            continue
        (marker,) = names
        source = sources[markers[marker]]
        rule = _projected_eager_child(child, source, marker, keys, closures)
        if rule is not None:
            result[cfg.extract_ast_span(source.statement, file_path)] = rule
    return result


def _restore_eager_host_symbols(
    closures: dict[LexicalScopeSite, ScopeClosureInfo],
    plans: Mapping[str, LexicalBindingPlan],
    regions: Iterable[EagerComprehension],
) -> None:
    projected = {_projected_source_key(name, plan): plan for name, plan in plans.items()}
    for region in regions:
        host = closures[region.host]
        ordinary = projected[region.host]
        cells = host.cell_vars | (ordinary.local_vars & region.closure.free_vars)
        private = region.induction_names - ordinary.local_vars - cells
        globals_ = host.global_vars
        if region.host[2] is ir.ScopeKind.MODULE:
            globals_ -= region.induction_names - ordinary.global_vars
        closures[region.host] = replace(
            host, local_vars=host.local_vars - private, cell_vars=cells, global_vars=globals_
        )
