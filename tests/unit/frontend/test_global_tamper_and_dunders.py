"""Exercise class hook evidence from the frontend and dynamic module epochs."""

import ast
from textwrap import dedent

import pytest

from pythonstan.frontend.global_tamper_indexer import (
    GlobalTamperIndexer,
    scan_ast_module_tamper_clues,
)
from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.ir_nodes import IRScopeUnit
from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor, AtomKind

pytestmark = pytest.mark.tier0


def _lower(
    builder: IRAndCFGBuilder, source: str, module: str = "example", path: str = "example.py"
) -> tuple[IRScopeUnit, ...]:
    text = dedent(source).lstrip()
    tac = TACLoweringPass(path).lower_module(ast.parse(text, filename=path))
    units, _ = builder.build_module(path, module, text, tac)
    return units


def _index(source: str) -> GlobalTamperIndexer:
    index = GlobalTamperIndexer()
    index.ingest_initial_scopes(_lower(IRAndCFGBuilder(), source))
    return index


def test_direct_and_transitive_hooks_include_multiple_bases_and_assignments() -> None:
    index = _index("""
        def size(self):
            return 0

        class LazyProxy:
            def __bool__(self): return False

        class SubProxy(LazyProxy): pass

        class Comparison:
            def __eq__(self, other): return False

        class Combined(SubProxy, Comparison):
            __len__ = size

        class Ordinary(object): pass
    """)
    assert index.all_custom_hook_classes(frozenset({"__bool__"})) == {
        "example.LazyProxy",
        "example.SubProxy",
        "example.Combined",
    }
    assert index.get_class_custom_dunders("example.Combined") == {"__bool__", "__eq__", "__len__"}
    assert index.get_class_custom_dunders("example.Ordinary") == frozenset()
    assert index.get_class_custom_dunders("unregistered") == frozenset()
    assert not index.all_custom_hook_classes(frozenset())
    assert index.all_custom_hook_classes(frozenset({"__len__", "__eq__"})) == {
        "example.Combined",
        "example.Comparison",
    }


def test_local_class_identity_is_lexical_and_aliases_preserve_the_base() -> None:
    index = _index("""
        class Base:
            def __eq__(self, other): return False

        def first():
            class Base:
                def __len__(self): return 0
            Alias = Base
            class Child(Alias): pass
            return Child

        def second():
            class Base: pass
            class Child(Base): pass
            return Child

        class Container:
            class InNamespace(Base): pass
            class Base: pass
            class InLocalNamespace(Base): pass
            def factory(self):
                class Child(Base): pass
                return Child
    """)
    assert index.get_class_custom_dunders("example.first.<locals>.Child") == {"__len__"}
    assert index.get_class_custom_dunders("example.second.<locals>.Child") == frozenset()
    assert index.get_class_custom_dunders("example.Container.InNamespace") == {"__eq__"}
    assert index.get_class_custom_dunders("example.Container.InLocalNamespace") == frozenset()
    assert index.get_class_custom_dunders("example.Container.factory.<locals>.Child") == {"__eq__"}


def test_imported_and_qualified_bases_resolve_independently_of_registration_order() -> None:
    builder = IRAndCFGBuilder()
    base = _lower(
        builder,
        "class Base:\n    def __eq__(self, other): return False\n",
        "pkg.base",
        "pkg/base.py",
    )
    consumer = _lower(
        builder,
        """
        from .base import Base as Local
        import pkg.base as module
        from builtins import object as Plain
        class LocalChild(Local): pass
        class QualifiedChild(module.Base): pass
        class Control(Plain): pass
    """,
        "pkg",
        "pkg/__init__.py",
    )
    index = GlobalTamperIndexer()
    index.ingest_initial_scopes(consumer)
    assert "__bool__" in index.get_class_custom_dunders("pkg.LocalChild")
    assert "pkg.LocalChild" in index.all_custom_hook_classes(frozenset({"__bool__"}))
    index.ingest_initial_scopes(base)
    assert index.get_class_custom_dunders("pkg.LocalChild") == {"__eq__"}
    assert index.get_class_custom_dunders("pkg.QualifiedChild") == {"__eq__"}
    assert index.get_class_custom_dunders("pkg.Control") == frozenset()
    assert not index.all_custom_hook_classes(frozenset({"__bool__"}))
    assert index.all_custom_hook_classes(frozenset({"__eq__"})) == {
        "pkg.LocalChild",
        "pkg.QualifiedChild",
        "pkg.base.Base",
    }
    assert index.current_epoch() == 0


def test_unknown_and_conditional_bases_are_conservative() -> None:
    index = _index("""
        class Plain: pass
        class Lazy:
            def __bool__(self): return False

        if choose():
            Either = Plain
        else:
            Either = Lazy

        class Mixed(Either): pass
        class Unresolved(factory()): pass
        class Descendant(Unresolved): pass
        class CustomMeta(metaclass=meta): pass

        def make(object):
            class Shadowed(object): pass
            return Shadowed
    """)
    assert index.get_class_custom_dunders("example.Mixed") == {"__bool__"}
    for name in ("Unresolved", "Descendant", "CustomMeta", "make.<locals>.Shadowed"):
        assert {"__bool__", "__eq__", "__get__", "__exit__"} <= index.get_class_custom_dunders(
            "example." + name
        )
    assert index.get_class_custom_dunders("example.Plain") == frozenset()


def test_global_base_reassignment_does_not_mask_hooks_or_pollute_a_local_name() -> None:
    index = _index("""
        class Base: pass

        class Hook:
            def __bool__(self): return False

        def replace_base():
            global Base
            Base = Hook

        replace_base()
        class Dynamic(Base): pass

        def factory():
            class Base: pass
            class Control(Base): pass
            return Control
    """)
    assert "__bool__" in index.get_class_custom_dunders("example.Dynamic")
    assert index.get_class_custom_dunders("example.factory.<locals>.Control") == frozenset()


def test_attribute_hook_installation_reaches_the_class_and_existing_subclasses() -> None:
    index = _index("""
        def custom(self): return False
        class Base: pass
        class Child(Base): pass
        class Unrelated: pass
        Alias = Base
        Alias.__bool__ = custom
        Unrelated.metadata = custom
    """)
    assert index.all_custom_hook_classes(frozenset({"__bool__"})) == {
        "example.Base",
        "example.Child",
    }
    assert index.get_class_custom_dunders("example.Unrelated") == frozenset()
    assert index.current_epoch() == 0


def test_unresolved_hook_write_receiver_keeps_all_registered_classes_possible() -> None:
    index = _index("""
        class First: pass
        class Second: pass
        def install(target, custom):
            target.__eq__ = custom
    """)
    assert index.all_custom_hook_classes(frozenset({"__eq__"})) == {
        "example.First",
        "example.Second",
    }


_REFLECTION_SOURCE = """
class Base: pass
class Child(Base): pass
class Other: pass
def implementation(self): return False
"""


@pytest.mark.parametrize(
    "operation",
    [
        "setattr(Base, '__bool__', implementation)",
        "setattr(Base, '__bool__', None)",
        "name = '__bool__'\nsetattr(Base, name, implementation)",
        "from builtins import setattr as assign\nassign(Base, '__bool__', implementation)",
        "import builtins as native\nassign = native.setattr\n"
        "assign(Base, '__bool__', implementation)",
        "if enabled(): setattr = implementation\nsetattr(Base, '__bool__', implementation)",
        "if enabled(): name = '__bool__'\nelse: name = 'plain'\n"
        "setattr(Base, name, implementation)",
        "setattr(Base, '__bool__', implementation, **unknown_keywords)",
    ],
)
def test_visible_builtin_setattr_installs_only_the_named_hook(operation: str) -> None:
    index = _index(_REFLECTION_SOURCE + operation)
    assert index.all_custom_hook_classes(frozenset({"__bool__"})) == {
        "example.Base",
        "example.Child",
    }
    assert index.get_class_custom_dunders("example.Child") == {"__bool__"}
    assert index.get_class_custom_dunders("example.Other") == frozenset()
    assert index.current_epoch() == 0


@pytest.mark.parametrize(
    "operation",
    [
        "setattr(Base, 'plain', implementation)",
        "setattr(Base, 3, implementation)",
        "setattr('example.Base', '__bool__', implementation)",
        "setattr(Base, '__bool__')",
        "def setattr(*args): pass\nsetattr(Base, '__bool__', implementation)",
        "setattr = 'builtins.setattr'\nsetattr(Base, '__bool__', implementation)",
        "def setattr(*args): pass\nsetattr(*(Base, '__bool__', implementation))",
        "setattr(*(Base, '__bool__', implementation), unexpected=1)",
    ],
)
def test_non_hook_names_values_and_shadowed_setters_do_not_install_hooks(operation: str) -> None:
    index = _index(_REFLECTION_SOURCE + operation)
    assert index.get_class_custom_dunders("example.Base") == frozenset()


def test_reflective_resolution_keeps_unknown_name_and_receiver_conservative() -> None:
    names = _index(_REFLECTION_SOURCE + "def install(name): setattr(Base, name, implementation)")
    on_base = {"example.Base", "example.Child"}
    assert names.all_custom_hook_classes(frozenset({"__bool__"})) == on_base
    assert names.all_custom_hook_classes(frozenset({"__eq__"})) == on_base

    targets = _index(
        _REFLECTION_SOURCE + "def install(obj): setattr(obj, '__bool__', implementation)"
    )
    assert targets.all_custom_hook_classes(frozenset({"__bool__"})) == on_base | {"example.Other"}
    assert not targets.all_custom_hook_classes(frozenset({"__eq__"}))


def test_packed_builtin_setattr_keeps_possible_classes_and_hooks() -> None:
    index = _index(_REFLECTION_SOURCE + "setattr(*(Base, '__bool__', implementation))")
    possible_classes = {"example.Base", "example.Child", "example.Other"}
    assert index.all_custom_hook_classes(frozenset({"__bool__"})) == possible_classes
    assert index.all_custom_hook_classes(frozenset({"__eq__"})) == possible_classes


def test_static_module_evidence_follows_aliases_and_scopes() -> None:
    builder = IRAndCFGBuilder()
    scopes = _lower(
        builder,
        """
        import sys as system
        from sys import modules as imported_registry
        system_alias = system
        registry = system_alias.modules
        alias = registry
        registry = alias
        contents = globals
        exported = contents()
        imported_registry["pkg"] = exported
        alias["example"] = exported
        def __getattr__(name): return None
    """,
    )
    assert scan_ast_module_tamper_clues(scopes[0]) == (True, True, True)
    assert scan_ast_module_tamper_clues(scopes[1]) == (False, False, False)
    second = _lower(
        builder,
        """
        import sys as system
        system.modules = replacement
        other = module.__dict__
        def ordinary(): pass
    """,
        "second",
        "second.py",
    )
    assert scan_ast_module_tamper_clues(second[0]) == (True, True, False)
    index = GlobalTamperIndexer()
    index.ingest_initial_scopes((*scopes, *second))
    assert index.has_escaped_globals("example")
    assert index.has_sys_modules_write("example")
    assert index.has_pep562_hook("example")
    assert not index.has_escaped_globals("unseen")
    assert not index.has_sys_modules_write("unseen")
    assert not index.has_pep562_hook("second")


def test_module_registry_aliases_preserve_qualified_leaves_through_cycles() -> None:
    (scope,) = _lower(
        IRAndCFGBuilder(),
        """
        import sys as current
        alias = current
        current = alias.modules
        current["victim"] = replacement
    """,
    )
    assert scan_ast_module_tamper_clues(scope) == (False, True, False)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("exec('name = replacement')", True),
        ("runner = eval\nrunner('(name := replacement)')", True),
        ("import builtins as runtime\nruntime.exec('name = replacement')", True),
        ("from builtins import eval as evaluate\nevaluate('(name := replacement)')", True),
        ("runner = exec", False),
        ("def deferred(): exec('name = replacement')", False),
    ],
)
def test_initial_namespace_execution_exposes_module_globals(source: str, expected: bool) -> None:
    index = _index(source)
    assert index.has_escaped_globals("example") is expected
    assert not index.has_sys_modules_write("example")


def test_late_setattr_growth_advances_the_epoch_once_per_changed_module() -> None:
    scopes = _lower(IRAndCFGBuilder(), "exported = globals()")
    index = GlobalTamperIndexer()
    index.ingest_initial_scopes(scopes)
    site, earlier = StmtId(20), StmtId(10)
    example = AtomDescriptor(AtomKind.MODULE, "example")
    unseen = AtomDescriptor(AtomKind.MODULE, "unseen")
    atom = AtomDescriptor(AtomKind.CLASS, "ignored")
    assert index.current_epoch() == 0
    assert not index.notify_points_to_delta(site, False, False, (example,))
    assert index.notify_points_to_delta(site, True, False, (atom, example, example)) == ("example",)
    assert index.current_epoch() == 1
    assert not index.notify_points_to_delta(site, True, True, (example,))
    assert index.current_epoch() == 1
    assert index.notify_points_to_delta(earlier, True, True, (unseen, example)) == (
        "example",
        "unseen",
    )
    assert index.current_epoch() == 3
    assert index.get_dyn_attr_write_sites("example") == (earlier, site)
    assert index.get_dyn_attr_write_sites("unseen") == (earlier,)
    assert index.get_dyn_attr_write_sites("absent") == ()
    assert index.has_escaped_globals("unseen")
    index.ingest_initial_scopes(scopes)
    assert index.get_dyn_attr_write_sites("example") == (earlier, site)
    assert index.current_epoch() == 3


@pytest.mark.parametrize(
    ("call", "possible_write"),
    [
        ("update({'name': target})", True),
        ("update(name=target)", True),
        ("update(**names)", True),
        ("update(*arguments)", True),
        ("clear()", True),
        ("popitem()", True),
        ("pop('name', target)", True),
        ("setdefault('name')", True),
        ("__setitem__('name', target)", True),
        ("__delitem__('name')", True),
        ("__ior__({'name': target})", True),
        ("__init__({'name': target})", True),
        ("update()", False),
        ("update({}, {})", False),
        ("clear(1)", False),
        ("pop()", False),
        ("pop(key='name')", False),
        ("get('name')", False),
        ("copy()", False),
    ],
)
def test_module_registry_mutator_call_shape(call: str, possible_write: bool) -> None:
    source = f"import sys as system\nregistry = system.modules\nregistry.{call}"
    assert _index(source).has_sys_modules_write("example") is possible_write


@pytest.mark.parametrize(
    ("source", "possible_write"),
    [
        ("from sys import modules as registry\nchange = registry.update\nchange(mapping)", True),
        ("registry = sys.modules\nchange = registry.update\nregistry = {}\nchange(mapping)", True),
        ("registry = sys.modules\nchange = registry.update\nchange = fake\nchange(mapping)", False),
        ("registry = sys.modules\nregistry = {}\nregistry.update(mapping)", False),
        ("registry = {}\nregistry.update(mapping)\nregistry = sys.modules", False),
        ("sys = fake\nsys.modules.update(mapping)", False),
        ("import fake as sys\nsys.modules.update(mapping)", False),
        ("registry = sys.modules.copy()\nregistry.update(mapping)", False),
        ("registry = {}\nregistry.update(mapping)", False),
        (
            "if flag:\n    registry = sys.modules\n"
            "else:\n    registry = {}\nregistry.update(mapping)",
            True,
        ),
        ("def deferred(): sys.modules.update(mapping)", False),
        ("registry = sys.modules\nregistry |= {'name': target}", True),
        ("registry = sys.modules\nregistry |= {}", False),
        ("registry = sys.modules\nregistry = {}\nregistry |= {'name': target}", False),
        ("registry = sys.modules\ndel registry['name']", True),
        ("registry = {}\ndel registry['name']", False),
    ],
)
def test_registry_call_uses_the_reaching_bound_method(source: str, possible_write: bool) -> None:
    index = _index("import sys\n" + source)
    assert index.has_sys_modules_write("example") is possible_write
    assert not index.has_sys_modules_write("unseen")
