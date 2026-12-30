"""Authenticate source annotations and lexical binding metadata."""

import ast
import sys
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace

from pythonstan.frontend.closure_and_scope_binder import (
    LexicalBindingPlan,
    build_module_lexical_plans,
    resolve_cell_owner_scope,
)
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.graph import cfg_model as cfg
from pythonstan.graph.cfg_model import SourceSpan, StmtId
from pythonstan.tcb_core import ir_nodes as ir


@dataclass(frozen=True, slots=True)
class VariableAnnotationSites:
    """Original annotation addresses retained across ordinary TAC assignments."""

    assigned: Mapping[SourceSpan, ast.AnnAssign]
    bare: Mapping[int, tuple[ast.AnnAssign, ...]]
    setup_suites: Mapping[int, str]
    postponed: bool

    def storage_key(self, scope_line: int, name: str) -> str:
        """Apply CPython's private-name rule using the original class identifier."""
        owner = self.setup_suites.get(scope_line, "").lstrip("_")
        if owner and name.startswith("__") and not name.endswith("__"):
            return f"_{owner}{name}"
        return name


def _source_parents(tree: ast.Module) -> dict[ast.AST, ast.AST]:
    return {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}


def source_variable_annotations(tree: ast.Module, file_path: str) -> VariableAnnotationSites:
    """Index eager suites without treating function-local annotations as executable."""
    annotated = tuple(node for node in ast.walk(tree) if isinstance(node, ast.AnnAssign))
    if not annotated:
        return VariableAnnotationSites({}, {}, {}, False)
    parents = _source_parents(tree)
    assigned: dict[SourceSpan, ast.AnnAssign] = {}
    direct_bare: dict[int, list[ast.AnnAssign]] = defaultdict(list)
    setup_suites: dict[int, str] = {}
    for node in annotated:
        parent = parents[node]
        enclosing = _annotation_suite(parent, parents)
        if enclosing is None:
            continue
        line, owner = (enclosing.lineno, enclosing.name) if isinstance(
            enclosing, ast.ClassDef
        ) else (0, "")
        setup_suites[line] = owner
        if node.value is not None:
            assigned[cfg.extract_ast_span(node, file_path)] = node
        elif parent is enclosing:
            direct_bare[line].append(node)
    return VariableAnnotationSites(
        assigned, {line: tuple(nodes) for line, nodes in direct_bare.items()},
        setup_suites, _postpones_annotations(tree),
    )


def _postpones_annotations(tree: ast.Module) -> bool:
    return any(
        isinstance(stmt, ast.ImportFrom)
        and (stmt.level, stmt.module) == (0, "__future__")
        and any(alias.name == "annotations" for alias in stmt.names)
        for stmt in tree.body
    )


def _annotation_suite(
    parent: ast.AST, parents: Mapping[ast.AST, ast.AST],
) -> ast.ClassDef | ast.Module | None:
    while not isinstance(parent, (ast.ClassDef, ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
        parent = parents[parent]
    return parent if isinstance(parent, ast.ClassDef | ast.Module) else None


def insert_direct_annotations(
    body: list[ast.stmt], annotations: tuple[ast.AnnAssign, ...],
) -> list[ast.stmt]:
    """Restore direct, value-less declarations before their following TAC statement."""
    if not annotations or any(isinstance(stmt, ast.AnnAssign) for stmt in body):
        return body
    statements: list[ast.stmt] = []
    cursor = 0
    for stmt in body:
        while cursor < len(annotations):
            item = annotations[cursor]
            if (item.lineno, item.col_offset) >= (stmt.lineno, stmt.col_offset):
                break
            statements.append(item)
            cursor += 1
        statements.append(stmt)
    statements.extend(annotations[cursor:])
    return statements


def lower_variable_annotation(
    annotation: ast.expr, target: str, file_path: str,
) -> tuple[ast.stmt, ...]:
    """Lower an annotation value without sharing TAC temporaries with its host."""
    store = ast.copy_location(ast.Name(target, ast.Store()), annotation)
    assign = ast.copy_location(ast.Assign([store], annotation), annotation)
    if any(map(_unmodeled_annotation, ast.walk(annotation))):
        helper = ast.copy_location(ast.Name("$opaque_AnnotationExpression", ast.Load()), annotation)
        assign.value = ast.copy_location(ast.Call(helper, [], []), annotation)
    lowered = TACLoweringPass(file_path).lower_module(ast.Module([assign], []))
    for node in ast.walk(lowered):
        if isinstance(node, ast.Name) and node.id.startswith("$tmp_"):
            node.id = f"{target}_{node.id}"
    return tuple(lowered.body)


_UNMODELED_ANNOTATION_NODES = (
    ast.Dict,
    ast.DictComp,
    ast.GeneratorExp,
    ast.Lambda,
    ast.ListComp,
    ast.NamedExpr,
    ast.SetComp,
    ast.Starred,
)


def _unmodeled_annotation(node: ast.AST) -> bool:
    return (
        isinstance(node, _UNMODELED_ANNOTATION_NODES)
        or (isinstance(node, ast.keyword) and node.arg is None)
        or (
            isinstance(node, ast.Call)
            and not all(isinstance(arg, ast.Name | ast.Constant) for arg in (
                *node.args, *(keyword.value for keyword in node.keywords)
            ))
        )
    )


_Locate = Callable[[ast.AST], tuple[StmtId, SourceSpan]]


def source_ordered_reads(tree: ast.Module) -> frozenset[tuple[int, int, str]]:
    """Locate source-name loads captured before an augmented RHS or call arguments."""
    reads = set()
    for node in ast.walk(tree):
        match node:
            case ast.AugAssign(target=ast.Name() as name) | ast.Call(func=ast.Name() as name):
                reads.add((name.lineno, name.col_offset, name.id))
    return frozenset(reads)


@dataclass(frozen=True, slots=True)
class ScopeClosureInfo:
    """Local, global, cell and free names reported for a lexical scope."""

    qualname: str
    local_vars: frozenset[str]
    global_vars: frozenset[str]
    cell_vars: frozenset[str]
    free_vars: frozenset[str]
    source_line: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class _PlannedClosure(ScopeClosureInfo):
    plan: LexicalBindingPlan


LexicalScopeSite = tuple[str, int, ir.ScopeKind]


def qualified_scope_name(parent: str, is_function: bool, name: str) -> str:
    """Match the compiler qualified name for a nested named scope."""
    sep = ".<locals>." if is_function else "."
    return name if parent == "<module>" else f"{parent}{sep}{name}"


def _compatibility_closures(scopes: Sequence[LexicalBindingPlan]) -> dict[str, ScopeClosureInfo]:
    held: dict[cfg.ScopeId, set[str]] = defaultdict(set)
    for scope in scopes:
        if scope.source_parent_scope is not None:
            held[scope.source_parent_scope].update(scope.symbol_free_vars)
    seen: dict[cfg.ScopeId, tuple[str, LexicalBindingPlan]] = {}
    result: dict[str, ScopeClosureInfo] = {}
    for scope in scopes:
        parent_id = scope.source_parent_scope
        qualname = "<module>"
        if parent_id is not None:
            parent_name, parent = seen[parent_id]
            qualname = qualified_scope_name(
                parent_name, parent.source_kind == "function", scope.source_name
            )
            # The original API flattened the compiler's singular 3.12 wrapper.
            if (
                sys.version_info < (3, 13)
                and parent.source_kind == "type parameter"
                and parent.source_name == scope.source_name
            ):
                qualname = parent_name
        seen[scope.scope_id] = qualname, scope
        local = scope.local_vars
        owners = frozenset({"__class__"}) if scope.source_kind == "class" else local
        cells = owners.intersection(held[scope.scope_id])
        result[qualname] = ScopeClosureInfo(
            qualname, local, scope.global_vars, cells, scope.symbol_free_vars, scope.source_line
        )
    return result


def compute_lexical_closures(
    source_code: str, file_path: str, *, tree: ast.Module | None = None
) -> dict[str, ScopeClosureInfo]:
    """Read compiler bindings using the historic names or declaration-qualified names."""
    plans = build_module_lexical_plans(
        "<module>", tree, source_text=source_code, filename=file_path
    )
    if tree is None:
        return _compatibility_closures(tuple(plans.values()))
    result: dict[str, ScopeClosureInfo] = {}
    for qualname, plan in plans.items():
        parts = [part.partition("#")[0] for part in qualname.split(".")]
        if plan.source_kind not in ("module", "class", "function") or "<type_parameters>" in parts:
            continue
        name = ".".join(parts[1:]) or "<module>"
        variables = (plan.local_vars, plan.global_vars, plan.cell_vars, plan.symbol_free_vars)
        result[qualname] = _PlannedClosure(name, *variables, plan.source_line, plan=plan)
    return result


def source_lexical_closures(
    tree: ast.Module, source_code: str, file_path: str
) -> dict[LexicalScopeSite, ScopeClosureInfo]:
    """Index the distinct declarations used to emit IR scopes."""
    closures = compute_lexical_closures(source_code, file_path, tree=tree)
    return {
        (scope.qualname, scope.source_line, ir.ScopeKind(scope.plan.source_kind)): scope
        for scope in closures.values()
        if isinstance(scope, _PlannedClosure)
    }


_SOURCE_SCOPES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Lambda,
    ast.GeneratorExp,
    ast.ListComp,
    ast.DictComp,
    ast.SetComp,
)
_EAGER_EXPRESSION = (
    ast.Name,
    ast.Constant,
    ast.Attribute,
    ast.Subscript,
    ast.Slice,
    ast.Tuple,
    ast.UnaryOp,
    ast.BinOp,
    ast.Compare,
    ast.Call,
)
_FRAME_NAMES = frozenset(("super", "__class__", "__classdict__", "locals", "vars", "eval", "exec"))


def _eager_plain_name(name: str) -> bool:
    return name not in _FRAME_NAMES and (not name.startswith("__") or name.endswith("__"))


def _eager_expr_part(node: ast.AST) -> bool:
    match node:
        case ast.Attribute(attr="__class__"):
            return True
        case ast.Name(id=name) | ast.Attribute(attr=name) | ast.keyword(arg=name):
            return name is None or _eager_plain_name(name)
        case ast.Call(keywords=keywords):
            return _eager_call_keywords(keywords)
        case ast.Compare(ops=[_]):
            return True
        case ast.Compare():
            return False
        case ast.JoinedStr() | ast.FormattedValue(conversion=-1, format_spec=None):
            return True
        case ast.Constant(value=value):
            return isinstance(value, (int, float, str, bytes, type(None)))
    return not isinstance(node, ast.expr) or isinstance(node, _EAGER_EXPRESSION)


def _eager_call_keywords(keywords: Sequence[ast.keyword]) -> bool:
    # A sole mapping is expanded by the call before any later keyword can run.
    return len(keywords) == 1 or all(keyword.arg is not None for keyword in keywords)


def _eager_expression(node: ast.expr) -> bool:
    return all(map(_eager_expr_part, ast.walk(node)))


def _nearest_source_scope(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> ast.AST | None:
    while (parent := parents.get(node)) is not None:
        if isinstance(parent, (ast.Module, *_SOURCE_SCOPES)):
            return parent
        node = parent
    return None


def _eager_source_owner(
    node: ast.AST, parents: Mapping[ast.AST, ast.AST]
) -> ast.FunctionDef | ast.Module | None:
    owner = _nearest_source_scope(node, parents)
    return owner if isinstance(owner, ast.FunctionDef | ast.Module) else None


def _deferred_atomic(node: ast.expr) -> bool:
    return isinstance(node, ast.Name) or (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float, str, bytes, type(None)))
    )


def is_lowered_comprehension(node: ast.AST) -> bool:
    """Recognize an internal helper name that cannot occur in parsed Python source."""
    return (
        isinstance(node, ast.FunctionDef)
        and node.name.startswith("$tmp_")
        and node.name.endswith("_listcomp")
    )


def _direct_comprehensions(body: Sequence[ast.stmt]) -> Iterator[ast.FunctionDef]:
    pending: list[ast.AST] = list(reversed(body))
    while pending:
        node = pending.pop()
        if isinstance(node, ast.FunctionDef) and is_lowered_comprehension(node):
            yield node
        elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            pending.extend(reversed(list(ast.iter_child_nodes(node))))


def _comprehension_scope(owner: ScopeClosureInfo, node: ast.FunctionDef) -> ScopeClosureInfo:
    names = [part for part in ast.walk(node) if isinstance(part, ast.Name)]
    local = {arg.arg for arg in node.args.args}
    local.update(part.id for part in names if isinstance(part.ctx, ast.Store))
    external = frozenset(part.id for part in names if isinstance(part.ctx, ast.Load)) - local
    captured = external & (owner.local_vars | owner.free_vars)
    name = qualified_scope_name(owner.qualname, True, node.name)
    return ScopeClosureInfo(
        name, frozenset(local), external - captured, frozenset(), captured, node.lineno
    )


def bind_lowered_comprehensions(
    owner: ScopeClosureInfo,
    body: Sequence[ast.stmt],
    closures: dict[LexicalScopeSite, ScopeClosureInfo],
) -> ScopeClosureInfo:
    """Allocate host cells for the explicitly isolated iteration scopes."""
    cells = set(owner.cell_vars)
    for definition in _direct_comprehensions(body):
        child = _comprehension_scope(owner, definition)
        closures[child.qualname, child.source_line, ir.ScopeKind.FUNCTION] = child
        cells.update(child.free_vars & owner.local_vars)
    return replace(owner, cell_vars=frozenset(cells)) if cells != owner.cell_vars else owner


def scope_cells(
    scope: ScopeClosureInfo,
    inherited: Mapping[str, cfg.CellId],
    source_cells: dict[tuple[cfg.ScopeId, str], cfg.CellId],
    start: int,
) -> tuple[dict[str, cfg.CellId], tuple[tuple[str, cfg.CellId], ...]]:
    """Allocate closure cells and reference only real compiler-reported free names."""
    owned = {name: cfg.CellId(start + i) for i, name in enumerate(sorted(scope.cell_vars))}
    if not isinstance(scope, _PlannedClosure):
        return owned, tuple(
            (name, inherited[name]) for name in sorted(scope.free_vars) if name in inherited
        )
    plan = scope.plan
    source_cells.update({(plan.scope_id, name): cell for name, cell in owned.items()})
    free = []
    for name in sorted(scope.free_vars):
        origin = resolve_cell_owner_scope(plan, name)
        if origin is not None and (cell := source_cells.get((origin, name))) is not None:
            free.append((name, cell))
    return owned, tuple(free)
