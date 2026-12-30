"""Exercise entry discovery with real project scopes, exports, and bindings."""

import unittest
from pathlib import Path
from runpy import run_path

import pytest

from pythonstan.frontend.entry_discovery import SyntheticEntryRoot, discover_entry_roots
from pythonstan.tcb_core.lattice.intern_table import AtomKind
from pythonstan.tcb_core.options import EntryPointDiscoveryMode as Mode, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput


def _project(folder: Path, sources: dict[str, str]) -> SessionOutput:
    for name, text in sources.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return DemandDrivenOrchestrator().run_project(str(folder), enable_local_refine=False)


def _roots(output: SessionOutput, mode: Mode) -> dict[str, SyntheticEntryRoot]:
    rows = discover_entry_roots(mode, output.sym_index, output.intern)
    assert tuple(sorted(row.target_scope_id for row in rows)) == tuple(
        row.target_scope_id for row in rows
    )
    return {output.intern.get_atom(row.target_atom).qualname: row for row in rows}


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (Mode.MODULE_TOP_ONLY, {"library", "tests"}),
        (Mode.PUBLIC_API_AND_MAIN, {"library", "library.read", "tests"}),
        (Mode.FRAMEWORK_AWARE_ROOTS, {"library", "library.read", "tests", "tests.test_read"}),
    ],
)
def test_discovery_consumes_pointer_options_and_preserves_mode_api(
    tmp_path: Path, mode: Mode, expected: set[str]
) -> None:
    output = _project(
        tmp_path,
        {
            "library.py": "def read(value): return value\ndef _helper(): pass\n",
            "tests.py": "def test_read(fixture): return fixture\n",
        },
    )
    options = PointerAnalysisOptions(entry_point_discovery=mode)
    direct = discover_entry_roots(mode=mode, sym_index=output.sym_index, intern=output.intern)
    configured = discover_entry_roots(
        mode=options, sym_index=output.sym_index, intern=output.intern
    )
    assert configured == direct
    assert {output.intern.get_atom(root.target_atom).qualname for root in configured} == expected
    assert all(
        root.open_caller and len(root.external_parameters) == 1
        for root in configured
        if root.reason != "module_main"
    )


def test_framework_tracks_methods_of_collected_pytest_classes(tmp_path: Path) -> None:
    output = _project(
        tmp_path,
        {
            "tests.py": (
                "class TestStorage(object):\n"
                "    def test_load(self, fixture): pass\n"
                "    def helper(self): pass\n"
                "class TestConstructed:\n"
                "    def __init__(self): pass\n"
                "    def test_other(self): pass\n"
                "class TestHidden:\n"
                "    __test__ = False\n"
                "    def test_other(self): pass\n"
                "class Helper:\n"
                "    def test_other(self): pass\n"
            )
        },
    )
    before = _roots(output, Mode.PUBLIC_API_AND_MAIN)
    roots = _roots(output, Mode.FRAMEWORK_AWARE_ROOTS)
    (name,) = set(roots) - set(before)
    assert name == "tests.TestStorage.test_load"
    assert roots[name].reason == "test_case" and roots[name].open_caller
    assert roots[name].external_parameters == ("self", "fixture")
    assert roots[name].owner_cls_atom is not None
    assert not output.pt_solver.is_all_callers_closed(roots[name].target_scope_id)


def test_exported_class_item_protocols_keep_their_caller_boundary(tmp_path: Path) -> None:
    output = _project(
        tmp_path,
        {
            "sample.py": (
                "class Store(object):\n"
                "    def __getitem__(self, key): return key\n"
                "    def __setitem__(self, key, value): pass\n"
                "    def __delitem__(self, key): pass\n"
                "    def _private(self): pass\n"
            )
        },
    )
    assert set(_roots(output, Mode.MODULE_TOP_ONLY)) == {"sample"}
    roots = _roots(output, Mode.PUBLIC_API_AND_MAIN)
    item_methods = ("__getitem__", "__setitem__", "__delitem__")
    assert set(roots) == {"sample", "sample.Store"} | {
        f"sample.Store.{name}" for name in item_methods
    }
    for name in item_methods:
        root = roots[f"sample.Store.{name}"]
        assert root.reason == "public_method" and root.open_caller
        assert root.owner_cls_atom == roots["sample.Store"].target_atom
        assert not output.pt_solver.is_all_callers_closed(root.target_scope_id)
    assert roots["sample.Store.__setitem__"].external_parameters == ("self", "key", "value")


def test_export_aliases_and_empty_all_gate_library_roots(tmp_path: Path) -> None:
    output = _project(
        tmp_path,
        {
            "pkg/__init__.py": (
                "from ._impl import Store as KVStore, _hook as _publish\n"
                "__all__ = ['KVStore', '_publish']\n"
                "def another(): pass\n"
            ),
            "pkg/_impl.py": (
                "__all__ = []\n"
                "class Store:\n"
                "    def __init__(self, path): pass\n"
                "    def set(self, key, /, value, *extra, ttl=None, **kw): pass\n"
                "    def __iter__(self): return self\n"
                "    def _save(self): pass\n"
                "    def __repr__(self): return 'state'\n"
                "def _hook(event): pass\n"
                "def unused(): pass\n"
            ),
            "tests/test_sample.py": "def test_api(): pass\ndef helper(): pass\n",
        },
    )
    module = _roots(output, Mode.MODULE_TOP_ONLY)
    assert set(module) == {"pkg", "pkg._impl", "tests.test_sample"}
    assert all(row.reason == "module_main" and not row.open_caller for row in module.values())
    public = _roots(output, Mode.PUBLIC_API_AND_MAIN)
    assert set(public) - set(module) == {
        "pkg._impl.Store",
        "pkg._impl.Store.__init__",
        "pkg._impl.Store.set",
        "pkg._impl.Store.__iter__",
        "pkg._impl._hook",
    }
    instance_method = public["pkg._impl.Store.set"]
    assert instance_method.reason == "public_method" and instance_method.open_caller
    assert instance_method.owner_cls_atom == public["pkg._impl.Store"].target_atom
    assert output.intern.get_atom(instance_method.target_atom).kind is AtomKind.FUNCTION
    assert instance_method.external_parameters == ("self", "key", "value", "extra", "ttl", "kw")
    assert public["pkg._impl._hook"].external_parameters == ("event",)
    framework = _roots(output, Mode.FRAMEWORK_AWARE_ROOTS)
    assert set(framework) - set(public) == {"tests.test_sample.test_api"}
    assert framework["tests.test_sample.test_api"].open_caller
    assert framework["tests.test_sample.test_api"].reason == "test_case"


def test_framework_routes_commands_hooks_and_aliased_test_base(tmp_path: Path) -> None:
    output = _project(
        tmp_path,
        {
            "entries.py": """\
from flask import Flask as App
import fastapi as api
import click as cli
from pluggy import HookimplMarker as Marker
from unittest.case import TestCase as Case
__all__ = []
app = App(__name__)
routes = api.APIRouter()
alias = routes
impl = Marker("plugin")

@app.route("/")
def _flask(v): pass

@alias.get("/")
@impl
def _fastapi(item): pass

@cli.group()
def _group(): pass

@_group.command("save")
def _command(path): pass

@impl(tryfirst=True)
def _hook(config): pass

class _First(Case):
    def test_first(self): pass

Alias = _First

class _Next(Alias):
    def setUp(self): pass
    def test_second(self): pass
    def _helper(self): pass
""",
        },
    )
    assert set(_roots(output, Mode.PUBLIC_API_AND_MAIN)) == {"entries"}
    rows = _roots(output, Mode.FRAMEWORK_AWARE_ROOTS)
    assert {name for name, row in rows.items() if row.reason == "framework_route"} == {
        "entries._flask",
        "entries._fastapi",
        "entries._group",
        "entries._command",
        "entries._hook",
    }
    assert {name for name, row in rows.items() if row.reason == "test_case"} == {
        "entries._First.test_first",
        "entries._Next.setUp",
        "entries._Next.test_second",
    }
    assert rows["entries._hook"].external_parameters == ("config",)


def test_unittest_candidates_across_effects_keep_external_parameters_open(tmp_path: Path) -> None:
    output = _project(
        tmp_path,
        {
            "suite_examples.py": """\
from unittest import TestCase as Captured
import unittest as unit
__all__ = []
settings = {}
settings["TZ"] = "UTC"
def initialize():
    return settings["TZ"]
initialize()

class _Qualified(unit.TestCase):
    def setUp(self): pass
    def test_probe(self): pass

class _Captured(Captured):
    def test_other(self): pass

class Replacement:
    class TestCase:
        pass

unit = Replacement()
class _Shadowed(unit.TestCase):
    def test_absent(self): pass
"""
        },
    )
    modes = _roots(output, Mode.PUBLIC_API_AND_MAIN)
    assert set(modes) == {"suite_examples"}
    roots = _roots(output, Mode.FRAMEWORK_AWARE_ROOTS)
    assert set(roots) - set(modes) == {
        "suite_examples._Qualified.setUp",
        "suite_examples._Qualified.test_probe",
        "suite_examples._Captured.test_other",
    }
    for name, root in roots.items():
        if name in modes:
            continue
        assert root.open_caller and root.external_parameters == ("self",)
        assert not output.pt_solver.is_all_callers_closed(root.target_scope_id)


def test_unittest_ordinary_methods_only_have_an_instance_hint(tmp_path: Path) -> None:
    source = """\
import unittest as unit
alias = unit.TestCase
seen = []
class TestOrdinary(alias):
    @classmethod
    def setUpClass(cls): seen.append(cls)
    def setUp(receiver): seen.append(type(receiver))
    def test_probe(receiver): seen.append(type(receiver))
    @staticmethod
    def test_static(): seen.append('static')
"""
    output = _project(tmp_path, {"test_fixture.py": source})
    native = run_path(str(tmp_path / "test_fixture.py"))
    owner = native["TestOrdinary"]
    result = unittest.TestLoader().loadTestsFromTestCase(owner).run(unittest.TestResult())
    assert result.wasSuccessful() and result.testsRun == 2
    assert native["seen"] == [owner, owner, owner, owner, "static"]
    rows = _roots(output, Mode.FRAMEWORK_AWARE_ROOTS)
    assert {name for name, row in rows.items() if row.unittest_instance_hint} == {
        "test_fixture.TestOrdinary.setUp",
        "test_fixture.TestOrdinary.test_probe",
    }
    assert rows["test_fixture.TestOrdinary.test_probe"].open_caller
    assert rows["test_fixture.TestOrdinary.setUpClass"].open_caller
    assert not any(
        row.unittest_instance_hint for row in _roots(output, Mode.PUBLIC_API_AND_MAIN).values()
    )


@pytest.mark.parametrize("patched", [False, True])
def test_explicit_receiver_redirection_retains_the_root_without_a_hint(
    tmp_path: Path, patched: bool
) -> None:
    hook = (
        ""
        if patched
        else (
            "    def __getattribute__(self, name):\n"
            "        if name == 'test_probe': return Foreign().probe\n"
            "        return super().__getattribute__(name)\n"
        )
    )
    patch = "TestRedirected.test_probe = lambda self: Foreign().probe()\n" if patched else ""
    source = (
        "from unittest import TestCase\nseen = []\n"
        "class Foreign:\n    def probe(self): seen.append(type(self))\n"
        "class TestRedirected(TestCase):\n"
        "    def test_probe(self): seen.append(type(self))\n" + hook + patch
    )
    output = _project(tmp_path, {"test_fixture.py": source})
    native = run_path(str(tmp_path / "test_fixture.py"))
    result = (
        unittest.TestLoader()
        .loadTestsFromTestCase(native["TestRedirected"])
        .run(unittest.TestResult())
    )
    assert result.wasSuccessful() and native["seen"] == [native["Foreign"]]
    root = _roots(output, Mode.FRAMEWORK_AWARE_ROOTS)["test_fixture.TestRedirected.test_probe"]
    assert root.open_caller and not root.unittest_instance_hint


def test_unittest_constructor_setter_can_replace_the_bound_method(tmp_path: Path) -> None:
    source = """\
from unittest import TestCase
seen = []
class Foreign:
    def probe(self): seen.append(type(self))
class TestRedirected(TestCase):
    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        if name == '_testMethodName':
            super().__setattr__('test_probe', Foreign().probe)
    def test_probe(self): seen.append(type(self))
"""
    output = _project(tmp_path, {"test_fixture.py": source})
    native = run_path(str(tmp_path / "test_fixture.py"))
    result = (
        unittest.TestLoader()
        .loadTestsFromTestCase(native["TestRedirected"])
        .run(unittest.TestResult())
    )
    assert result.wasSuccessful() and native["seen"] == [native["Foreign"]]
    root = _roots(output, Mode.FRAMEWORK_AWARE_ROOTS)["test_fixture.TestRedirected.test_probe"]
    assert root.open_caller and not root.unittest_instance_hint


def test_unittest_member_rebinding_drops_namespace_candidate_but_keeps_captured_base(
    tmp_path: Path,
) -> None:
    output = _project(
        tmp_path,
        {
            "suite_examples.py": """\
from unittest import TestCase as Captured
import unittest as unit
__all__ = []
class Replaced:
    pass
alias = unit
alias.TestCase = Replaced
class _Shadow(unit.TestCase):
    def test_absent(self): pass
class _Original(Captured):
    def test_present(self): pass
"""
        },
    )
    assert set(_roots(output, Mode.FRAMEWORK_AWARE_ROOTS)) == {
        "suite_examples",
        "suite_examples._Original.test_present",
    }


@pytest.mark.parametrize("receiver", ["alias", "unit.case"])
def test_unittest_child_member_write_cannot_be_reconstructed_via_import_or_parent(
    tmp_path: Path, receiver: str
) -> None:
    output = _project(
        tmp_path,
        {
            "suite_examples.py": f"""\
import unittest as unit
from unittest import case as cases
from unittest.case import TestCase as Captured
__all__ = []
class Replaced:
    pass
alias = cases
{receiver}.TestCase = Replaced
from unittest.case import TestCase as Refetched
class _ViaParent(unit.case.TestCase):
    def test_absent(self): pass
class _ViaAlias(cases.TestCase):
    def test_absent(self): pass
class _ViaImport(Refetched):
    def test_absent(self): pass
class _FromTop(unit.TestCase):
    def test_present(self): pass
class _FromSnapshot(Captured):
    def test_present(self): pass
cases.TestCase = Captured
class _Restored(unit.case.TestCase):
    def test_present(self): pass
"""
        },
    )
    roots = _roots(output, Mode.FRAMEWORK_AWARE_ROOTS)
    assert set(roots) == {
        "suite_examples",
        "suite_examples._FromTop.test_present",
        "suite_examples._FromSnapshot.test_present",
        "suite_examples._Restored.test_present",
    }
    assert all(root.open_caller for name, root in roots.items() if name != "suite_examples")


@pytest.mark.parametrize(
    ("member", "requested", "base"),
    [
        ("TestCase", "Captured", "unit.TestCase"),
        ("case", "captured_module", "unit.case.TestCase"),
    ],
)
def test_custom_module_setter_cannot_authenticate_a_fresh_unittest_base(
    tmp_path: Path, member: str, requested: str, base: str
) -> None:
    replacement = "Replacement" if member == "TestCase" else "Namespace()"
    output = _project(
        tmp_path,
        {
            "suite_examples.py": f"""\
from types import ModuleType
from unittest.case import TestCase as Captured
from unittest import case as captured_module
import unittest as unit
__all__ = []
class Replacement:
    pass
class Namespace:
    TestCase = Replacement
class Redirect(ModuleType):
    def __setattr__(self, key, value):
        if key == {member!r}:
            value = {replacement}
        return super().__setattr__(key, value)
unit.__class__ = Redirect
unit.{member} = {requested}
class _ViaNamespace({base}):
    def test_absent(self): pass
class _FromSnapshot(Captured):
    def test_present(self): pass
"""
        },
    )
    assert set(_roots(output, Mode.FRAMEWORK_AWARE_ROOTS)) == {
        "suite_examples",
        "suite_examples._FromSnapshot.test_present",
    }


@pytest.mark.parametrize(
    "shadow",
    [
        "app = Local()",
        "app.route = Local().route",
        "setattr(app, 'route', Local().route)",
        "if unknown:\n    app = Local()",
        "override()",
    ],
)
def test_route_like_object_rebindings_do_not_establish_framework_identity(
    tmp_path: Path, shadow: str
) -> None:
    output = _project(
        tmp_path,
        {
            "program.py": (
                "from flask import Flask as App\n"
                "__all__ = []\n"
                "class Local:\n"
                "    def route(self, path): return lambda fn: fn\n"
                "app = App(__name__)\n" + shadow + "\n@app.route('/')\ndef _fake(): pass\n"
            )
        },
    )
    assert set(_roots(output, Mode.FRAMEWORK_AWARE_ROOTS)) == {"program"}


def test_package_shadow_and_plain_decorator_names_are_not_framework_identity(
    tmp_path: Path,
) -> None:
    output = _project(
        tmp_path,
        {
            "flask.py": "__all__ = []\nclass Flask: pass\n",
            "project.py": (
                "from flask import Flask\n"
                "__all__ = []\n"
                "f = Flask()\n"
                "@f.route('/')\n"
                "def _fake_route(): pass\n"
                "def hookimpl(f): return f\n"
                "@hookimpl\n"
                "def _fake_hook(): pass\n"
                "class TestCase: pass\n"
                "class _FakeTests(TestCase):\n"
                "    def test_fake(self): pass\n"
                "def test_outside_collection_file(): pass\n"
            ),
        },
    )
    assert set(_roots(output, Mode.FRAMEWORK_AWARE_ROOTS)) == {"flask", "project"}


def test_rebound_export_does_not_report_its_old_definition(tmp_path: Path) -> None:
    output = _project(
        tmp_path,
        {
            "sample.py": (
                "__all__ = ['available', 'old', 'alias']\n"
                "def available(): pass\n"
                "def old(): pass\n"
                "def _aliased(): pass\n"
                "alias = _aliased\n"
                "old = 1\n"
            )
        },
    )
    rows = _roots(output, Mode.PUBLIC_API_AND_MAIN)
    assert set(rows) == {"sample", "sample.available", "sample._aliased"}


def test_framework_factory_uses_local_import_and_never_assumes_parameter_identity(
    tmp_path: Path,
) -> None:
    output = _project(
        tmp_path,
        {
            "sample.py": """\
__all__ = []
def builder(router):
    from fastapi import APIRouter as LocalRouter
    local = LocalRouter()
    @local.get("/")
    def _bound(): pass
    @router.get("/")
    def _unproved(): pass
    return local
""",
        },
    )
    assert set(_roots(output, Mode.FRAMEWORK_AWARE_ROOTS)) == {
        "sample",
        "sample.builder.<locals>._bound",
    }


def _framework_project(folder: Path, sources: dict[str, str]) -> SessionOutput:
    for name, text in sources.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    opts = PointerAnalysisOptions(entry_point_discovery=Mode.FRAMEWORK_AWARE_ROOTS)
    return DemandDrivenOrchestrator().run_project(
        str(folder), enable_local_refine=False, pointer_opts=opts
    )


def _solved_call_edges(output: SessionOutput) -> set[tuple[str, str]]:
    return {(e.caller_scope, e.callee_qualname) for e in output.pt_solver.call_edges()}


def test_pytest_fixtures_conftest_inheritance_alias_and_yield_flow(tmp_path: Path) -> None:
    from pythonstan.frontend.pytest_protocol_discovery import discover_pytest_bindings

    output = _framework_project(
        tmp_path,
        {
            "conftest.py": (
                "import pytest\n"
                "class BaseClient:\n    def ping(self): return 'base'\n"
                "class Handle:\n    def close(self): return 'closed'\n"
                "@pytest.fixture\ndef client(): return BaseClient()\n"
                "@pytest.fixture(name='aliased_handle')\ndef _make_handle(): yield Handle()\n"
            ),
            "suite/conftest.py": (
                "from pytest import fixture\n"
                "class SubClient:\n    def ping(self): return 'sub'\n"
                "@fixture\ndef client(): return SubClient()\n"
            ),
            "suite/test_service.py": (
                "import pytest\n"
                "class LocalToken:\n    def verify(self): return True\n"
                "@pytest.fixture\ndef token(): return LocalToken()\n"
                "def test_flow(client, aliased_handle, token):\n"
                "    client.ping(); aliased_handle.close(); token.verify()\n"
            ),
        },
    )
    fixtures, rows = discover_pytest_bindings(output.sym_index)
    assert rows == ()
    by_param = {
        (output.sym_index.get_scope_unit(b.consumer_scope).qualname, b.param_name): b
        for b in fixtures
    }
    assert by_param[("suite.test_service.test_flow", "aliased_handle")].is_yield_fixture is True
    assert by_param[("suite.test_service.test_flow", "client")].is_yield_fixture is False
    (client_sid,) = by_param[("suite.test_service.test_flow", "client")].fixture_scopes
    assert output.sym_index.get_scope_unit(client_sid).module_qualname == "suite.conftest"
    edges = _solved_call_edges(output)
    assert ("suite.test_service.test_flow", "suite.conftest.SubClient.ping") in edges
    assert ("suite.test_service.test_flow", "conftest.BaseClient.ping") not in edges
    assert ("suite.test_service.test_flow", "conftest.Handle.close") in edges
    assert ("suite.test_service.test_flow", "suite.test_service.LocalToken.verify") in edges


def test_pytest_ambiguous_non_ancestor_conftests_prune_to_lca(tmp_path: Path) -> None:
    from pythonstan.frontend.pytest_protocol_discovery import discover_pytest_bindings

    output = _framework_project(
        tmp_path,
        {
            "suites/conftest.py": (
                "import pytest\n"
                "class RootItem:\n    def act(self): pass\n"
                "@pytest.fixture\ndef shared(): return RootItem()\n"
            ),
            "suites/a/conftest.py": "import pytest\n@pytest.fixture\ndef shared(): return 1\n",
            "suites/b/conftest.py": "import pytest\n@pytest.fixture\ndef shared(): return 2\n",
            "suites/c/conftest.py": "import pytest\n@pytest.fixture\ndef shared(): return 3\n",
            "external/test_consumer.py": "def test_check(shared): shared.act()\n",
        },
    )
    fixtures, _ = discover_pytest_bindings(output.sym_index)
    (binding,) = [
        b
        for b in fixtures
        if output.sym_index.get_scope_unit(b.consumer_scope).module_qualname
        == "external.test_consumer"
    ]
    assert binding.param_name == "shared" and len(binding.fixture_scopes) == 1
    assert output.sym_index.get_scope_unit(binding.fixture_scopes[0]).module_qualname == "suites.conftest"
    assert not output.pt_solver.is_all_callers_closed(binding.consumer_scope)
    assert ("external.test_consumer.test_check", "suites.conftest.RootItem.act") in _solved_call_edges(output)


def test_pytest_parametrize_binds_constants_and_symbols_with_open_soundness(tmp_path: Path) -> None:
    from pythonstan.frontend.pytest_protocol_discovery import discover_pytest_bindings

    output = _framework_project(
        tmp_path,
        {
            "test_params.py": (
                "import pytest\n"
                "class Alpha:\n    def execute(self): return 1\n"
                "class Beta:\n    def execute(self): return 2\n"
                "ALPHA = Alpha()\nBETA = Beta()\n"
                "@pytest.mark.parametrize('actor, label', [(ALPHA, 'first'), pytest.param(BETA, 'second')])\n"
                "def test_dispatch(actor, label): actor.execute()\n"
                "@pytest.mark.parametrize('dyn', [x for x in (1, 2)])\n"
                "def test_dynamic(dyn): return dyn\n"
            )
        },
    )
    _fixtures, rows = discover_pytest_bindings(output.sym_index)
    dispatch_rows = [
        r for r in rows if output.sym_index.get_scope_unit(r.consumer_scope).qualname == "test_params.test_dispatch"
    ]
    assert len(dispatch_rows) == 2
    assert all(r.param_names == ("actor", "label") and len(r.row_expr_spans) == 2 for r in dispatch_rows)
    edges = _solved_call_edges(output)
    assert ("test_params.test_dispatch", "test_params.Alpha.execute") in edges
    assert ("test_params.test_dispatch", "test_params.Beta.execute") in edges
    assert not output.pt_solver.is_all_callers_closed(dispatch_rows[0].consumer_scope)


def test_threading_and_executor_submit_callbacks_dispatch_first_order_targets(tmp_path: Path) -> None:
    from pythonstan.tcb_core.global_base.builtin_summaries import BuiltinSummaryRegistry, BuiltinTransferKind
    from pythonstan.tcb_core.global_base.stdlib_stub_loader import StubCallable, load_stdlib_stub_catalog
    from pythonstan.tcb_core.options import StdlibSummaryTier

    registry = BuiltinSummaryRegistry()
    assert registry.lookup("threading.Thread").kind is BuiltinTransferKind.CALLBACK_DISPATCH
    assert registry.lookup("concurrent.futures.ThreadPoolExecutor.submit").kind is BuiltinTransferKind.CALLBACK_DISPATCH
    catalog = load_stdlib_stub_catalog(StdlibSummaryTier.TIER2_WITH_STUBS)
    assert "threading" in catalog.stub_modules and isinstance(catalog.lookup_stub("threading.Thread.start"), StubCallable)
    output = _framework_project(
        tmp_path,
        {
            "jobs.py": (
                "import threading\n"
                "from concurrent.futures import Executor, ProcessPoolExecutor, ThreadPoolExecutor\n"
                "class Payload:\n    def handle(self): return 'ok'\n"
                "class Extra:\n    def audit(self): return 'done'\n"
                "def thread_job(item, *, extra=None):\n"
                "    item.handle()\n    if extra is not None: extra.audit()\n"
                "def pool_job(item): item.handle()\n"
                "def proc_job(*, item): item.handle()\n"
                "def unbound_job(item): item.handle()\n"
                "def launch_all():\n"
                "    worker = threading.Thread(target=thread_job, args=(Payload(),), kwargs={'extra': Extra()})\n"
                "    worker.start()\n"
                "    tpool = ThreadPoolExecutor(max_workers=2)\n"
                "    tpool.submit(pool_job, Payload())\n"
                "    with ProcessPoolExecutor() as ppool:\n        ppool.submit(proc_job, item=Payload())\n"
                "    Executor.submit(tpool, unbound_job, Payload())\n"
            )
        },
    )
    edges = _solved_call_edges(output)
    for fn in ("thread_job", "pool_job", "proc_job", "unbound_job"):
        assert ("jobs.launch_all", f"jobs.{fn}") in edges
        assert (f"jobs.{fn}", "jobs.Payload.handle") in edges
    assert ("jobs.thread_job", "jobs.Extra.audit") in edges
