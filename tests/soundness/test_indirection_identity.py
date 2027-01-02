"""Preserve shared immutable evidence and isolate mutable branch state."""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import replace
from types import MappingProxyType, SimpleNamespace

import pytest

from pythonstan.tcb_core.gates.indirection_v31 import (
    components_v31 as components,
    deferred_proof,
    installation_index,
    literal_routes,
    receiver_supply,
    widgets_v31 as widgets,
)
from pythonstan.tcb_core.gates.indirection_v31.branch_state import fork
from pythonstan.tcb_core.gates.indirection_v31.operand_links import OperandLinks
from pythonstan.tcb_core.gates.indirection_v31.p03_support import Ref
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    BoundArgument,
    CallArguments,
    CallBindProcessor,
    KeywordExpansion,
    StarredArgument,
)
from pythonstan.tcb_core.ir_nodes import ParamSigSpec
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal


def test_bind_equal_positions_distinct_owners_and_packs():
    # Equal source records with distinct identities and equal bottom markers.
    actuals = [Ref(12, "same", 81) for _ in range(9)]
    links = OperandLinks()
    marks = [links.mark(x) for x in actuals]
    assert len(links) == 9
    assert all(
        isinstance(m, BoundArgument) and m.value == ProductLatticeVal.bottom() for m in marks
    )
    assert marks[0] == marks[1] and marks[0] is not marks[1]
    sig = ParamSigSpec(
        ("owner", "left"), ("right",), "rest", ("flag", "option"), "extra", (("option", "init"),)
    )
    args = CallArguments(
        (marks[1], StarredArgument(tuple(marks[2:5]))),
        (
            ("flag", marks[5]),
            KeywordExpansion((("other", marks[6]), ("last", marks[7]))),
        ),
    )
    plan = CallBindProcessor().bind_call_arguments(
        sig, args, {"init": marks[8]}, bound_self=marks[0]
    )
    assert isinstance(plan, BindingPlan)
    named = dict(links.named(plan.named))
    for name, index in (("owner", 0), ("left", 1), ("right", 2), ("flag", 5), ("option", 8)):
        assert named[name] is actuals[index]
    assert plan.varargs[0] == "rest" and plan.kwargs[0] == "extra"
    pos = links.positional(plan.varargs[1])
    assert len(pos) == 2 and pos[0] is actuals[3] and pos[1] is actuals[4]
    kw = links.named(plan.kwargs[1])
    assert tuple(k for k, _ in kw) == ("other", "last")
    assert kw[0][1] is actuals[6] and kw[1][1] is actuals[7]


def test_nominally_equal_substitute_is_refused():
    links = OperandLinks()
    a = links.mark("a")
    foreign = OperandLinks().mark("b")
    for candidate in (
        foreign,
        replace(a),
        replace(a, ordinal=-1),
        replace(a, ordinal=1),
        BoundArgument(ProductLatticeVal.bottom()),
    ):
        with pytest.raises(KeyError):
            links.positional((candidate,))


@pytest.mark.parametrize("engine", (widgets, components))
def test_branch_aliasing_cycles_and_proof(engine):
    widgets_mode = engine is widgets
    value = engine.Value if widgets_mode else engine.V
    proof = engine.Proof(gaps=("condition",))
    owner = (
        engine.Obj("pkg.C", "owner", token=42, transferred=True)
        if widgets_mode
        else engine.Obj("pkg.C")
    )
    root = value("object" if widgets_mode else "host", owner, proof)
    other = replace(root, proof=engine.Proof())
    owner.fields.update(owner=root, other=other)
    pair = (root, "read")
    access = value("bound", pair, proof)
    # Separate equal keys and a second alias of one captured method tuple.
    clone = value("bound", tuple([root, "read"]), proof)
    assert clone.data is not access.data
    seq = [access, replace(access), clone]
    group = value("list", seq, proof)
    owner.fields["seq"] = group
    owner.fields["alias"] = replace(group)
    env = {"this": root, "other": other, "again": root}
    x = fork(env)
    y = fork(env)
    assert x["again"] is x["this"] and x["this"] is not x["other"]
    assert x["this"].proof is proof
    box = x["this"].data
    assert box is x["other"].data and box is not owner and box is not y["this"].data
    assert box.fields["owner"] is x["this"] and box.fields["other"] is x["other"]
    if widgets_mode:
        assert box.transferred and box.token == 42 and x["this"].origin == root.origin
    group1 = box.fields["seq"].data
    assert group1 is box.fields["alias"].data and group1 is not seq
    assert group1[0].data is group1[1].data
    assert group1[0].data is not group1[2].data
    assert group1[0].data[0] is x["this"]
    group1.clear()
    assert len(seq) == len(y["this"].data.fields["seq"].data) == 3
    box.fields["write"] = root
    assert "write" not in owner.fields and "write" not in y["this"].data.fields


def test_widget_mapping_self_cycle_and_marks():
    proof = widgets.Proof(gaps=("opaque-supplier",))
    m = widgets.Mapping({}, True, proof)
    receiver = widgets.Value("mapping", m, proof, origin=43)
    m.items["x"] = receiver
    output = fork({"x": receiver, "y": replace(receiver, origin=46)})
    a, b = output["x"], output["y"]
    assert a.data is b.data and (a.origin, b.origin) == (43, 46)
    assert a.data.items["x"] is a
    assert a.data.proof is proof and m.items["x"] is receiver
    a.data.usable = False
    assert not b.data.usable and m.usable


def test_component_capture_keeps_scope_and_entry_links():
    signed = SimpleNamespace(scope_id=41)
    obj = components.Obj("pkg.D")
    v = components.V("manager", obj)
    env = {"m": v}
    fn = components.V("function", (signed, env))
    m = components.Mapping([(v, fn)], usable=True, forwarded=True)
    obj.fields["records"] = components.V("dict", m)
    clone = fork(v)
    records = clone.data.fields["records"].data
    key, handler = records.entries[0]
    assert key is clone and handler.data[0] is signed
    assert handler.data[1] is not env and handler.data[1]["m"] is clone
    assert records.forwarded and records.usable
    records.entries.clear()
    assert m.entries == [(v, fn)]


def test_opaque_identity_differs_from_literal_equality():
    value, same = components.V, components._same_key
    key = value("list", [])
    assert same(key, replace(key)) and not same(key, value("list", []))
    assert not same(key, replace(key, kind="sequence"))
    assert same(value("literal", 1), value("literal", True))
    nan = float("nan")
    assert same(value("literal", nan), value("literal", nan))
    assert not same(value("literal", nan), value("literal", float("nan")))
    assert same(value("class", "K"), value("class", "K"))
    assert not same(value("reference", "K"), value("class", "K"))


def test_same_span_parents_are_not_spliced():
    # Two separately parsed modules have identical spellings and coordinates.
    trees = {name: ast.parse("consume(arg=provide())") for name in ("left", "right")}
    world = SimpleNamespace(units={}, lens=SimpleNamespace(modules=trees))
    first = literal_routes.Scanner(world)
    second = receiver_supply.Index(world, Counter())
    for name, tree in trees.items():
        second.module(name)
        call = tree.body[0].value
        keyword = call.keywords[0]
        assert first.parents[keyword] is call
        assert second.parents[keyword.value] is keyword
        assert second.parents[keyword] is call
    duplicate = ast.parse("consume(arg=provide())").body[0].value.keywords[0]
    assert duplicate not in first.parents and duplicate.value not in second.parents


def test_global_policy_is_transitively_read_only():
    assert isinstance(deferred_proof.PHYSICAL, MappingProxyType)
    assert all(type(row) is frozenset for row in deferred_proof.PHYSICAL.values())
    assert isinstance(installation_index.SIMPLE, frozenset)
    with pytest.raises(TypeError):
        deferred_proof.PHYSICAL["IRCallStmt"] = frozenset()
    with pytest.raises(AttributeError):
        deferred_proof.PHYSICAL["IRClassDef"].add("extra")
