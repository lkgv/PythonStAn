"""Compare lexical plans with native CPython scopes and controlled execution."""

from __future__ import annotations

import ast
import symtable
import sys
from collections.abc import Iterator
from textwrap import dedent
from types import CodeType

import pytest

from pythonstan.frontend.closure_and_scope_binder import (
    LexicalBindingPlan,
    build_module_lexical_plans,
    resolve_cell_owner_scope,
)
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.graph.cfg_model import ScopeId


def _plans(source: str, *, normalized: bool = False) -> dict[str, LexicalBindingPlan]:
    tree = ast.parse(dedent(source))
    if normalized:
        tree = TACLoweringPass("sample.py").lower_module(tree)
    original = ast.dump(tree, include_attributes=True)
    plans = build_module_lexical_plans("sample", tree)
    assert ast.dump(tree, include_attributes=True) == original
    return plans


def _run(source: str) -> dict[str, object]:
    namespace: dict[str, object] = {}
    exec(compile(dedent(source), "sample.py", "exec"), namespace)
    return namespace


def _code_scopes(code: CodeType) -> Iterator[CodeType]:
    yield code
    for item in code.co_consts:
        if isinstance(item, CodeType):
            yield from _code_scopes(item)


def _assert_compiler_cells(source: str, plans: dict[str, LexicalBindingPlan]) -> None:
    code = compile(dedent(source), "sample.py", "exec")
    for scope in _code_scopes(code):
        name = "sample" if scope.co_name == "<module>" else f"sample.{scope.co_qualname}"
        assert plans[name].cell_vars == frozenset(scope.co_cellvars), name
        assert plans[name].free_vars == frozenset(scope.co_freevars), name


def test_class_capture_regression_uses_global_instead_of_class_dictionary() -> None:
    source = """
        x = "module"
        class C:
            x = "class"
            def f(self): return x
        result = C().f()
    """
    plans = _plans(source, normalized=True)
    cls, method = plans["sample.C"], plans["sample.C.f"]
    assert _run(source)["result"] == "module"
    assert "x" in cls.local_vars and "x" not in cls.cell_vars
    assert method.local_vars == {"self"}
    assert method.global_vars == {"x"} and not method.free_vars
    assert resolve_cell_owner_scope(method, "x") is None
    _assert_compiler_cells(source, plans)


def test_source_scope_identity_tracks_each_compiler_parent() -> None:
    source = (
        "def outer():\n"
        "    def leaf(): return lambda: None\n"
        "def outer():\n"
        "    def leaf(): return lambda: 1\n"
    )
    plans = build_module_lexical_plans(
        "sample", ast.parse(source), first_scope_id=ScopeId(42), source_text=source
    )
    assert plans["sample"].source_parent_scope is None
    first = plans["sample.outer.<locals>.leaf"]
    second = plans["sample.outer#2.<locals>.leaf"]
    assert first.source_name == second.source_name == "leaf"
    assert first.source_parent_scope == plans["sample.outer"].scope_id
    assert second.source_parent_scope == plans["sample.outer#2"].scope_id
    closure = plans["sample.outer#2.<locals>.leaf.<locals>.<lambda>"]
    assert closure.source_name == "lambda" and closure.source_parent_scope == second.scope_id


def test_original_source_supplies_scope_tree_without_tac() -> None:
    source = "def read():\n    return 1\n"
    expected = build_module_lexical_plans(
        "sample", ast.parse(source), first_scope_id=ScopeId(5), source_text=source
    )
    assert (
        build_module_lexical_plans("sample", None, first_scope_id=ScopeId(5), source_text=source)
        == expected
    )
    with pytest.raises(TypeError, match="TAC tree or original source"):
        build_module_lexical_plans("sample", None)


def test_class_local_shadow_forwards_outer_cell_without_owning_it() -> None:
    source = """
        def outer():
            x = "outer"
            class C:
                x = "class"
                def f(self): return x
            return C().f(), C.x
        result = outer()
    """
    plans = _plans(source)
    outer = plans["sample.outer"]
    cls = plans["sample.outer.<locals>.C"]
    method = plans["sample.outer.<locals>.C.f"]
    table = symtable.symtable(dedent(source), "source.py", "exec")
    (outer_table,) = table.get_children()
    (cls_table,) = outer_table.get_children()
    assert not cls_table.lookup("x").is_free()
    assert cls.local_vars & cls.free_vars == {"x"}
    assert cls.cell_vars == frozenset()
    assert _run(source)["result"] == ("outer", "class")
    assert (
        resolve_cell_owner_scope(cls, "x")
        == resolve_cell_owner_scope(method, "x")
        == outer.scope_id
    )
    _assert_compiler_cells(source, plans)


def test_nonlocal_write_transits_intermediate_function_and_reaches_siblings() -> None:
    source = """
        def outer(x, /):
            def middle():
                def write(value):
                    nonlocal x
                    x = value
                return write
            def read(): return x
            middle()(41)
            return read()
        result = outer(0)
    """
    plans = _plans(source, normalized=True)
    outer = plans["sample.outer"]
    assert {name for name in outer.local_vars if not name.startswith("$")} == {
        "x",
        "middle",
        "read",
    }
    assert outer.cell_vars == {"x"}
    for name in ("middle", "middle.<locals>.write", "read"):
        scope = plans[f"sample.outer.<locals>.{name}"]
        assert scope.free_vars == {"x"} and not scope.cell_vars
        assert resolve_cell_owner_scope(scope, "x") == outer.scope_id
    assert resolve_cell_owner_scope(outer, "x") == outer.scope_id
    assert _run(source)["result"] == 41
    _assert_compiler_cells(source, plans)


@pytest.mark.parametrize("container", ["def", "class"])
def test_explicit_global_blocks_capture_only_in_a_function_scope(container: str) -> None:
    args = "()" if container == "def" else ""
    source = f"""
        x = 1
        def outer():
            x = 2
            {container} middle{args}:
                global x
                def inner(): return x
                {"return inner" if container == "def" else ""}
            return middle()() if {container == "def"} else middle.inner()
        result = outer()
    """
    plans = _plans(source)
    middle = plans["sample.outer.<locals>.middle"]
    sep = ".<locals>." if container == "def" else "."
    inner = plans[f"sample.outer.<locals>.middle{sep}inner"]
    assert middle.global_vars == {"x"}
    if container == "def":
        assert inner.global_vars == {"x"}
        assert resolve_cell_owner_scope(inner, "x") is None
        assert _run(source)["result"] == 1
    else:
        assert middle.free_vars == {"x"}
        assert resolve_cell_owner_scope(inner, "x") == plans["sample.outer"].scope_id
        assert _run(source)["result"] == 2
    _assert_compiler_cells(source, plans)


def test_zero_argument_super_and_dunder_class_share_the_defining_class_cell() -> None:
    source = """
        class Base:
            def invoke(self): return "base"
        class Child(Base):
            def invoke(self):
                def closure(self):
                    return super().invoke(), __class__.__name__
                return closure(self)
            def literal(self):
                __class__ = "frame"
                return lambda: __class__
        result = Child().invoke(), Child().literal()()
    """
    plans = _plans(source, normalized=True)
    owner = plans["sample.Child"]
    method = plans["sample.Child.invoke"]
    closure = plans["sample.Child.invoke.<locals>.closure"]
    assert owner.cell_vars == {"__class__"}
    for consumer in (owner, method, closure):
        assert consumer.injects_dunder_class
        assert resolve_cell_owner_scope(consumer, "__class__") == owner.scope_id
    ordinary = plans["sample.Child.literal"]
    lamb = plans["sample.Child.literal.<locals>.<lambda>"]
    assert not (ordinary.injects_dunder_class or lamb.injects_dunder_class)
    assert ordinary.cell_vars == {"__class__"}
    assert resolve_cell_owner_scope(lamb, "__class__") == ordinary.scope_id
    assert not plans["sample.Base"].injects_dunder_class
    assert _run(source)["result"] == (("base", "Child"), "frame")
    _assert_compiler_cells(source, plans)


def test_nested_class_can_own_and_read_different_dunder_class_cells() -> None:
    source = """
        class Outer:
            def make(self):
                class Inner:
                    lexical = __class__.__name__
                    def classify(self): return __class__.__name__
                return Inner
        made = Outer().make()
        result = made.lexical, made().classify()
    """
    plans = _plans(source)
    outer = plans["sample.Outer"]
    inner = plans["sample.Outer.make.<locals>.Inner"]
    classify = plans["sample.Outer.make.<locals>.Inner.classify"]
    assert outer.injects_dunder_class and inner.injects_dunder_class
    assert inner.cell_vars == inner.free_vars == {"__class__"}
    assert resolve_cell_owner_scope(inner, "__class__") == outer.scope_id
    assert resolve_cell_owner_scope(classify, "__class__") == inner.scope_id
    assert _run(source)["result"] == ("Outer", "Inner")
    _assert_compiler_cells(source, plans)


def test_implicit_nested_class_body_capture_matches_compiler() -> None:
    source = """
        class Outer:
            class Inner:
                reference = __class__
    """
    plans = _plans(source)
    inner = plans["sample.Outer.Inner"]
    owner = plans["sample.Outer"]
    assert owner.injects_dunder_class and not inner.injects_dunder_class
    assert resolve_cell_owner_scope(inner, "__class__") == owner.scope_id
    _assert_compiler_cells(source, plans)


def test_generator_scope_preserves_walrus_target_and_isolates_the_iteration_binding() -> None:
    source = """
        def outer(data):
            target = 0
            stream = ((target := item) for item in data)
            return list(stream), target
        result = outer([2, 3])
    """
    plans = _plans(source, normalized=True)
    host = plans["sample.outer"]
    generator = plans["sample.outer.<locals>.<genexpr>"]
    assert "data" in host.local_vars and "item" not in host.local_vars
    assert generator.local_vars == {".0", "item"}
    assert generator.free_vars == host.cell_vars == {"target"}
    assert resolve_cell_owner_scope(generator, "target") == host.scope_id
    assert _run(source)["result"] == ([2, 3], 3)
    _assert_compiler_cells(source, plans)


@pytest.mark.skipif(sys.version_info < (3, 12), reason="annotation scopes require Python 3.12")
def test_generic_headers_and_class_dict_have_distinct_cell_origins() -> None:
    source = """
        class Container[T]:
            wrapped = list
            type Kind = wrapped[T]
            def inner(self): return T
        def explicit[T](value: T): return value
    """
    plans = _plans(source)
    header = plans["sample.Container.<type_parameters>"]
    cls = plans["sample.Container"]
    method = plans["sample.Container.inner"]
    alias = plans["sample.Container.Kind"]
    assert header.cell_vars >= {"T", ".type_params"}
    assert resolve_cell_owner_scope(method, "T") == header.scope_id
    assert resolve_cell_owner_scope(cls, "T") == header.scope_id
    assert resolve_cell_owner_scope(alias, "T") == header.scope_id
    assert cls.cell_vars == {"__classdict__"}
    assert resolve_cell_owner_scope(alias, "__classdict__") == cls.scope_id
    assert not cls.injects_dunder_class
    assert plans["sample.explicit"].local_vars == {"value"}


def test_two_same_named_scopes_get_distinct_ids_and_closure_origins() -> None:
    source = """
        def outer(p):
            def read(): return p
            return read
        def outer(q):
            def read(): return q
            return read
        genexpr = lambda: 42
        def native():
            async def load(): return 1
            return load
    """
    tree = ast.parse(dedent(source))
    plans = build_module_lexical_plans("pkg.module", tree, first_scope_id=ScopeId(40))
    assert list(plans) == [
        "pkg.module",
        "pkg.module.outer",
        "pkg.module.outer.<locals>.read",
        "pkg.module.outer#2",
        "pkg.module.outer#2.<locals>.read",
        "pkg.module.<lambda>",
        "pkg.module.native",
        "pkg.module.native.<locals>.load",
    ]
    assert [scope.scope_id for scope in plans.values()] == list(range(40, 48))
    for prefix, variable in (("pkg.module.outer", "p"), ("pkg.module.outer#2", "q")):
        captured = plans[f"{prefix}.<locals>.read"]
        assert resolve_cell_owner_scope(captured, variable) == plans[prefix].scope_id
    assert plans == build_module_lexical_plans("pkg.module", tree, first_scope_id=ScopeId(40))


def test_tac_names_roundtrip_and_do_not_alias_real_source_identifiers() -> None:
    source = """
        def choose(_pythonstan_lexical_0, flag):
            def inner(): return _pythonstan_lexical_0
            return (flag or _pythonstan_lexical_0), inner
    """
    plans = _plans(source, normalized=True)
    parent = plans["sample.choose"]
    assert any(name.startswith("$tmp_") for name in parent.local_vars)
    assert parent.cell_vars == {"_pythonstan_lexical_0"}
    assert (
        resolve_cell_owner_scope(plans["sample.choose.<locals>.inner"], "_pythonstan_lexical_0")
        == parent.scope_id
    )
    assert all(not name.startswith("_pythonstan_lexical_x_") for name in parent.local_vars)
    assert plans["sample.choose.<locals>.inner"].free_vars == {"_pythonstan_lexical_0"}


def test_invalid_nonlocal_propagates_cpython_compile_time_error() -> None:
    tree = ast.parse("def f():\n    nonlocal missing\n")
    with pytest.raises(SyntaxError, match="no binding for nonlocal"):
        build_module_lexical_plans("bad", tree)


def test_exact_source_keeps_annotation_and_forwarded_cell_coordinates() -> None:
    source = (
        "\n\ndef outer():\n"
        "    x: int\n"
        "    class C:\n"
        "        x = 1\n"
        "        def method(self): return x\n"
        "    return C\n"
    )
    tac = TACLoweringPass("source.py").lower_module(ast.parse(source))
    plans = build_module_lexical_plans("sample", tac, source_text=source, filename="source.py")
    outer = plans["sample.outer"]
    cls = plans["sample.outer.<locals>.C"]
    method = plans["sample.outer.<locals>.C.method"]
    assert (outer.source_line, cls.source_line, method.source_line) == (3, 5, 7)
    assert outer.cell_vars == {"x"} and cls.local_vars == {"x", "method"}
    assert cls.free_vars == method.symbol_free_vars == {"x"}
    assert not cls.symbol_free_vars
    assert resolve_cell_owner_scope(method, "x") == outer.scope_id
