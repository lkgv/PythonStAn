"""Synthetic, signed source and publication tests for conditional direct references."""

from collections import Counter
from dataclasses import replace

import pytest
from tests.soundness.indirection.fixture import world
from tests.soundness.indirection.test_native import native

from pythonstan.tcb_core.gates.indirection_v31 import direct_reference as refs
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused

GLOBAL = """def score(value):
    return value
def consume(items):
    return all(score(x) for x in items)
"""
LOCAL = """def collect(items):
    def convert(value):
        return (value,value)
    return dict(convert(x) for x in items)
"""
ALIAS = """class Record:
    def use(self):
        return self.read()
    def source(self):
        return (1,)
    read = take = source
"""
FIRST = ALIAS.replace("return self.read()", "return (x for x in self.read())")


ACTIVE = (
    ALIAS.replace("return self.read()", "for item in self.read():\n            return item")
    + "record = Record()\nrecord.use()\n"
)


def candidates(text, extra=None):
    w = world(text, extra)
    return w, list(refs.Scanner(w).scan())


def proposal(text):
    w, rows = candidates(text)
    assert len(rows) == 1
    return rows[0].identify(w)[0]


@pytest.mark.parametrize(
    ("text", "op"), [(GLOBAL, "global"), (LOCAL, "cell"), (ALIAS, "alias"), (FIRST, "alias")]
)
def test_replay_preserves_span_after_ids_shift(text, op):
    w, rows = candidates(text)
    assert len(rows) == 1
    record = rows[0]
    d = record.identify(w)[0]
    assert record.operation == op
    assert refs.parse(d.query()) == d
    newer, rows = candidates(text, {"aaa.py": "def shift(): return 7\n"})
    assert len(rows) == 1 and rows[0].identify(newer)[0] == d
    assert rows[0].call.stmt_id != record.call.stmt_id
    assert d.span[0] == record.call.span.start_line


@pytest.mark.parametrize(
    "text",
    [
        GLOBAL.replace("all(", "unknown("),
        GLOBAL.replace("all(", "iter("),
        GLOBAL.replace("items):", "items,all):"),
        GLOBAL.replace("items):", "items,score):"),
        GLOBAL.replace("score(x)", "score(x,x)"),
        GLOBAL.replace("score(x)", "score(*x)"),
        GLOBAL.replace("score(x)", "score(**x)"),
        GLOBAL.replace("x in items", "x in ()"),
        GLOBAL.replace("x in items", "x in items if False"),
        GLOBAL.replace("score(x)", "score(x)").replace("x in items", "score in items"),
        GLOBAL.replace("def score", "@unknown\ndef score"),
        GLOBAL.replace("def consume", "score = other\ndef consume"),
        LOCAL.replace("return dict", "convert = other\n    return dict"),
        LOCAL.replace("convert(x)", "convert(other=x)"),
        ALIAS.replace("source(self)", "source(self,arg)"),
        ALIAS.replace("read = take = source", "read = take = transform(source)"),
        ALIAS.replace("read = take = source", "read = source\n    read = other"),
        ALIAS.replace("def source", "@property\n    def source"),
        ALIAS.replace("def source", "@staticmethod\n    def source"),
        ALIAS.replace("return self.read()", "self.read = other\n        return self.read()"),
        ALIAS.replace("def use(self):", "def use(self,elsewhere):").replace(
            "self.read", "elsewhere.read"
        ),
        ALIAS.replace(
            "def use(self):", "def __getattribute__(self,key): return key\n    def use(self):"
        ),
    ],
)
def test_refuses_unsupported_source(text):
    assert not candidates(text)[1]


@pytest.mark.parametrize("text", [GLOBAL, LOCAL, FIRST, ACTIVE])
def test_native(tmp_path, text):
    d = proposal(text)
    _, counts, seen = native(tmp_path, text, [d])
    assert counts["reference_accepted"] == 1 and seen == {(d.host, d.target)}


def test_active_caller_frame_never_contributes_a_public_join(tmp_path):
    d = proposal(ALIAS)
    s, counts, seen = native(tmp_path, ALIAS, [d])
    current = [u.scope_id for u in s._scopes.values() if u.qualname == d.host]
    assert current and current[0] in s._frames.active
    assert not seen and counts["reference_reject_foreign"] == 1


def test_shapes_digests_and_same_length_edits():
    d = proposal(GLOBAL)
    old = proposal(GLOBAL)
    assert d == old
    assert proposal(GLOBAL.replace("return value", "return -1234")) != d
    assert proposal(GLOBAL.replace("all(score", "any(score")) != d
    assert proposal(GLOBAL.replace("score(x)", "score(1)")) != d
    for invalid in (
        replace(d, proof="a" * 63),
        replace(d, host="tests.fake"),
        replace(d, target="tests.some"),
        replace(d, channel="other"),
    ):
        with pytest.raises(Refused):
            refs.parse(invalid.query())


@pytest.mark.parametrize("mutation", ["duplicate", "digest", "source"])
def test_stale_duplicate_native(tmp_path, mutation):
    d = proposal(GLOBAL)
    text = GLOBAL
    if mutation == "source":
        text = text.replace("return value", "return -1234")
    if mutation == "digest":
        d = replace(d, proof="0" * 64)
    requests = [d, d] if mutation == "duplicate" else [d]
    _, counts, seen = native(tmp_path, text, requests)
    assert not seen and counts["producer_refused"] == len(requests)


def test_closed_site_and_no_shared_authority():
    from pythonstan.tcb_core.gates.witness_evidence_v31 import Evidence
    from pythonstan.tcb_core.gates.witness_search_v31 import Search

    w, [x] = candidates(GLOBAL)
    d = x.identify(w)[0]
    z = frozenset()
    source = Evidence({}, {}, z, z, z, z, z, z)
    for ev in (
        source,
        replace(source, polluted={x.unit.module_qualname}),
        replace(source, closed={x.call.stmt_id}),
    ):
        e = Search(w, ev)
        counts = Counter()
        refs.release(e, [(0, d.query())], counts)
        assert counts["producer_refused"] == 1
        assert (
            not e.table.events
            and not e.table.values
            and not e.table.watch
            and not e.table.links
            and not e.table.pending
        )


@pytest.mark.parametrize("text", [LOCAL, GLOBAL, FIRST])
def test_each_required_operand_is_current(tmp_path, monkeypatch, text):
    from types import SimpleNamespace

    d = proposal(text)
    observed = []
    original = refs.support

    def capture(w, ev, x, read):
        outcome = original(w, ev, x, read)
        observed.append((w, ev, x, read))
        return outcome

    with monkeypatch.context() as m:
        m.setattr(refs, "support", capture)
        solver, _, seen = native(tmp_path, text, [d])
    assert seen
    w, ev, x, read = observed[-1]
    before = len(solver._intern._slot_map)
    assert original(w, ev, x, read) in ("alias", "lexical", "builtin")
    for evidence in (
        replace(ev, closed={x.call.stmt_id}),
        replace(ev, polluted={x.target.module_qualname}),
    ):
        with pytest.raises(Refused):
            original(w, evidence, x, read)
    for method, bad in (
        ("declared", lambda u: u is not x.target),
        ("signed", lambda u: u is not x.unit),
        ("bad", lambda u, op: op is x.call),
    ):
        with monkeypatch.context() as m, pytest.raises(Refused):
            m.setattr(read, method, bad)
            original(w, ev, x, read)
    ids = refs.ids
    if x.operation == "alias":
        aliases = [w.layout[k.site][1].target for k in x.steps if k.operation == "class_alias"]
        required = [ids.make_var_slot_desc(x.owner.scope_id, k) for k in aliases]
        actor = ids.SlotDescriptor(ids.SlotKind.PARAM, x.unit.scope_id, x.raw)
        required.append(actor)
        receiver = read.value(actor)[0][0]
        name = w.layout[x.steps[-2].site][1].attr_name
        denied = [
            ids.make_field_slot_desc(receiver, name),
            ids.make_call_target_slot_desc(x.call.stmt_id),
        ]
        source = ids.make_var_slot_desc(x.owner.scope_id, x.name)
    else:
        root, gen = w.layout[x.steps[2].site]
        consumer = w.layout[x.steps[3].site][1]
        required = [
            ids.make_call_target_slot_desc(x.call.stmt_id),
            ids.make_var_slot_desc(root.scope_id, gen.target),
        ]
        denied = [ids.make_call_target_slot_desc(consumer.stmt_id)]
        if x.operation == "cell":
            cell = dict(x.declaration.cell_bindings)[x.name]
            source = ids.SlotDescriptor(ids.SlotKind.CELL, cell, "")
        else:
            source = ids.make_var_slot_desc(x.declaration.scope_id, x.name)
        with monkeypatch.context() as m, pytest.raises(Refused):
            m.setattr(read, "blocks", {("*", x.raw)})
            original(w, ev, x, read)
        with pytest.raises(Refused):
            original(w, replace(ev, closed={consumer.stmt_id}, exact=set()), x, read)
    value = read.value
    for field in [source, *required]:
        with monkeypatch.context() as m, pytest.raises(Refused):
            m.setattr(
                read,
                "value",
                lambda desc, field=field: ((), False) if desc == field else value(desc),
            )
            original(w, ev, x, read)
    for field in denied:
        with monkeypatch.context() as m, pytest.raises(Refused):
            m.setattr(
                read,
                "value",
                lambda desc, field=field: value(source) if desc == field else value(desc),
            )
            original(w, ev, x, read)
    with monkeypatch.context() as m, pytest.raises(Refused):
        m.setattr(read, "value", lambda d: (value(d)[0], True) if d == source else value(d))
        original(w, ev, x, read)
    # Present either a mixed value or a public peer through an isolated view.
    for peer in (None, 7):
        view = SimpleNamespace(
            _intern=solver._intern,
            _frames=SimpleNamespace(public_peer=lambda _s, route=peer: route),
            _slot=lambda _s: SimpleNamespace(v_heur={5}),
        )
        with (
            monkeypatch.context() as m,
            pytest.raises(Refused, match="mixed" if peer is None else "split"),
        ):
            m.setattr(read, "s", view)
            read.value(source)
    assert len(solver._intern._slot_map) == before


def test_unobserved_host_without_current_context_is_refused():
    w, [x] = candidates(LOCAL)
    assert x.unit.parent_scope_id == x.owner.scope_id
    with pytest.raises(Refused, match="context"):
        refs.Current(w.ctx)
