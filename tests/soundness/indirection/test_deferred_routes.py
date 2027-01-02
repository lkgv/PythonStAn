"""Only structural H matching on fresh synthetic signed Worlds."""

import json
from dataclasses import replace

import pytest
from tests.soundness.indirection.deferred_examples import BASE, USERS, world

from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import Failure
from pythonstan.tcb_core.gates.indirection_v31.deferred_proof import questions, verify
from pythonstan.tcb_core.gates.indirection_v31.deferred_routes import (
    Candidate,
    Projection,
    Step,
    audit,
    project,
    scan,
    selected,
)
from pythonstan.tcb_core.gates.indirection_v31.delayed import scan as source
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import (
    Candidate as RelayCandidate,
    Step as RelayStep,
)


def test_addresses_on_linked_and_unresolved_consumers():
    w = world(BASE + USERS)
    result = project(w)
    assert result.rows and result.stats["fully_shaped"] == 4
    assert result.stats["native_binds"] > 0
    assert (
        result.stats["native_success"] + result.stats["native_errors"]
        == result.stats["native_binds"]
    )
    assert result.stats["class_endpoint"] == 5
    assert Candidate._fields == RelayCandidate._fields and Step._fields == RelayStep._fields
    directions, checks = audit(w, result)
    assert checks == {"addressable": len(result.rows)}
    for address, row in directions.items():
        assert address.channel == "delayed" and address.target == row.target
        assert address.span == row.span and row.level == "structural"
        assert row.target.endswith((".__init__", ".__new__"))
        assert all(type(s.site) is int and s.site in w.layout for s in row.path)
        assert "mutable-carrier" in row.gaps
        assert native.reason(w, row) is None and native.signed_target(row)
        assert native.identify(w, "delayed", row)[0] == address
        assert address.query().members[0] == "path=delayed"
        assert row.path[-1].site == row.statement


def test_native_rejects_missing_binding():
    w = world(BASE)
    r = project(w).rows[0]
    stripped = r._replace(path=tuple(x for x in r.path if x.operation != "bind"))
    assert not native.signed_target(stripped)
    assert not native.reason(w, stripped)


def test_completion_only_for_physical_binding_and_one_common_packet():
    w = world(BASE)
    result = project(w)
    assert len(result.rows) == 6 and result.stats["external_templates"] == 6
    assert result.stats["existential"] == 6 and result.stats["fully_shaped"] == 0
    assert all(
        {"external-class-entry", "consumer-entry", "existential-arguments"} <= set(r.gaps)
        for r in result.rows
    )
    for r in result.rows:
        assert Step("possible-bind", r.statement, r.target) in r.path
        assert Step("bind", r.statement, r.target) in r.path
        (packet,) = [s for s in r.path if s.operation == "argument-completion"]
        count, names = json.loads(packet.symbol)
        assert packet.site == r.statement and "attached" in names
        assert count > 0 or "value" in names
        assert all(
            type(w.layout[x.site][1]).__name__ == "IRCallStmt"
            for x in r.path
            if x.operation == "bind"
        )
    terms = project(w, allow_existential=False)
    assert not terms.rows and terms.stats["unresolved_arity"] == 6


def test_focus_does_not_skip_charging_source_scan():
    w = world(BASE + USERS)
    result = project(w)
    assert project(w, {result.rows[0].statement}) == result
    empty = project(w, set())
    assert empty.rows == () and empty.stats["native_binds"] == result.stats["native_binds"]
    assert tuple(scan(w)) == result.rows


def test_contradiction_rejected_before_addressing():
    w = world(
        BASE
        + """one=Alpha(1,2,*unknown)
one.render(None)
"""
    )
    projected = project(w)
    assert projected.stats["open_conflict_rejected"] == 1
    assert projected.stats["rejected_arity"] == 1
    assert all(not any(p.symbol == "app.Alpha" for p in x.path) for x in projected.rows)


def test_replay_selection_matches_exactly_the_two_methods():
    w = world(BASE + USERS)
    (q,) = questions(w, tuple(source(w)))
    alternatives = [a for a in q.alternatives if a.choice.consumer is not None]
    assert len(alternatives) == 2
    rows = selected(w, alternatives[0].choice)
    assert len(rows) == 2 and set(rows) <= set(scan(w))
    assert set(rows).isdisjoint(selected(w, alternatives[1].choice))
    with pytest.raises(Failure):
        selected(w, replace(alternatives[0].choice, producer=alternatives[1].choice.producer))


def test_duplicate_normalized_addresses_are_rejected():
    w = world(BASE)
    row = project(w).rows[0]
    addresses, stats = audit(w, Projection((row, row), {}))
    assert not addresses and stats["ambiguous"] == 1


def test_missing_or_relabelled_conditional_packet_is_rejected():
    w = world(BASE)
    r = next(x for x in source(w) if x.endpoint == "initializer")
    with pytest.raises(Failure):
        verify(w, [replace(r, gaps=tuple(x for x in r.gaps if x != "existential-arguments"))])
    with pytest.raises(Failure):
        verify(
            w, [replace(r, path=tuple(x for x in r.path if x.operation != "argument-completion"))]
        )
    with pytest.raises(Failure):
        verify(
            w,
            [
                replace(
                    r,
                    path=tuple(
                        x if x.operation != "argument-completion" else x._replace(symbol="[0,[]]")
                        for x in r.path
                    ),
                )
            ],
        )


def test_inserted_module_changes_ir_sites_but_preserves_source_addresses():
    from tests.soundness.indirection.deferred_addresses_probe import sample

    _, left = sample(None)
    _, right = sample(
        {"aardvark.py": "class Nothing:\n    def method(self,x):return x+1\n\na=Nothing()\n"}
    )
    assert {r.statement for r in left.values()} != {r.statement for r in right.values()}
    assert set(left) == set(right)


def test_generated_label_canonicalization_preserves_all_repeated_uses():
    from pythonstan.tcb_core.gates.indirection_v31.deferred_routes import _stable_steps

    old = (
        Step("operand", 2, "$ir_123"),
        Step("alias", 5, "app.$tmp_20"),
        Step("keyword-spread", 8, "$ir_123"),
        Step("operand", 8, "$ir_999"),
        Step("lacks-key", 8, "$ir_123"),
        Step("keyword", 9, "visible"),
    )
    new = tuple(_stable_steps(old))
    assert new[0].symbol == new[2].symbol and new[0].symbol != new[3].symbol
    assert new[1].symbol.startswith("app.") and new[-2:] == old[-2:]
    assert [(s.operation, s.site) for s in old] == [(s.operation, s.site) for s in new]
