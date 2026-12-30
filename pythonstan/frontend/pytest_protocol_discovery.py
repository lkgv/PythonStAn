"""Discover pytest fixture bindings and parametrize rows from IRScopeUnit metadata."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Final

from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops

_PYTEST_ROOTS: Final = frozenset(("pytest", "_pytest"))
_AMBIGUOUS_CAP: Final = 3

@dataclass(frozen=True, slots=True)
class PytestFixtureBinding:
    consumer_scope: ScopeId
    param_name: str
    fixture_scopes: tuple[ScopeId, ...]
    is_yield_fixture: bool

@dataclass(frozen=True, slots=True)
class PytestParametrizeRow:
    consumer_scope: ScopeId
    param_names: tuple[str, ...]
    row_expr_spans: tuple[StmtId, ...]

@dataclass(frozen=True, slots=True)
class _FixtureDef:
    name: str
    scope_id: ScopeId
    module_qualname: str
    owner_class: ScopeId | None
    directory: PurePosixPath
    is_conftest: bool
    is_yield: bool

@dataclass(slots=True)
class _ScopeScan:
    tags: dict[str, str] = field(default_factory=dict)
    strs: dict[str, str] = field(default_factory=dict)
    allocs: dict[str, ir.IRAllocObj] = field(default_factory=dict)
    def_sites: dict[str, StmtId] = field(default_factory=dict)
    param_calls: dict[str, tuple[str, ...]] = field(default_factory=dict)
    fix_decs: dict[str, str] = field(default_factory=dict)
    param_decs: dict[str, tuple[tuple[str, ...], tuple[tuple[StmtId, ...], ...]]] = field(default_factory=dict)
    fixtures: list[_FixtureDef] = field(default_factory=list)
    rows: list[PytestParametrizeRow] = field(default_factory=list)
    marked: set[ScopeId] = field(default_factory=set)

def _p(file_path: str) -> PurePosixPath: return PurePosixPath(file_path.replace("\\", "/"))
def _is_conftest(scope: ir.IRScopeUnit) -> bool: return _p(scope.file_path).stem == "conftest" or scope.module_qualname.split(".")[-1] == "conftest"
def _is_pytest_module(scope: ir.IRScopeUnit) -> bool:
    stem = _p(scope.file_path).stem
    return stem in ("test", "tests") or stem.startswith("test_") or stem.endswith("_test")
def _symbol_tag(sym: str | None) -> str | None:
    return {"fixture": "pytest.fixture", "yield_fixture": "pytest.fixture", "mark": "pytest.mark", "param": "pytest.param", "parametrize": "pytest.mark.parametrize"}.get(sym or "")
def _pos(stmt: ir.IRCallStmt, idx: int) -> str | None:
    return stmt.pos_args[idx][0] if len(stmt.pos_args) > idx and not stmt.pos_args[idx][1] else None
def _import_tag(stmt: ir.IRImportStmt) -> str | None:
    if stmt.relative_level or stmt.module_qualname.partition(".")[0] not in _PYTEST_ROOTS:
        return None
    if stmt.imported_symbol is not None:
        return _symbol_tag(stmt.imported_symbol)
    if stmt.module_qualname == "pytest.mark" and stmt.target_var != "pytest":
        return "pytest.mark"
    return "pytest" if stmt.module_qualname in _PYTEST_ROOTS or stmt.target_var == "pytest" else None
def _attr_tag(base_tag: str | None, attr: str) -> str | None:
    if base_tag == "pytest":
        return _symbol_tag(attr)
    return ("pytest.mark.parametrize" if attr == "parametrize" else "pytest.mark.other") if base_tag == "pytest.mark" else None
def _parse_argnames(var: str | None, scan: _ScopeScan) -> tuple[str, ...]:
    if var is None: return ()
    if (raw := scan.strs.get(var)) is not None: items = raw.replace(",", " ").split()
    else:
        alloc = scan.allocs.get(var)
        items = [scan.strs.get(e, "").strip() for e in alloc.elem_vars] if alloc and alloc.alloc_kind in ("tuple", "list") else []
    return tuple(items) if items and all(map(str.isidentifier, items)) else ()
def _unpack_row(item_var: str, arity: int, scan: _ScopeScan) -> tuple[StmtId, ...]:
    if (pargs := scan.param_calls.get(item_var)) is not None: seq: Sequence[str] = pargs
    elif arity == 1: seq = (item_var,)
    else:
        alloc = scan.allocs.get(item_var)
        seq = alloc.elem_vars if alloc and alloc.alloc_kind in ("tuple", "list") else ()
    found = tuple(scan.def_sites[v] for v in seq if v in scan.def_sites) if len(seq) == arity else ()
    return found if len(found) == arity else ()
def _parse_parametrize(stmt: ir.IRCallStmt, scan: _ScopeScan) -> tuple[tuple[str, ...], tuple[tuple[StmtId, ...], ...]] | None:
    kw = dict(pair for pair in stmt.kw_args if pair[0] is not None)  # type: ignore[arg-type]
    if not (names := _parse_argnames(_pos(stmt, 0) or kw.get("argnames"), scan)): return None
    alloc = scan.allocs.get(_pos(stmt, 1) or kw.get("argvalues") or "")
    if alloc is None or alloc.alloc_kind not in ("list", "tuple", "set"): return names, ((),)
    rows = tuple(_unpack_row(ev, len(names), scan) for ev in alloc.elem_vars)
    return names, (rows if rows else ((),))
def _record_fixture_call(target: str, stmt: ir.IRCallStmt, scan: _ScopeScan) -> str | None:
    if target == (stmt.pos_args[0][0] if stmt.pos_args else ""): return None
    kw = dict(pair for pair in stmt.kw_args if pair[0] is not None)  # type: ignore[arg-type]
    scan.fix_decs[target] = scan.strs.get(kw.get("name", ""), "")
    return "pytest.fixture.dec"
def _handle_call(stmt: ir.IRCallStmt, scan: _ScopeScan) -> str | None:
    ftag = scan.tags.get(stmt.func_var)
    if stmt.target is None or ftag is None: return None
    if ftag == "pytest.param":
        if all(not star for _, star in stmt.pos_args): scan.param_calls[stmt.target] = tuple(v for v, _ in stmt.pos_args)
        return None
    if ftag == "pytest.fixture": return _record_fixture_call(stmt.target, stmt, scan)
    if ftag == "pytest.mark.parametrize" and (parsed := _parse_parametrize(stmt, scan)) is not None: scan.param_decs[stmt.target] = parsed
    return "pytest.mark.dec" if ftag.startswith("pytest.mark.") else None
def _record_func(scope: ir.IRScopeUnit, stmt: ir.IRFuncDef, scan: _ScopeScan, by_id: Mapping[ScopeId, ir.IRScopeUnit]) -> None:
    child = by_id.get(stmt.child_scope_id)
    yields = stmt.is_generator or (child is not None and any(isinstance(s, ir.IRYieldStmt | ops.IRYieldFromStmt) for s in child.stmts))
    owner_cls = scope.scope_id if scope.kind is ir.ScopeKind.CLASS else None
    for dec in stmt.decorator_vars:
        if dec in scan.fix_decs or scan.tags.get(dec) == "pytest.fixture":
            name = scan.fix_decs.get(dec, "") or stmt.target_var
            scan.fixtures.append(_FixtureDef(name, stmt.child_scope_id, scope.module_qualname, owner_cls, _p(scope.file_path).parent, _is_conftest(scope), yields))
        if (pinfo := scan.param_decs.get(dec)) is not None:
            scan.marked.add(stmt.child_scope_id)
            scan.rows.extend(PytestParametrizeRow(stmt.child_scope_id, pinfo[0], r) for r in pinfo[1])
        elif scan.tags.get(dec) in ("pytest.mark.other", "pytest.mark.dec"): scan.marked.add(stmt.child_scope_id)
def _record_class(stmt: ir.IRClassDef, scan: _ScopeScan, by_id: Mapping[ScopeId, ir.IRScopeUnit]) -> None:
    cls_unit, decs = by_id.get(stmt.child_scope_id), [scan.param_decs[d] for d in stmt.decorator_vars if d in scan.param_decs]
    if cls_unit is None or not decs: return
    for member in cls_unit.stmts:
        if isinstance(member, ir.IRFuncDef) and member.target_var.startswith("test_"):
            params = set(_param_names(by_id.get(member.child_scope_id), skip_self=True))
            scan.marked.add(member.child_scope_id)
            for pnames, prows in decs:
                if set(pnames) <= params: scan.rows.extend(PytestParametrizeRow(member.child_scope_id, pnames, r) for r in prows)
def _step_stmt(scope: ir.IRScopeUnit, stmt: ir.IRStmt, scan: _ScopeScan, by_id: Mapping[ScopeId, ir.IRScopeUnit]) -> str | None:
    match stmt:
        case ir.IRImportStmt(): return _import_tag(stmt)
        case ir.IRCopyVar():
            if stmt.source in scan.strs: scan.strs[stmt.target] = scan.strs[stmt.source]
            if stmt.source in scan.allocs: scan.allocs[stmt.target] = scan.allocs[stmt.source]
            return scan.tags.get(stmt.source)
        case ir.IRLoadAttr(): return _attr_tag(scan.tags.get(stmt.base_var), stmt.attr_name)
        case ir.IRAssignConst(lit_kind=ir.LiteralKind.STR, lit_val=str() as val): scan.strs[stmt.target] = val
        case ir.IRAllocObj(): scan.allocs[stmt.target] = stmt
        case ir.IRCallStmt(): return _handle_call(stmt, scan)
        case ir.IRFuncDef(): _record_func(scope, stmt, scan, by_id)
        case ir.IRClassDef(): _record_class(stmt, scan, by_id)
    return None
def _scan_scope(scope: ir.IRScopeUnit, scan: _ScopeScan, by_id: Mapping[ScopeId, ir.IRScopeUnit]) -> _ScopeScan:
    for stmt in scope.stmts:
        tag = _step_stmt(scope, stmt, scan, by_id)
        rebind = isinstance(stmt, ir.IRCallStmt) and len(stmt.pos_args) == 1 and stmt.target == stmt.pos_args[0][0]
        for var in ir.stmt_write_vars(stmt):
            if not rebind: scan.def_sites[var] = stmt.stmt_id
            if tag is not None: scan.tags[var] = tag
            elif not rebind: scan.tags.pop(var, None)
    return scan
def _param_names(scope: ir.IRScopeUnit | None, *, skip_self: bool) -> tuple[str, ...]:
    if scope is None or scope.param_sig is None: return ()
    ordered = (*scope.param_sig.posonly_params, *scope.param_sig.pos_or_kw_params)
    return (*(ordered[1:] if skip_self else ordered), *scope.param_sig.kwonly_params)
def _lca_conftests(confs: Sequence[_FixtureDef]) -> tuple[_FixtureDef, ...]:
    ordered = sorted((f.directory for f in confs), key=lambda d: len(d.parts))
    if all(a == b or a in b.parents for a, b in zip(ordered, ordered[1:], strict=False)): return tuple(confs)
    parts = list(ordered[0].parts)
    for d in ordered[1:]:
        while parts and tuple(parts) != d.parts[: len(parts)]: parts.pop()
    lca = PurePosixPath(*parts) if parts else PurePosixPath(".")
    return tuple(f for f in confs if f.directory == lca)
def _closest_conftest(c_dir: PurePosixPath, confs: Sequence[_FixtureDef], strict_outer: bool) -> _FixtureDef | None:
    allowed, best = (set(c_dir.parents) if strict_outer else {c_dir, *c_dir.parents}), None
    for item in confs:
        if item.directory in allowed and (best is None or len(item.directory.parts) >= len(best.directory.parts)): best = item
    return best
def _local_fixture(consumer: ir.IRScopeUnit, pool: Sequence[_FixtureDef], own_names: frozenset[str], param: str) -> _FixtureDef | None:
    cls_hit = mod_hit = None
    for item in pool:
        if consumer.parent_scope_id is not None and item.owner_class == consumer.parent_scope_id: cls_hit = item
        elif item.owner_class is None and item.module_qualname == consumer.module_qualname: mod_hit = item
    return cls_hit if cls_hit is not None else (None if param in own_names else mod_hit)
def _resolve_fixture(consumer: ir.IRScopeUnit, param: str, by_name: Mapping[str, list[_FixtureDef]], own_names: frozenset[str]) -> tuple[_FixtureDef, ...] | None:
    if not (pool := [f for f in by_name.get(param, ()) if f.scope_id != consumer.scope_id]): return None
    if (local := _local_fixture(consumer, pool, own_names, param)) is not None: return (local,)
    if not (confs := [f for f in pool if f.is_conftest]): return None
    if (anc := _closest_conftest(_p(consumer.file_path).parent, confs, param in own_names and _is_conftest(consumer))) is not None: return (anc,)
    return _lca_conftests(confs) if len(confs) > _AMBIGUOUS_CAP else tuple(confs)
def _consumer_role(unit: ir.IRScopeUnit, by_id: Mapping[ScopeId, ir.IRScopeUnit], special: frozenset[ScopeId]) -> tuple[bool, bool]:
    if unit.kind is not ir.ScopeKind.FUNCTION or unit.parent_scope_id is None: return False, False
    parent = by_id.get(unit.parent_scope_id)
    in_cls = parent is not None and parent.kind is ir.ScopeKind.CLASS
    if unit.scope_id in special: return True, in_cls
    if not unit.qualname.rsplit(".", 1)[-1].startswith("test_") or not _is_pytest_module(unit): return False, False
    return parent is not None and (parent.kind is ir.ScopeKind.MODULE or parent.qualname.rsplit(".", 1)[-1].startswith("Test")), in_cls
def _bind_consumers(units: Sequence[ir.IRScopeUnit], by_id: Mapping[ScopeId, ir.IRScopeUnit], fixtures: Sequence[_FixtureDef], rows: Sequence[PytestParametrizeRow], marked: set[ScopeId]) -> tuple[PytestFixtureBinding, ...]:
    if not fixtures: return ()
    own, by_name, bound = dict[ScopeId, set[str]](), dict[str, list[_FixtureDef]](), dict[ScopeId, set[str]]()
    for f in fixtures:
        own.setdefault(f.scope_id, set()).add(f.name); by_name.setdefault(f.name, []).append(f)
    for r in rows: bound.setdefault(r.consumer_scope, set()).update(r.param_names)
    special, out = frozenset(own) | frozenset(marked), list[PytestFixtureBinding]()
    for unit in units:
        ok, skip_self = _consumer_role(unit, by_id, special)
        if not ok: continue
        skip, own_set = bound.get(unit.scope_id, set()), frozenset(own.get(unit.scope_id, ()))
        for pname in _param_names(unit, skip_self=skip_self):
            if pname not in skip and (matched := _resolve_fixture(unit, pname, by_name, own_set)) is not None:
                out.append(PytestFixtureBinding(unit.scope_id, pname, tuple(dict.fromkeys(m.scope_id for m in matched)), any(m.is_yield for m in matched)))
    return tuple(out)
def _has_pytest(units: Sequence[ir.IRScopeUnit]) -> bool:
    if any(u.kind is ir.ScopeKind.MODULE and u.module_qualname.partition(".")[0] == "pytest" for u in units): return False
    return any(isinstance(s, ir.IRImportStmt) and not s.relative_level and s.module_qualname.partition(".")[0] in _PYTEST_ROOTS for u in units for s in u.stmts)
@lru_cache(maxsize=4)
def _discover_cached(sym_index: ProjectSymbolIndex, stamp: tuple[tuple[int, int, int], ...]) -> tuple[tuple[PytestFixtureBinding, ...], tuple[PytestParametrizeRow, ...]]:
    by_id = {ScopeId(sid): sym_index.get_scope_unit(ScopeId(sid)) for sid, _, _ in stamp}
    units = tuple(by_id.values())
    if not _has_pytest(units): return (), ()
    mod_scans, fixtures, rows, marked = dict[ScopeId, _ScopeScan](), list[_FixtureDef](), list[PytestParametrizeRow](), set[ScopeId]()
    for u in units:
        if u.kind is ir.ScopeKind.MODULE:
            mod_scans[u.scope_id] = sc = _scan_scope(u, _ScopeScan(), by_id)
            fixtures.extend(sc.fixtures); rows.extend(sc.rows); marked.update(sc.marked)
    for u in units:
        if u.kind is ir.ScopeKind.CLASS and (m := mod_scans.get(u.parent_scope_id)) is not None:
            sc = _scan_scope(u, _ScopeScan(dict(m.tags), dict(m.strs), dict(m.allocs), dict(m.def_sites)), by_id)
            fixtures.extend(sc.fixtures); rows.extend(sc.rows); marked.update(sc.marked)
    return _bind_consumers(units, by_id, fixtures, rows, marked), tuple(rows)

def discover_pytest_bindings(sym_index: ProjectSymbolIndex) -> tuple[tuple[PytestFixtureBinding, ...], tuple[PytestParametrizeRow, ...]]:
    """Resolve intra-module and ancestor conftest.py @pytest.fixture (including name= aliases)
    and @pytest.mark.parametrize constant/symbol rows using IRScopeUnit metadata only."""
    stamp = tuple((int(sid), len(u.stmts), int(u.stmts[-1].stmt_id) if u.stmts else -1) for sid in sym_index.scope_ids_in_project() if (u := sym_index.get_scope_unit(sid)))
    return _discover_cached(sym_index, stamp)
