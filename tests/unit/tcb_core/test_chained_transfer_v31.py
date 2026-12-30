"""Assignment target order is part of the proof of must-alias and outer kind."""

import inspect
from textwrap import dedent

import pytest

from pythonstan.clients_and_eval.normal_contracts_v31 import evaluate, identity
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.claims_v31 import RET, Claim
from pythonstan.tcb_core.gates.houdini_v31 import joint


def overwritten(x, y):
    r = r[0] = left, right = [x, y]
    return left


def nested(x, y):
    r = r[0][0] = (left, right), extra = ([x, y], None)
    return left


def descriptor(sink):
    sink.value = left, right = [[], None]
    return left


class ChangeFirst:
    @property
    def value(self):
        return None

    @value.setter
    def value(self, supplied):
        supplied[0] = 7


def compile_body(tmp_path, func):
    (tmp_path / "m.py").write_text(dedent(inspect.getsource(func)))
    return Lens(tmp_path), "m." + func.__name__


def checked(tmp_path, source, claims):
    (tmp_path / "m.py").write_text(dedent(source).lstrip())
    return joint(Lens(tmp_path), claims)


@pytest.mark.parametrize("func", [overwritten, nested])
def test_chained_stores_can_mutate_before_unpack(tmp_path, func):
    x, y = object(), object()
    result = func(x, y)
    assert result is not x
    if func is overwritten:
        assert result[0] is result
    else:
        assert result[0][0] is result
    lens, name = compile_body(tmp_path, func)
    proposal = Claim(name, 0, RET, ("arg", "x"))
    proof, client = evaluate(lens, [proposal])
    assert not proof.survivors
    assert client.entry_identity(identity(lens, name)) is None


def test_descriptor_can_rewrite_a_fresh_literal_before_unpack(tmp_path):
    assert descriptor(ChangeFirst()) == 7
    lens, name = compile_body(tmp_path, descriptor)
    proposal = Claim(name, 0, RET, ("outer", "list"))
    proof, client = evaluate(lens, [proposal])
    assert not proof.survivors
    assert client.outer_type(identity(lens, name)) is None


@pytest.mark.parametrize("target", ["left,other", "[left, other]", "((left), other)"])
def test_forget_prior_facts_when_later_unpack_is_skipped(tmp_path, target):
    src = f"def f(x,y):\n    left=x\n    r = r[0] = {target} = [x,y]\n    return left\n"
    assert not checked(tmp_path, src, [Claim("m.f", 0, RET, ("arg", "x"))]).survivors


def test_chained_assignment_breaks_loop_consecution_and_dependent_return(tmp_path):
    src = """
        def f(x,ys):
            left=x
            for i in ys:
                r = r[0] = left,right = [x,i]
            return left
    """
    head = Claim("m.f", 3, "left", ("arg", "x"))
    ret = Claim("m.f", 0, RET, ("arg", "x"))
    p = checked(tmp_path, src, [head, ret])
    assert not p.survivors
    assert [(r, c) for r, c, _ in p.dropped] == [(1, head), (2, ret)]


@pytest.mark.parametrize(
    "target,value,returned,fact",
    [
        ("left,other = r", "[x,y]", "left", ("arg", "x")),
        ("(left,other),rest", "([x,y],y)", "left", ("arg", "x")),
        ("r = r[0] = left,other", "[x,y]", "r", ("outer", "list")),
        ("left = x", "y", "left", ("arg", "y")),
        ("x,y", "y,x", "y", ("arg", "x")),
        ("(x,x)", "(x,y)", "x", ("arg", "y")),
    ],
)
def test_first_unpack_and_name_copies_use_the_original_rhs(tmp_path, target, value, returned, fact):
    src = f"def f(x,y):\n    {target} = {value}\n    return {returned}\n"
    c = Claim("m.f", 0, RET, fact)
    assert checked(tmp_path, src, [c]).survivors == (c,)
