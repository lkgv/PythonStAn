"""A conditional transfer carries its premises even for the same short method name."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.clients_and_eval.tuple_origins_v31 import origins, uses
from pythonstan.tcb_core.gates.tuple_results_v31 import definitions

PRODUCER = """class Library:
    def pack(self,x,y,swap):
        if swap:
            return x,None,3
        return None,y,0
"""


def identity():
    ((key, _),) = definitions("pkg", PRODUCER)
    return key


def test_preserve_rows_instead_of_cartesian_product():
    relation = origins(PRODUCER, identity())
    assert relation.premise.width == 3 and len(relation.premise.rows) == 2
    assert relation.excludes_non_null == ((0, 1),)
    assert [len(x.sources) for x in relation.positions] == [2, 2, 2]
    assert relation.positions[0].sources[0].expression[0] == 4
    selected = origins(PRODUCER, identity(), (("swap", True),))
    assert selected.excludes_non_null == ()
    assert selected.premise.when == (("swap", True),)
    assert all(x.always_none for x in selected.positions[1].sources)


def test_unknown_values_cannot_be_excluded():
    text = PRODUCER.replace("None,y", "x,y")
    ((key, _),) = definitions("pkg", text)
    assert not origins(text, key).excludes_non_null


def test_direct_unpacks_and_signed_constant_positions():
    client = """def call(instance):
    a,b,c=instance.pack(1,2,True)
    [i,j,k]=instance.pack(3,4,False)
    head=instance.pack(5,6,swap=True)[0]
    tail=instance.pack(7,8,swap=False)[-1]
    return head,tail
"""
    records = uses(PRODUCER, identity(), client)
    assert len(records) == 4
    events = {r.call[0]: r.operation for r in records}
    assert events[2].names == ("a", "b", "c") and events[3].names == ("i", "j", "k")
    assert events[4].indices == (0,) and events[5].indices == (2,)
    (match,) = uses(PRODUCER, identity(), client, (("swap", True),))
    assert match.call[0] == 4 and match.relation.premise.body == identity()
    assert len({r.caller_source for r in records}) == 1
    assert match.caller_source != uses(PRODUCER, identity(), client + "\n")[0].caller_source


@pytest.mark.parametrize(
    "statement",
    [
        "a,b=lib.pack()",
        "a,*rest=lib.pack()",
        "a,a,c=lib.pack()",
        "a,(b,z),c=lib.pack()",
        "a,t.attr,c=lib.pack()",
        "a,b,c=other=lib.pack()",
        "a,b,c=lib.elsewhere()",
        "a,b,c=lib.pack(*args)",
        "a,b,c=lib.pack(**options)",
        "a,b,c=lib.pack(x=1,x=2)",
        "lib.pack()[0]=value",
        "del lib.pack()[2]",
        "x=lib.pack()[True]",
        "x=lib.pack()[3]",
        "x=lib.pack()[-4]",
        "x=lib.pack()[0:2]",
        "x=lib.pack()[i]",
        "a,b,c=lib.pack(",
        "a,b,c=func()()",
    ],
)
def test_no_unsupported_unpack_or_index(statement):
    assert uses(PRODUCER, identity(), statement) == ()


@pytest.mark.parametrize("expr", ["1", "None", "'yes'", "flag", "False", "[]"])
def test_condition_requires_a_literal_boolean_keyword(expr):
    before = "x,y,z=lib.pack(1,2,swap="
    assert not uses(PRODUCER, identity(), before + expr + ")", (("swap", True),))


def test_caller_cannot_relabel_a_stale_body():
    assert not uses(PRODUCER, replace(identity(), source="changed"), "a,b,c=lib.pack()")
    assert not origins(PRODUCER + " ", identity())
