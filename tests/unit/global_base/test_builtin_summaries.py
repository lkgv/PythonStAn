"""Check builtin declarations and arguments reachable from unknown calls."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from pythonstan.tcb_core.global_base.builtin_summaries import (
    BuiltinSummaryRegistry,
    BuiltinTransferKind,
    compute_mutable_escape_closure,
    is_immutable_builtin_kind,
)
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenPortKind,
    SessionInternTable,
)


@pytest.mark.parametrize("name", ("os.getenv", "os.environ.get"))
def test_config_read_preserves_default_and_external_state(name: str) -> None:
    registry = BuiltinSummaryRegistry()
    assert registry._rules is None
    rule = registry.lookup(name)
    assert rule.kind is BuiltinTransferKind.ENV_CONFIG_READ
    assert rule.propagates_default_arg_idx == 1
    assert rule.emits_open_port is OpenPortKind.UNRESOLVED_CONFIG
    assert not rule.mutates_reachable_args
    assert registry.lookup(name) is rule
    with pytest.raises(FrozenInstanceError):
        rule.propagates_default_arg_idx = None


@pytest.mark.parametrize(
    ("name", "kind"),
    (
        ("builtins.len", BuiltinTransferKind.PURE_SCALAR),
        ("builtins.int", BuiltinTransferKind.PURE_SCALAR),
        ("builtins.str", BuiltinTransferKind.PURE_SCALAR),
        ("builtins.float", BuiltinTransferKind.PURE_SCALAR),
        ("builtins.bool", BuiltinTransferKind.PURE_SCALAR),
        ("builtins.bytes", BuiltinTransferKind.PURE_SCALAR),
        ("builtins.isinstance", BuiltinTransferKind.TYPE_PREDICATE),
        ("builtins.issubclass", BuiltinTransferKind.TYPE_PREDICATE),
        ("builtins.getattr", BuiltinTransferKind.ATTR_REFLECT_READ),
        ("builtins.setattr", BuiltinTransferKind.ATTR_REFLECT_WRITE),
        ("builtins.iter", BuiltinTransferKind.ITER_CREATE),
        ("builtins.next", BuiltinTransferKind.ITER_NEXT),
        ("builtins.type", BuiltinTransferKind.PURE_SCALAR),
        ("builtins.super", BuiltinTransferKind.PURE_SCALAR),
        ("list.append", BuiltinTransferKind.CONTAINER_WRITE),
        ("list.extend", BuiltinTransferKind.CONTAINER_WRITE),
        ("list.pop", BuiltinTransferKind.CONTAINER_WRITE),
        ("dict.get", BuiltinTransferKind.CONTAINER_READ),
        ("dict.setdefault", BuiltinTransferKind.CONTAINER_WRITE),
        ("dict.update", BuiltinTransferKind.CONTAINER_WRITE),
        ("dict.keys", BuiltinTransferKind.CONTAINER_READ),
        ("dict.values", BuiltinTransferKind.CONTAINER_READ),
        ("dict.items", BuiltinTransferKind.CONTAINER_READ),
        ("set.add", BuiltinTransferKind.CONTAINER_WRITE),
        ("set.update", BuiltinTransferKind.CONTAINER_WRITE),
        ("importlib.import_module", BuiltinTransferKind.REFLECTIVE_IMPORT),
    ),
)
def test_registered_builtin_transfers_have_specific_rule(
    name: str, kind: BuiltinTransferKind
) -> None:
    rule = BuiltinSummaryRegistry().lookup(name)
    assert rule.qualname == name
    assert rule.kind is kind


@pytest.mark.parametrize("name", ("vendor.extension", "builtins.unknown"))
def test_unknown_external_call_can_mutate_only_reachable_objects(name: str) -> None:
    registry = BuiltinSummaryRegistry()
    assert registry.lookup("builtins.list.append") is registry.lookup("list.append")
    rule = registry.lookup(name)
    assert rule.qualname == name
    assert rule.kind is BuiltinTransferKind.UNMODELED_NATIVE_EXT
    assert rule.emits_open_port is OpenPortKind.EXT_OPEN_TOP
    assert rule.mutates_reachable_args


def test_escape_closure_traverses_immutable_tuple_and_marks_only_mutables() -> None:
    intern = SessionInternTable()
    integer = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "4", const_val=4))
    text = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "word", const_val="word"))
    container = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "tuple", class_qualname="builtins.tuple")
    )
    list_obj = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "list", class_qualname="builtins.list")
    )
    child_obj = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "child"))
    intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "unreachable"))
    heap = {container: (integer, list_obj, text), list_obj: (container, child_obj)}
    visited: list[AtomId] = []

    def neighbors(atom: AtomId) -> tuple[AtomId, ...]:
        visited.append(atom)
        return heap.get(atom, ())

    assert compute_mutable_escape_closure((container, container), neighbors, intern) == (
        list_obj,
        child_obj,
    )
    assert len(visited) == len(set(visited)) == 5
    assert compute_mutable_escape_closure((), neighbors, intern) == ()


def test_builtin_atom_immutability_is_exact() -> None:
    assert {kind for kind in AtomKind if is_immutable_builtin_kind(kind)} == {
        AtomKind.CONST_INT,
        AtomKind.CONST_STR,
        AtomKind.CONST_FLOAT,
        AtomKind.CONST_BOOL,
        AtomKind.CONST_NONE,
        AtomKind.CONST_BYTES,
        AtomKind.STR_TOP,
        AtomKind.INT_TOP,
        AtomKind.FUNCTION,
        AtomKind.BUILTIN_FUNC,
    }
