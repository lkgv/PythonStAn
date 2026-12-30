"""Verify symbolic registration and bounded static import expansion."""

from __future__ import annotations

from time import perf_counter

import pytest

from pythonstan.frontend.symbol_index import (
    ProjectSymbolIndex,
    StaticSymbolKind,
    module_qualname_from_path,
    resolve_relative_qualname,
)
from pythonstan.graph.cfg_model import (
    BasicBlock,
    BlockId,
    ControlFlowGraph,
    ScopeId,
    SourceSpan,
    StmtId,
)
from pythonstan.tcb_core.ir_nodes import (
    IRAssignConst,
    IRClassDef,
    IRFuncDef,
    IRImportStmt,
    IRScopeUnit,
    IRStmt,
    LiteralKind,
    ScopeKind,
)
from pythonstan.tcb_core.lattice.intern_table import AtomKind, SessionInternTable
from pythonstan.tcb_core.protocols import SymbolIndexView
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs

SPAN = SourceSpan("pkg/__init__.py", 1, 0)


def _unit(
    scope_id: int,
    module: str,
    *,
    qualname: str = "",
    stmts: tuple[IRStmt, ...] = (),
    is_package: bool = False,
    kind: ScopeKind = ScopeKind.MODULE,
) -> IRScopeUnit:
    name = "/".join(module.split("."))
    path = f"{name}/__init__.py" if is_package else f"{name}.py"
    return IRScopeUnit(
        ScopeId(scope_id),
        None,
        kind,
        qualname or module,
        module,
        path,
        None,
        stmts,
        frozenset(),
        frozenset(),
        (),
        (),
    )


def _cfg(scope_id: int) -> ControlFlowGraph:
    entry = BlockId(0)
    block = BasicBlock(entry, ())
    return ControlFlowGraph(
        ScopeId(scope_id),
        entry,
        entry,
        entry,
        (block,),
        immutable_map_from_pairs(((entry, block),)),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
    )


def test_package_aliases_resolve_original_class_and_method() -> None:
    top = _unit(
        1,
        "pkg",
        is_package=True,
        stmts=(IRImportStmt(StmtId(1), SPAN, "Public", "sub", "Middle", 1),),
    )
    middle = _unit(
        2,
        "pkg.sub",
        is_package=True,
        stmts=(IRImportStmt(StmtId(2), SPAN, "Middle", "deep", "Inner", 1),),
    )
    inner = _unit(
        3,
        "pkg.sub.deep",
        is_package=True,
        stmts=(IRImportStmt(StmtId(3), SPAN, "Inner", "origin", "Thing", 1),),
    )
    origin = _unit(
        4,
        "pkg.sub.deep.origin",
        stmts=(
            IRClassDef(StmtId(4), SPAN, "Thing", ScopeId(5), (), None),
            IRFuncDef(StmtId(5), SPAN, "factory", ScopeId(7), False, False),
            IRAssignConst(StmtId(6), SPAN, "COUNT", LiteralKind.INT, 3),
            IRAssignConst(StmtId(7), SPAN, "$t0", LiteralKind.INT, 2),
        ),
    )
    klass = _unit(5, origin.module_qualname, qualname="Thing", kind=ScopeKind.CLASS)
    method = _unit(
        6, origin.module_qualname, qualname="pkg.sub.deep.origin.Thing.run", kind=ScopeKind.FUNCTION
    )
    factory = _unit(7, origin.module_qualname, qualname="factory", kind=ScopeKind.FUNCTION)

    intern = SessionInternTable()
    idx = ProjectSymbolIndex()
    graph = _cfg(6)
    idx.register_module_units(
        (method, inner, middle, top, origin, klass, factory), (graph,), intern
    )
    assert isinstance(idx, SymbolIndexView)
    assert idx.resolve_qualname("pkg.Public") is None
    idx.finalize_reexports()
    atom = idx.resolve_qualname("pkg.sub.deep.origin:Thing")
    run = idx.resolve_qualname("pkg.sub.deep.origin.Thing.run")
    global_var = idx.resolve_qualname("pkg.sub.deep.origin.COUNT")
    assert atom is not None and intern.get_atom(atom).kind is AtomKind.CLASS
    assert run is not None and intern.get_atom(run).kind is AtomKind.FUNCTION
    assert global_var is not None and intern.get_atom(global_var).kind is AtomKind.INSTANCE
    assert idx._direct_symbols["pkg.sub.deep.origin.COUNT"].kind is StaticSymbolKind.GLOBAL_VAR
    assert idx.resolve_qualname("pkg.Public") == atom
    assert idx.resolve_qualname("pkg.Public.run") == run
    assert idx.resolve_qualname(" pkg:Public.run ") == run
    assert idx.resolve_qualname("pkg.ghost:Fake") is None
    assert idx.resolve_qualname("pkg.sub.deep.origin.$t0") is None
    assert idx.get_scope_unit(ScopeId(6)) is method
    assert idx.get_cfg(ScopeId(6)) is graph
    with pytest.raises(KeyError):
        idx.get_scope_unit(ScopeId(90))
    with pytest.raises(KeyError):
        idx.get_cfg(ScopeId(90))
    assert idx.scope_ids_in_project() == tuple(ScopeId(index) for index in range(1, 8))
    assert idx.all_module_qualnames() == ("pkg", "pkg.sub", "pkg.sub.deep", "pkg.sub.deep.origin")
    assert ProjectSymbolIndex().resolve_qualname("pkg.Public") is None


def test_import_cycles_terminate_and_leave_unknown_aliases_unresolved() -> None:
    first = _unit(
        1,
        "pkg.first",
        stmts=(IRImportStmt(StmtId(1), SPAN, "A", "second", "B", 1),),
    )
    second = _unit(
        2,
        "pkg.second",
        stmts=(IRImportStmt(StmtId(2), SPAN, "B", "first", "A", 1),),
    )
    idx = ProjectSymbolIndex()
    idx.register_module_units((second, first), (), SessionInternTable())
    start = perf_counter()
    idx.finalize_reexports()
    assert perf_counter() - start < 0.01
    assert idx.resolve_qualname("pkg.first.A") is None
    assert idx.resolve_qualname("pkg.second.B") is None
    assert idx.resolve_qualname("pkg.first.A.child") is None


def test_module_imports_cover_dotted_root_and_explicit_alias_bindings() -> None:
    importer = _unit(
        1,
        "consumer",
        stmts=(
            IRImportStmt(StmtId(1), SPAN, "pkg", "pkg.sub", None, 0),
            IRImportStmt(StmtId(2), SPAN, "renamed", "pkg.sub", None, 0),
            IRImportStmt(StmtId(3), SPAN, "unresolved", "pkg", "Old", 2),
        ),
    )
    pkg = _unit(
        2,
        "pkg",
        is_package=True,
        stmts=(IRImportStmt(StmtId(4), SPAN, "forward", "", "sub", 1),),
    )
    sub = _unit(3, "pkg.sub")
    idx = ProjectSymbolIndex()
    idx.register_module_units((importer, pkg, sub), (), SessionInternTable())
    idx.finalize_reexports()
    atom_pkg = idx.resolve_qualname("pkg")
    atom_sub = idx.resolve_qualname("pkg.sub")
    assert atom_pkg is not None and atom_sub is not None and atom_pkg != atom_sub
    assert idx.resolve_qualname("consumer.pkg") == atom_pkg
    assert idx.resolve_qualname("consumer.pkg.sub") == atom_sub
    assert idx.resolve_qualname("consumer.renamed") == atom_sub
    assert idx.resolve_qualname("pkg.forward") == atom_sub
    assert idx.resolve_qualname("consumer.unresolved") is None


@pytest.mark.parametrize(
    ("root", "source", "expected"),
    [
        ("/project", "/project/pkg/sub/__init__.py", "pkg.sub"),
        ("/project", "/project/pkg/sub/main.py", "pkg.sub.main"),
        ("/project", "pkg/core.py", "pkg.core"),
        ("project", "project/pkg/core.py", "pkg.core"),
        ("/project", "/project/__init__.py", "project"),
    ],
)
def test_maps_paths_to_module_names(root: str, source: str, expected: str) -> None:
    assert module_qualname_from_path(root, source) == expected


@pytest.mark.parametrize("source", ["/else/m.py", "../m.py", "file.txt"])
def test_rejects_invalid_module_paths(source: str) -> None:
    with pytest.raises(ValueError):
        module_qualname_from_path("/project", source)


@pytest.mark.parametrize(
    ("module", "package", "target", "level", "expected"),
    [
        ("a.b.c", False, "x", 0, "x"),
        ("a.b.c", False, None, 0, None),
        ("a.b.c", False, None, 1, "a.b"),
        ("a.b.c", False, "x", 2, "a.x"),
        ("a.b", True, "x", 1, "a.b.x"),
        ("a.b", True, "m", 3, None),
        ("a", False, "m", 1, None),
        ("", False, "relative", 1, None),
        ("a.b", False, "m", -1, None),
    ],
)
def test_relative_resolution_obeys_package_boundaries(
    module: str,
    package: bool,
    target: str | None,
    level: int,
    expected: str | None,
) -> None:
    assert resolve_relative_qualname(module, package, target, level) == expected


def test_replaced_scope_clears_obsolete_symbols_and_imports() -> None:
    intern = SessionInternTable()
    idx = ProjectSymbolIndex()
    mod = _unit(
        1,
        "pkg",
        is_package=True,
        stmts=(
            IRImportStmt(StmtId(1), SPAN, "old_alias", "pkg.src", None, 0),
            IRAssignConst(StmtId(2), SPAN, "old_val", LiteralKind.INT, 0),
        ),
    )
    idx.register_module_units((mod, _unit(2, "pkg.src")), (), intern)
    idx.finalize_reexports()
    assert idx.resolve_qualname("pkg.old_alias") is not None
    assert idx.resolve_qualname("pkg.old_val") is not None
    idx.register_module_units((_unit(1, "pkg", is_package=True),), (), intern)
    assert idx.resolve_qualname("pkg.old_alias") is None
    assert idx.resolve_qualname("pkg.old_val") is None
    idx.finalize_reexports()
    assert idx.resolve_qualname("pkg.old_alias") is None
    assert idx.resolve_qualname("pkg.src") is not None
