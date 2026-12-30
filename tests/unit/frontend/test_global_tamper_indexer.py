"""Check static module clues and monotone late points-to evidence."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from pythonstan.frontend.global_tamper_indexer import (
    GlobalTamperIndexer,
    ModuleTamperRecord,
    scan_ast_module_tamper_clues,
)
from pythonstan.graph.cfg_model import ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.ir_nodes import (
    IRCallStmt,
    IRCopyVar,
    IRFuncDef,
    IRImportStmt,
    IRLoadAttr,
    IRScopeUnit,
    IRStmt,
    IRStoreAttr,
    IRStoreSubscr,
    ScopeKind,
)
from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor, AtomKind
from pythonstan.tcb_core.protocols import TamperIndexView

SPAN = SourceSpan("module.py", 1, 0)
SITE = StmtId(9)


def _scope(
    module: str,
    *stmts: IRStmt,
    kind: ScopeKind = ScopeKind.MODULE,
) -> IRScopeUnit:
    return IRScopeUnit(
        ScopeId(1),
        None,
        kind,
        module,
        module,
        f"{module}.py",
        None,
        stmts,
        frozenset(),
        frozenset(),
        (),
        (),
    )


def test_static_scope_detects_aliases_module_replacement_and_pep562() -> None:
    scope = _scope(
        "mod",
        IRImportStmt(SITE, SPAN, "system", "sys", None, 0),
        IRCopyVar(SITE, SPAN, "sys_alias", "system"),
        IRLoadAttr(SITE, SPAN, "registry", "sys_alias", "modules"),
        IRCopyVar(SITE, SPAN, "registry_alias", "registry"),
        IRCopyVar(SITE, SPAN, "registry", "registry_alias"),
        IRCopyVar(SITE, SPAN, "get_globals", "globals"),
        IRCallStmt(SITE, SPAN, "exported", "get_globals", (), ()),
        IRStoreSubscr(SITE, SPAN, "registry_alias", "name", "new_value"),
        IRFuncDef(SITE, SPAN, "__getattr__", ScopeId(2), False, False),
    )
    assert scan_ast_module_tamper_clues(scope) == (True, True, True)
    idx = GlobalTamperIndexer()
    assert isinstance(idx, TamperIndexView)
    idx.ingest_initial_scopes((scope, _scope("silent"), _scope("other", kind=ScopeKind.CLASS)))
    assert idx.has_escaped_globals("mod")
    assert idx.has_sys_modules_write("mod")
    assert idx.has_pep562_hook("mod")
    assert not idx.has_escaped_globals("silent")
    assert not idx.has_sys_modules_write("missing")
    assert not idx.has_pep562_hook("other")
    assert idx.current_epoch() == 0
    idx.ingest_initial_scopes((_scope("mod"),))
    assert idx.has_escaped_globals("mod")
    assert idx.has_sys_modules_write("mod")
    assert idx.has_pep562_hook("mod")


def test_static_clues_distinguish_sys_imports_and_subscript_base() -> None:
    from_import = _scope(
        "mod",
        IRImportStmt(SITE, SPAN, "mods", "sys", "modules", 0),
        IRStoreSubscr(SITE, SPAN, "mods", "key", "value"),
    )
    direct = _scope("mod", IRStoreAttr(SITE, SPAN, "sys", "modules", "value"))
    unrelated = _scope(
        "mod",
        IRImportStmt(SITE, SPAN, "other", "sys", "stdout", 0),
        IRImportStmt(SITE, SPAN, "relative", "sys", "modules", 1),
        IRImportStmt(SITE, SPAN, "wrong", "other", "modules", 0),
        IRLoadAttr(SITE, SPAN, "non_registry", "sys", "stdout"),
        IRStoreSubscr(SITE, SPAN, "other", "key", "value"),
        IRStoreSubscr(SITE, SPAN, "relative", "key", "value"),
        IRStoreSubscr(SITE, SPAN, "wrong", "key", "value"),
        IRStoreAttr(SITE, SPAN, "sys", "version", "value"),
        IRCallStmt(SITE, SPAN, None, "available", (), ()),
        IRFuncDef(SITE, SPAN, "fn", ScopeId(2), False, False),
    )
    assert scan_ast_module_tamper_clues(from_import) == (False, True, False)
    assert scan_ast_module_tamper_clues(direct) == (False, True, False)
    assert scan_ast_module_tamper_clues(unrelated) == (False, False, False)


def test_unknown_dict_access_is_treated_as_possible_module_globals_read() -> None:
    read = IRLoadAttr(SITE, SPAN, "mapping", "may_be_module", "__dict__")
    assert scan_ast_module_tamper_clues(_scope("mod", read)) == (True, False, False)
    assert scan_ast_module_tamper_clues(_scope("mod", read, kind=ScopeKind.FUNCTION)) == (
        False,
        False,
        False,
    )


def test_dynamic_setattr_in_another_module_records_real_target_and_is_idempotent() -> None:
    idx = GlobalTamperIndexer()
    idx.ingest_initial_scopes((_scope("a"), _scope("b")))
    module = AtomDescriptor(AtomKind.MODULE, "a")
    other = AtomDescriptor(AtomKind.CLASS, "b")
    assert idx.notify_points_to_delta(SITE, True, False, (module, other, module)) == ("a",)
    assert idx.get_dyn_attr_write_sites("a") == (SITE,)
    assert idx.get_dyn_attr_write_sites("b") == ()
    assert not idx.has_escaped_globals("a")
    assert idx.current_epoch() == 1
    assert idx.notify_points_to_delta(SITE, True, False, (module,)) == ()
    assert idx.current_epoch() == 1
    assert idx.notify_points_to_delta(StmtId(3), True, False, (module,)) == ("a",)
    assert idx.get_dyn_attr_write_sites("a") == (StmtId(3), SITE)
    assert idx.current_epoch() == 2


def test_dynamic_escape_and_writes_update_each_affected_module_once() -> None:
    idx = GlobalTamperIndexer()
    mod_a = AtomDescriptor(AtomKind.MODULE, "a")
    mod_z = AtomDescriptor(AtomKind.MODULE, "z")
    assert idx.notify_points_to_delta(SITE, False, False, (mod_a, mod_z)) == ()
    assert idx.notify_points_to_delta(SITE, False, True, (mod_z,)) == ("z",)
    assert idx.get_dyn_attr_write_sites("z") == ()
    assert idx.has_escaped_globals("z")
    assert idx.notify_points_to_delta(SITE, True, True, (mod_z, mod_a)) == ("a", "z")
    assert idx.current_epoch() == 3
    assert idx.has_escaped_globals("a")
    idx.ingest_initial_scopes((_scope("a"), _scope("z")))
    assert idx.has_escaped_globals("a")
    assert idx.get_dyn_attr_write_sites("a") == idx.get_dyn_attr_write_sites("z") == (SITE,)
    assert idx.notify_points_to_delta(SITE, True, True, ()) == ()
    assert idx.current_epoch() == 3


def test_tamper_record_cannot_be_mutated() -> None:
    record = ModuleTamperRecord()
    with pytest.raises(FrozenInstanceError):
        record.escaped_globals = True
