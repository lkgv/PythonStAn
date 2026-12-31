"""Verify literal exports, scoped imports, and bounded star propagation."""

from __future__ import annotations

import ast
from dataclasses import dataclass, replace

import pytest

from pythonstan.frontend import module_exports, symbol_resolution
from pythonstan.frontend.module_exports import (
    collect_all_scope_imports,
    compute_package_submodule_links,
    extract_static_dunder_all,
    inspect_module_exports,
    mentions_dunder_all,
)
from pythonstan.frontend.symbol_index import (
    ProjectSymbolIndex,
    module_qualname_from_path,
    resolve_relative_qualname,
)
from pythonstan.graph.cfg_model import ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.ir_nodes import (
    IRAssignConst,
    IRImportStmt,
    IRScopeUnit,
    IRStmt,
    LiteralKind,
    ScopeKind,
)
from pythonstan.tcb_core.lattice.intern_table import SessionInternTable


def unit(
    ident: int, module: str, *stmts: IRStmt, kind: ScopeKind = ScopeKind.MODULE
) -> IRScopeUnit:
    name = module if kind is ScopeKind.MODULE else f"{module}.scope_{ident}"
    return IRScopeUnit(
        ScopeId(ident),
        None,
        kind,
        name,
        module,
        module.replace(".", "/") + ".py",
        None,
        stmts,
        frozenset(),
        frozenset(),
        (),
        (),
    )


def import_stmt(
    site: int, name: str, source: str, member: str | None = None, level: int = 0
) -> IRImportStmt:
    return IRImportStmt(StmtId(site), SourceSpan("sample.py", site, 0), name, source, member, level)


def value(site: int, name: str) -> IRAssignConst:
    return IRAssignConst(StmtId(site), SourceSpan("sample.py", site, 0), name, LiteralKind.INT, 1)


def test_statement_owner_snapshot_reuses_only_stable_registered_ir() -> None:
    index = ProjectSymbolIndex()
    intern = SessionInternTable()
    assert index.statement_owner_snapshot() == {}
    first, last = unit(1, "left", value(6, "first")), unit(2, "right", value(6, "last"))
    index.register_module_units((last, first), (), intern)
    old = index.statement_owner_snapshot()
    assert old == {StmtId(6): ScopeId(2)}
    assert index.statement_owner_snapshot() is old
    index.register_module_units((), (), intern)
    assert index.statement_owner_snapshot() is old

    index.register_module_units((replace(last, stmts=(value(18, "new"),)),), (), intern)
    new = index.statement_owner_snapshot()
    assert new == {StmtId(6): ScopeId(1), StmtId(18): ScopeId(2)}
    assert old == {StmtId(6): ScopeId(2)}

    class ExternalStmt(IRAssignConst):
        pass

    external = ExternalStmt(
        StmtId(19), SourceSpan("sample.py", 19, 0), "external", LiteralKind.INT, 1
    )
    index.register_module_units((replace(last, stmts=(external,)),), (), intern)
    assert index.statement_owner_snapshot() is None
    index.register_module_units((last,), (), intern)
    assert index.statement_owner_snapshot() == old


@pytest.mark.parametrize(
    ("source", "expected", "mentions"),
    [
        ("x = 1", None, False),
        ("__all__: (__all__ := ['later']) = ['first']", None, True),
        (
            "from __future__ import annotations\n__all__: (__all__ := ['later']) = ['first']",
            ("first",),
            True,
        ),
        ("__all__ = []", (), True),
        ("__all__: tuple[str, ...] = ('api',)", ("api",), True),
        (
            "__all__ = ['api']; __all__ += ['hook']; __all__.extend(['run'])",
            ("api", "hook", "run"),
            True,
        ),
        ("__all__ = ('a',); __all__ += ('b',)", ("a", "b"), True),
        ("__all__ = ['a']; __all__ += ('b',)", ("a", "b"), True),
        ("__all__ = ('a',); __all__ += ['b']", None, True),
        ("__all__ = ('a',); __all__.extend(['b'])", None, True),
        ("__all__ = ['a']; __all__ = dynamic()", None, True),
        ("__all__ += ['a']", None, True),
        ("__all__ = [42]", None, True),
        ("__all__ = ['a']; aliases = __all__", None, True),
        ("__all__ = ['a']; __all__[0] = 'b'", None, True),
        ("__all__ = ['a']; globals()['__all__'].append('b')", None, True),
        ("__all__ = ['a']; exec(\"__all__.append('b')\")", None, True),
        ("__all__ = ['a']\nif flag:\n    __all__.extend(['b'])", None, True),
        ("__all__ = ['a']\ndef deferred():\n    return __all__", ("a",), True),
        ("__all__ = ['a']\ndef deferred(x=__all__):\n    return x", None, True),
        ("__all__ = ['a']\ndef mutate():\n    __all__.append('b')\nmutate()", None, True),
        ("def bind():\n    global __all__\n    __all__ = ['b']\nbind()", None, True),
        (
            "__all__ = ['a']\ndef decorate(fn):\n    __all__.append('b')\n    return fn\n"
            "@decorate\ndef api():\n    pass",
            None,
            True,
        ),
        (
            "def bind():\n    __all__.append('a')\nalias = bind\n__all__ = ['b']\nalias()",
            None,
            True,
        ),
        (
            "__all__ = ['a']\ndef bind():\n    __all__.append('b')\n"
            "def run():\n    bind()\nrun()\n__all__ = ['reset']",
            ("reset",),
            True,
        ),
        ("__all__ = ['a']\ndef __all__():\n    return []", None, True),
        ("from registry import __all__ as exports", None, False),
        ("from registry import exports as __all__", None, True),
        ("__all__ = lambda: __all__\n__all__ = ['reset']", ("reset",), True),
        ("__all__ = ['a']; deferred = lambda: __all__", ("a",), True),
        (
            "__all__ = ['a']\ndef outside():\n    async def inside():\n"
            "        return lambda: __all__\n    return inside\ninvoke()",
            None,
            True,
        ),
        (
            "__all__ = ['a']\nclass Namespace:\n    def outside(self):\n"
            "        async def inside():\n            return lambda: 'unchanged'\n"
            "        return inside\ninvoke()",
            ("a",),
            True,
        ),
    ],
)
def test_dunder_all_static_shapes(
    source: str, expected: tuple[str, ...] | None, mentions: bool
) -> None:
    tree = ast.parse(source)
    assert extract_static_dunder_all(tree) == expected
    assert mentions_dunder_all(tree) is mentions
    assert inspect_module_exports(tree) == (expected, mentions)


def test_combined_exports_walks_deferred_bodies_once(monkeypatch: pytest.MonkeyPatch) -> None:
    tree = ast.parse("def edit():\n    __all__.append('held')\nalias = edit\nalias()")
    original = module_exports._has_deferred_export_effect
    scanned = []

    def count_deferred(source: ast.Module) -> bool:
        scanned.append(source)
        return original(source)

    monkeypatch.setattr(module_exports, "_has_deferred_export_effect", count_deferred)
    index = ProjectSymbolIndex()
    library = unit(1, "library", value(1, "exported"))
    consumer = unit(2, "consumer", import_stmt(2, "*", "library", "*"))
    index.register_module_units(
        (library, consumer), (), SessionInternTable(), module_trees={library.scope_id: tree}
    )
    index.finalize_reexports()
    assert scanned == [tree]
    assert index.has_open_star_import(consumer.scope_id)


def test_combined_exports_preserves_additional_fields_on_custom_modules() -> None:
    class CustomModule(ast.Module):
        _fields = (*ast.Module._fields, "epilogue")
        epilogue: ast.Name

    tree = CustomModule(body=[], type_ignores=[])
    tree.epilogue = ast.Name(id="__all__", ctx=ast.Load())
    assert extract_static_dunder_all(tree) is None
    assert mentions_dunder_all(tree)
    assert inspect_module_exports(tree) == (None, True)


def test_all_scope_sites_keep_exact_lexical_owner() -> None:
    mod = unit(1, "pkg.source", import_stmt(1, "module_alias", "pkg.target"))
    klass = unit(2, "pkg.source", import_stmt(2, "near", "", "name", 1), kind=ScopeKind.CLASS)
    function = unit(3, "pkg.source", import_stmt(3, "near", "", "name", 1), kind=ScopeKind.FUNCTION)
    sites = collect_all_scope_imports((function, mod, klass))
    assert [(edge.scope_id, edge.stmt_id, edge.target_var) for edge in sites] == [
        (ScopeId(1), StmtId(1), "module_alias"),
        (ScopeId(2), StmtId(2), "near"),
        (ScopeId(3), StmtId(3), "near"),
    ]
    assert [edge.relative_level for edge in sites] == [0, 1, 1]


def test_links_include_implied_parent_packages_in_stable_order() -> None:
    assert compute_package_submodule_links(("a.b.c", "x", "a.b", "a.b.c")) == (
        ("a", "b", "a.b"),
        ("a.b", "c", "a.b.c"),
    )


@pytest.mark.parametrize(
    ("file", "expected"),
    [
        ("/work/pkg/__init__.py", "pkg"),
        ("/work/pkg/child.py", "pkg.child"),
        ("pkg/__init__.py", "pkg"),
        ("/elsewhere/pkg.py", None),
        ("/work/pkg/readme.txt", None),
    ],
)
def test_package_and_module_identity_from_source_paths(file: str, expected: str | None) -> None:
    if expected is None:
        with pytest.raises(ValueError):
            module_qualname_from_path("/work", file)
    else:
        assert module_qualname_from_path("/work", file) == expected


def test_relative_package_context_and_namespace_aliases() -> None:
    assert resolve_relative_qualname("pkg.sub.worker", False, "origin", 2) == "pkg.origin"
    assert resolve_relative_qualname("pkg.sub", True, None, 2) == "pkg"
    assert resolve_relative_qualname("pkg.sub", True, "missing", -1) is None
    index = ProjectSymbolIndex()
    index.finalize_reexports()
    assert index.get_package_submodule_links() == ()
    child = unit(1, "pkg.sub.child")
    scope = replace(
        unit(
            2,
            "client",
            import_stmt(1, "pkg", "pkg.sub.child"),
            import_stmt(2, "leaf", "pkg.sub.child"),
            kind=ScopeKind.CLASS,
        ),
        qualname="ScopeLocal",
    )
    index.register_module_units((child, scope), (), SessionInternTable())
    index.finalize_reexports()
    assert index.get_scope_unit(scope.scope_id) is scope
    with pytest.raises(KeyError):
        index.get_cfg(scope.scope_id)
    assert index.scope_ids_in_project() == (child.scope_id, scope.scope_id)
    assert index.resolve_qualname("client.ScopeLocal") is not None
    namespace = index.resolve_qualname("pkg")
    leaf = index.resolve_qualname("pkg.sub.child")
    assert namespace is not None and leaf is not None and namespace != leaf
    assert index.resolve_scope_import(scope.scope_id, "pkg") == (namespace,)
    assert index.resolve_scope_import(scope.scope_id, "leaf") == (leaf,)
    assert index.get_package_submodule_links() == (
        ("pkg", "sub", "pkg.sub"),
        ("pkg.sub", "child", "pkg.sub.child"),
    )


@dataclass(frozen=True, slots=True)
class ScopeWithExportMetadata(IRScopeUnit):
    """Model the pending IR producer field when it is unavailable in base v2."""

    exported_all: tuple[str, ...] | None = None


def test_ir_export_metadata_and_missing_snapshot_relative_source() -> None:
    source = ScopeWithExportMetadata(
        ScopeId(1),
        None,
        ScopeKind.MODULE,
        "pkg",
        "pkg",
        "pkg/__init__.py",
        None,
        (value(1, "kept"), value(2, "omitted")),
        frozenset(),
        frozenset(),
        (),
        (),
        exported_all=("kept",),
    )
    importer = unit(2, "client", import_stmt(3, "*", "pkg", "*"))
    invalid = unit(3, "invalid")
    index = ProjectSymbolIndex()
    index.register_module_units(
        (source, importer, invalid),
        (),
        SessionInternTable(),
        module_trees={invalid.scope_id: ast.parse("from ..unknown import *")},
    )
    index.finalize_reexports()
    kept = index.resolve_qualname("pkg.kept")
    assert kept is not None and index.resolve_scope_import(importer.scope_id, "*") == (kept,)
    assert index.resolve_scope_import(importer.scope_id, "omitted") == ()
    assert index.has_open_star_import(invalid.scope_id)
    assert not index.has_open_star_import(importer.scope_id)


def test_growing_dotted_alias_cycle_never_invents_an_anchor() -> None:
    recursive = unit(1, "recursive", import_stmt(1, "nested", "recursive.nested.tail"))
    index = ProjectSymbolIndex()
    index.register_module_units((recursive,), (), SessionInternTable())
    index.finalize_reexports()
    assert index.resolve_qualname("recursive:nested.member") is None
    assert index.resolve_scope_import(recursive.scope_id, "nested") == ()


def test_star_cycle_resolves_only_anchored_names() -> None:
    first = unit(1, "a", value(1, "first"), import_stmt(2, "*", "b", "*"))
    second = unit(2, "b", import_stmt(3, "*", "a", "*"), value(4, "second"))
    index = ProjectSymbolIndex()
    index.register_module_units((second, first), (), SessionInternTable())
    index.finalize_reexports()
    first_atom = index.resolve_qualname("a.first")
    second_atom = index.resolve_qualname("b.second")
    assert first_atom is not None and second_atom is not None and first_atom != second_atom
    assert index.resolve_qualname("b.first") == first_atom
    assert index.resolve_qualname("a.second") == second_atom
    assert index.resolve_qualname("a.not_bound") is None
    assert index.resolve_scope_import(first.scope_id, "second") == (second_atom,)
    assert index.resolve_scope_import(second.scope_id, "first") == (first_atom,)
    assert not index.has_open_star_import(second.scope_id)
    table = index.get_module_export_table("b")
    assert table is not None and table.defined_public_names == ("first", "second")


def test_dense_star_graph_resolves_with_a_polynomial_walk(monkeypatch: pytest.MonkeyPatch) -> None:
    modules = tuple(f"module_{i}" for i in range(10))
    indexed = tuple(
        unit(
            i + 1,
            name,
            *(import_stmt(j + 1, "*", source, "*") for j, source in enumerate(modules) if i != j),
            *(value(len(modules), "anchor"),) if i == 0 else (),
        )
        for i, name in enumerate(modules)
    )
    visits = 0
    original = symbol_resolution._expand_alias

    def count(name: str, links: dict[str, set[str]]) -> tuple[str, set[str]]:
        nonlocal visits
        visits += 1
        assert visits <= 2 * len(modules) ** 3
        return original(name, links)

    monkeypatch.setattr(symbol_resolution, "_expand_alias", count)
    index = ProjectSymbolIndex()
    index.register_module_units(indexed, (), SessionInternTable())
    index.finalize_reexports()
    assert visits > 0
    anchor = index.resolve_qualname("module_0.anchor")
    assert anchor is not None
    assert index.resolve_scope_import(indexed[-1].scope_id, "anchor") == (anchor,)


def test_dynamic_all_is_open_even_with_known_fallback_exports() -> None:
    source = unit(1, "source", value(1, "visible"), value(2, "_private"))
    relay = unit(2, "relay", import_stmt(3, "*", "source", "*"))
    target = unit(3, "target", import_stmt(4, "*", "relay", "*"))
    index = ProjectSymbolIndex()
    index.register_module_units(
        (source, relay, target),
        (),
        SessionInternTable(),
        module_trees={source.scope_id: ast.parse("__all__ = dynamic()")},
    )
    index.finalize_reexports()
    known = index.resolve_qualname("source.visible")
    assert known is not None
    assert index.resolve_scope_import(target.scope_id, "visible") == (known,)
    assert index.resolve_scope_import(target.scope_id, "_private") == ()
    assert index.has_open_star_import(relay.scope_id)
    assert index.has_open_star_import(target.scope_id)


def test_empty_snapshot_all_survives_ast_mutation_and_scope_replacement() -> None:
    source = unit(1, "source", value(1, "public"))
    importer = unit(2, "importer", import_stmt(2, "*", "source", "*"))
    tree = ast.parse("__all__ = []")
    index = ProjectSymbolIndex()
    intern = SessionInternTable()
    index.register_module_units(
        (source, importer),
        (),
        intern,
        module_trees={source.scope_id: tree},
    )
    tree.body.clear()
    index.finalize_reexports()
    assert index.resolve_scope_import(importer.scope_id, "public") == ()
    table = index.get_module_export_table("source")
    assert table is not None and table.explicit_all == ()
    index.register_module_units((source,), (), intern)
    assert index.resolve_scope_import(importer.scope_id, "public") == ()
    index.finalize_reexports()
    expected = index.resolve_qualname("source.public")
    assert expected is not None and index.resolve_scope_import(importer.scope_id, "public") == (
        expected,
    )


def test_local_imports_keep_competing_candidates_separate_from_module_exports() -> None:
    left = unit(1, "left", value(1, "api"))
    right = unit(2, "right", value(2, "api"))
    owner = unit(3, "client")
    fun = unit(
        4,
        "client",
        import_stmt(3, "api", "left", "api"),
        import_stmt(4, "api", "right", "api"),
        kind=ScopeKind.FUNCTION,
    )
    module = unit(
        5, "ambiguous", import_stmt(5, "*", "left", "*"), import_stmt(6, "*", "right", "*")
    )
    index = ProjectSymbolIndex()
    index.register_module_units((left, right, owner, fun, module), (), SessionInternTable())
    index.finalize_reexports()
    expected = {index.resolve_qualname("left.api"), index.resolve_qualname("right.api")}
    assert None not in expected and len(expected) == 2
    assert set(index.resolve_scope_import(fun.scope_id, "api")) == expected
    assert set(index.resolve_scope_import(module.scope_id, "api")) == expected
    assert index.resolve_scope_import(owner.scope_id, "api") == ()
    assert index.resolve_qualname("client.api") is None
    assert index.resolve_qualname("ambiguous.api") is None


def test_import_sites_keep_missing_targets_and_package_links_separate() -> None:
    known = import_stmt(1, "chosen", "pkg.sub.child")
    missing = import_stmt(2, "chosen", "missing")
    caller = unit(1, "caller", known, missing)
    child = unit(2, "pkg.sub.child")
    index = ProjectSymbolIndex()
    index.register_module_units((caller, child), (), SessionInternTable())
    index.finalize_reexports()
    pkg, sub, target = map(index.resolve_qualname, ("pkg", "pkg.sub", "pkg.sub.child"))
    assert pkg is not None and sub is not None and target is not None
    assert index.resolve_import_site(caller.scope_id, known) == (
        (target,),
        True,
        ((pkg, "sub", sub), (sub, "child", target)),
    )
    assert index.resolve_import_site(caller.scope_id, missing) == ((), False, ())
    assert index.resolve_scope_import(caller.scope_id, "chosen") == (target,)


def test_unresolvable_and_missing_star_sources_leave_open_evidence() -> None:
    escaped = unit(1, "pkg.module", import_stmt(1, "*", "parent", "*", level=3))
    external = unit(2, "external", import_stmt(2, "*", "not_in_project", "*"))
    index = ProjectSymbolIndex()
    index.register_module_units((escaped, external), (), SessionInternTable())
    index.finalize_reexports()
    for module in (escaped, external):
        assert index.resolve_scope_import(module.scope_id, "*") == ()
        assert index.has_open_star_import(module.scope_id)


def test_missing_explicit_all_member_keeps_named_and_open_outcomes() -> None:
    source = unit(1, "source", value(1, "present"))
    relay = unit(2, "relay", import_stmt(2, "*", "source", "*"))
    consumer = unit(3, "consumer", import_stmt(3, "*", "relay", "*"))
    index = ProjectSymbolIndex()
    index.register_module_units(
        (source, relay, consumer),
        (),
        SessionInternTable(),
        module_trees={source.scope_id: ast.parse("__all__ = ['present', 'missing']")},
    )
    index.finalize_reexports()
    known = index.resolve_qualname("source.present")
    assert known is not None
    for importer in (relay, consumer):
        assert index.resolve_scope_import(importer.scope_id, "present") == (known,)
        assert index.resolve_scope_import(importer.scope_id, "missing") == ()
        assert index.has_open_star_import(importer.scope_id)
