"""Independent arity and keyword checks against inspect.Signature."""

from inspect import Parameter, Signature
from itertools import chain, combinations, product
from types import SimpleNamespace

import pytest

from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import (
    Binder,
    Failure,
    Function,
    Keywords,
    Shape,
    scalar,
)
from pythonstan.tcb_core.gates.indirection_v31.p03_support import ir


def signature(posonly=(), normal=(), kw=(), defaults=(), star=False, extra=False):
    sentinel = object()
    params = []

    def add(names, kind):
        for name in names:
            params.append(
                Parameter(name, kind, default=sentinel if name in defaults else Parameter.empty)
            )

    add(posonly, Parameter.POSITIONAL_ONLY)
    add(normal, Parameter.POSITIONAL_OR_KEYWORD)
    if star:
        add(("args",), Parameter.VAR_POSITIONAL)
    add(kw, Parameter.KEYWORD_ONLY)
    if extra:
        add(("kwargs",), Parameter.VAR_KEYWORD)
    native = ir.ParamSigSpec(
        posonly,
        normal,
        "args" if star else None,
        kw,
        "kwargs" if extra else None,
        tuple((k, "default_" + k) for k in defaults),
    )
    return Function(SimpleNamespace(param_sig=native, qualname="synthetic.call"), None), Signature(
        params
    )


def powerset(values):
    return chain.from_iterable(combinations(values, r) for r in range(len(values) + 1))


def oracle(targets, shape):
    # Every required keyword is in this finite universe. Extra unknown keys
    # cannot make an otherwise impossible Python call bind successfully.
    missing = sorted({"x", "y", "k", "v"} - set(shape.kw.names) - shape.kw.absent)
    for count in range(shape.minimum, 5 if None in shape.pos else shape.minimum + 1):
        for extra in powerset(missing) if shape.kw.unknown else [()]:
            args = [None] * count
            kwargs = dict.fromkeys([*shape.kw.names, *extra])
            try:
                for _, sig in targets:
                    sig.bind(*args, **kwargs)
            except TypeError:
                continue
            return True
    return False


def handoff(signatures, shape):
    binder = Binder()
    try:
        frames = binder.fit(tuple(t for t, _ in signatures), shape, 1)
    except Failure as exc:
        assert exc.contradiction, exc.reason
        return False
    assert all(frame.open == shape.open for frame in frames)
    return True


SHAPES = [
    signature(normal=("x", "y"), kw=("k",), defaults=("y",)),
    signature(posonly=("x",), normal=("y",), kw=("k",), extra=True),
    signature(normal=("x",), kw=("v",), star=True),
    signature(kw=("k",), star=True, extra=True),
    signature(normal=("x", "y"), kw=("v",), defaults=("x", "y", "v"), extra=True),
    signature(star=True, extra=True),
    signature(),
]


@pytest.mark.parametrize(
    "left,right",
    [
        (0, None),
        (1, None),
        (2, None),
        (3, None),
        (4, None),
        (5, None),
        (6, None),
        (0, 1),
        (0, 2),
        (1, 3),
        (2, 3),
        (3, 4),
        (2, 6),
    ],
)
def test_feasibility_matches_python_over_known_and_open_completions(left, right):
    targets = [SHAPES[left]] + ([SHAPES[right]] if right is not None else [])
    for prefix, star, known, open_kw, exclude in product(
        (0, 1, 2, 3),
        (False, True),
        [(), ("x",), ("y", "k"), ("k",), ("v",), ("unknown",)],
        (False, True),
        (False, True),
    ):
        pos = (scalar("ordinary"),) * prefix + ((None,) if star else ())
        kw = Keywords(
            tuple((k, scalar(k)) for k in known),
            open_kw,
            frozenset({"k"} if exclude and "k" not in known else ()),
        )
        shape = Shape(pos, kw)
        assert handoff(targets, shape) == oracle(targets, shape), (
            left,
            right,
            prefix,
            star,
            known,
            open_kw,
            exclude,
        )


def test_individually_feasible_alloc_and_init_need_a_joint_call():
    targets = [signature(kw=("x",)), signature(kw=("y",))]
    shape = Shape((None,), Keywords(unknown=True))
    assert all(handoff([target], shape) for target in targets)
    assert not handoff(targets, shape)


def test_missing_posonly_cannot_be_filled_by_unknown_keywords():
    shape = Shape((), Keywords(unknown=True))
    assert not handoff([signature(posonly=("x",), extra=True)], shape)


def test_guaranteed_missing_key_does_not_reappear():
    data = Keywords(unknown=True).assume("trigger", False)
    assert data.state("trigger") is False
    with pytest.raises(Failure) as err:
        data.assume("trigger", True)
    assert err.value.contradiction
    seen = data.combine(Keywords((("trigger", scalar("v")),)), overlay=True)
    assert seen.state("trigger") is True


def test_duplicate_keyword_is_different_from_overlay():
    a = Keywords((("k", scalar("old")),))
    b = Keywords((("k", scalar("new")),))
    with pytest.raises(Failure):
        a.combine(b)
    assert a.combine(b, overlay=True).items == b.items
