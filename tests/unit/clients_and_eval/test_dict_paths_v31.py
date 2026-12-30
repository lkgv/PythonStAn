"""Challenge the premises and frame of a conditional dictionary-path proof."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.clients_and_eval.dict_paths_v31 import Answer, Dispatch, verify
from pythonstan.clients_and_eval.normal_contracts_v31 import identity
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.claims_v31 import RET, Claim
from pythonstan.untrusted_llm.contracts_v31 import enumerate_claims

PROGRAM = """
def top():
    return {'tree': middle(), 'other': other(), 'borrowed': value}
def middle():
    return {'left': end(), 'right': None}
def other():
    return {'left': end(), 'absent': False}
def end():
    return {'here': 1, 'also': 2}
def kept():
    d = {'here':1, 'also':2}
    mutate(d)
    return d
"""


def panel(tmp_path, program=PROGRAM):
    (tmp_path / "m.py").write_text(program)
    index = Lens(tmp_path)
    proposed = tuple(c for fn in index.defs.values() for c in enumerate_claims(fn))
    return index, proposed, verify(index, proposed)


def choose(data, caller, key, *targets):
    site = next(x for s in data.shapes if s.body == caller for x in s.sites if x.key == key)
    return Dispatch(site, targets, open=False)


@pytest.fixture()
def sample(tmp_path):
    index, _, queries = panel(tmp_path)
    top, middle, other, end = [identity(index, "m." + q) for q in ("top", "middle", "other", "end")]
    a = choose(queries, top, "tree", middle)
    b = choose(queries, middle, "left", end)
    return queries, top, a, b, other


def test_presence_needs_all_premises(sample):
    q, top, a, b, _ = sample
    keys = ("tree", "left", "here")
    claim = q.under(top, keys, (b, a))
    assert claim.answer is Answer.PRESENT and claim.depth == 3
    assert claim.required == (a, b)
    for args in ((), (a,), (b,), (a, a, b), (replace(a, open=True), b), (a, replace(b, open=True))):
        assert q.under(top, keys, args).answer is Answer.OPEN
    assert q.under(top, ("other", "left", "here"), (a, b)).answer is Answer.OPEN


def test_unknown_override_and_mixed_targets(sample):
    q, top, a, b, other = sample
    choices = replace(a, direct=(*a.direct, other))
    claim = q.under(top, ("tree", "left"), (choices,))
    assert claim.answer is Answer.PRESENT
    for key in ("absent", "right"):
        assert q.under(top, ("tree", key), (choices,)).answer is Answer.OPEN
    assert q.under(top, ("tree", "unknown"), (choices,)).answer is Answer.MISSING
    assert q.under(top, ("tree", "left", "also"), (choices, b)).answer is Answer.OPEN
    extra = choose(q, other, "left", *b.direct)
    assert q.under(top, ("tree", "left", "also"), (choices, b, extra)).answer is Answer.PRESENT


def test_no_alias_or_shape_only_proofs(tmp_path):
    index, cs, q = panel(tmp_path)
    root = identity(index, "m.top")
    forged = Claim("m.kept", 0, RET, ("keys", "also", "here"))
    data = verify(index, (*cs, forged))
    assert data == q
    assert data.under(identity(index, "m.kept"), ("here",)).answer is Answer.OPEN
    unary = verify(index, [c for c in cs if c.fact[0] == "outer"])
    assert unary.under(root, ("tree",)).answer is Answer.OPEN
    assert q.under(root, ("borrowed", "k")).answer is Answer.OPEN


def test_missing_intermediate_and_last(sample):
    q, top, a, b, _ = sample
    assert q.under(top, ("tree",)).answer is Answer.PRESENT
    for depth, keys in enumerate(
        [("absent", "left", "here"), ("tree", "x", "here"), ("tree", "left", "no")], start=1
    ):
        d = q.under(top, keys, (a, b))
        assert d.answer is Answer.MISSING and d.depth == depth
        assert len(d.required) == depth - 1


def test_modified_source_and_location(sample, tmp_path):
    q, top, a, b, _ = sample
    new_index, _, current = panel(tmp_path, PROGRAM.replace("'here': 1", "'gone': 1"))
    keys = ("tree", "left", "here")
    assert current.under(top, keys, (a, b)).answer is Answer.OPEN
    new_top = identity(new_index, "m.top")
    assert current.under(new_top, keys, (a, b)).answer is Answer.OPEN
    location = replace(a.site, span=(3, 0, 3, 1))
    assert q.under(top, keys, (replace(a, site=location), b)).answer is Answer.OPEN
    assert q.under(top, keys, (replace(a, direct=(new_top,)), b)).answer is Answer.OPEN


@pytest.mark.parametrize(
    "arg", [(), ("a", "b", "c", "d"), ("tree", 1), ("tree", b"left"), ["tree"], "tree", None]
)
def test_invalid_paths_stay_open(sample, arg):
    q, top, a, b, _ = sample
    assert q.under(top, arg, (a, b)).answer is Answer.OPEN


def test_exact_strings_only(sample):
    class S(str):
        def __hash__(self):
            raise AssertionError("unsafe key")

    q, top, a, b, _ = sample
    assert q.under(top, (S("tree"),), (a, b)).answer is Answer.OPEN
    bad = replace(a, site=replace(a.site, key=S("tree")))
    assert q.under(top, ("tree", "left"), (bad,)).answer is Answer.OPEN
    assert q.under(top, ("tree", "left"), (replace(a, open=0),)).answer is Answer.OPEN


@pytest.mark.parametrize(
    "expr", ["{'a': 1, 'a': 2}", "{'b': 0, **d}", "{k:1, 'b':2}", "dict(a=0,b=1)", "{'a':1}"]
)
def test_malformed_dictionary_cannot_use_forged_keys(tmp_path, expr):
    (tmp_path / "m.py").write_text("def f():\n    return " + expr + "\n")
    index = Lens(tmp_path)
    q = verify(index, (Claim("m.f", 0, RET, ("keys", "a", "b")),))
    assert q.shapes == ()


def test_no_target_no_guard(sample):
    q, top, a, _, _ = sample
    for alternatives in ((), None, (*a.direct,) * 17):
        assert (
            q.under(top, ("tree", "left"), (replace(a, direct=alternatives),)).answer is Answer.OPEN
        )
