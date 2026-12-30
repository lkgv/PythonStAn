"""Tests for AST isolation and deterministic graph helpers."""

from __future__ import annotations

import ast

import pytest

from pythonstan.utils.ast_helpers import (
    RenameTransformer,
    TempVarGenerator,
    VarCollector,
    canonical_ast_sha256,
    is_destructurable_ast,
    tarjan_scc,
    toposort_dag,
)

pytestmark = pytest.mark.tier0


def test_temporary_names_and_locations_are_session_local() -> None:
    first = TempVarGenerator()
    second = TempVarGenerator()
    source = ast.parse("\ninput_name").body[0]
    load, store = first.next_load_store_pair(source)
    assert load.id == store.id == second.next_name() == "$tmp_0"
    assert isinstance(load.ctx, ast.Load)
    assert isinstance(store.ctx, ast.Store)
    assert load.lineno == store.lineno == 2
    assert first.next_name() == "$tmp_1"
    assert TempVarGenerator("local_").next_name() == "local_0"


def test_collect_only_current_scope_and_evaluated_headers() -> None:
    tree = ast.parse(
        """
import package.module
import original as alias
from names import *
assigned = outer
del old
@decorate
def f(pos=default, *, missing, named=kw):
    inner = nested
async def g(x=async_default):
    return private
@class_decorator
class C(base, metaclass=meta):
    member = ignored
callback = lambda item=lambda_default: body
"""
    )
    collector = VarCollector()
    assert collector.collect(tree, "load") == {
        "outer",
        "decorate",
        "default",
        "kw",
        "async_default",
        "class_decorator",
        "base",
        "meta",
        "lambda_default",
    }
    assert collector.collect(tree, "store") == {
        "package",
        "alias",
        "assigned",
        "f",
        "g",
        "C",
        "callback",
    }
    assert collector.collect(tree, "del") == {"old"}


def test_rename_copies_ast_and_preserves_the_context_and_span() -> None:
    tree = ast.parse("\nvalue = value + other")
    result = RenameTransformer({"value": "renamed"}).rewrite(tree)
    assert ast.unparse(tree) == "value = value + other"
    assert ast.unparse(result) == "renamed = renamed + other"
    assert isinstance(result, ast.Module)
    assert result.body is not tree.body
    assert isinstance(result.body[0], ast.Assign)
    name = result.body[0].targets[0]
    assert isinstance(name, ast.Name)
    assert isinstance(name.ctx, ast.Store)
    assert name.lineno == 2
    assert ast.unparse(RenameTransformer({}).rewrite(ast.parse("match x:\n case [a,b]: pass")))


def test_normalized_hash_and_unpackable_nodes() -> None:
    original = ast.parse("value = 42")
    assert canonical_ast_sha256(original) == canonical_ast_sha256(
        ast.parse("\n# comment\nvalue=42  # suffix\n")
    )
    assert canonical_ast_sha256(original) != canonical_ast_sha256(ast.parse("value=43"))
    assert len(canonical_ast_sha256(original)) == 64
    assert is_destructurable_ast(ast.parse("[a, b]", mode="eval").body)
    assert is_destructurable_ast(ast.parse("(a, b)", mode="eval").body)
    assert not is_destructurable_ast(ast.Name(id="a", ctx=ast.Store()))


def test_tarjan_deep_chain_without_recursion() -> None:
    result = tarjan_scc(range(5_000), lambda node: (node + 1,))
    assert result == tuple((node,) for node in reversed(range(5_000)))


def test_tarjan_partitions_cycles_and_closed_successors() -> None:
    outgoing = {
        0: (1, 9),
        1: (0, 2),
        2: (2, 3),
        3: (2,),
        4: (2,),
    }
    assert tarjan_scc((4, 1, 2, 0, 3, 4), outgoing.__getitem__) == ((2, 3), (0, 1), (4,))
    assert tarjan_scc((), outgoing.__getitem__) == ()


def test_kahn_uses_minimum_ready_id_and_induces_graph() -> None:
    outgoing = {0: (), 1: (3, 3, 9), 2: (3,), 3: (0,), 4: ()}
    assert toposort_dag((4, 1, 2, 3, 0, 4), outgoing.__getitem__) == (1, 2, 3, 0, 4)
    assert toposort_dag((), outgoing.__getitem__) == ()


@pytest.mark.parametrize("outgoing", [{0: (0,)}, {0: (1,), 1: (0,)}])
def test_kahn_rejects_cycles(outgoing: dict[int, tuple[int, ...]]) -> None:
    with pytest.raises(ValueError, match="Cycle detected in DAG"):
        toposort_dag(tuple(outgoing), outgoing.__getitem__)
