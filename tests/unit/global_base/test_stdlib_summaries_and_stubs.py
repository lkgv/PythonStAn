"""Check stdlib tier differences, AST-only extraction, and native protocol controls."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import MappingProxyType
from typing import cast

import pytest

from pythonstan.tcb_core.global_base.builtin_summaries import (
    BuiltinSummaryRegistry,
    BuiltinSummaryRule,
    BuiltinTransferKind as Transfer,
    compute_mutable_escape_closure,
)
from pythonstan.tcb_core.global_base.stdlib_stub_loader import (
    StubCallable,
    StubClass,
    load_stdlib_stub_catalog,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import PointerAnalysisOptions, StdlibSummaryTier as Tier


def test_real_stub_inventory_and_strict_tier_differences() -> None:
    minimal, core, full = (
        load_stdlib_stub_catalog(PointerAnalysisOptions(stdlib_summary_tier=tier)) for tier in Tier
    )
    assert minimal.modules == {"builtins"}
    assert len(core.modules - minimal.modules) == 16 and len(full.stub_modules) == 46
    assert minimal.modules < core.modules < full.modules
    assert minimal.stub_modules == core.stub_modules == frozenset()
    for catalog in (minimal, core, full):
        rule = catalog.lookup("builtins.len")
        assert isinstance(rule, BuiltinSummaryRule) and rule.kind is Transfer.PURE_SCALAR
        append = catalog.lookup("builtins.list.append")
        assert isinstance(append, BuiltinSummaryRule) and append.kind is Transfer.CONTAINER_WRITE
    partial = core.lookup("functools.partial")
    assert minimal.lookup("functools.partial") is None
    assert isinstance(partial, BuiltinSummaryRule) and partial.kind is Transfer.PARTIAL
    assert all(
        catalog.lookup(symbol) is None
        for catalog in (minimal, core)
        for symbol in ("pathlib.Path.joinpath", "urllib.parse.urlparse")
    )
    joinpath = full.lookup("pathlib.Path.joinpath")
    assert isinstance(joinpath, StubCallable)
    assert joinpath.qualname == "pathlib.PurePath.joinpath"
    assert joinpath.signature.vararg == "other" and joinpath.return_constructors == (
        "pathlib.PurePath",
    )
    urlparse = full.lookup("urllib.parse.urlparse")
    assert isinstance(urlparse, StubCallable)
    assert urlparse.return_constructors == ("urllib.parse.ParseResult",)
    assert {"urllib", "urllib.parse"} <= full.stub_modules
    assert full is load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS)
    assert isinstance(full.rules, MappingProxyType) and isinstance(full.symbols, MappingProxyType)


@pytest.mark.parametrize(
    ("qualname", "kind", "wrapped"),
    (
        ("contextlib.contextmanager", Transfer.CONTEXTMANAGER, 0),
        ("contextlib.asynccontextmanager", Transfer.ASYNC_CONTEXTMANAGER, 0),
        ("functools.wraps", Transfer.WRAPS, 0),
        ("functools.partial", Transfer.PARTIAL, 0),
        ("functools.lru_cache", Transfer.LRU_CACHE, None),
        ("functools.cached_property", Transfer.CACHED_PROPERTY, 0),
        ("operator.attrgetter", Transfer.ATTRGETTER, None),
        ("operator.itemgetter", Transfer.ITEMGETTER, None),
        ("operator.methodcaller", Transfer.METHODCALLER, None),
        ("copy.copy", Transfer.SHALLOW_COPY, None),
        ("copy.deepcopy", Transfer.DEEP_COPY, None),
        ("importlib.import_module", Transfer.REFLECTIVE_IMPORT, None),
    ),
)
def test_curated_wrapper_rules_require_verified_external_identity(
    qualname: str, kind: Transfer, wrapped: int | None
) -> None:
    catalog = load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS)
    assert catalog.lookup_rule(qualname, external_identity_verified=False) is None
    assert catalog.lookup_rule(f"builtins.{qualname}", external_identity_verified=True) is None
    rule = catalog.lookup_rule(qualname, external_identity_verified=True)
    assert rule is not None and rule.kind is kind and rule.wrapped_target_arg == wrapped
    assert catalog.lookup(qualname) is rule
    assert isinstance(catalog.lookup_stub(qualname), (StubCallable, StubClass))


def test_property_declaration_tracks_verified_identity_with_open_effects() -> None:
    for tier in Tier:
        catalog = load_stdlib_stub_catalog(tier)
        rule = BuiltinSummaryRegistry(tier).lookup("builtins.property")
        assert catalog.lookup_rule("property", external_identity_verified=True) is None
        assert catalog.lookup_rule("builtins.property", external_identity_verified=False) is None
        assert catalog.lookup_rule("builtins.property", external_identity_verified=True) is rule
        assert rule.kind is Transfer.PROPERTY and rule.wrapped_target_arg == 0
        assert rule.return_atom_kind is None
        assert rule.emits_open_port is ids.OpenPortKind.EXT_OPEN_TOP and rule.mutates_reachable_args


def test_contextmanager_rules_match_lazy_native_ownership() -> None:
    events = []

    @contextmanager
    def wrapped() -> Iterator[str]:
        events.append("enter")
        try:
            yield "sync"
        finally:
            events.append("exit")

    @asynccontextmanager
    async def async_wrapped() -> AsyncIterator[str]:
        events.append("async enter")
        try:
            yield "async"
        finally:
            events.append("async exit")

    async def drive() -> None:
        manager = async_wrapped()
        assert events == ["enter", "exit"]
        async with manager as value:
            assert value == "async"

    manager = wrapped()
    assert events == []
    with manager as value:
        assert value == "sync"
    asyncio.run(drive())
    assert events == ["enter", "exit", "async enter", "async exit"]
    catalog = load_stdlib_stub_catalog(Tier.TIER1_CORE_STDLIB)
    sync = catalog.lookup_rule("contextlib.contextmanager", external_identity_verified=True)
    async_rule = catalog.lookup_rule(
        "contextlib.asynccontextmanager", external_identity_verified=True
    )
    assert sync is not None and sync.kind is Transfer.CONTEXTMANAGER
    assert async_rule is not None and async_rule.kind is Transfer.ASYNC_CONTEXTMANAGER
    assert sync.wrapped_target_arg == async_rule.wrapped_target_arg == 0


@pytest.mark.parametrize("name", ("json.loads", "pickle.loads"))
def test_deserialization_is_open_in_every_registry_tier(name: str) -> None:
    for tier in Tier:
        rule = BuiltinSummaryRegistry(tier).lookup(name)
        assert rule.emits_open_port is ids.OpenPortKind.DESERIALIZE_TAINT
        assert rule.mutates_reachable_args
    assert load_stdlib_stub_catalog(Tier.MINIMAL_BUILTINS).lookup(name) is None
    assert BuiltinSummaryRegistry().lookup(name).kind is Transfer.DESERIALIZE


def test_native_iter_and_next_binding_and_fallback() -> None:
    registry = BuiltinSummaryRegistry()
    choices = iter(("a", "b", "stop"))
    pull = choices.__next__
    sentinel = "stop"
    iterate = registry.lookup("builtins.iter")
    ordinary, sentinel_call = iterate.positional_overload(1), iterate.positional_overload(2)
    assert ordinary is not None and ordinary.protocols == ("__iter__", "__getitem__")
    assert sentinel_call is not None and sentinel_call.protocols == ("__call__", "__eq__")
    assert sentinel_call.bind((pull, sentinel)) == (("callable", pull), ("sentinel", sentinel))
    assert sentinel_call.bind((pull,)) is None and iterate.positional_overload(3) is None
    stream = iter(pull, sentinel)
    read = registry.lookup("builtins.next").positional_overload(2)
    assert read is not None and read.default_on_exception == "builtins.StopIteration"
    assert read.bind((stream, None)) == (("iterator", stream), ("default", None))
    assert read.bind((stream,)) == (("iterator", stream),)
    assert [next(stream, None) for _ in range(3)] == ["a", "b", None]


def test_native_getattr_and_setattr_roles_and_exception_boundary() -> None:
    class Example:
        attr = object()

        def __getattr__(self, name: str) -> object:
            if name == "broken":
                raise ValueError("broken property")
            raise AttributeError(name)

    obj = Example()
    written = object()
    registry = BuiltinSummaryRegistry()
    getter = registry.lookup("builtins.getattr").positional_overload(3)
    setter = registry.lookup("builtins.setattr").positional_overload(3)
    assert getter is not None and setter is not None
    assert getter.bind((obj, "value", written)) == (
        ("object", obj),
        ("name", "value"),
        ("default", written),
    )
    assert getter.default_on_exception == "builtins.AttributeError"
    assert setter.bind((obj, "value", written)) == (
        ("object", obj),
        ("name", "value"),
        ("value", written),
    )
    assert setter.protocols == ("__setattr__",)
    assert getattr(obj, "missing", written) is written
    with pytest.raises(ValueError, match="broken property"):
        getattr(obj, "broken", written)
    bound = setter.bind((obj, "value", written))
    assert bound is not None
    name = dict(bound)["name"]
    assert isinstance(name, str)
    setattr(obj, name, written)
    assert getattr(obj, name) is written


def test_ast_only_and_content_keyed_cache(tmp_path: Path) -> None:
    path = tmp_path / "vendor.py"
    marker = tmp_path / "executed"
    source = (
        f"open({str(marker)!r}, 'w').write('executed')\n"
        "class First:\n    pass\n"
        "async def build(lead, /, count=0, *args, flag, opt=None, **kwargs) -> First:\n"
        "    def inner(): return dict()\n"
        "    return First()\n"
        "def shadow(First): return First()\n"
        "def indirect(): return unknown_callable()\n"
    )
    path.write_text(source, encoding="utf-8")
    old = load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS, root=tmp_path)
    assert not marker.exists()
    build = old.lookup("vendor.build")
    assert isinstance(build, StubCallable) and build.is_async
    assert build.signature.positional_only == ("lead",)
    assert build.signature.positional_or_keyword == ("count",)
    assert build.signature.required_positional == 1
    assert build.signature.keyword_only == (("flag", True), ("opt", False))
    assert build.signature.vararg == "args" and build.signature.kwarg == "kwargs"
    assert build.returns_annotation == "First" and build.return_constructors == ("vendor.First",)
    for name in ("shadow", "indirect"):
        other = old.lookup(f"vendor.{name}")
        assert isinstance(other, StubCallable) and not other.return_constructors
    assert old.lookup("vendor.build.inner") is None
    assert old is load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS, root=tmp_path)
    timestamp = path.stat()
    path.write_text(source.replace("First", "Other"), encoding="utf-8")
    os.utime(path, ns=(timestamp.st_atime_ns, timestamp.st_mtime_ns))
    new = load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS, root=tmp_path)
    assert new is not old and new.lookup("vendor.First") is None
    assert isinstance(old.lookup("vendor.First"), StubClass)
    assert isinstance(new.lookup("vendor.Other"), StubClass)
    assert not marker.exists()


def test_package_aliases_and_inheritance_stop_at_ambiguous_bases(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text(
        "from . import child as sub\n"
        "class Root:\n    def run(self): return list()\n"
        "def sibling(): return sub.Single()\n",
        encoding="utf-8",
    )
    (package / "child.py").write_text(
        "import pkg as namespace\n"
        "from pkg import Root as Alias\n"
        "from . import Root as Relative\n"
        "from .. import Missing\n"
        "class Single(Alias): pass\n"
        "class RelativeSingle(Relative): pass\n"
        "class Mixed(Alias, object): pass\n"
        "class Circular(Circular): pass\n"
        "def factory(): return namespace.Root()\n",
        encoding="utf-8",
    )
    catalog = load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS, root=tmp_path)
    assert catalog.stub_modules == {"pkg", "pkg.child"}
    inherited = catalog.lookup("pkg.child.Single.run")
    assert isinstance(inherited, StubCallable) and inherited.return_constructors == (
        "builtins.list",
    )
    assert catalog.lookup("pkg.child.RelativeSingle.run") is inherited
    assert catalog.lookup("pkg.child.Mixed.run") is None
    assert catalog.lookup("pkg.child.Circular.run") is None
    factory = catalog.lookup("pkg.child.factory")
    assert isinstance(factory, StubCallable) and factory.return_constructors == ("pkg.Root",)
    sibling = catalog.lookup("pkg.sibling")
    assert isinstance(sibling, StubCallable) and sibling.return_constructors == (
        "pkg.child.Single",
    )


def test_tiers_skip_input_reads_and_highest_tier_surfaces_bad_sources(tmp_path: Path) -> None:
    unavailable = tmp_path / "missing"
    assert load_stdlib_stub_catalog(Tier.MINIMAL_BUILTINS, root=unavailable).modules == {"builtins"}
    with pytest.raises(FileNotFoundError, match="unavailable"):
        load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS, root=unavailable)
    bad = tmp_path / "bad.py"
    bad.write_text("def broken(", encoding="utf-8")
    assert "contextlib" in load_stdlib_stub_catalog(Tier.TIER1_CORE_STDLIB, root=tmp_path).modules
    with pytest.raises(SyntaxError) as raised:
        load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS, root=tmp_path)
    assert raised.value.filename == "bad.py"
    with pytest.raises(TypeError, match="StdlibSummaryTier"):
        load_stdlib_stub_catalog(cast("Tier", "unrecognized"))


def test_stub_paths_reject_aliases_duplicates_and_invalid_module_names(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="real directory"):
        load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS, root=link)
    source = real / "entry.py"
    source.write_text("pass\n", encoding="utf-8")
    alias = real / "alias.py"
    alias.symlink_to(source)
    with pytest.raises(ValueError, match="regular source file"):
        load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS, root=real)
    alias.unlink()
    invalid = real / "bad-name.py"
    invalid.write_text("pass\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid standard-library stub path"):
        load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS, root=real)
    invalid.unlink()
    package = real / "entry"
    package.mkdir()
    (package / "__init__.py").write_text("pass\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Multiple standard-library stubs for entry"):
        load_stdlib_stub_catalog(Tier.TIER2_WITH_STUBS, root=real)


def test_mutable_escape_traverses_nested_objects_and_keeps_callable_roots() -> None:
    intern = ids.SessionInternTable()
    mapping = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "dict"))
    sequence = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "list"))
    wrapper = intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.INSTANCE, "tuple", class_qualname="builtins.tuple")
    )
    callback = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, "internal"))
    heap = {mapping: (wrapper,), wrapper: (sequence,), sequence: (callback, mapping)}
    found = compute_mutable_escape_closure(
        (mapping, mapping), lambda atom: heap.get(atom, ()), intern
    )
    assert found == (mapping, sequence, callback)
