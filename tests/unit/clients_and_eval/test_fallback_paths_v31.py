"""Adversarial producer and consumer edits against the conditional sentinel transfer."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.clients_and_eval.fallback_paths_v31 import Claim, Step, chain, joint
from pythonstan.tcb_core.gates.fallback_v31 import Proposal
from pythonstan.tcb_core.gates.sentinel_v31 import Transfer, exclude, trace, unpack
from pythonstan.tcb_core.gates.tuple_results_v31 import definitions

PRODUCER = """def take(d, x=False, y=False):
    if x or y:
        return (d, None)
    if missing:
        return d
    result = read()
    return (key, result)
"""
CLIENT = """def run():
    'A consumer'
    fallback = (None, MISSING)
    _, selected = store.take(d=fallback)
    if selected is MISSING:
        raise LookupError()
    return selected
"""


def make(producer=PRODUCER, client=CLIENT):
    src = next(definitions("p", producer))[0]
    dst = next(definitions("q", client))[0]
    return Transfer(dst, Proposal(src, (("x", False), ("y", False)), "d", 2), 1)


def test_path_persists_all_runtime_premises():
    q = make()
    path = trace(PRODUCER, CLIENT, q)
    assert path.calls[0][0] == 6
    e = path.excluded
    assert e.sentinel == "MISSING" and e.creation[0] == 3 and e.comparison[0] == 5
    assert e.result[0] == 7 and e.guard[0] == 5
    assert e.unpack.call[0] == 4 and e.unpack.transfer == q
    assert e.unpack.omitted == q.query.when and e.unpack.selected == "selected"


def test_explicit_flags_are_recorded_separately():
    client = CLIENT.replace("d=fallback", "x=False,d=fallback")
    q = make(client=client)
    assert unpack(PRODUCER, client, q).omitted == (("y", False),)


def test_keyword_only_defaults_and_default_alignment():
    producer = PRODUCER.replace("take(d,", "take(d,*,")
    assert trace(producer, CLIENT, make(producer))
    producer = producer.replace("x=False", "x")
    assert unpack(producer, CLIENT, make(producer)) is None


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("MISSING)", "MISSING, None)"),
        ("MISSING)", "*seq)"),
        ("MISSING)", "MISSING, ) + ()"),
        ("d=fallback", "d=other"),
        ("d=fallback", "fallback"),
        ("d=fallback", "**opts"),
        ("d=fallback", "x=True,d=fallback"),
        ("d=fallback", "y=0,d=fallback"),
        ("d=fallback", "y=dynamic,d=fallback"),
        ("d=fallback", "d=(0,1)"),
        ("_, selected", "selected, selected"),
        ("_, selected", "o.k, selected"),
        ("_, selected", "_, *selected"),
        ("_, selected", "_, a, selected"),
        ("store.take", "store.fake"),
        ("fallback =", "a = fallback ="),
        ("    if selected", "    fallback = None\n    if selected"),
        ("    return selected", "    yield selected"),
        ("    return selected", "    return locals()"),
    ],
)
def test_unproved_actual_binding(old, new):
    client = CLIENT.replace(old, new)
    assert unpack(PRODUCER, client, make(client=client)) is None


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("is MISSING", "== MISSING"),
        ("is MISSING", "is not MISSING"),
        ("is MISSING", "is OTHER"),
        ("is MISSING", "is MISSING is marker"),
        ("if selected", "if _"),
        ("raise LookupError()", "pass"),
        ("raise LookupError()", "return None"),
        ("raise LookupError()", "raise LookupError()\n    else: pass"),
        ("return selected", "return _"),
        ("return selected", "return selected + 1"),
        ("None, MISSING", "MISSING, None"),
        ("None, MISSING", "None, source.marker"),
        ("None, MISSING", "None, selected"),
        ("MISSING", "_"),
    ],
)
def test_width_does_not_prove_sentinel_exclusion(old, new):
    client = CLIENT.replace(old, new)
    t = make(client=client)
    assert unpack(PRODUCER, client, t)
    assert exclude(PRODUCER, client, t) is None


def test_no_assumption_by_name_only():
    p = PRODUCER.replace("x=False", "x=True")
    assert unpack(p, CLIENT, make(p)) is None
    s = PRODUCER.replace("take(d,", "take(d,/,")
    assert unpack(s, CLIENT, make(s)) is None


def test_result_is_the_call_value_only_given_an_exclusive_writer():
    p = PRODUCER.replace("result = read()", "result = text")
    t = make(p)
    assert exclude(p, CLIENT, t)
    assert trace(p, CLIENT, t) is None


@pytest.mark.parametrize("index", [True, -1, False, 1.0, 2])
def test_invalid_position(index):
    q = replace(make(), index=index)
    assert trace(PRODUCER, CLIENT, q) is None
    assert joint(PRODUCER, CLIENT, chain(q)) is None


def test_digest_on_each_side():
    q = make()
    assert trace(PRODUCER, CLIENT + "\n", q) is None
    assert trace(PRODUCER + "\n", CLIENT, q) is None


def test_monotone_elimination_of_missing_parent():
    proposals = chain(make())
    result = joint(PRODUCER, CLIENT, proposals[1:])
    assert result.survivors == ()
    assert [i for i, _, _ in result.eliminated] == [1, 2, 3]
    assert result.rounds == 3
    complete = joint(PRODUCER, CLIENT, proposals * 2)
    assert complete.rounds == 1 and len(complete.survivors) == 4
    assert not complete.eliminated


def test_submission_permutation_cannot_create_a_premise():
    claims = chain(make())
    a = joint(PRODUCER, CLIENT, claims[1:])
    b = joint(PRODUCER, CLIENT, claims[:0:-1])
    assert a == b
    c = joint(PRODUCER, CLIENT, (claims[0], *claims[2:]))
    assert len(c.survivors) == 1 and c.survivors[0][0] == claims[0]


def test_unknown_inputs_never_reach_the_hash_table():
    q = make()
    assert joint(PRODUCER, CLIENT, [*chain(q)]) is None
    assert joint(PRODUCER, CLIENT, chain(q) * 33) is None
    assert joint(PRODUCER, CLIENT, (Claim("return", q.query),)) is None
    bad = replace(q.query, formal=[])
    assert joint(PRODUCER, CLIENT, (Claim(Step.RETURN, bad),)) is None
    assert joint(PRODUCER, CLIENT, (Claim(Step.RETURN, q.query, q),)) is None
    assert joint(PRODUCER, CLIENT, (Claim(Step.UNPACK, replace(q.query, width=4), q),)) is None


def test_malformed_client_preserves_producer_only():
    q = make()
    p = joint(PRODUCER, CLIENT + "\n", chain(q))
    assert len(p.survivors) == 1 and p.survivors[0][0].step is Step.RETURN
