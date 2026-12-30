"""Exercise C3, descriptors, and conservative symbolic class construction."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest
from tests.fixtures.contract_mocks import StubSymbolIndexView

from pythonstan.graph.cfg_model import ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.ir_nodes import (
    IRAllocObj,
    IRAssignConst,
    IRCallStmt,
    IRClassDef,
    IRCopyVar,
    IRFuncDef,
    IRReturnStmt,
    IRScopeUnit,
    IRStmt,
    IRStoreAttr,
    LiteralKind,
    ParamSigSpec,
    ScopeKind,
)
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.local_meta_ai import (
    DescriptorKind,
    LocalMetaInterpreter,
    c3_linearize_mro,
    classify_descriptor_slot,
)
from pythonstan.tcb_core.local_refine.local_state import FieldSlotKey, LocalExecState
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet, immutable_map_from_pairs


class Root:
    pass


class Left(Root):
    pass


class Right(Root):
    pass


class Diamond(Left, Right):
    pass


class Reversed(Right, Left):
    pass


class Parallel:
    pass


class ParallelDiamond(Diamond, Parallel):
    pass


class Nested(ParallelDiamond):
    pass


@pytest.mark.parametrize("cls", (Root, Left, Diamond, Reversed, Nested))
def test_c3_matches_python_on_local_test_classes(cls: type) -> None:
    atoms = {base: AtomId(index) for index, base in enumerate(cls.__mro__)}
    direct = {atoms[base]: tuple(atoms[parent] for parent in base.__bases__) for base in atoms}
    assert c3_linearize_mro(atoms[cls], direct.__getitem__) == tuple(
        atoms[base] for base in cls.__mro__
    )


def test_inconsistent_c3_cycle_and_duplicate_bases() -> None:
    with pytest.raises(TypeError, match="consistent method"):

        class Conflict(Diamond, Reversed):
            pass

    nodes = tuple(AtomId(i) for i in range(6))
    root, first, second, a, b, common = nodes
    bad = {
        root: (first, second),
        first: (a, b),
        second: (b, a),
        a: (common,),
        b: (common,),
        common: (),
    }
    assert c3_linearize_mro(root, bad.__getitem__) is None
    bad[root] = (a, a)
    assert c3_linearize_mro(root, bad.__getitem__) is None
    bad[a] = (root,)
    assert c3_linearize_mro(root, bad.__getitem__) is None


def _state(fields: tuple[tuple[FieldSlotKey, ProductLatticeVal], ...] = ()) -> LocalExecState:
    return LocalExecState(
        ImmutableMap.empty(),
        immutable_map_from_pairs((key, (value, ImmutableSet.empty())) for key, value in fields),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
    )


def _put(
    state: LocalExecState, owner: AtomId, name: str, value: ProductLatticeVal
) -> LocalExecState:
    key = FieldSlotKey(owner, "attr", name)
    return replace(state, heap_ver_map=state.heap_ver_map.put(key, (value, ImmutableSet.empty())))


def _fact(intern: SessionInternTable, kind: AtomKind, name: str, cls: str | None = None) -> AtomId:
    return intern.intern_atom(AtomDescriptor(kind, name, class_qualname=cls))


def test_descriptor_classification_covers_data_nondata_and_plain_values() -> None:
    def only(dunders: set[str]) -> Callable[[str, str], bool]:
        return lambda cls, method: cls == "Desc" and method in dunders

    descriptor = AtomDescriptor(AtomKind.INSTANCE, "d", class_qualname="Desc")
    assert (
        classify_descriptor_slot((descriptor,), only({"__get__", "__delete__"}))
        is DescriptorKind.DATA_DESCRIPTOR
    )
    assert (
        classify_descriptor_slot((descriptor,), only({"__get__"}))
        is DescriptorKind.NON_DATA_DESCRIPTOR
    )
    assert classify_descriptor_slot((descriptor,), only({"__set__"})) is DescriptorKind.PLAIN_VALUE
    assert (
        classify_descriptor_slot((AtomDescriptor(AtomKind.FUNCTION, "f"),), only(set()))
        is DescriptorKind.NON_DATA_DESCRIPTOR
    )


def test_data_descriptor_wins_and_instance_dictionary_shadows_plain_methods() -> None:
    intern = SessionInternTable()
    view = LocalMetaInterpreter()
    cls = _fact(intern, AtomKind.CLASS, "app.C")
    owner = _fact(intern, AtomKind.INSTANCE, "instance", "app.C")
    property_atom = _fact(intern, AtomKind.INSTANCE, "C.x.property", "builtins.property")
    property_result = _fact(intern, AtomKind.CONST_STR, "descriptor result")
    instance_result = _fact(intern, AtomKind.CONST_STR, "instance result")
    method = _fact(intern, AtomKind.FUNCTION, "app.C.fn")
    state = _state(
        (
            (FieldSlotKey(cls, "attr", "__bases__"), ProductLatticeVal.bottom()),
            (FieldSlotKey(cls, "attr", "x"), ProductLatticeVal.from_exact_atom(property_atom)),
            (FieldSlotKey(cls, "attr", "fn"), ProductLatticeVal.from_exact_atom(method)),
            (FieldSlotKey(owner, "attr", "x"), ProductLatticeVal.from_exact_atom(instance_result)),
            (
                FieldSlotKey(property_atom, "attr", "__get_result__"),
                ProductLatticeVal.from_exact_atom(property_result),
            ),
        )
    )
    init = (StubSymbolIndexView(), intern, ConstantQuotientNormalizer(intern))
    recv = ProductLatticeVal.from_exact_atom(owner)
    value, error = view.resolve_attribute_read(recv, "x", state, *init)
    assert value == ProductLatticeVal.from_exact_atom(property_result) and not error
    assert view.has_intercepting_write_protocol(recv, "x", state, intern)
    assert not view.has_intercepting_write_protocol(recv, "fn", state, intern)

    bound, _ = view.resolve_attribute_read(recv, "fn", state, *init)
    desc = intern.get_atom(AtomId(next(iter(bound.v_exact))))
    assert desc.kind is AtomKind.BOUND_METHOD and desc.receiver_atom == owner
    class_fn, _ = view.resolve_attribute_read(
        ProductLatticeVal.from_exact_atom(cls), "fn", state, *init
    )
    assert class_fn == ProductLatticeVal.from_exact_atom(method)

    override = _put(state, owner, "fn", ProductLatticeVal.from_exact_atom(instance_result))
    value, _ = view.resolve_attribute_read(recv, "fn", override, *init)
    assert value == ProductLatticeVal.from_exact_atom(instance_result)


def test_local_mro_uses_ordered_positions_and_preserves_open_bases() -> None:
    intern = SessionInternTable()
    left, right, cls = (_fact(intern, AtomKind.CLASS, name) for name in ("left", "right", "app.C"))
    empty = ProductLatticeVal.bottom()
    ordered = _state(
        (
            (FieldSlotKey(left, "attr", "__bases__"), empty),
            (FieldSlotKey(right, "attr", "__bases__"), empty),
            (FieldSlotKey(cls, "tuple_idx", "tuple#0"), ProductLatticeVal.from_exact_atom(right)),
            (FieldSlotKey(cls, "tuple_idx", "tuple#1"), ProductLatticeVal.from_exact_atom(left)),
        )
    )
    index = StubSymbolIndexView()
    view = LocalMetaInterpreter()
    exact = view.linearize_class_mro(cls, ordered, index, intern)
    assert exact.is_exact_closed and exact.mro_classes == (cls, right, left)
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(7)))
    open_state = _put(ordered, cls, "__bases__", ProductLatticeVal.from_open_port(port))
    uncertain = view.linearize_class_mro(cls, open_state, index, intern)
    assert not uncertain.is_exact_closed and uncertain.mro_classes == (cls, right, left)


SPAN = SourceSpan("app.py", 1, 0)


def _scope(
    sid: int, name: str, args: tuple[str, ...], *stmts: IRStmt, kind: ScopeKind = ScopeKind.FUNCTION
) -> IRScopeUnit:
    signature = ParamSigSpec((), args, None, (), None, ())
    return IRScopeUnit(
        ScopeId(sid),
        ScopeId(0),
        kind,
        name,
        "app",
        "app.py",
        signature,
        stmts,
        frozenset(),
        frozenset(),
        (),
        (),
    )


def test_materializes_prepared_namespace_descriptor_and_subclass_hooks() -> None:
    intern = SessionInternTable()
    cls = _fact(intern, AtomKind.CLASS, "app.C")
    meta = _fact(intern, AtomKind.CLASS, "app.Meta")
    parent = _fact(intern, AtomKind.CLASS, "app.Base")
    instance = _fact(intern, AtomKind.INSTANCE, "descriptor", "app.Descriptor")
    prepared = _scope(
        2,
        "app.Meta.__prepare__",
        ("meta",),
        IRAssignConst(StmtId(2), SPAN, "$key", LiteralKind.STR, "prepared"),
        IRAssignConst(StmtId(3), SPAN, "$value", LiteralKind.INT, 42),
        IRAllocObj(StmtId(4), SPAN, "$namespace", "dict", ("$value",), ("$key",)),
        IRReturnStmt(StmtId(5), SPAN, "$namespace"),
    )
    set_name = _scope(
        3,
        "app.Descriptor.__set_name__",
        ("self", "owner", "name"),
        IRCopyVar(StmtId(6), SPAN, "alias", "name"),
        IRStoreAttr(StmtId(7), SPAN, "self", "assigned_name", "alias"),
    )
    on_subclass = _scope(
        4,
        "app.Base.__init_subclass__",
        ("cls",),
        IRAssignConst(StmtId(8), SPAN, "flag", LiteralKind.BOOL, True),
        IRStoreAttr(StmtId(9), SPAN, "cls", "registered", "flag"),
    )
    child = _scope(
        1,
        "app.C",
        (),
        IRFuncDef(StmtId(10), SPAN, "method", ScopeId(5), False, False),
        IRCopyVar(StmtId(11), SPAN, "$temporary", "stored"),
        IRCallStmt(StmtId(12), SPAN, None, "unknown_effect", (), ()),
        kind=ScopeKind.CLASS,
    )
    state = _state()
    for sid, name, atom in ((0, "Meta", meta), (0, "Base", parent), (1, "stored", instance)):
        state = replace(
            state,
            env_map=state.env_map.put(
                (ScopeId(sid), name), ProductLatticeVal.from_exact_atom(atom)
            ),
        )
    index = StubSymbolIndexView(
        scope_units={item.scope_id: item for item in (prepared, set_name, on_subclass, child)}
    )
    ctor = IRClassDef(StmtId(1), SPAN, "C", child.scope_id, ("Base",), "Meta")
    revised = LocalMetaInterpreter().materialize_metaclass_effects(
        cls, ctor, state, index, intern, ConstantQuotientNormalizer(intern)
    )
    for target, label, literal in (
        (cls, "prepared", 42),
        (instance, "assigned_name", "stored"),
        (cls, "registered", True),
    ):
        item = revised.heap_ver_map.get(FieldSlotKey(target, "attr", label))
        assert item is not None
        assert intern.get_atom(AtomId(next(iter(item[0].v_exact)))).const_val == literal
    assert FieldSlotKey(cls, "attr", "method") in revised.heap_ver_map
    assert FieldSlotKey(cls, "any_key", "*") in revised.heap_ver_map
    assert FieldSlotKey(cls, "attr", "$temporary") not in revised.heap_ver_map


def test_open_getter_preserves_boundary_and_custom_setter_blocks_strong_update() -> None:
    intern = SessionInternTable()
    view = LocalMetaInterpreter()
    cls = _fact(intern, AtomKind.CLASS, "app.C")
    owner = _fact(intern, AtomKind.INSTANCE, "obj")
    setter = _fact(intern, AtomKind.FUNCTION, "app.C.__setattr__")
    fallback = _fact(intern, AtomKind.FUNCTION, "app.C.__getattr__")
    descriptor = _fact(intern, AtomKind.INSTANCE, "desc", "builtins.property")
    exact = ProductLatticeVal.from_exact_atom
    state = _state(
        (
            (FieldSlotKey(cls, "attr", "__bases__"), ProductLatticeVal.bottom()),
            (FieldSlotKey(cls, "attr", "__setattr__"), exact(setter)),
            (FieldSlotKey(cls, "attr", "__getattr__"), exact(fallback)),
            (FieldSlotKey(cls, "attr", "open_descriptor"), exact(descriptor)),
        )
    )
    state = replace(state, live_class_map=state.live_class_map.put(owner, exact(cls).v_exact))
    init = (StubSymbolIndexView(), intern, ConstantQuotientNormalizer(intern))
    recv = exact(owner)
    assert view.has_intercepting_write_protocol(recv, "some_field", state, intern)
    for field in ("open_descriptor", "missing"):
        value, may_error = view.resolve_attribute_read(recv, field, state, *init)
        assert may_error and not value.omega_open.is_empty()

    result_atom = _fact(intern, AtomKind.CONST_STR, "fallback")
    state = _put(state, owner, "__getattr_result__", exact(result_atom))
    value, may_error = view.resolve_attribute_read(recv, "missing", state, *init)
    assert value == exact(result_atom) and not may_error
    heuristic = ProductLatticeVal(v_heur=recv.v_exact)
    value, _ = view.resolve_attribute_read(heuristic, "missing", state, *init)
    assert value.v_heur.contains(result_atom) and value.v_exact.is_empty()
    assert view.has_intercepting_write_protocol(heuristic, "some_field", state, intern)


def test_missing_class_namespace_is_an_explicit_open_effect() -> None:
    intern = SessionInternTable()
    cls = _fact(intern, AtomKind.CLASS, "app.Unknown")
    revised = LocalMetaInterpreter().materialize_metaclass_effects(
        cls,
        IRClassDef(StmtId(2), SPAN, "Unknown", ScopeId(2), (), None),
        _state(),
        StubSymbolIndexView(),
        intern,
        ConstantQuotientNormalizer(intern),
    )
    effect = revised.heap_ver_map.get(FieldSlotKey(cls, "any_key", "*"))
    assert effect is not None and not effect[0].omega_open.is_empty()
