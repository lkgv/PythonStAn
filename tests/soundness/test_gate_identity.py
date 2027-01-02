"""Check object identity across native argument binding and accessor transfer."""

import ast
import itertools
import json
from collections import Counter
from hashlib import sha256
from types import SimpleNamespace as Box

import pytest

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_packing_v31 as packing,
    initializer_order_v31 as order,
    witness_binding_v31 as binding,
    witness_constructor_flow_v31 as flow,
    witness_constructor_provider_v31 as provider,
    witness_operator_v31 as operator,
    witness_split_v31 as split,
)


def member(pos_only, normal, varargs=None, keyword=(), varkw=None, defaults=()):
    sig = ir.ParamSigSpec(pos_only, normal, varargs, keyword, varkw, defaults)
    return Box(scope=Box(param_sig=sig))


def test_marker_identity():
    a, b, c = (binding.BoundArgument(binding.Value.bottom()) for _ in range(3))
    assert a == b == c
    assert a is not b and b is not c
    owners = [(a, "left"), (b, "right")]
    assert binding._source(owners, a) == "left"
    assert binding._source(owners, b) == "right"
    assert binding._source(owners, c) is None


def test_formal_identity():
    obj = member(("self", "x"), ("y", "z"), keyword=("k",), defaults=(("z", "init"),))
    keys = (("k", "K"), ("y", "Y"))
    assert binding.bind(obj, None, None, (("X",), keys)) == (
        "self",
        (("X", "x"), ("Y", "y"), ("K", "k")),
    )
    assert binding.bind(obj, None, None, ((None,), keys)) == ("self", (("Y", "y"), ("K", "k")))
    assert binding.bind(obj, None, None, (("",), keys)) == (
        "self",
        (("", "x"), ("Y", "y"), ("K", "k")),
    )
    assert binding.bind(obj, None, None, ((), (("x", "X"), *keys))) is None
    assert binding.bind(obj, None, None, (("X", "Y"), keys)) is None
    assert binding.bind(obj, None, None, (("X",), keys), bound=False) is None


def test_arity_bound():
    obj = member(("self",), (), "args")
    assert binding.bind(obj, None, None, (("v",) * 96, ())) == ("self", ())
    assert binding.bind(obj, None, None, (("v",) * 97, ())) is None


def test_archived_binding_equivalence():
    """Compare native parameter flow for reordered, missing and inconsistent inputs."""
    # Reference output recorded on revision 9ba6160 with every signature and arity below.
    expected = sha256()
    signatures = (
        member((), ()),
        member(("s",), ("x", "y")),
        member((), ("s", "x"), keyword=("y",), defaults=(("x", "default"),)),
        member(("s", "x"), (), "args", ("y",), "kw", (("y", "default"),)),
        member((), (), "args", (), "kw"),
    )
    shapes = [
        keys for n in range(4) for keys in itertools.product(("x", "y", "s", "extra"), repeat=n)
    ]
    checked = Counter()
    for obj, bound, n, keys in itertools.product(signatures, (False, True), range(6), shapes):
        pos = ("", "a", None, "b", "b")[:n]
        named = tuple((k, f"v{i}") for i, k in enumerate(keys))
        actual = binding.bind(obj, None, None, (pos, named), bound=bound)
        expected.update(json.dumps(actual, separators=(",", ":")).encode() + b"\n")
        checked[actual is not None] += 1
    assert (
        expected.hexdigest() == "25308f7e4f9af275f76b25cde50275db8e95f50f6c320dfa17d3720e7733b160"
    )
    assert sum(checked.values()) == 5100
    assert checked[True] == 886 and checked[False] == 4214


def test_accessor_pair_by_object():
    a, b, clone = (Box(scope_id=7) for _ in range(3))
    assert a == b == clone
    rd = Box(scope=a, binding="property", guarded=False)
    wr = Box(scope=b, binding="property", guarded=False)
    w = Box(member=lambda cls, key, action="read": rd if action == "read" else wr)
    for pair in [(a, b), (b, a)]:
        assert split._members(w, "C", "x", pair) == (rd, wr)
    for pair in [(a, a), (a, clone), (clone, b), (b,), (a, b, clone)]:
        assert split._members(w, "C", "x", pair) is None
    wr.guarded = True
    assert split._members(w, "C", "x", (a, b)) is None
    wr.guarded = False
    wr.scope = a
    assert split._members(w, "C", "x", (a, a)) is None


class EqualNode(ast.Name):
    def __eq__(self, other):
        return True

    __hash__ = None


def test_cycle_check_preserves_scope_and_object():
    a, b = (EqualNode(id="n") for _ in range(2))
    seen = []
    u = Box(qualname="outer", scope_id=7)
    index = Box(
        calls=[],
        classes={},
        units={u.qualname: u},
        w=Box(),
        valid=lambda scope, node: seen.append(node) is None,
        scope=lambda scope, name: scope,
        entry=lambda *args: None,
        assignment=lambda *args: (b, 42),
    )
    f = flow.Flow(index, None)
    assert not tuple(f.resolve(u, a))
    assert len(seen) == 2 and seen[0] is a and seen[1] is b
    assert not tuple(f.resolve(u, b, ((7, b),)))
    assert len(seen) == 2
    assert not tuple(f.resolve(u, b, ((8, b),)))
    assert len(seen) == 3
    assert not tuple(f.resolve(u, b, ((9, a),) * 8))
    assert len(seen) == 3


@pytest.mark.parametrize(
    "table", [packing._KINDS, order.PARENTS, operator._BIN, operator._UNARY, operator._UNARY_NAMES]
)
def test_table_is_read_only(table):
    key = next(iter(table))
    with pytest.raises(TypeError):
        table[key] = table[key]


def test_forbidden_sets_immutable():
    assert isinstance(provider._FORBIDDEN, frozenset)
    assert isinstance(order._LAYOUT_HOOKS, frozenset)
    assert not provider._safe_namespace(ast.parse("return {'__new__': x}"))
    assert provider._safe_namespace(ast.parse("return {'name': x}"))


def test_lookup_requires_the_exact_syntax_node():
    call = ast.parse("load(base)", mode="eval").body
    clone = ast.parse("load(base)", mode="eval").body
    index = Box(
        returns={},
        stat=Counter(),
        w=Box(binding={(1, "base"): True}),
        assignment=lambda *args: (call, 10),
        external=lambda *args: True,
        sites={10: clone},
    )
    makers = provider.Providers(index)
    u = Box(scope_id=1)
    assert makers._lookup(u, "base", None) is None
    index.sites[10] = call
    assert makers._lookup(u, "base", None) == (10, ())
    index.sites.clear()
    assert makers._lookup(u, "base", None) is None
    index.w.binding.clear()
    assert makers._lookup(u, "base", None) == (None, ())
