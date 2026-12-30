"""Exercise value, evaluation, and control-flow preservation through normal TAC."""

from __future__ import annotations

import ast
import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, replace
from textwrap import dedent
from typing import cast

import pytest

from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.options import AbstractInterpOptions


def _execute(
    source: str, env: dict[str, object], cofactoring: bool | None = None
) -> dict[str, object]:
    tree = ast.parse(dedent(source))
    if cofactoring is not None:
        options = AbstractInterpOptions(enable_short_circuit_cofactoring=cofactoring)
        tree = TACLoweringPass("fixture.py", options=options).lower_module(tree)
    exec(compile(tree, "fixture.py", "exec"), env)
    return env


@dataclass(frozen=True)
class _Truth:
    tag: str
    truth: bool | ValueError
    events: list[str]

    def __bool__(self) -> bool:
        self.events.append(f"truth:{self.tag}")
        if isinstance(self.truth, ValueError):
            raise self.truth
        return self.truth


@pytest.mark.parametrize("cofactoring", [True, False])
@pytest.mark.parametrize(
    ("expression", "plan", "selected", "events"),
    [
        ('make("a") or make("b")', {"a": True, "b": False}, "a", ["make:a", "truth:a"]),
        ('make("a") and make("b")', {"a": False, "b": True}, "a", ["make:a", "truth:a"]),
        (
            'make("a") and make("b") and make("c")',
            {"a": True, "b": False, "c": True},
            "b",
            ["make:a", "truth:a", "make:b", "truth:b"],
        ),
        (
            'make("a") or (make("b") and make("c"))',
            {"a": False, "b": True, "c": False},
            "c",
            ["make:a", "truth:a", "make:b", "truth:b", "make:c"],
        ),
        (
            '(make("a") and make("b")) or make("c")',
            {"a": False, "b": True, "c": False},
            "c",
            ["make:a", "truth:a", "truth:a", "make:c"],
        ),
    ],
)
def test_boolean_values_preserve_identity_and_truth_order(
    expression: str,
    plan: dict[str, bool],
    selected: str,
    events: list[str],
    cofactoring: bool,
) -> None:
    trace: list[str] = []
    values = {name: _Truth(name, truth, trace) for name, truth in plan.items()}

    def make(name: str) -> _Truth:
        trace.append(f"make:{name}")
        return values[name]

    out = _execute(f"result = {expression}", {"make": make}, cofactoring)
    assert out["result"] is values[selected]
    assert trace == events


@pytest.mark.parametrize("cofactoring", [True, False])
@pytest.mark.parametrize(
    ("condition", "expected"), [("probe and skipped()", "no"), ("not (probe and skipped())", "yes")]
)
def test_if_short_circuit_tests_the_user_object_once(
    condition: str, expected: str, cofactoring: bool
) -> None:
    trace: list[str] = []

    def skipped() -> None:
        raise AssertionError("short-circuited operand evaluated")

    source = f'if {condition}:\n    value = "yes"\nelse:\n    value = "no"'
    env = {"probe": _Truth("probe", False, trace), "skipped": skipped}
    assert _execute(source, env, cofactoring)["value"] == expected
    assert trace == ["truth:probe"]


@pytest.mark.parametrize("cofactoring", [True, False])
def test_control_expression_preserves_earlier_eager_callee_and_argument(cofactoring: bool) -> None:
    old, new, selected = object(), object(), object()
    trace: list[str] = []

    def sink(left: object, right: object) -> object:
        assert left is old and right is selected
        return right

    def fallback() -> object:
        env.update(left=new, sink=lambda *args: new)
        return selected

    env = dict(sink=sink, left=old, probe=_Truth("probe", False, trace), fallback=fallback)
    controlled = "result = sink(left, probe or fallback())"
    assert _execute(controlled, env, cofactoring)["result"] is selected
    assert trace == ["truth:probe"]
    env.update(left=old, sink=sink)
    ordinary = "sink = sink\nresult = sink(left, right=fallback())"
    assert _execute(ordinary, env, cofactoring)["result"] is selected


@dataclass(frozen=True)
class _Compared:
    name: str
    comparisons: dict[str, _Truth]
    trace: list[str]

    def __lt__(self, other: _Compared) -> _Truth:
        self.trace.append(f"compare:{self.name}:{other.name}")
        return self.comparisons[self.name]


@pytest.mark.parametrize("cofactoring", [True, False])
@pytest.mark.parametrize("first_truth", [True, False])
@pytest.mark.parametrize("predicate", [True, False])
def test_chained_comparison_evaluates_middle_once_and_retains_raw_result(
    cofactoring: bool, first_truth: bool, predicate: bool
) -> None:
    trace: list[str] = []
    comparisons = {
        "a": _Truth("ab", first_truth, trace),
        "b": _Truth("bc", True, trace),
    }

    def make(name: str) -> _Compared:
        trace.append(f"make:{name}")
        return _Compared(name, comparisons, trace)

    expr = 'make("a") < make("b") < make("c")'
    source = (
        f"if {expr}:\n    result = True\nelse:\n    result = False"
        if predicate
        else f"result = {expr}"
    )
    env = _execute(source, {"make": make}, cofactoring)
    expected = ["make:a", "make:b", "compare:a:b", "truth:ab"]
    if first_truth:
        expected += ["make:c", "compare:b:c"]
        if predicate:
            expected.append("truth:bc")
    assert trace == expected
    selected: object = first_truth if predicate else comparisons["b" if first_truth else "a"]
    assert env["result"] is selected


@pytest.mark.parametrize("cofactoring", [None, True, False])
@pytest.mark.parametrize("literal", [False, True])
def test_real_ir_edges_preserve_short_circuit_and_make_option_observable(
    cofactoring: bool | None, literal: bool
) -> None:
    left = '""' if literal else "left()"
    source = f"result = {left} or right()"
    options = (
        None
        if cofactoring is None
        else AbstractInterpOptions(enable_short_circuit_cofactoring=cofactoring)
    )
    original = ast.parse(source)
    lowered = TACLoweringPass("fixture.py", options=options).lower_module(original)
    (scope,), (graph,) = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, lowered)
    jump = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond))
    right = next(
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "right"
    )
    assert right.target is not None
    assert (jump.cond_var == right.target) is (literal and cofactoring is not False)
    block = cfg.BlockId(right.stmt_id)
    assert block in replace(graph, entry_block=jump.false_target).reverse_postorder()
    assert block not in replace(graph, entry_block=jump.true_target).reverse_postorder()
    assert any(
        isinstance(stmt, ir.IRCopyVar) and stmt.target == "result" and stmt.source == right.target
        for stmt in scope.stmts
    )


@dataclass
class _Manager:
    name: str
    trace: list[str]
    fail: bool = False

    def __enter__(self) -> str:
        self.trace.append(f"enter:{self.name}")
        if self.fail:
            raise RuntimeError("entry")
        return self.name

    def __exit__(self, typ: type[BaseException] | None, *ignored: object) -> bool:
        self.trace.append(f"exit:{self.name}:{typ.__name__ if typ else 'normal'}")
        return self.name == "outer"

    async def __aenter__(self) -> str:
        return self.__enter__()

    async def __aexit__(self, typ: type[BaseException] | None, *ignored: object) -> bool:
        return self.__exit__(typ, *ignored)


@pytest.mark.parametrize("asynchronous", [True, False])
@pytest.mark.parametrize("fail", [True, False])
def test_multi_with_preserves_native_entry_exit_and_suppression(
    asynchronous: bool, fail: bool
) -> None:
    async_word = "async " if asynchronous else ""
    source = f"""
        {async_word}def run():
            {async_word}with outer as a, inner as b:
                trace.append(f"body:{{a}}:{{b}}")
                raise ValueError("body")
            trace.append("after")
    """

    def observe(cofactoring: bool | None) -> list[str]:
        trace: list[str] = []
        env: dict[str, object] = {
            "outer": _Manager("outer", trace),
            "inner": _Manager("inner", trace, fail),
            "trace": trace,
        }
        run = cast(Callable[[], object], _execute(source, env, cofactoring)["run"])
        if asynchronous:
            asyncio.run(cast(Coroutine[object, object, object], run()))
        else:
            run()
        return trace

    assert observe(True) == observe(None)


def test_native_comprehension_keeps_iteration_local_and_walrus_in_host_scope() -> None:
    source = """
        x = "host"
        values = [y := f(x) for x in (1, 2)]
        result = (x, y, values)
    """
    assert _execute(source, {"f": lambda number: number + 1}, True)["result"] == ("host", 3, [2, 3])


@dataclass(frozen=True)
class _Point:
    x: int
    y: int


@pytest.mark.parametrize(
    "selected",
    [
        0,
        None,
        [1, 2, 3, 4],
        [1],
        [],
        {"x": 3, "other": 4},
        {"a": 7},
        {"b": 8},
        _Point(1, 2),
        _Point(0, 2),
        7,
        "other",
    ],
)
def test_existing_match_fixtures_keep_subject_and_guard_order(selected: object) -> None:
    source = """
        match subject():
            case 0 | 1:
                result = "literal"
            case None:
                result = "none"
            case [first, *middle, last]:
                result = (first, middle, last)
            case [single]:
                result = ("single", single)
            case [*_]:
                result = "sequence"
            case {"x": value as alias, **rest} if guard(value):
                result = (alias, rest)
            case {"a": alt} | {"b": alt}:
                result = alt
            case Point(a, y=b) if guard(a):
                result = (a, b)
            case int(number):
                result = number
            case _:
                result = "fallback"
    """

    def observe(mode: bool | None) -> tuple[object, list[object]]:
        trace: list[object] = []

        def subject() -> object:
            trace.append("subject")
            return selected

        def guard(value: int) -> bool:
            trace.append(value)
            return value > 0

        result = _execute(source, {"subject": subject, "Point": _Point, "guard": guard}, mode)
        return result["result"], trace

    assert observe(True) == observe(None)


def test_defaults_and_wrappers_keep_control_operand_identity_in_defining_scope() -> None:
    source = """
        @wrap("outer")
        @wrap("inner")
        def target(first: object = probe or fallback(), /, count: int = 4,
                   *args: tuple, flag: object = fallback(), other: object = None,
                   **kwargs: dict) -> object:
            unused: object
            return first, count, flag, other

        class Derived(base(), metaclass=metaclass()):
            def method(self):
                note: object
    """
    trace: list[str] = []
    value = object()

    def wrap(label: str) -> Callable[[object], object]:
        trace.append(f"evaluate:{label}")

        def apply(function: object) -> object:
            trace.append(f"apply:{label}")
            return function

        return apply

    def fallback() -> object:
        trace.append("fallback")
        return value

    def base() -> type[object]:
        trace.append("base")
        return object

    def metaclass() -> type[type]:
        trace.append("metaclass")
        return type

    env: dict[str, object] = {
        "wrap": wrap,
        "fallback": fallback,
        "base": base,
        "metaclass": metaclass,
        "probe": _Truth("probe", False, trace),
    }
    target = cast(Callable[[], object], _execute(source, env, True)["target"])
    assert target() == (value, 4, value, None)
    assert trace[:2] == ["evaluate:outer", "evaluate:inner"]
    assert trace[2:5] == ["truth:probe", "fallback", "fallback"]
    assert trace[5:] == ["apply:inner", "apply:outer", "base", "metaclass"]


def test_inherited_group_handler_and_type_alias_shapes_remain_supported() -> None:
    source = """
        try:
            drop: int
        except* RuntimeError as caught:
            raise lookup(caught) from lookup(caught)
        finally:
            cleanup()
    """
    source = dedent(source)
    if hasattr(ast, "TypeAlias"):
        source += "\ntype LocalAlias = int\n"
    (block,) = TACLoweringPass().lower_module(ast.parse(source)).body
    assert isinstance(block, ast.Try)
    assert isinstance(block.body[0], ast.Pass)
    assert block.handlers[0].name == "caught"
    assert isinstance(block.handlers[0].body[-1], ast.Raise)
    assert block.finalbody


def test_eager_receivers_collections_and_operator_order_survive_lowering() -> None:
    source = """
        class Item:
            def current(self): return 3
        data: list = [2, 7]
        data[1:] += (4,) if data[0] else (5,)
        label, parts = "-", (("a", "b"),)
        label += label.join(*parts) if parts else "(missing)"
        result = (label, *data, -data[1], data[1:] + [Item().current()], {data[0]})
    """
    assert _execute(source, {}, True)["result"] == ("-a-b", 2, 7, 4, -7, [7, 4, 3], {2})


@pytest.mark.parametrize("cofactoring", [False, True])
@pytest.mark.parametrize("comparison", [False, True])
def test_flat_source_chains_lower_without_extra_operand_evaluation(
    comparison: bool, cofactoring: bool
) -> None:
    size, stop = 1200, 749
    trace: list[int] = []
    selected = object()

    def step(index: int) -> object:
        trace.append(index)
        if comparison:
            return -1 if index == stop else index
        return selected if index == stop else None

    operator = " < " if comparison else " or "
    expression = operator.join(f"step({i})" for i in range(size))
    result = _execute(f"result = {expression}", {"step": step}, cofactoring)
    expected = False if comparison else selected
    assert result["result"] is expected
    assert trace == list(range(stop + 1))


@pytest.mark.parametrize("cofactoring", [False, True])
@pytest.mark.parametrize("body", ["result = probe or 1", "if probe or 1: result = 'wrong'"])
def test_throwing_truth_keeps_reachable_handler(cofactoring: bool, body: str) -> None:
    source = f"try:\n    {body}\nexcept ValueError:\n    result = 'handled'"
    probe = _Truth("probe", ValueError("truth"), [])
    assert _execute(source, {"probe": probe}, cofactoring)["result"] == "handled"
    options = AbstractInterpOptions(enable_short_circuit_cofactoring=cofactoring)
    tree = TACLoweringPass(options=options).lower_module(ast.parse(source))
    (scope,), (graph,) = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tree)
    catch = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCatchExc))
    assert cfg.BlockId(catch.stmt_id) in graph.reverse_postorder()
