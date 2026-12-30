"""Select entire backward-reachable methods within a bounded analysis slice."""

from __future__ import annotations

import ast
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from pythonstan.graph.cfg_model import (
    BlockId,
    ControlFlowGraph,
    LoopReplayUnavailable as LoopReplayUnavailable,
    ScopeId,
    StmtId,
    natural_loop_members as natural_loop_members,
)
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine.lexical_class_bindings import extended_lexical_function_bindings
from pythonstan.tcb_core.protocols import PointsToGraphView, SymbolIndexView

_SCOPED_SLOTS = frozenset((ids.SlotKind.VAR, ids.SlotKind.PARAM, ids.SlotKind.RET))
_AnchorSnapshot = Callable[[], Mapping[StmtId, ScopeId] | None]


@dataclass(frozen=True, slots=True)
class BackwardSlice:
    """Identify complete scopes and open boundary slots selected for refinement."""

    root_query_stmt: StmtId
    root_scope_id: ScopeId
    included_scopes: tuple[ScopeId, ...]
    entry_scopes: tuple[ScopeId, ...]
    is_truncated: bool
    truncated_boundary_slots: tuple[ids.SlotId, ...]
    total_ir_stmts: int
    intra_method_cone: frozenset[StmtId] = frozenset()


def _scope_name(scope: ir.IRScopeUnit) -> str:
    return scope.qualname.removeprefix(scope.module_qualname + ".")


def _top_level_value(node: ast.stmt) -> ast.expr | None:
    match node:
        case ast.Expr(value=value) | ast.Assign(targets=[ast.Name()], value=value):
            return value
    return None


def _omitted_effect(node: ast.AST) -> bool:
    if isinstance(node, ast.arg):
        return node.annotation is not None
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        return bool(
            node.decorator_list
            or node.returns
            or getattr(node, "type_params", ())
            or node.args.defaults
            or any(node.args.kw_defaults)
        )
    return isinstance(node, ast.AnnAssign | getattr(ast, "TypeAlias", ast.AnnAssign))


def _pristine_source(tree: ast.Module) -> bool:
    return not any(_omitted_effect(node) for node in ast.walk(tree)) and all(
        isinstance(node, ast.FunctionDef | ast.Pass)
        or isinstance(_top_level_value(node), ast.Constant)
        for node in tree.body[:-1]
    )


def _definition_atom(
    stmt: ir.IRFuncDef,
    module: ir.IRScopeUnit,
    symbols: SymbolIndexView,
    intern: ids.SessionInternTable,
) -> ids.AtomId | None:
    if any((stmt.is_async, stmt.is_coroutine, stmt.decorator_vars)):
        return None
    child = symbols.get_scope_unit(stmt.child_scope_id)
    qualified = f"{module.module_qualname}.{stmt.target_var}"
    if child.parent_scope_id != module.scope_id or child.qualname != qualified:
        return None
    atom = symbols.resolve_qualname(qualified)
    if atom is None:
        return None
    descriptor = intern.get_atom(atom)
    canonical = descriptor.kind is ids.AtomKind.FUNCTION and descriptor.qualname == qualified
    return atom if canonical else None


def _lexical_preamble(
    module: ir.IRScopeUnit, symbols: SymbolIndexView, intern: ids.SessionInternTable
) -> tuple[dict[str, tuple[ScopeId, ids.AtomId]], set[str]] | None:
    bindings: dict[str, tuple[ScopeId, ids.AtomId]] = {}
    literals: set[str] = set()
    for stmt in module.stmts[:-1]:
        if isinstance(stmt, ir.IRAssignConst) and stmt.target not in (bindings.keys() | literals):
            literals.add(stmt.target)
        elif isinstance(stmt, ir.IRFuncDef):
            name = stmt.target_var
            atom = _definition_atom(stmt, module, symbols, intern)
            if atom is None or name in bindings or name in literals:
                return None
            bindings[name] = stmt.child_scope_id, atom
        else:
            return None
    return bindings, literals


def _root_invocation(
    module: ir.IRScopeUnit, root: ir.IRScopeUnit, tree: ast.Module
) -> ir.IRCallStmt | None:
    if not tree.body or not module.stmts:
        return None
    source = _top_level_value(tree.body[-1])
    call = module.stmts[-1]
    if not isinstance(call, ir.IRCallStmt) or not isinstance(source, ast.Call):
        return None
    if not isinstance(source.func, ast.Name) or source.keywords or call.kw_args:
        return None
    if any(not isinstance(arg, ast.Constant | ast.Name) for arg in source.args):
        return None
    name = _scope_name(root)
    if (source.func.id, source.lineno) != (name, call.span.start_line) or call.func_var != name:
        return None
    return call


def _literal_actuals(root: ir.IRScopeUnit, call: ir.IRCallStmt, names: set[str]) -> bool:
    signature = root.param_sig
    if signature is None or signature.kwonly_params:
        return False
    expected = len(signature.posonly_params) + len(signature.pos_or_kw_params)
    return len(call.pos_args) == expected and all(
        not star and arg in names for arg, star in call.pos_args
    )


def _sole_module(module: ir.IRScopeUnit, symbols: SymbolIndexView) -> bool:
    units = (symbols.get_scope_unit(sid) for sid in symbols.scope_ids_in_project())
    modules = [unit.scope_id for unit in units if unit.kind is ir.ScopeKind.MODULE]
    return modules == [module.scope_id]


def initialized_lexical_function_bindings(
    root_scope: ScopeId,
    sym_index: SymbolIndexView,
    intern: ids.SessionInternTable,
    *,
    module_tree: ast.Module | None = None,
) -> dict[tuple[str, str], ids.AtomId]:
    """Prove definition identities at the sole root call or untampered package module."""
    root = sym_index.get_scope_unit(root_scope)
    if module_tree is None or root.parent_scope_id is None:
        return {}
    module = sym_index.get_scope_unit(root.parent_scope_id)
    call = _root_invocation(module, root, module_tree) if _sole_module(module, sym_index) else None
    if call is not None and _pristine_source(module_tree) and (pre := _lexical_preamble(module, sym_index, intern)) is not None:
        bindings, literals = pre
        if (br := bindings.get(call.func_var)) is not None and br[0] == root_scope and call.target not in bindings and _literal_actuals(root, call, literals):
            return {(module.qualname, name): atom for name, (_, atom) in bindings.items()}
    return extended_lexical_function_bindings(root, module, sym_index, intern, module_tree)


def _import_name(scope: ir.IRScopeUnit, stmt: ir.IRImportStmt) -> str:
    module = stmt.module_qualname
    if stmt.relative_level:
        parts = scope.module_qualname.split(".")
        drop = stmt.relative_level - int(scope.file_path.rsplit("/", 1)[-1] == "__init__.py")
        parent = ".".join(parts[: max(0, len(parts) - drop)])
        module = ".".join(part for part in (parent, module) if part)
    return module if stmt.imported_symbol is None else f"{module}:{stmt.imported_symbol}"


class ASTDirectGraphView(PointsToGraphView):
    """Expose direct static bindings while leaving each slot and caller relation open."""

    def __init__(self, sym_index: SymbolIndexView, intern: ids.SessionInternTable) -> None:
        """Bind the standalone view to one project's symbols and interned slots."""
        self._symbols = sym_index
        self._intern = intern
        self._callers: dict[ScopeId, tuple[tuple[ScopeId, StmtId], ...]] | None = None

    def _resolve(self, scope: ir.IRScopeUnit, name: str) -> ids.AtomId | None:
        for stmt in scope.stmts:
            if isinstance(stmt, ir.IRImportStmt) and stmt.target_var == name:
                return self._symbols.resolve_qualname(_import_name(scope, stmt))
        prefix = scope.module_qualname + ":"
        if scope.kind is not ir.ScopeKind.MODULE and name in scope.local_vars:
            return self._symbols.resolve_qualname(f"{prefix}{_scope_name(scope)}.{name}")
        return self._symbols.resolve_qualname(prefix + name)

    def get_slot_val(self, slot: ids.SlotId) -> ProductLatticeVal:
        """Return any direct binding together with a conservative open port."""
        desc = self._intern.get_slot(slot)
        site = StmtId(desc.owner_id) if desc.kind is ids.SlotKind.PRODUCER_ANCHOR else StmtId(0)
        port = self._intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, site))
        opened = ProductLatticeVal.from_open_port(port)
        if desc.kind is not ids.SlotKind.VAR:
            return opened
        scope = self._symbols.get_scope_unit(ScopeId(desc.owner_id))
        bound = self._resolve(scope, desc.key_label)
        if bound is None:
            return opened
        return ProductLatticeVal(v_exact=opened.v_exact.add(bound), omega_open=opened.omega_open)

    def incoming_producers(self, slot: ids.SlotId) -> tuple[ids.SlotId, ...]:
        """Collect statement anchors for syntactic assignments to a scoped slot."""
        desc = self._intern.get_slot(slot)
        if desc.kind not in _SCOPED_SLOTS:
            return ()
        scope = self._symbols.get_scope_unit(ScopeId(desc.owner_id))
        return tuple(
            self._intern.intern_slot(ids.make_anchor_slot_desc(stmt.stmt_id))
            for stmt in scope.stmts
            if desc.key_label in ir.stmt_write_vars(stmt)
            or (desc.kind is ids.SlotKind.RET and isinstance(stmt, ir.IRReturnStmt))
        )

    def callers_of_scope(self, scope_id: ScopeId) -> tuple[tuple[ScopeId, StmtId], ...]:
        """Return syntactically direct callsites without assuming caller completeness."""
        if self._callers is None:
            self._callers = self._index_callers()
        return self._callers.get(scope_id, ())

    def _index_callers(self) -> dict[ScopeId, tuple[tuple[ScopeId, StmtId], ...]]:
        scopes = tuple(
            self._symbols.get_scope_unit(s) for s in self._symbols.scope_ids_in_project()
        )
        targets: dict[ids.AtomId, list[ScopeId]] = {}
        for scope in scopes:
            atom = self._symbols.resolve_qualname(f"{scope.module_qualname}:{_scope_name(scope)}")
            if atom is not None:
                targets.setdefault(atom, []).append(scope.scope_id)
        callers: dict[ScopeId, list[tuple[ScopeId, StmtId]]] = {}
        for scope in scopes:
            for stmt in scope.stmts:
                if isinstance(stmt, ir.IRCallStmt):
                    atom = self._resolve(scope, stmt.func_var)
                    if atom is not None:
                        for target in targets.get(atom, ()):
                            callers.setdefault(target, []).append((scope.scope_id, stmt.stmt_id))
        return {scope: tuple(sorted(set(sites))) for scope, sites in callers.items()}

    def is_all_callers_closed(self, scope_id: ScopeId) -> bool:
        """Return false because static direct calls provide an incomplete caller set."""
        return False


class _SlotOwners:
    def __init__(
        self,
        intern: ids.SessionInternTable,
        symbols: SymbolIndexView,
        anchor_snapshot: _AnchorSnapshot | None,
    ) -> None:
        self._intern = intern
        self._symbols = symbols
        self._anchor_snapshot = anchor_snapshot
        self._anchors: Mapping[StmtId, ScopeId] | None = None

    def allocation_inputs(self, slot: ids.SlotId) -> set[ids.SlotId]:
        """Keep aggregate operands that a points-to allocation fact does not record."""
        desc = self._intern.get_slot(slot)
        if desc.kind is not ids.SlotKind.VAR:
            return set()
        scope = self._symbols.get_scope_unit(ScopeId(desc.owner_id))
        return {
            self._intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, name))
            for stmt in scope.stmts
            if isinstance(stmt, ir.IRAllocObj) and stmt.target == desc.key_label
            for name in ir.stmt_read_vars(stmt)
        }

    def lookup(self, slot: ids.SlotId) -> ScopeId | None:
        desc = self._intern.get_slot(slot)
        if desc.kind in _SCOPED_SLOTS:
            return ScopeId(desc.owner_id)
        if desc.kind not in (ids.SlotKind.PRODUCER_ANCHOR, ids.SlotKind.VERSIONED_PROD):
            return None
        if self._anchors is None and self._anchor_snapshot is not None:
            self._anchors = self._anchor_snapshot()
        if self._anchors is None:
            self._anchors = {
                stmt.stmt_id: scope_id
                for scope_id in self._symbols.scope_ids_in_project()
                for stmt in self._symbols.get_scope_unit(scope_id).stmts
            }
        return self._anchors.get(StmtId(desc.owner_id))


class MethodSafeBackwardSlicer:
    """Select complete scopes by traversing backwards across calls and producers."""

    _native_symbols: SymbolIndexView | None = None
    _anchor_snapshot: _AnchorSnapshot | None = None

    def __init__(
        self, symbols: SymbolIndexView | None = None, anchor_snapshot: _AnchorSnapshot | None = None
    ) -> None:
        """Accept an optional read-only statement snapshot for one exact symbol index."""
        self._native_symbols = symbols
        self._anchor_snapshot = anchor_snapshot

    def _snapshot_for(self, symbols: SymbolIndexView) -> _AnchorSnapshot | None:
        return self._anchor_snapshot if self._native_symbols is symbols else None

    def extract_slice(
        self,
        root_scope: ScopeId,
        root_stmt: StmtId,
        target_slot: ids.SlotId,
        sym_index: SymbolIndexView,
        pt_view: PointsToGraphView,
        intern: ids.SessionInternTable,
        max_funcs: int = 25,
        max_stmts: int = 4000,
    ) -> BackwardSlice:
        """Stop expansion at the first whole-scope budget boundary."""
        if max_funcs <= 0 or max_stmts < 0:
            raise ValueError("Slice budgets require positive scopes and nonnegative statements")
        owners = _SlotOwners(intern, sym_index, self._snapshot_for(sym_index))
        pending: deque[tuple[ScopeId | None, ids.SlotId]] = deque([(root_scope, target_slot)])
        included: dict[ScopeId, tuple[tuple[ScopeId, StmtId], ...]] = {}
        seen_slots: set[ids.SlotId] = set()
        boundary: tuple[ids.SlotId, ...] = ()
        total = 0
        while pending:
            scope, slot = pending.popleft()
            if scope is not None and scope not in included:
                size = len(sym_index.get_scope_unit(scope).stmts)
                if len(included) == max_funcs or total + size > max_stmts:
                    boundary = tuple(sorted({target_slot, slot, *(item[1] for item in pending)}))
                    break
                total += size
                callers = tuple(sorted(pt_view.callers_of_scope(scope)))
                included[scope] = callers
                pending.extend(
                    (caller, intern.intern_slot(ids.make_anchor_slot_desc(stmt)))
                    for caller, stmt in callers
                )
            if slot in seen_slots:
                continue
            seen_slots.add(slot)
            producers = owners.allocation_inputs(slot).union(pt_view.incoming_producers(slot))
            pending.extend((owners.lookup(producer), producer) for producer in sorted(producers))
        entries = _slice_entries(included, pt_view, root_scope)
        cone = _single_method_cone(
            max_funcs, root_scope in included, root_scope, root_stmt, sym_index
        )
        return BackwardSlice(
            root_stmt, root_scope, tuple(included), entries, bool(boundary), boundary, total, cone
        )


def _single_method_cone(
    max_funcs: int, root_included: bool, root: ScopeId, stmt: StmtId, symbols: SymbolIndexView
) -> frozenset[StmtId]:
    if max_funcs != 1 or not root_included:
        return frozenset()
    return extract_intra_method_cone(symbols.get_cfg(root), symbols.get_scope_unit(root), stmt)


def _slice_entries(
    included: dict[ScopeId, tuple[tuple[ScopeId, StmtId], ...]],
    pt_view: PointsToGraphView,
    root: ScopeId,
) -> tuple[ScopeId, ...]:
    entries = sorted(
        scope
        for scope, callers in included.items()
        if not callers
        or not pt_view.is_all_callers_closed(scope)
        or any(caller not in included for caller, _ in callers)
    )
    return tuple(entries) if entries or root not in included else (root,)


def _relevant(stmt: ir.IRStmt, needs: set[str]) -> bool:
    if isinstance(stmt, ir.IRJumpCond):
        return True
    if isinstance(stmt, (ir.IRStoreAttr, ir.IRStoreSubscr)):
        return stmt.base_var in needs
    if isinstance(stmt, ir.IRCallStmt) and not needs.isdisjoint(ir.stmt_read_vars(stmt)):
        return True
    return not needs.isdisjoint(ir.stmt_write_vars(stmt))


def extract_intra_method_cone(
    cfg: ControlFlowGraph, scope: ir.IRScopeUnit, target_stmt: StmtId
) -> frozenset[StmtId]:
    """Collect conservative control and data predecessors for telemetry only."""
    instructions = {stmt.stmt_id: stmt for stmt in scope.stmts}
    for block in cfg.blocks:
        if target_stmt in block.stmts and target_stmt in instructions:
            return _backward_cone(cfg, instructions, block.block_id, target_stmt)
    return frozenset()


def _backward_cone(
    cfg: ControlFlowGraph, instructions: dict[StmtId, ir.IRStmt], block: BlockId, target: StmtId
) -> frozenset[StmtId]:
    stop = cfg.get_block(block).stmts.index(target)
    initial_reads = set(ir.stmt_read_vars(instructions[target]))
    pending = deque([(block, stop, initial_reads)])
    reached: dict[tuple[BlockId, int], set[str]] = {}
    cone = {target}
    while pending:
        block, stop, needs = pending.popleft()
        key = (block, stop)
        if key in reached and needs.issubset(reached[key]):
            continue
        needs = reached.setdefault(key, set()).union(needs)
        reached[key] = set(needs)
        for stmt_id in reversed(cfg.get_block(block).stmts[:stop]):
            stmt = instructions[stmt_id]
            if _relevant(stmt, needs):
                cone.add(stmt_id)
                needs.difference_update(ir.stmt_write_vars(stmt))
                needs.update(ir.stmt_read_vars(stmt))
        for edge in cfg.preds(block):
            incoming = set(needs)
            if edge.guard_var is not None:
                incoming.add(edge.guard_var)
            pending.append((edge.src, len(cfg.get_block(edge.src).stmts), incoming))
    return frozenset(cone)
