from __future__ import annotations

import json
from textwrap import dedent

import pytest

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.claims_v31 import RET, Claim, decode
from pythonstan.tcb_core.gates.houdini_v31 import joint
from pythonstan.untrusted_llm.contracts_v31 import decode_result, enumerate_claims, request, select


def index(tmp_path, source):
    (tmp_path / "sample.py").write_text(dedent(source).lstrip())
    return Lens(tmp_path)


def returns(*facts):
    return Claim("sample.f", 0, RET, facts)


def invariant(name, *facts, line=3):
    return Claim("sample.f", line, name, facts)


def test_swap_requires_mutual_induction_and_transfer_to_result(tmp_path):
    source = """
        def f(x, xs):
            a,b = x,x
            for i in xs:
                a,b = b,a
            return a
    """
    lens = index(tmp_path, source)
    a, b = invariant("a", "arg", "x"), invariant("b", "arg", "x")
    output = returns("arg", "x")
    possible = (a, b, output)
    assert all(not joint(lens, [c]).survivors for c in possible)
    proof = joint(lens, possible)
    assert proof.survivors == tuple(sorted(possible)) and proof.rounds == 1
    assert proof == joint(lens, [output, b, a, b])
    assert set(possible) <= set(enumerate_claims(lens.defs["sample.f"]))
    assert proof.snapshot == lens.digest
    revised = index(tmp_path, source.replace("x,x", "x,xs"))
    assert revised.digest != proof.snapshot
    result = joint(revised, possible)
    assert not result.survivors
    assert [i for i, c, why in result.dropped] == [1, 2, 3]
    assert [why for i, c, why in result.dropped] == [
        "initiation",
        "consecution",
        "not entailed on normal return",
    ]


def test_missing_key_contract_weakens_consumer(tmp_path):
    src = """
        def pack(x):
            return {'tag':'x', 'payload':x}
        def f(a):
            row = pack(a)
            return row['payload']
    """
    lens = index(tmp_path, src)
    key = Claim("sample.pack", 0, RET, ("keys", "payload", "tag"))
    lookup = returns("lookup", "sample.pack", "payload")
    assert not joint(lens, [lookup]).survivors
    assert set(joint(lens, [lookup, key]).survivors) == {key, lookup}
    assert joint(lens, [lookup, key]).rounds == 1
    for revised in (
        src.replace("'payload':x", "'another':x"),
        src.replace("return {", "row = {").replace(
            ":x}", ":x}\n            mutate(row)\n            return row"
        ),
        src.replace("'tag':'x',", "**other,"),
    ):
        proof = joint(index(tmp_path, revised), [lookup, key])
        assert not proof.survivors
        assert [(i, c) for i, c, _ in proof.dropped] == [(1, key), (2, lookup)]
    changed = index(tmp_path, src.replace("return row", "mutate(row)\n            return row"))
    assert joint(changed, [lookup, key]).survivors == (key,)


@pytest.mark.parametrize(
    "middle",
    [
        "x += b",
        "if b:\n        x = b",
        "x, *rest = pair",
        "x, y = unknown",
        "for x in b:\n        pass",
        "del x",
        "assert (x := b)",
        "exec('x=b')",
        "def hidden():\n        nonlocal x\n        x = b",
        "yield x",
        "return b",
        "try:\n        x = b\n    finally:\n        pass",
        "from module import x",
        "with ctx as x:\n        pass",
        "while b:\n        x = b\n        break",
        "class x: pass",
        "match b:\n        case (x,y): pass",
        "raise ValueError()",
    ],
)
def test_kill_or_refuse(tmp_path, middle):
    src = "def f(x,b):\n    " + middle + "\n    return x\n"
    assert not joint(index(tmp_path, src), [returns("arg", "x")]).survivors


def test_normal_only_assignment_and_non_aliasing(tmp_path):
    src = """
        def f(a,b):
            x = []
            if b:
                x = [a]
            else:
                raise RuntimeError
            mutate(x)
            return x
    """
    lens = index(tmp_path, src)
    shape = returns("outer", "list")
    proof = joint(lens, [shape, returns("arg", "a"), returns("keys", "k1", "k2")])
    assert proof.survivors == (shape,)
    assert not joint(index(tmp_path, src.replace("raise RuntimeError", "x = b")), [shape]).survivors


def test_mangling_cannot_hide_kill(tmp_path):
    lens = index(
        tmp_path, "class A:\n    def f(self,_A__x):\n        __x = 0\n        return _A__x"
    )
    assert not joint(lens, [Claim("sample.A.f", 0, RET, ("arg", "_A__x"))]).survivors


def test_malformed_duplicates_and_impossible_heads(tmp_path):
    lens = index(tmp_path, "def f(x):\n    return x")
    assert not joint(
        lens, [invariant("x", "arg", "x"), invariant("x", "arg", "x", line=999)]
    ).survivors
    assert not joint(
        lens, [Claim([], 0, None, []), Claim("sample.f", False, RET, ("arg", "x")), {}, 3]
    ).survivors
    for fact in [
        [],
        ["outer", "bytes"],
        ["arg", None],
        ["keys", "k", "b"],
        ["keys", "k", "k"],
        ["arg", "f.x"],
    ]:
        assert decode("sample.f", dict(line=0, subject=RET, fact=fact)) is None
    for text in ["[]", "{}", "null", "x", '{"claims":false}', json.dumps({"claims": [None] * 33})]:
        assert decode_result("sample.f", text) == ((), 1)
    with pytest.raises(ValueError):
        index(tmp_path, "def f(x: int):\n    return x")
    multiple = index(tmp_path, "def f(x): return x\ndef f(x): return x")
    assert not joint(multiple, [returns("arg", "x")]).survivors


def test_stage_one_sieve_canonical_cache_and_ast_stability(tmp_path):
    lens = index(
        tmp_path,
        '''
        def literal():
            return 1
        def pack(x):
            """Documentation MUST_NOT_PERSIST."""
            return {'a': x, 'b':3}
        def f(a):
            row=pack(a)
            return row['a']
    ''',
    )
    calls = [request(lens, fn) for fn in select(lens)]
    assert len(calls) == 2 and calls[0]["messages"][0] == calls[1]["messages"][0]
    assert calls == [request(lens, fn) for fn in select(lens)]
    assert "MUST_NOT_PERSIST" not in str(calls)
    assert json.loads(calls[0]["messages"][-1]["content"])["peek_symbol"]["target"] == "sample.pack"
    assert len(lens.defs["sample.pack"].node.body) == 2


def test_consumer_requires_closed_exact_body_and_unchanged_snapshot(tmp_path):
    from pythonstan.clients_and_eval.normal_contracts_v31 import evaluate, identity

    src = """
        def pack(a):
            return {"p": a, "q":3}
        def f(a):
            data = pack(a)
            return data['p']
        def alias(a):
            return a
    """
    lens = index(tmp_path, src)
    pack = identity(lens, "sample.pack")
    caller = identity(lens, "sample.f")
    claims = [c for fn in select(lens) for c in enumerate_claims(fn)]
    _, client = evaluate(lens, claims)
    assert client.entry_identity(identity(lens, "sample.alias")) == "a"
    assert client.outer_type(pack) == "builtins.dict"
    assert client.missing_key_possible(caller, 5, "p", [pack])
    assert not client.missing_key_possible(caller, 5, "p", [pack], dispatch_open=False)
    assert client.missing_key_possible(caller, 5, "p", [], dispatch_open=False)
    assert client.missing_key_possible(caller, 5, "p", [pack, caller], dispatch_open=False)
    assert client.missing_key_possible(caller, 5, "q", [pack], dispatch_open=False)
    assert client.missing_key_possible(caller, 4, "p", [pack], dispatch_open=False)
    newer = index(tmp_path, src.replace('"p"', '"x"'))
    changed = identity(newer, "sample.pack")
    assert client.outer_type(changed) is None
    assert client.missing_key_possible(caller, 5, "p", [changed], dispatch_open=False)
    _, second = evaluate(newer, claims)
    assert second.missing_key_possible(
        identity(newer, "sample.f"), 5, "p", [changed], dispatch_open=False
    )


def test_untrusted_clause_cannot_become_guard_on_invalid_provider(tmp_path):
    from pythonstan.clients_and_eval.normal_contracts_v31 import evaluate

    lens = index(tmp_path, "def f(x):\n    return x")
    _, results = evaluate(
        lens,
        [
            returns("keys", "hidden", "payload"),
            returns("outer", "dict"),
            returns("lookup", "sample.f", "hidden"),
        ],
    )
    assert not results.lookups and not results.shapes
