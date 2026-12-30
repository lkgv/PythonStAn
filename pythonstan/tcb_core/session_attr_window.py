"""Identify source-backed attribute-window observations in lowered statements."""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from pythonstan.graph.cfg_model import ScopeId, SourceSpan, StmtId, extract_ast_span
from pythonstan.tcb_core import ir_nodes as ir, ir_ops
from pythonstan.tcb_core.global_base import fast_path as routing
from pythonstan.tcb_core.local_refine import transfer_engine


@dataclass(frozen=True, slots=True)
class _ObservationOwner:
    scope_id: ScopeId
    can_capture: bool
    wide_call: bool = False
    fixed_subscript: bool = False
    authored_augmented_load: bool = False


@dataclass(frozen=True, slots=True)
class _ObservationQuery:
    query: routing.QuerySpec
    owner: _ObservationOwner


_ObservationSignature = tuple[type[ir.IRStmt], SourceSpan]
_LoweredObservation = tuple[ScopeId, int, ir.IRStmt]
_UnpackNames = tuple[tuple[str, SourceSpan], ...]


def _literal_index(node: ast.expr) -> bool:
    if type(node) is ast.UnaryOp and isinstance(node.op, ast.UAdd | ast.USub):
        node = node.operand
    return type(node) is ast.Constant and type(node.value) is int


def _source_operations(
    tree: ast.Module,
    file: str,
    operations: Mapping[type[ast.expr], type[ir.IRStmt]],
    *,
    fixed_subscripts: bool = False,
) -> Iterator[tuple[_ObservationSignature, bool]]:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call | ast.Attribute | ast.Subscript):
            continue
        lowered = operations.get(type(node))
        if (
            lowered is not None
            and (isinstance(node, ast.Call) or type(node.ctx) is ast.Load)
            and node.end_lineno is not None
            and node.end_col_offset is not None
        ):
            eligible = (
                not fixed_subscripts
                or type(node) is not ast.Subscript
                or _literal_index(node.slice)
            )
            yield (lowered, extract_ast_span(node, file)), eligible


def _authored_observations(
    trees: Mapping[ScopeId, ast.Module] | None,
    units: Sequence[ir.IRScopeUnit],
    *,
    guided: bool,
    fixed_subscripts: bool = False,
) -> frozenset[_ObservationSignature]:
    if type(trees) is not transfer_engine.FrontendModuleSources:
        return frozenset()
    operations: Mapping[type[ast.expr], type[ir.IRStmt]] = (
        {ast.Call: ir.IRCallStmt, ast.Attribute: ir.IRLoadAttr, ast.Subscript: ir.IRLoadSubscr}
        if guided
        else {ast.Call: ir.IRCallStmt}
    )
    kinds = frozenset(operations.values())
    lowered = Counter(
        (type(stmt), stmt.span) for unit in units for stmt in unit.stmts if type(stmt) in kinds
    )
    original = _unique_source_operations(
        trees, units, operations, fixed_subscripts=fixed_subscripts
    )
    return frozenset(
        site for site, eligible in original.items() if eligible and lowered.get(site) == 1
    )


def _unique_source_operations(
    trees: transfer_engine.FrontendModuleSources,
    units: Sequence[ir.IRScopeUnit],
    operations: Mapping[type[ast.expr], type[ir.IRStmt]],
    *,
    fixed_subscripts: bool,
) -> dict[_ObservationSignature, bool]:
    original: dict[_ObservationSignature, bool] = {}
    for unit in units:
        if unit.scope_id in trees:
            for site, eligible in _source_operations(
                trees[unit.scope_id], unit.file_path, operations, fixed_subscripts=fixed_subscripts
            ):
                original[site] = eligible and site not in original
    return original


def _source_augmented_attributes(
    trees: transfer_engine.FrontendModuleSources, units: Sequence[ir.IRScopeUnit]
) -> dict[SourceSpan, tuple[SourceSpan, str] | None]:
    targets: dict[SourceSpan, tuple[SourceSpan, str] | None] = {}
    for unit in units:
        if unit.scope_id not in trees:
            continue
        for node in ast.walk(trees[unit.scope_id]):
            if (
                isinstance(node, ast.AugAssign)
                and type(node.target) is ast.Attribute
                and type(node.target.ctx) is ast.Store
            ):
                span = extract_ast_span(node.target, unit.file_path)
                origin = extract_ast_span(node, unit.file_path), node.target.attr
                targets[span] = origin if span not in targets else None
    return targets


def _linked_augmented_read(
    parts: Mapping[_ObservationSignature, _LoweredObservation | None],
    target: SourceSpan,
    assignment: SourceSpan,
    attr: str,
) -> StmtId | None:
    load = parts.get((ir.IRLoadAttr, target))
    update = parts.get((ir_ops.IRAugAssign, assignment))
    store = parts.get((ir.IRStoreAttr, target))
    match load, update, store:
        case (
            (scope, first, ir.IRLoadAttr() as read),
            (update_scope, middle, ir_ops.IRAugAssign() as operation),
            (store_scope, last, ir.IRStoreAttr() as write),
        ) if (
            scope == update_scope == store_scope
            and first < middle < last
            and read.attr_name == write.attr_name == attr
            and read.base_var == write.base_var
            and read.target == operation.base_var
            and operation.target == write.value_var
        ):
            return read.stmt_id
    return None


def _augmented_attribute_observations(
    trees: Mapping[ScopeId, ast.Module] | None, units: Sequence[ir.IRScopeUnit]
) -> set[StmtId]:
    if type(trees) is not transfer_engine.FrontendModuleSources:
        return set()
    targets = _source_augmented_attributes(trees, units)
    if not targets:
        return set()
    assignments = {origin[0] for origin in targets.values() if origin is not None}
    keys: set[_ObservationSignature] = {
        (op, target) for target in targets for op in (ir.IRLoadAttr, ir.IRStoreAttr)
    }
    keys.update((ir_ops.IRAugAssign, assignment) for assignment in assignments)
    parts = _unique_lowered_observations(units, keys)
    return {
        site
        for target, origin in targets.items()
        if origin is not None
        and (site := _linked_augmented_read(parts, target, *origin)) is not None
    }


def _unique_lowered_observations(
    units: Sequence[ir.IRScopeUnit], keys: set[_ObservationSignature]
) -> dict[_ObservationSignature, _LoweredObservation | None]:
    parts: dict[_ObservationSignature, _LoweredObservation | None] = {}
    kinds = {kind for kind, _ in keys}
    for unit in units:
        for position, stmt in enumerate(unit.stmts):
            if type(stmt) in kinds and (key := (type(stmt), stmt.span)) in keys:
                parts[key] = (unit.scope_id, position, stmt) if key not in parts else None
    return parts


def _source_functions(
    trees: transfer_engine.FrontendModuleSources,
    units: Sequence[ir.IRScopeUnit],
    files: set[str],
) -> dict[SourceSpan, ast.FunctionDef | None]:
    if not trees._matches_index({unit.scope_id: unit for unit in units}):
        return {}
    functions: dict[SourceSpan, ast.FunctionDef | None] = {}
    for unit in units:
        if unit.file_path in files and unit.scope_id in trees:
            for node in ast.walk(trees[unit.scope_id]):
                if type(node) is ast.FunctionDef:
                    span = extract_ast_span(node, unit.file_path)
                    functions[span] = node if span not in functions else None
    return functions


def _flat_unpack_targets(
    function: ast.FunctionDef, file: str, wanted: set[SourceSpan]
) -> Iterator[tuple[SourceSpan, _UnpackNames]]:
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            continue
        pending.extend(ast.iter_child_nodes(node))
        match node:
            case ast.Assign(targets=[ast.Tuple(elts=parts, ctx=ast.Store()) as target]) if (
                origin := extract_ast_span(target, file)
            ) in wanted:
                names = tuple(
                    (name.id, extract_ast_span(name, file))
                    for name in parts
                    if type(name) is ast.Name and type(name.ctx) is ast.Store
                )
                if names and len(names) == len(parts):
                    yield origin, names


def _source_unpack_targets(
    trees: transfer_engine.FrontendModuleSources,
    units: Sequence[ir.IRScopeUnit],
    wanted: set[SourceSpan],
) -> dict[tuple[ScopeId, SourceSpan], _UnpackNames | None]:
    functions = _source_functions(trees, units, {span.file_path for span in wanted})
    keys: set[_ObservationSignature] = {(ir.IRFuncDef, span) for span in functions}
    declarations = _unique_lowered_observations(units, keys)
    scopes = {unit.scope_id: unit for unit in units}
    targets: dict[tuple[ScopeId, SourceSpan], _UnpackNames | None] = {}
    for (_, span), lowered in declarations.items():
        function = functions[span]
        match lowered:
            case parent, _, ir.IRFuncDef(target_var=name, child_scope_id=child) if (
                function is not None
                and name == function.name
                and (scope := scopes.get(child)) is not None
                and (
                    scope.kind,
                    scope.parent_scope_id,
                    scope.file_path,
                    scope.qualname.rsplit(".", 1)[-1],
                )
                == (ir.ScopeKind.FUNCTION, parent, span.file_path, name)
            ):
                for origin, names in _flat_unpack_targets(function, scope.file_path, wanted):
                    key = child, origin
                    targets[key] = names if key not in targets else None
    return targets


def _linked_unpack_group(
    following: Sequence[ir.IRStmt],
    call: ir.IRCallStmt,
    names: _UnpackNames,
    writes: Counter[str],
) -> tuple[StmtId, ...]:
    match call:
        case ir.IRCallStmt(
            target=str() as output,
            func_var="$opaque_unpack",
            pos_args=((_, False),),
            kw_args=(),
            generator_body=None,
            subscript_delete=None,
        ) if writes[output] == 1:
            demands = []
            for ordinal, target in enumerate(names):
                start = 3 * ordinal
                match following[start : start + 3]:
                    case (
                        ir.IRAssignConst(lit_kind=ir.LiteralKind.INT) as constant,
                        ir.IRLoadSubscr() as load,
                        ir.IRCopyVar(may_read_unbound=False) as bind,
                    ) if (
                        type(constant.lit_val) is int
                        and constant.lit_val == ordinal
                        and (load.span, load.base_var, load.index_var)
                        == (call.span, output, constant.target)
                        and (bind.target, bind.span, bind.source) == (*target, load.target)
                        and writes[constant.target] == writes[load.target] == 1
                    ):
                        demands.append(load.stmt_id)
                    case _:
                        return ()
            return tuple(demands)
    return ()


def _scope_unpack_observations(
    unit: ir.IRScopeUnit,
    targets: Mapping[tuple[ScopeId, SourceSpan], _UnpackNames | None],
    spans: Counter[SourceSpan],
) -> Iterator[StmtId]:
    calls = [
        (position, stmt)
        for position, stmt in enumerate(unit.stmts)
        if type(stmt) is ir.IRCallStmt and (unit.scope_id, stmt.span) in targets
    ]
    if not calls:
        return
    writes = Counter(var for stmt in unit.stmts for var in ir.stmt_write_vars(stmt))
    for position, stmt in calls:
        names = targets[unit.scope_id, stmt.span]
        if names and spans[stmt.span] == len(names) + 1:
            following = unit.stmts[position + 1 : position + 1 + 3 * len(names)]
            yield from _linked_unpack_group(following, stmt, names, writes)


def _fixed_unpack_observations(
    trees: Mapping[ScopeId, ast.Module] | None,
    units: Sequence[ir.IRScopeUnit],
    requested: Sequence[tuple[ScopeId, ir.IRStmt]],
    authored: frozenset[_ObservationSignature] = frozenset(),
) -> set[StmtId]:
    """Identify compiler unpack reads as demands, leaving the unpack operation native."""
    wanted = {
        stmt.span
        for _, stmt in requested
        if type(stmt) is ir.IRLoadSubscr and (type(stmt), stmt.span) not in authored
    }
    if not wanted or type(trees) is not transfer_engine.FrontendModuleSources:
        return set()
    targets = _source_unpack_targets(trees, units, wanted)
    spans = Counter(
        stmt.span
        for unit in units
        for stmt in unit.stmts
        if type(stmt) in (ir.IRCallStmt, ir.IRLoadSubscr) and stmt.span in wanted
    )
    return {site for unit in units for site in _scope_unpack_observations(unit, targets, spans)}


def _authored_value_call(stmt: ir.IRCallStmt, authored: frozenset[_ObservationSignature]) -> bool:
    return (
        stmt.target is not None
        and stmt.generator_body is None
        and stmt.subscript_delete is None
        and (type(stmt), stmt.span) in authored
    )


def _ordinary_observation(stmt: ir.IRStmt, authored: frozenset[_ObservationSignature]) -> bool:
    if type(stmt) is ir.IRCallStmt:
        return _authored_value_call(stmt, authored)
    return type(stmt) in (ir.IRLoadAttr, ir.IRLoadSubscr)


def _is_guided_observation_site(
    stmt: ir.IRStmt, authored: frozenset[_ObservationSignature], augmented: set[StmtId]
) -> bool:
    if type(stmt) is ir.IRCallStmt:
        return not stmt.func_var.startswith("$opaque_") and _authored_value_call(stmt, authored)
    return (type(stmt), stmt.span) in authored or stmt.stmt_id in augmented


def _observation_owner(
    scope: ScopeId,
    stmt: ir.IRStmt,
    augmented: set[StmtId],
    *,
    wide_calls: bool,
    fixed_subscripts: bool,
    fixed_augmented_loads: bool,
) -> _ObservationOwner:
    authored_augmented = stmt.stmt_id in augmented
    return _ObservationOwner(
        scope,
        type(stmt) is ir.IRLoadAttr and not authored_augmented,
        wide_calls and type(stmt) is ir.IRCallStmt,
        fixed_subscripts and type(stmt) is ir.IRLoadSubscr,
        fixed_augmented_loads and authored_augmented,
    )
