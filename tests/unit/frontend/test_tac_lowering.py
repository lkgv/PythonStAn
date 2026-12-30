"""Check TAC ordering, annotation erasure, and protocol lowering."""

from __future__ import annotations

import ast
from textwrap import dedent

import pytest

from pythonstan.frontend.tac_lowering import (
    TACLoweringPass,
    desugar_decorator_chain,
    lower_match_to_if_chain,
    lower_trystar_to_try,
)
from pythonstan.utils.ast_helpers import TempVarGenerator


def _parse(source: str) -> ast.Module:
    return ast.parse(dedent(source), type_comments=True)


def _lower(source: str) -> ast.Module:
    original = _parse(source)
    before = ast.dump(original, include_attributes=True)
    pipeline = TACLoweringPass("test.py")
    result = pipeline.lower_module(original)
    assert ast.dump(original, include_attributes=True) == before
    assert ast.dump(result, include_attributes=True) == ast.dump(
        pipeline.lower_module(original), include_attributes=True
    )
    return result


def _calls_in_block(body: list[ast.stmt]) -> list[str]:
    return [
        stmt.value.func.id
        for stmt in body
        if isinstance(stmt, (ast.Assign, ast.Expr))
        and isinstance(stmt.value, ast.Call)
        and isinstance(stmt.value.func, ast.Name)
    ]


def test_raise_evaluates_operands_left_to_right() -> None:
    """Retain both calls in the exception operand and in the explicit cause."""
    result = _lower("raise make_err(fetch_code()) from cause(fetch_more())\nraise")
    assert _calls_in_block(result.body) == ["fetch_code", "make_err", "fetch_more", "cause"]
    raised = result.body[-2]
    assert isinstance(raised, ast.Raise)
    assert isinstance(raised.exc, ast.Name) and isinstance(raised.cause, ast.Name)
    reraised = result.body[-1]
    assert isinstance(reraised, ast.Raise) and reraised.exc is None and reraised.cause is None


def test_annotations_are_discarded_and_future_import_stays_first() -> None:
    """Remove annotation-only writes and preserve the assigned value and future import."""
    assert _lower("x: list[int]").body == []
    result = _lower('"doc"\nfrom __future__ import annotations\nx: int = make()')
    assert ast.get_docstring(result) == "doc"
    future = result.body[1]
    assert isinstance(future, ast.ImportFrom) and future.module == "__future__"
    assert _calls_in_block(result.body) == ["make"]
    assert all(not isinstance(node, ast.AnnAssign) for node in ast.walk(result))


def test_simple_decorators_apply_from_inside_out() -> None:
    """Expand a definition and each decorator call in their application order."""
    tree = _parse("@d1\n@d2\ndef f(): pass")
    definition = tree.body[0]
    assert isinstance(definition, ast.FunctionDef)
    direct = desugar_decorator_chain(definition, TempVarGenerator())
    result = _lower("@d1\n@d2\ndef f(): pass").body
    assert _calls_in_block(direct) == _calls_in_block(result) == ["d2", "d1"]
    raw, inner, outer = result
    assert isinstance(raw, ast.FunctionDef) and not raw.decorator_list
    assert isinstance(inner, ast.Assign) and isinstance(outer, ast.Assign)
    assert isinstance(outer.targets[0], ast.Name) and outer.targets[0].id == "f"
    assert isinstance(inner.targets[0], ast.Name)
    assert isinstance(outer.value, ast.Call) and isinstance(outer.value.args[0], ast.Name)
    assert outer.value.args[0].id == inner.targets[0].id
    assert len(definition.decorator_list) == 2


def test_defaults_are_allocated_once_in_defining_scope() -> None:
    """Hoist defaults, retain argument structure, and discard all type metadata."""
    result = _lower(
        """
        @decorator_factory()
        async def f(p: T=existing, /, x: U=[], c: C=3, *args: A, k: K,
                    flag: F=make_flag(), **kwargs: W) -> R:
            dropped: T
            return sink(x)
        def g():
            local: T
        """
    )
    assert _calls_in_block(result.body)[:2] == ["decorator_factory", "make_flag"]
    assert sum(isinstance(node, ast.List) for node in ast.walk(result)) == 1
    f = next(stmt for stmt in result.body if isinstance(stmt, ast.AsyncFunctionDef))
    assert f.returns is None and all(
        argument.annotation is None for argument in ast.walk(f) if isinstance(argument, ast.arg)
    )
    assert isinstance(f.args.defaults[0], ast.Name) and isinstance(f.args.defaults[1], ast.Name)
    assert isinstance(f.args.defaults[2], ast.Constant)
    assert f.args.kw_defaults[0] is None and isinstance(f.args.kw_defaults[1], ast.Name)
    g = result.body[-1]
    assert isinstance(g, ast.FunctionDef) and isinstance(g.body[0], ast.Pass)


def test_class_header_eager_operands_and_body() -> None:
    """Hoist class header expressions and retain metaclass keywords and body captures."""
    result = _lower(
        """
        @wrap
        class C(base(), *more(), metaclass=make_meta()):
            annotated: T = collect(-x, a + b, sample[1], sample[1:2], factory.attr,
                                   *build(), k=[x, y], values=(x, y), other={x, y})
            def method(self):
                return
        """
    )
    assert _calls_in_block(result.body) == ["base", "more", "make_meta", "wrap"]
    cls = next(stmt for stmt in result.body if isinstance(stmt, ast.ClassDef))
    assert not cls.decorator_list
    assert cls.keywords[0].arg == "metaclass" and isinstance(cls.keywords[0].value, ast.Name)
    assert isinstance(cls.bases[1], ast.Starred) and isinstance(cls.bases[1].value, ast.Name)
    assert "collect" in _calls_in_block(cls.body)


def test_match_subject_bindings_and_guards_are_ordered() -> None:
    """Keep class, sequence, mapping, OR, singleton and guard arms represented."""
    source = """
        match make_subject():
            case 0 | 1:
                case_one()
            case None:
                case_two()
            case [first, *middle, last]:
                case_three()
            case [*_]:
                case_four()
            case [single]:
                one_item()
            case {'x': inner as alias, **rest} if check(inner):
                case_five()
            case {'a': item} | {'b': item}:
                case_six()
            case Point(x, y=yy):
                case_seven()
            case int(number):
                case_eight()
            case _:
                fallback()
    """
    tree = _parse(source)
    match_node = tree.body[0]
    assert isinstance(match_node, ast.Match)
    direct = lower_match_to_if_chain(match_node, TempVarGenerator())
    assert len(direct) == len(match_node.cases) + 2
    result = _lower(source)
    assert _calls_in_block(result.body).count("make_subject") == 1
    assert all(not isinstance(node, ast.Match) for node in ast.walk(result))
    guard_case = direct[7]
    assert isinstance(guard_case, ast.If)
    assert isinstance(guard_case.body[0], ast.Assign) and isinstance(guard_case.body[-1], ast.If)


def test_trystar_preserves_handlers_and_empty_region_stays_valid() -> None:
    """Keep handler identity and rethrow flow while discarding type-only statements."""
    source = """
        try:
            dropped: T
        except* Problem as exc:
            handle(exc)
        finally:
            cleanup()
        for item in things:  # type: E
            removed: T
    """
    original = _parse(source).body[0]
    assert isinstance(original, ast.TryStar)
    plain = lower_trystar_to_try(original)
    assert plain.handlers[0].name == "exc" and plain.finalbody == original.finalbody
    lowered = _lower(source)
    region, iteration = lowered.body
    assert isinstance(region, ast.Try) and isinstance(region.body[0], ast.Pass)
    assert _calls_in_block(region.handlers[0].body) == ["handle"]
    assert isinstance(iteration, ast.For) and iteration.type_comment is None
    assert isinstance(iteration.body[0], ast.Pass)


def test_type_alias_is_removed_on_python_312() -> None:
    """Remove Python 3.12 type aliases and clear generic parameters on definitions."""
    if not hasattr(ast, "TypeAlias"):
        pytest.skip("type statements require Python 3.12")
    result = _lower("type Alias = int\ndef generic[T](arg: T) -> T: return arg")
    assert len(result.body) == 1
    function = result.body[0]
    assert isinstance(function, ast.FunctionDef)
    assert not getattr(function, "type_params", ())


def test_definition_without_type_params_remains_portable() -> None:
    """Support the function node fields available with Python 3.11."""
    original = _parse("def old(): return")
    node = original.body[0]
    if hasattr(node, "type_params"):
        delattr(node, "type_params")
    assert isinstance(TACLoweringPass().lower_module(original).body[0], ast.FunctionDef)
