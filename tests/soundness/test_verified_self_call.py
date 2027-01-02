"""A real call to a host with a closed, versioned callable formal."""

from dataclasses import replace

import pytest

from pythonstan.tcb_core.gates import witness_publication_v31 as publication
from pythonstan.tcb_core.gates.witness_authority_v31 import UseCertificate
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

BODY = """class Item:
    def __init__(self,x,y):
        self.name=x
        self.val=y
    def __str__(self):
        return self()
    def render(self):
        return self()
    def __call__(self, text=None, **options):
        return self.name
"""
DRIVER = """from comp import Item
def test_sample():
    orig='good'
    obj=Item('foo',2)
    assert obj() == orig
    assert str(obj) == orig
    assert obj.render() == orig
"""
HOST = "comp.Item.__str__"
TARGET = "comp.Item.__call__"


def solve(path, body=BODY, driver=DRIVER, *, enable=True):
    for name, text in [("comp", body), ("test_sample", driver)]:
        (path / (name + ".py")).write_text(text)
    plan = FixpointPlan(
        positive_events=True,
        independent_stages=True,
        demand_property_calls=enable,
        conditional_events=True,
        split_provenance=True,
    )
    cfg = PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=True)
    return (
        DemandDrivenOrchestrator()
        .run_project(
            str(path),
            pointer_opts=cfg,
            enable_local_refine=False,
            enable_backfill=False,
            enable_smt=False,
            max_refinement_queries=0,
        )
        .pt_solver
    )


def own(s):
    publication_record = publication.current(s)
    if not publication_record:
        return ()
    return tuple(r for r in publication_record.certificates if r.family == "ClosedSelfCall")


def exact(s, name=HOST):
    return [
        (st, e)
        for st, e in s.call_edges_by_statement()
        if e.caller_scope == name and e.callee_qualname == TARGET and e.provenance == "Exact"
    ]


def test_independent_self_call(tmp_path):
    base = solve(tmp_path, enable=False)
    assert not own(base) and not exact(base)
    s = solve(tmp_path)
    (receipt,) = own(s)
    assert type(receipt) is UseCertificate and receipt.current(s)
    event = receipt.event
    assert event.exact and event.proof.anchor is not None
    [entry] = receipt.frames
    assert entry[2] >= 0 and entry[0] == event.host
    assert receipt.allocation == ((event.proof.allocation, "comp.Item"),)
    assert all(not v.v_heur for _, v in receipt.inputs)
    val = dict(receipt.inputs)[event.proof.anchor]
    assert val.is_closed_exact() and tuple(val.v_exact) == (event.receiver.ident,)
    assert receipt.supports(event, publication.current(s).source)
    assert any(rc is receipt and st == event.site for rc, st, e in s.contracts.supported_calls(s))
    assert [st for st, e in exact(s)] == [event.site]
    assert not exact(s, "comp.Item.render")
    assert not s._call_evidence[event.host, event.site].callee_closed
    assert s._vals == base._vals and s._calls_by_stmt == base._calls_by_stmt
    assert s._call_evidence == base._call_evidence and s._out_edges == base._out_edges
    assert s._intern._ports == base._intern._ports
    assert s._intern._atoms == base._intern._atoms and s._intern._slots == base._intern._slots


def test_no_stale_receiver(tmp_path, monkeypatch):
    s = solve(tmp_path)
    (rc,) = own(s)
    for key, _value in rc.inputs:
        with monkeypatch.context() as m:
            m.setitem(s._vals, key, None)
            assert not rc.current(s)
    for key, unit in rc.identity:
        with monkeypatch.context() as m:
            m.setitem(s._scopes, key, replace(unit))
            assert not rc.current(s)
    for site in [rc.frames[0][2], rc.allocation[0][0]]:
        with monkeypatch.context() as m:
            m.delitem(s._calls_by_stmt, site)
            assert not rc.current(s) and not exact(s)
    with monkeypatch.context() as m:
        m.setattr(s, "_budget_exhausted", True)
        assert not rc.current(s) and not exact(s)
    assert not replace(rc, revision=object()).current(s)
    assert not replace(
        rc, fingerprint=replace(rc.fingerprint, tamper_epoch=rc.fingerprint.tamper_epoch + 1)
    ).current(s)
    assert rc.current(s)


@pytest.mark.parametrize(
    "driver",
    [
        DRIVER.replace("str(obj)", "repr(obj)"),
        DRIVER.replace("def test_sample():", "def test_sample(other):"),
        DRIVER.replace("Item('foo',2)", "Item(orig,2)"),
        DRIVER.replace("    assert str(obj)", "    obj=Item('x',3)\n    assert str(obj)"),
        DRIVER.replace("    assert str(obj)", "    if flag: obj=unknown()\n    assert str(obj)"),
        DRIVER + "def test_other():\n    assert str(Item('bar',3))=='b'\n",
        DRIVER + "def replace_method(value,fn):\n    value.__call__=fn\n",
        DRIVER.replace("def test_sample():", "@external\ndef test_sample():"),
        DRIVER.replace("def test_sample():", "def _unused():"),
    ],
)
def test_no_imagined_driver(tmp_path, driver):
    s = solve(tmp_path, driver=driver)
    assert not own(s)


@pytest.mark.parametrize(
    "body",
    [
        BODY.replace("text=None", "text"),
        BODY.replace("def __call__", "@classmethod\n    def __call__"),
        BODY.replace("return self()", "return self(1)"),
        BODY.replace("return self()", "self=unknown()\n        return self()"),
        BODY.replace("class Item:", "class Item(External):"),
        BODY.replace("class Item:", "@external\nclass Item:"),
        BODY + "    def __getattribute__(self,key): return external(self,key)\n",
        BODY + "    def __new__(cls,*args): return external(cls)\n",
        BODY + "Item.__call__ = foreign\n",
    ],
)
def test_replaced_or_unbound(tmp_path, body):
    s = solve(tmp_path, body=body)
    assert not own(s)


@pytest.mark.parametrize(
    "change", ["external", "scopes", "active", "duplicate", "replace", "marker"]
)
def test_only_driver_changes_retire_the_proof(tmp_path, change):
    s = solve(tmp_path)
    (receipt,) = own(s)
    root = receipt.driver
    uid = root.owner.scope_id
    assert uid not in {host for host, bit, site in receipt.frames}
    assert root.current(s) and exact(s)
    if change == "duplicate":
        s._dynamic.append(root.marker)
    elif change == "replace":
        s._dynamic[root.ordinal] = replace(root.marker)
    elif change == "marker":
        s._dynamic[root.ordinal] = replace(root.marker, synthetic_entry=False)
    else:
        setattr(s._frames, change, getattr(s._frames, change) | {uid})
    assert not root.current(s) and not receipt.current(s)
    assert not exact(s) and not own(s)
