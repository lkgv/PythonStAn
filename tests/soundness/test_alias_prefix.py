"""The literal path to an alias must reach the call with its actual arguments."""

from __future__ import annotations

import ast
from textwrap import indent

import pytest
from tests.soundness.test_verified_alias import DRIVER, SRC, invoke, receipts

from pythonstan.tcb_core.gates.alias_prefix_v31 import LiteralPath
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused


def _address(source):
    (endpoint,) = (
        n
        for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.Call) and ast.unparse(n.func) == "backend.process"
    )
    return ".".join(map(str, _span(endpoint)))


def _call(text):
    return ast.parse(text, mode="eval").body


@pytest.mark.parametrize(
    "expr,expected",
    [
        ("False and missing", False),
        ("True or missing", True),
        ("None is not None", False),
        ("False is False", True),
        ("(False or {}) is not None", True),
        ("'key' in {'key': 2}", True),
        ("dict({'k': 2}).setdefault('k', 5)", 2),
        ("dict().setdefault('k', 5)", 5),
        ("{'a': 2}.get('b', 4)", 4),
        ("not None", True),
        ("(False, {}, [1])", (False, {}, [1])),
    ],
)
def test_safe_literal_fragment(expr, expected):
    path = LiteralPath(lambda name: name == "dict")
    assert path.value(_call(expr)) == expected


@pytest.mark.parametrize(
    "expr",
    [
        "dict({})",
        "dict(**{})",
        "other()",
        "ignored or True",
        "1 is 1",
        "[1] == [1]",
        "value.name",
        "{}['missing']",
        "1 < 3",
        "1 == 1 == 1",
        "{**{}}",
        "{[]: 1}",
        "list(range(5))",
        "0 and passthrough() or f()",
        "{}.pop('x')",
        "().__class__",
        "self",
        "getattr(owner, 'x')",
        "not (1 + 1)",
    ],
)
def test_opaque_or_failing_operation(expr):
    with pytest.raises(Refused):
        LiteralPath(lambda name: False).value(_call(expr))


def test_private_arguments_and_fuel():
    host = ast.parse("def f(self, key, /, val=None, *args, strict, **kwargs): pass").body[0]
    p = LiteralPath(lambda _: True)
    p.enter(host.args, p.actuals(_call("f('item', 2, 3, 4, strict=True, mode='a')")))
    assert p.env == dict(key="item", val=2, args=(3, 4), strict=True, kwargs={"mode": "a"})
    for bad in ("f()", "f(strict=1)", "f(key='x', strict=True)", "f(1,2,val=3,strict=True)"):
        with pytest.raises(Refused):
            p.enter(host.args, p.actuals(_call(bad)))
    with pytest.raises(Refused):
        LiteralPath(lambda _: True, 2).value(_call("not not False"))


@pytest.mark.parametrize(
    "prefix,passes",
    [
        ("if True:\n    return 0", False),
        ("if False:\n    raise RuntimeError()", True),
        ("if not option:\n    return data", False),
        ("if option:\n    return data", True),
        ("if option:\n    pass\nelse:\n    raise RuntimeError()", False),
        ("del data", False),
        ("data = {}['missing']", False),
        ("while True:\n    pass", False),
        ("unknown(data)", False),
        (
            "state = dict(options or {})\nstate.setdefault('ok', option)\n"
            "if not state['ok']:\n    return None",
            False,
        ),
        (
            "state = dict(options or {})\nstate.setdefault('ok', option)\n"
            "if state['ok']:\n    return None",
            True,
        ),
    ],
)
def test_only_the_physical_callers_fallthrough_counts(tmp_path, prefix, passes):
    host = SRC.replace(
        "        return backend.", indent(prefix, "        ") + "\n        return backend."
    )
    result = invoke(tmp_path, host=host, address=_address(host))
    assert bool(receipts(result)) is passes


@pytest.mark.parametrize(
    "rewrite",
    [
        "dict = parameter",
        "from pkg import other as dict",
        "def dict(values): return {'blocked': True}",
    ],
)
def test_shadowed_builtin_cannot_justify_the_prefix(tmp_path, rewrite):
    prefix = (
        "        copied = dict(options)\n        if copied.get('blocked'):\n            return\n"
    )
    host = (
        rewrite + "\n" + SRC.replace("        return backend.", prefix + "        return backend.")
    )
    assert not receipts(invoke(tmp_path, host=host, driver=DRIVER, address=_address(host)))


@pytest.mark.parametrize(
    "prior,eligible",
    [
        ("patch.object(backend, 'process', replacement).start()", False),
        ("patch('pkg.backend.process', replacement).start()", False),
        ("patch('pkg.interface.backend', replacement).start()", False),
        ("patch('builtins.dict', replacement).start()", False),
        ("backend.Worker.process.__globals__['process'] = replacement", False),
        ("name = 'setattr'\ngetattr(builtins, name)(backend, 'process', replacement)", False),
        ("patch('external.network.process', replacement).start()", True),
        ("patch.object(backend, 'other', replacement, create=True).start()", True),
        ("unused = patch.object(backend, 'process', replacement)", True),
    ],
)
def test_alias_interference_is_route_specific(tmp_path, prior, eligible):
    extra = (
        "import builtins\nfrom unittest.mock import patch\nfrom pkg import backend\n"
        "def replacement(data, option=False): return False\n" + prior + "\n"
    )
    out = invoke(tmp_path, driver=extra + DRIVER)
    assert bool(receipts(out)) is eligible
