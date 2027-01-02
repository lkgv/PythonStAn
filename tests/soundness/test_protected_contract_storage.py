"""Synthetic checks for same-key event identity and scoped native settlement."""

from dataclasses import replace

import pytest
from tests.soundness.test_convergence_demand_cross import FACTORY, solve
from tests.soundness.test_verified_alias import invoke, publication, receipts

from pythonstan.tcb_core.gates import (
    constructor_property_alias_v31 as prop,
    scoped_constructor_v31 as scoped,
    witness_authority_v31 as gate,
    witness_evidence_v31 as evidence,
    witness_table_v31 as table,
)
from pythonstan.tcb_core.global_base import (
    contract_records_v31 as data,
    scoped_runtime_v31 as native,
)
from pythonstan.tcb_core.global_base.contract_store import Dispatch, Write

REGISTERED = """items = {}
class Service:
    def __init_subclass__(cls):
        for key in cls.names:
            items[key] = cls
class Plugin(Service):
    names = ['ready']
    def act(self): return 1
def create(key):
    child = items.get(key)
    if child is None:
        raise ValueError()
    return child()
class Holder:
    def __init__(self):
        self.service = create('ready')
    def launch(self):
        return self.service.act()
holder = Holder()
holder.launch()
"""

FORWARD = FACTORY.replace(
    "    def act", "    def _get(self): return self.parent\n    owner = property(_get)\n    def act"
)
EMPTY = (
    FORWARD.replace("def __init__(self, parent):", "def __init__(self):")
    .replace("self.parent = parent", "self.parent = 3")
    .replace("return Part(self)", "return Part()")
)


def test_reexported_classes_are_the_native_classes():
    assert gate.UseCertificate is data.UseCertificate
    assert gate.DriverDependency is data.DriverDependency
    assert evidence.Origin is data.Origin and evidence.Receiver is data.Receiver
    assert evidence.Step is data.Step and table.Event is data.Event
    assert scoped.Scoped is native.Scoped and prop.Layouts is native.Layouts
    assert Dispatch is data.Dispatch and Write is data.Write


def _signed(path):
    out = invoke(path)
    s = out.pt_solver
    batch = publication.current(s)
    (certificate,) = receipts(out)
    event = certificate.event
    assert event.exact and event.proof.request is not None
    row = next(row for e, row in zip(batch.proof, batch.edges, strict=True) if e is event)
    return s, batch, certificate, event, row


def test_same_key_copies_cannot_borrow_independent_support(tmp_path):
    s, batch, c, e, row = _signed(tmp_path)
    other = replace(e)
    assert e == other and e is not other
    receipts = tuple(replace(c, event=other) if r is c else r for r in batch.certificates)
    same_key = tuple(other if x is e else x for x in batch.proof)
    bad = [
        replace(batch, proof=same_key),
        replace(batch, certificates=receipts),
        replace(batch, certificates=batch.certificates + (replace(c),)),
        replace(batch, proof=batch.proof + (other,), edges=batch.edges + (row,)),
        replace(batch, certificates=()),
        replace(batch, revision=object()),
        replace(batch, source="foreign"),
    ]
    counter = dict(s.contracts.counters)
    for rejected in bad:
        with pytest.raises(ValueError):
            s.contracts.commit_calls(s, rejected)
        assert s.contracts.counters == counter
        assert publication.current(s) is batch
    assert [(i, r) for r, i, _ in s.contracts.supported_calls(s) if r is c] == [(e.site, c)]


def test_foreign_receipt_implementations_are_never_invoked(tmp_path):
    s, batch, c, _, _ = _signed(tmp_path)

    class Forgery:
        def current(self, s):
            raise AssertionError("foreign checker executed")

    for impostor in (Forgery(), replace(c, driver=Forgery())):
        with pytest.raises(ValueError):
            s.contracts.commit_calls(s, replace(batch, certificates=(impostor,)))
        assert publication.current(s) is batch


@pytest.mark.parametrize("withdraw", ["driver", "call", "operand", "allocation"])
def test_stale_positive_does_not_remove_same_key_sibling(tmp_path, withdraw):
    s, batch, c, e, row = _signed(tmp_path)
    sibling = replace(e, receiver=e.receiver.limited(), proof=replace(e.proof, anchor=None))
    weak = (row[0], replace(row[1], provenance="HeuristicSeed"))
    pair = replace(
        batch, proof=(sibling, e), edges=(weak, row), certificates=(c,), open_only=frozenset()
    )
    s.contracts.commit_calls(s, pair)
    assert publication.current(s) is pair
    assert list(s.contracts.supported_calls(s)) == [(c, *row)]
    before = s.contracts.counters.get("revoked_event_uses", 0)
    if withdraw == "driver":
        s._dynamic[c.driver.ordinal] = replace(c.driver.marker)
    elif withdraw == "call":
        del s._calls_by_stmt[c.frames[-1][2]]
    elif withdraw == "allocation":
        del s._calls_by_stmt[e.proof.allocation]
    else:
        s._vals[e.proof.anchor] = None
    assert not c.current(s)
    clean = publication.current(s)
    assert clean.proof == (sibling,) and clean.proof[0] is sibling
    assert clean.edges == (weak,) and not clean.certificates
    assert publication.current(s) is clean
    assert not list(s.contracts.supported_calls(s))
    assert s.contracts.counters["revoked_event_uses"] == before + 1


@pytest.mark.parametrize("source", [FORWARD, EMPTY])
def test_native_ownership_is_strict_and_revocable(tmp_path, source):
    s = solve(tmp_path, source).pt_solver
    (record,) = [r for r in s.contracts.owned.values() if type(r.write) is scoped.Scoped]
    w = record.write
    assert w.family == native.DIRECT
    assert w.inputs_current(s) and w.proof.aliases and native.reserved(s, w.slot)
    claim = s.contracts._scoped_calls[w.slot]
    assert native.active(s, claim.item) is claim
    assert native.active(s, replace(claim.item)) is None
    s.contracts._scoped_calls[w.slot] = replace(claim, write=replace(w))
    assert native.active(s, claim.item) is None
    s.contracts._scoped_calls[w.slot] = claim
    assert claim.cert == record.ident and claim.write is w
    assert s._slot(w.slot).omega_open and s._slot(w.proof.destination).omega_open
    assert s.contracts.counters["scoped_authorized"] == 1
    assert s.contracts.counters["scoped_native_calls"] == 1
    assert any(x is claim.item for x in s._dynamic)
    assert {"app.Part", "app.Part.__init__"} <= {
        e.callee_qualname for e in s._calls_by_stmt[w.proof.construct] if e.provenance == "Exact"
    }
    s.invalidate_certificate(record.ident)
    assert w.slot not in s.contracts.by_slot and w.slot not in s.contracts._scoped_calls
    assert not any(x is claim.item for x in s._dynamic)
    assert native.active(s, claim.item) is None
    assert s.contracts.counters["scoped_native_retracted"] == 1
    assert not s._slot(w.slot).v_exact
    assert not list(s.contracts.supported_calls(s))


def test_settlement_rederives_before_installing_and_denies_forgeries(tmp_path, monkeypatch):
    execute = scoped.commit
    seen = []

    def challenge(s, claims, fp):
        for w in claims:
            if type(w) is not scoped.Scoped:
                continue
            seen.append(w)
            forged = [
                replace(w, proof=replace(w.proof, demand=False)),
                replace(w, family=native.FAMILY),
                replace(w, proof=object()),
                replace(w, returned=object()),
                replace(
                    w, returned=replace(w.returned, provenance_bit=1 - w.returned.provenance_bit)
                ),
                replace(w, returned=replace(w.returned, pos_arg_slots=())),
                Write(native.DIRECT, w.slot, w.exact, w.inputs),
                Write("Ordinary", w.slot, w.exact, w.inputs),
            ]
            for attempt in forged:
                assert attempt != w
                assert not execute(s, (attempt,), fp)
                assert not s.contracts.commit(s, (attempt,), fp)
                assert w.slot not in s.contracts.by_slot
            assert not s.contracts.commit(s, (w,), fp)
            assert not execute(s, (w,), replace(fp, tamper_epoch=fp.tamper_epoch + 1))
            assert not s.contracts.counters.get("scoped_authorized")
        return execute(s, claims, fp)

    monkeypatch.setattr(scoped, "commit", challenge)
    s = solve(tmp_path, FORWARD).pt_solver
    assert len(seen) == 1
    assert s.contracts.counters["scoped_authorized"] == 1
    assert s.contracts.counters["scoped_native_calls"] == 1


def test_registered_constructor_uses_native_layout_and_expires(tmp_path):
    source = REGISTERED.replace(
        "    def act", "    def __init__(self): self.ready=True\n    def act"
    )
    s = solve(tmp_path, source, enumerate_property_calls=True).pt_solver
    (record,) = [r for r in s.contracts.owned.values() if type(r.write) is scoped.Scoped]
    w = record.write
    assert w.family == native.FAMILY and w.inputs_current(s)
    activation = s.contracts._scoped_calls[w.slot]
    assert native.active(s, activation.item) is activation
    dest = w.proof.destination
    actual = s._slot(dest)
    assert actual.omega_open and not actual.v_heur
    assert any(
        s._constructed_instances.get(i) == w.proof.child
        and s._intern.get_context(s._intern.get_atom(i).heap_context_id) == native._token(w.proof)
        for i in actual.v_exact
    )
    assert {"app.Plugin", "app.Plugin.__init__"} <= {
        e.callee_qualname for e in s._calls_by_stmt[w.proof.construct] if e.provenance == "Exact"
    }
    assert s._slot(w.slot).omega_open and s.contracts.counters["scoped_authorized"] == 1
    s.invalidate_certificate(record.ident)
    assert native.active(s, activation.item) is None
    assert not s._slot(w.slot).v_exact
    assert all(item is not activation.item for item in s._dynamic)
    assert s.contracts.counters["scoped_native_retracted"] == 1
