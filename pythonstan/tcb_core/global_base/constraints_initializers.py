"""Prove source initializers, class namespace evidence, and large constant container folding."""

from __future__ import annotations

import ast
from collections import Counter, deque
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from sys import stdlib_module_names
from typing import Final

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.solver_invalidation import ActiveEdge
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer, ProductLatticeVal

LARGE_CONSTANT_LITERAL_THRESHOLD: Final[int] = 1_000
_NAMESPACE_ACCESS = frozenset({"__builtins__", "__import__", "eval", "exec", "globals", "locals"})
_BUILTINS_MODULES = frozenset({"builtins", "__builtin__"})
_INITIALIZER_IMPORTS = frozenset({"sys", "os", "signal", "json", "threading"})
_INITIALIZER_REFLECTION = _NAMESPACE_ACCESS | {"setattr", "delattr", "vars"}
_INITIALIZER_ATTR_REFLECTION = frozenset({"__dict__", "__globals__", "f_builtins", "f_globals", "f_locals", "_getframe", "modules"})
_INITIALIZER_NAMES = frozenset({"TypeError", "object"})
_NAMESPACE_SOURCE_REFLECTION = _INITIALIZER_REFLECTION | _INITIALIZER_ATTR_REFLECTION | {
    "getattr", "hasattr", "attrgetter", "methodcaller", "__getattribute__", "__getattr__",
    "__setattr__", "__delattr__", "__set_name__", "__subclasses__",
}
_AstContainer = ast.List | ast.Set | ast.Tuple | ast.Dict
_PreservedItem = ast.expr | tuple[ast.expr | None, ast.expr] | str | tuple[str, str]

@dataclass(frozen=True, slots=True)
class ConstantContainerFoldResult:
    """Quotient-normalized constant payload and preserved non-constant container entries."""
    quotient_val: ProductLatticeVal
    folded_constant_count: int
    preserved_items: tuple[_PreservedItem, ...]

def _intern_constant_value(value: object, intern: ids.SessionInternTable) -> ids.AtomId | None:
    if value is None:
        return ids.NONE_ATOM_ID
    if isinstance(value, bool):
        return ids.TRUE_ATOM_ID if value else ids.FALSE_ATOM_ID
    if isinstance(value, float):
        return intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_FLOAT, repr(value), class_qualname="builtins.float"))
    kind = ids.AtomKind.CONST_INT if isinstance(value, int) else ids.AtomKind.CONST_STR if isinstance(value, str) else ids.AtomKind.CONST_BYTES if isinstance(value, bytes) else None
    return intern.intern_atom(ids.AtomDescriptor(kind, repr(value), const_val=value)) if kind else None

def _partition_ast_container(node: _AstContainer, intern: ids.SessionInternTable) -> tuple[list[ids.AtomId], list[_PreservedItem]]:
    atoms, preserved = list[ids.AtomId](), list[_PreservedItem]()
    if isinstance(node, ast.Dict):
        for key, val in zip(node.keys, node.values, strict=True):
            aid = _intern_constant_value(val.value, intern) if isinstance(val, ast.Constant) else None
            if key is not None and isinstance(key, ast.Constant) and aid is not None:
                atoms.append(aid)
            else:
                preserved.append((key, val))
        return atoms, preserved
    for elt in node.elts:
        aid = _intern_constant_value(elt.value, intern) if isinstance(elt, ast.Constant) else None
        atoms.append(aid) if aid is not None else preserved.append(elt)
    return atoms, preserved

def _partition_ir_container(
    stmt: ir.IRAllocObj, consts: Mapping[str, ir.IRAssignConst], intern: ids.SessionInternTable,
) -> tuple[list[ids.AtomId], list[_PreservedItem], list[str]]:
    atoms, preserved, folded_vars = list[ids.AtomId](), list[_PreservedItem](), list[str]()
    is_dict = stmt.alloc_kind == "dict" and len(stmt.key_vars) == len(stmt.elem_vars)
    for idx, elem in enumerate(stmt.elem_vars):
        c_val, k_var = consts.get(elem), (stmt.key_vars[idx] if is_dict else None)
        key_ok = not is_dict or (k_var is not None and k_var in consts)
        aid = _intern_constant_value(c_val.lit_val, intern) if (c_val and key_ok) else None
        if aid is not None:
            atoms.append(aid)
            folded_vars.append(elem)
        else:
            preserved.append((k_var or "*", elem) if is_dict else elem)
    return atoms, preserved, folded_vars

def fold_constant_container_literal(
    container: _AstContainer | tuple[ir.IRAllocObj, Mapping[str, ir.IRAssignConst]],
    intern: ids.SessionInternTable, norm: ConstantQuotientNormalizer, *, threshold: int = LARGE_CONSTANT_LITERAL_THRESHOLD,
) -> ConstantContainerFoldResult | None:
    """Fold >threshold pure ast.Constant elements via ConstantQuotientNormalizer without dropping non-constants."""
    if isinstance(container, tuple):
        atoms, preserved, _ = _partition_ir_container(container[0], container[1], intern)
    else:
        atoms, preserved = _partition_ast_container(container, intern)
    if len(atoms) <= threshold:
        return None
    quotient = ProductLatticeVal(v_exact=norm.normalize_atoms(bitset_from_ints(atoms)))
    return ConstantContainerFoldResult(quotient, len(atoms), tuple(preserved))

def _alloc_owner_atom(scope: ir.IRScopeUnit, stmt: ir.IRAllocObj, intern: ids.SessionInternTable) -> ids.AtomId:
    prefix = (
        scope.module_qualname if scope.kind is ir.ScopeKind.MODULE
        else scope.qualname if scope.qualname.startswith(f"{scope.module_qualname}.")
        else f"{scope.module_qualname}.{scope.qualname}"
    )
    return intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, f"{prefix}:{stmt.stmt_id}", stmt.stmt_id, f"builtins.{stmt.alloc_kind}"))

def _collect_settled_const_slots(
    scope_id: ScopeId, owner: ids.AtomId, folded_vars: Sequence[str], intern: ids.SessionInternTable,
    out_edges: Mapping[ids.SlotId, Sequence[ActiveEdge]], incoming: Mapping[ids.SlotId, Mapping[ids.SlotId, int]], pruned: set[ids.SlotId],
) -> None:
    slot_count = intern.slot_count()
    for var_name in folded_vars:
        if var_name.startswith("$"):
            slot = intern.intern_slot(ids.make_var_slot_desc(scope_id, var_name))
            edges = out_edges.get(slot, ())
            if not incoming.get(slot) and edges and all(0 <= e.dst < slot_count and intern.get_slot(e.dst).owner_id == owner for e in edges):
                pruned.add(slot)
                pruned.update(e.dst for e in edges if not out_edges.get(e.dst))

def _fold_scope_containers(
    scope: ir.IRScopeUnit, intern: ids.SessionInternTable, norm: ConstantQuotientNormalizer,
    vals: dict[ids.SlotId, ProductLatticeVal], out_edges: Mapping[ids.SlotId, Sequence[ActiveEdge]],
    incoming: Mapping[ids.SlotId, Mapping[ids.SlotId, int]], pruned: set[ids.SlotId], threshold: int,
) -> None:
    consts: dict[str, ir.IRAssignConst] | None = None
    for stmt in scope.stmts:
        if not isinstance(stmt, ir.IRAllocObj) or len(stmt.elem_vars) <= threshold:
            continue
        if consts is None:
            counts = Counter(name for s in scope.stmts for name in ir.stmt_write_vars(s))
            consts = {s.target: s for s in scope.stmts if isinstance(s, ir.IRAssignConst) and counts[s.target] == 1}
        folded = fold_constant_container_literal((stmt, consts), intern, norm, threshold=threshold)
        if folded is not None:
            owner = _alloc_owner_atom(scope, stmt, intern)
            wildcard = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.FIELD_ANY, owner, "*"))
            vals[wildcard] = vals.get(wildcard, ProductLatticeVal.bottom()).join(folded.quotient_val, norm)
            _, _, folded_vars = _partition_ir_container(stmt, consts, intern)
            _collect_settled_const_slots(scope.scope_id, owner, folded_vars, intern, out_edges, incoming, pruned)

def fold_large_constant_containers(
    scopes: Mapping[ScopeId, ir.IRScopeUnit], intern: ids.SessionInternTable, norm: ConstantQuotientNormalizer,
    vals: dict[ids.SlotId, ProductLatticeVal], out_edges: Mapping[ids.SlotId, Sequence[ActiveEdge]],
    incoming: Mapping[ids.SlotId, Mapping[ids.SlotId, int]], worklist: deque[ids.SlotId], in_queue: set[ids.SlotId],
    *, threshold: int = LARGE_CONSTANT_LITERAL_THRESHOLD,
) -> int:
    """Collapse pre-replayed pure-constant literal slots on >threshold containers before wave solving."""
    pruned: set[ids.SlotId] = set()
    for scope in scopes.values():
        if len(scope.stmts) > threshold:
            _fold_scope_containers(scope, intern, norm, vals, out_edges, incoming, pruned, threshold)
    if not pruned:
        return 0
    in_queue.difference_update(pruned)
    kept = [slot for slot in worklist if slot not in pruned]
    worklist.clear()
    worklist.extend(kept)
    return len(pruned)

def _passive_initializer_prefix(node: ast.stmt) -> bool:
    match node:
        case ast.Pass() | ast.Expr(value=ast.Constant()):
            return True
        case ast.Import(names=names):
            return all(p.name in _INITIALIZER_IMPORTS and p.asname not in _INITIALIZER_NAMES for p in names)
        case ast.ImportFrom(module="threading", level=0, names=[ast.alias(name="Thread", asname=alias)]):
            return alias not in _INITIALIZER_NAMES
        case ast.FunctionDef(decorator_list=[], returns=None):
            return _passive_initializer_signature(node)
    return False

def _passive_initializer_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    args = node.args
    params = (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg)
    return (
        node.name not in _INITIALIZER_NAMES and not getattr(node, "type_params", [])
        and all(a is None or a.annotation is None for a in params)
        and all(d is None or isinstance(d, ast.Constant) for d in (*args.defaults, *args.kw_defaults))
    )

def _visible_initializer_mutation(node: ast.AST) -> bool:
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            return name in _INITIALIZER_NAMES or name in _INITIALIZER_REFLECTION
        case ast.Name(id=name):
            return name in _INITIALIZER_REFLECTION
        case ast.Attribute(attr=name):
            return name in _INITIALIZER_ATTR_REFLECTION or name in _INITIALIZER_NAMES
        case ast.alias(name=name):
            return name in _INITIALIZER_ATTR_REFLECTION or name in _INITIALIZER_REFLECTION
    return False

def _passive_initializer_member(member: ast.stmt) -> bool:
    return isinstance(member, (ast.Pass, ast.Expr, ast.FunctionDef)) and _passive_initializer_prefix(member)

def _ordinary_initializer_class(node: ast.stmt | None) -> bool:
    match node:
        case ast.ClassDef(decorator_list=[], keywords=[], bases=[] | [ast.Name(id="object")]):
            return not getattr(node, "type_params", [])
    return False

def _literal_typeerror_call(member: ast.stmt) -> ast.Call | None:
    match member:
        case ast.Assign(targets=[ast.Name(id=target)], value=ast.Call(func=ast.Name(id="TypeError"), args=[ast.Constant(value=str())], keywords=[]) as call) if not target.startswith("__"):
            return call
    return None

def _source_typeerror_initializer(tree: ast.Module) -> tuple[ast.ClassDef, ast.Call] | None:
    owner = next((n for n in tree.body if not _passive_initializer_prefix(n)), None)
    if not isinstance(owner, ast.ClassDef) or not _ordinary_initializer_class(owner):
        return None
    init: ast.Call | None = None
    for member in owner.body:
        call = _literal_typeerror_call(member)
        if call is not None and init is None:
            init = call
        elif not _passive_initializer_member(member):
            return None
    return (owner, init) if init is not None else None

def _typeerror_initializer_site(module: ir.IRScopeUnit, tree: ast.Module, scopes: Mapping[ScopeId, ir.IRScopeUnit]) -> StmtId | None:
    src = _source_typeerror_initializer(tree)
    if src is None:
        return None
    cls, call = src
    for stmt in module.stmts:
        if isinstance(stmt, ir.IRClassDef) and (stmt.target_var, stmt.span.start_line) == (cls.name, cls.lineno):
            owner = scopes.get(stmt.child_scope_id)
            if owner is None or owner.parent_scope_id != module.scope_id:
                return None
            return next((e.stmt_id for e in owner.stmts if isinstance(e, ir.IRCallStmt) and e.func_var == "TypeError" and (e.span.start_line, e.span.start_col) == (call.lineno, call.col_offset)), None)
    return None

def _inert_typeerror_project(scopes: Sequence[ir.IRScopeUnit], mod_map: Mapping[ScopeId, ir.IRScopeUnit], trees: Mapping[ScopeId, ast.Module]) -> bool:
    if len({u.module_qualname for u in mod_map.values()}) != len(mod_map):
        return False
    if any(u.module_qualname.partition(".")[0] in stdlib_module_names for u in mod_map.values()):
        return False
    if any(_visible_initializer_mutation(n) for t in trees.values() for n in ast.walk(t)):
        return False
    return not any("TypeError" in _scope_bindings(u) for u in scopes)

def _literal_typeerror_initializers(scopes: Sequence[ir.IRScopeUnit], trees: Mapping[ScopeId, ast.Module] | None, namespace_available: bool) -> frozenset[StmtId]:
    if not namespace_available or trees is None:
        return frozenset()
    mod_map = {u.scope_id: u for u in scopes if u.kind is ir.ScopeKind.MODULE}
    if mod_map.keys() != trees.keys():
        return frozenset()
    by_id = {u.scope_id: u for u in scopes}
    cands = frozenset(s for m in mod_map.values() if (s := _typeerror_initializer_site(m, trees[m.scope_id], by_id)) is not None)
    return cands if (cands and _inert_typeerror_project(scopes, mod_map, trees)) else frozenset()

def _erased_annotation_effect(node: ast.AST) -> bool:
    ann: ast.expr | None = None
    match node:
        case ast.arg(annotation=ann) | ast.AnnAssign(annotation=ann):
            pass
        case ast.FunctionDef(returns=ann) | ast.AsyncFunctionDef(returns=ann):
            if getattr(node, "type_params", []):
                return True
        case ast.ClassDef():
            return bool(getattr(node, "type_params", []))
    return ann is not None and not isinstance(ann, ast.Name | ast.Constant)

def _namespace_access(node: ast.AST) -> bool:
    match node:
        case ast.Attribute(ctx=ast.Del()):
            return True
        case ast.Name(id=name) | ast.Attribute(attr=name) | ast.alias(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            return name in _NAMESPACE_SOURCE_REFLECTION
    return False

def _has_unlowered_effects(trees: Mapping[ScopeId, ast.Module]) -> bool:
    return any(_erased_annotation_effect(n) or _namespace_access(n) for t in trees.values() for n in ast.walk(t))

def _passive_namespace_member(member: ast.stmt, inert_calls: set[tuple[int, int]]) -> bool:
    match member:
        case ast.Assign(targets=[ast.Name()], value=ast.Constant() | ast.Name()):
            return True
        case ast.Assign():
            call = _literal_typeerror_call(member)
            return call is not None and (call.lineno, call.col_offset) in inert_calls
    return _passive_initializer_member(member)

def _prove_namespace(unit: ir.IRScopeUnit, source: ast.ClassDef | None, initializers: frozenset[StmtId]) -> bool:
    if source is None or not _ordinary_initializer_class(source):
        return False
    inert = {(s.span.start_line, s.span.start_col) for s in unit.stmts if s.stmt_id in initializers}
    return all(_passive_namespace_member(m, inert) for m in source.body)

def _original_classes(module: ir.IRScopeUnit, tree: ast.Module, by_id: Mapping[ScopeId, ir.IRScopeUnit]) -> Iterator[tuple[ir.IRScopeUnit, ast.ClassDef | None]]:
    decls = {(n.name, n.lineno, n.col_offset): n for n in tree.body if isinstance(n, ast.ClassDef)}
    for stmt in module.stmts:
        if isinstance(stmt, ir.IRClassDef):
            unit = by_id.get(stmt.child_scope_id)
            if unit is not None and unit.parent_scope_id == module.scope_id:
                yield unit, decls.get((stmt.target_var, stmt.span.start_line, stmt.span.start_col))

def _initial_class_namespace_map(scopes: Sequence[ir.IRScopeUnit], tree_keys: Collection[ScopeId]) -> tuple[dict[ScopeId, ir.IRScopeUnit], set[ScopeId], dict[ScopeId, bool]]:
    by_id = {u.scope_id: u for u in scopes}
    mod_ids = {u.scope_id for u in scopes if u.kind is ir.ScopeKind.MODULE}
    recorded = {by_id[sid].module_qualname for sid in set(tree_keys) & mod_ids}
    result = {u.scope_id: False for u in scopes if u.kind is ir.ScopeKind.CLASS and u.module_qualname in recorded}
    return by_id, mod_ids, result

def _passive_source_namespaces(scopes: Sequence[ir.IRScopeUnit], trees: Mapping[ScopeId, ast.Module] | None, initializers: frozenset[StmtId]) -> dict[ScopeId, bool]:
    if not trees:
        return {}
    by_id, mod_ids, result = _initial_class_namespace_map(scopes, trees.keys())
    if mod_ids != trees.keys() or _has_unlowered_effects(trees):
        return result
    for sid, tree in trees.items():
        for unit, src in _original_classes(by_id[sid], tree, by_id):
            result[unit.scope_id] = _prove_namespace(unit, src, initializers)
    return result

def _has_visible_namespace_effect(tree: ast.Module) -> bool:
    nodes = tuple(ast.walk(tree))
    direct = {
        n.func for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        and n.func.id == "getattr" and len(n.args) == 2 and not n.keywords and all(isinstance(a, ast.Name) for a in n.args)
    }
    return any(_erased_annotation_effect(n) or (_namespace_access(n) and n not in direct) for n in nodes)

def _literal_call_arguments(call: ast.Call) -> bool:
    fn_ok = isinstance(call.func, ast.Name) or (isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name))
    return fn_ok and all(isinstance(a, ast.Constant) for a in call.args) and all(kw.arg is not None and isinstance(kw.value, ast.Constant) for kw in call.keywords)

def _source_class_call_sites(unit: ir.IRScopeUnit, source: ast.ClassDef | None) -> tuple[StmtId, ...] | None:
    if source is None or not _ordinary_initializer_class(source):
        return None
    coords: set[tuple[str, int, int]] = set()
    for member in source.body:
        match member:
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as call) if not name.startswith("__") and _literal_call_arguments(call):
                coords.add((name, call.lineno, call.col_offset))
            case _ if not _passive_namespace_member(member, set()):
                return None
    sites = tuple(s.stmt_id for s in unit.stmts if isinstance(s, ir.IRCallStmt) and s.target is not None and (s.target, s.span.start_line, s.span.start_col) in coords)
    return sites if len(sites) == len(coords) else None

def _declared_source_class_calls(scopes: Sequence[ir.IRScopeUnit], trees: Mapping[ScopeId, ast.Module] | None) -> dict[ScopeId, tuple[StmtId, ...]]:
    if not trees:
        return {}
    mod_map = {u.scope_id: u for u in scopes if u.kind is ir.ScopeKind.MODULE}
    if mod_map.keys() != trees.keys():
        return {}
    by_id = {u.scope_id: u for u in scopes}
    decls = {unit.scope_id: sites for sid, tree in trees.items() for unit, orig in _original_classes(mod_map[sid], tree, by_id) if (sites := _source_class_call_sites(unit, orig)) is not None}
    return {} if (not any(decls.values()) or any(map(_has_visible_namespace_effect, trees.values()))) else decls

def _scope_bindings(scope: ir.IRScopeUnit) -> set[str]:
    bindings = set(scope.local_vars)
    for stmt in scope.stmts:
        bindings.update(ir.stmt_write_vars(stmt))
    return bindings
