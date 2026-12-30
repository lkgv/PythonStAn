"""Probe the metadata handoff from the frontend to the symbol index."""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from runpy import run_path

import pytest

from pythonstan.frontend.ast_loader import load_python_ast
from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.symbol_index import ProjectSymbolIndex, module_qualname_from_path
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.graph.cfg_model import ControlFlowGraph, ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.ir_nodes import IRCallStmt, IRScopeUnit, ScopeKind
from pythonstan.tcb_core.lattice.intern_table import AtomKind, PortId, SessionInternTable
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


def _legacy_residual(node: ast.AST, location: tuple[StmtId, SourceSpan], kind: str) -> IRCallStmt:
    assert isinstance(node, ast.ImportFrom) and kind == "ImportFrom"
    return IRCallStmt(*location, None, "$opaque_SyntaxResidual_ImportFrom", (), ())


def test_pkg_reexports_and_delayed_imports_are_exact_at_the_index(tmp_path: Path) -> None:
    sources = {
        "consumer.py": "from pkg import *\n",
        "pkg/__init__.py": "__all__ = ['api']\nfrom .core import *\n",
        "pkg/core.py": (
            "def api():\n    return 7\ndef helper():\n    return 8\ndef _private():\n    return 9\n"
        ),
        "pkg/sub/mod.py": (
            "def delayed():\n"
            "    import pkg.sub.mod\n"
            "    import pkg.sub.mod as leaf\n"
            "    from ..core import helper as selected\n"
            "    return selected\n"
            "class Binder:\n"
            "    from ..core import helper as chosen\n"
        ),
    }
    builder = IRAndCFGBuilder(_legacy_residual)
    scopes: list[IRScopeUnit] = []
    graphs: list[ControlFlowGraph] = []
    snapshots: dict[ScopeId, ast.Module] = {}
    for relative, source in sources.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        module = module_qualname_from_path(str(tmp_path), str(path))
        loaded = load_python_ast(str(path), module)
        tac = TACLoweringPass(str(path)).lower_module(loaded.ast_tree)
        units, cfgs = builder.build_module(str(path), module, loaded.source_code, tac)
        scopes.extend(units)
        graphs.extend(cfgs)
        module_scope = next(unit for unit in units if unit.kind is ScopeKind.MODULE)
        snapshots[module_scope.scope_id] = loaded.ast_tree

    index = ProjectSymbolIndex()
    intern = SessionInternTable()
    index.register_module_units(scopes, graphs, intern, module_trees=snapshots)
    index.finalize_reexports()
    scopes_by_name = {scope.qualname: scope.scope_id for scope in scopes}
    api = index.resolve_qualname("pkg.core.api")
    helper = index.resolve_qualname("pkg.core.helper")
    package = index.resolve_qualname("pkg")
    leaf = index.resolve_qualname("pkg.sub.mod")
    namespace = index.resolve_qualname("pkg.sub")
    assert api is not None and helper is not None and package is not None and leaf is not None
    assert namespace is not None and intern.get_atom(namespace).kind is AtomKind.MODULE
    assert index.resolve_qualname("pkg.api") == api
    assert index.resolve_qualname("consumer.api") == api
    assert index.resolve_qualname("consumer.helper") is None
    assert index.resolve_qualname("pkg._private") is None

    delayed = scopes_by_name["pkg.sub.mod.delayed"]
    binder = scopes_by_name["pkg.sub.mod.Binder"]
    consumer = scopes_by_name["consumer"]
    assert index.resolve_scope_import(delayed, "selected") == (helper,)
    assert index.resolve_scope_import(delayed, "pkg") == (package,)
    assert index.resolve_scope_import(delayed, "leaf") == (leaf,)
    assert index.resolve_scope_import(binder, "chosen") == (helper,)
    assert index.resolve_scope_import(consumer, "*") == (api,)
    assert not index.has_open_star_import(consumer)
    assert index.get_package_submodule_links() == (
        ("pkg", "core", "pkg.core"),
        ("pkg", "sub", "pkg.sub"),
        ("pkg.sub", "mod", "pkg.sub.mod"),
    )
    exports = index.get_module_export_table("pkg")
    assert exports is not None and exports.explicit_all == ("api",)
    assert exports.defined_public_names == ("api", "helper")
    with pytest.raises(IndexError):
        intern.get_port(PortId(0))


@pytest.mark.parametrize("via_star", [False, True])
@pytest.mark.parametrize("explicit_all", [False, True])
def test_reexport_through_module_getattr_retains_open_star_provenance(
    tmp_path: Path, explicit_all: bool, via_star: bool
) -> None:
    provider_source = (
        "def public(): return 'public'\n"
        "def _hidden(): return 'hidden'\n"
        "def __getattr__(name):\n"
        "    if name == '__all__': return ['_hidden']\n"
        "    raise AttributeError(name)\n"
    )
    sources = {
        "provider": provider_source,
        "relay": "from provider import *\n",
        "consumer": "from relay import *\ndef query(): return public()\n",
    }
    owner = "relay" if via_star else "provider"
    if via_star:
        sources["provider"] += "__all__ = ['__getattr__']\n"
        sources["relay"] += "def public(): return 'public'\ndef _hidden(): return 'hidden'\n"
    if explicit_all:
        sources[owner] += "__all__ = ['public']\n"
    for module, source in sources.items():
        (tmp_path / f"{module}.py").write_text(source, encoding="utf-8")

    session = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, enable_smt=False, enable_backfill=False
    )
    assert not session.syntax_residuals
    index = session.sym_index
    units = {
        index.get_scope_unit(sid).qualname: index.get_scope_unit(sid)
        for sid in index.scope_ids_in_project()
    }
    assert index.has_open_star_import(units["relay"].scope_id) is (
        not via_star and not explicit_all
    )
    assert index.has_open_star_import(units["consumer"].scope_id) is not explicit_all
    query = units["consumer.query"]
    (call,) = (stmt for stmt in query.stmts if isinstance(stmt, IRCallStmt))
    evidence = session.pt_solver.call_site_evidence(query.scope_id, call.stmt_id)
    assert evidence.callee_closed is explicit_all
    assert evidence.opaque_effect is not explicit_all
    if explicit_all:
        atom = index.resolve_qualname(f"{owner}.public")
        assert atom is not None
        assert index.resolve_scope_import(units["consumer"].scope_id, "public") == (atom,)


@pytest.mark.parametrize(
    ("statements", "native_result", "expected_open"),
    [
        ("__all__ = ['ordinary']\nfrom export_fixture_provider import *\n", "NameError", True),
        (
            "from export_fixture_provider import *\n__all__: 'annotation' = ['ordinary']\n",
            "ordinary",
            True,
        ),
        (
            "__all__ = ['ordinary']\nif False:\n    from export_fixture_provider import *\n",
            "ordinary",
            False,
        ),
        (
            "__all__ = ['ordinary']\nif 0:\n    from export_fixture_provider import *\n",
            "ordinary",
            False,
        ),
        ("from export_fixture_provider import *; __all__ = ['ordinary']\n", "ordinary", False),
        (
            "__all__ = ['ordinary']\nif True:\n    from export_fixture_provider import *\n",
            "NameError",
            True,
        ),
        (
            "__all__ = ['ordinary']\nfrom export_fixture_provider import *\n__all__ += ['other']\n",
            "NameError",
            True,
        ),
        (
            "if True:\n    from export_fixture_provider import *\n__all__ = ['ordinary']\n",
            "ordinary",
            False,
        ),
        (
            "__all__ = ['ordinary']\nfrom export_fixture_provider import *\n"
            "__all__ = ['ordinary']\n",
            "ordinary",
            False,
        ),
    ],
)
def test_star_export_overwrite_requires_a_later_literal_reset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    statements: str,
    native_result: str,
    expected_open: bool,
) -> None:
    provider = "export_fixture_provider"
    relay = "export_fixture_relay"
    sources = {
        provider: "__all__ = ['__all__', '_hidden']\ndef _hidden(): return 'hidden'\n",
        relay: statements + "def ordinary(): return 'ordinary'\ndef other(): return 'other'\n",
        "consumer": f"from {relay} import *\ndef query(): return ordinary()\n",
    }
    for name, source in sources.items():
        (tmp_path / f"{name}.py").write_text(source, encoding="utf-8")

    monkeypatch.syspath_prepend(str(tmp_path))
    with monkeypatch.context() as importer:
        importer.delitem(sys.modules, provider, raising=False)
        importer.delitem(sys.modules, relay, raising=False)
        try:
            native = run_path(str(tmp_path / "consumer.py"))["query"]
            if native_result == "NameError":
                with pytest.raises(NameError):
                    native()
            else:
                assert native() == native_result
        finally:
            sys.modules.pop(provider, None)
            sys.modules.pop(relay, None)

    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, enable_smt=False, enable_backfill=False
    )
    index = output.sym_index
    table = index.get_module_export_table(relay)
    assert table is not None
    assert table.explicit_all == (None if expected_open else ("ordinary",))
    units = {
        unit.qualname: unit
        for sid in index.scope_ids_in_project()
        if (unit := index.get_scope_unit(sid))
    }
    (call,) = (stmt for stmt in units["consumer.query"].stmts if isinstance(stmt, IRCallStmt))
    evidence = output.pt_solver.call_site_evidence(units["consumer.query"].scope_id, call.stmt_id)
    assert index.has_open_star_import(units["consumer"].scope_id) is expected_open
    assert evidence.callee_closed is not expected_open
    assert evidence.opaque_effect is expected_open


_MUTATING_ANNOTATION = (
    "def marker():\n    global __all__\n    __all__ = ['_hidden']\n    return str\n"
    "__all__: marker() = ['ordinary']\n"
)


@pytest.mark.parametrize(
    ("declaration", "native_raises"),
    [
        (_MUTATING_ANNOTATION, True),
        ("from __future__ import annotations\n" + _MUTATING_ANNOTATION, False),
        (_MUTATING_ANNOTATION + "__all__ = ['ordinary']\n", False),
        ("def marker(): return str\n__all__: marker() = ['ordinary']\n", False),
        ("__all__: list[str] = ['ordinary']\n", False),
        ("__all__: (__all__ := ['_hidden']) = ['ordinary']\n", True),
    ],
)
def test_eager_export_annotation_keeps_effect_time_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    declaration: str,
    native_raises: bool,
) -> None:
    relay = "annotation_fixture_relay"
    consumer = tmp_path / "consumer.py"
    consumer.write_text(
        f"from {relay} import *\ndef query(): return ordinary()\n", encoding="utf-8"
    )
    (tmp_path / f"{relay}.py").write_text(
        declaration + "def ordinary(): return 'ordinary'\ndef _hidden(): return 'hidden'\n",
        encoding="utf-8",
    )

    with monkeypatch.context() as imports:
        imports.syspath_prepend(str(tmp_path))
        imports.delitem(sys.modules, relay, raising=False)
        try:
            native = run_path(str(consumer))["query"]
            if native_raises:
                with pytest.raises(NameError):
                    native()
            else:
                assert native() == "ordinary"
        finally:
            sys.modules.pop(relay, None)

    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, enable_smt=False, enable_backfill=False
    )
    assert not output.syntax_residuals
    index = output.sym_index
    exports = index.get_module_export_table(relay)
    assert exports is not None
    assert exports.explicit_all == (None if native_raises else ("ordinary",))
    scopes = {index.get_scope_unit(sid).qualname: sid for sid in index.scope_ids_in_project()}
    assert index.has_open_star_import(scopes["consumer"]) is native_raises
    scope = index.get_scope_unit(scopes["consumer.query"])
    (call,) = (stmt for stmt in scope.stmts if isinstance(stmt, IRCallStmt))
    evidence = output.pt_solver.call_site_evidence(scope.scope_id, call.stmt_id)
    assert evidence.callee_closed is not native_raises
    assert evidence.opaque_effect is native_raises
