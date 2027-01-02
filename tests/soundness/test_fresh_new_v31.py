"""A normal-call proof at the first direct application of a fresh local tuple class."""

from dataclasses import replace

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import witness_publication_v31 as publication
from pythonstan.tcb_core.gates.witness_authority_v31 import UseCertificate
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import (
    EntryPointDiscoveryMode,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

SIMPLE = """class Marker(tuple):
    def __new__(cls,key):
        return tuple.__new__(cls,(key,))
    def __repr__(self):
        return str(self[0])
TAG="value"
FIRST=Marker("x")
SECOND=Marker("y")
"""
PACK = "from .core import Marker, FIRST, SECOND\n"
LATER = """
class Later:
    def change(self,key,value): setattr(self,key,value)
"""


def newcase(path, src=SIMPLE, package=PACK, extra=None, enable=True):
    package_dir = path / "items"
    package_dir.mkdir(parents=True, exist_ok=True)
    for key, text in {"items/core": src, "items/__init__": package, **(extra or {})}.items():
        (path / f"{key}.py").write_text(text)
    plan = FixpointPlan(
        positive_events=True,
        split_provenance=True,
        independent_stages=True,
        decorated_seeds=True,
        demand_property_calls=enable,
    )
    opts = PointerAnalysisOptions(
        fixpoint=plan,
        separate_decorator_returns=True,
        entry_point_discovery=EntryPointDiscoveryMode.MODULE_TOP_ONLY,
    )
    return DemandDrivenOrchestrator().run_project(
        str(path),
        enable_smt=False,
        enable_local_refine=False,
        enable_backfill=False,
        max_refinement_queries=0,
        pointer_opts=opts,
    )


AFTER = "import items as store\ndef later(obj,key,value): setattr(obj,key,value)\n"
HOST = "items.core"
CLASS = HOST + ".Marker"
TARGET = CLASS + ".__new__"


def own(s):
    current = publication.current(s)
    if not current:
        return ()
    return tuple(r for r in current.certificates if r.family == "FreshClassNew")


def lines(rows):
    return {
        line
        for e in rows
        if e.provenance == "Exact"
        for line in (e.callsite_line,)
        if canonical_call_pair(e.caller_scope, e.callee_qualname) == (HOST, TARGET)
    }


def verify(out):
    s = out.pt_solver
    (proof,) = own(s)
    assert type(proof) is UseCertificate and proof.current(s)
    e = proof.event
    assert e.exact and e.receiver.form == "class" and e.proof.allocation is None
    assert proof.supports(e, publication.current(s).source)
    assert not proof.frames and proof.allocation == ((e.site, CLASS),)
    assert all(not value.v_heur for slot, value in proof.inputs)
    assert any(r is proof and site == e.site for r, site, _ in s.contracts.supported_calls(s))
    assert lines(s.call_edges()) == {7}
    assert lines(CallGraphClient().extract_call_graph(out, current=True)) == {7, 8}
    assert not s._call_evidence[e.host, e.site].callee_closed
    assert all(x.callee_qualname != TARGET for x in s._calls_by_stmt[e.site])
    return proof


def places(s, proof):
    scopes = {u.qualname: u.scope_id for u in s._scopes.values()}

    def var(owner, key):
        return s._intern._slot_map[ids.make_var_slot_desc(scopes[owner], key)]

    site = proof.event.site
    target = proof.event.receiver.ident
    base = next(
        i
        for k, i in s._intern._slot_map.items()
        if k.kind is ids.SlotKind.TUPLE_IDX and k.owner_id == target
    )
    copy = s._native_method_copy_source(base)
    op = next(t for t in s._scopes[scopes[HOST]].stmts if t.stmt_id == site)
    alias = var(HOST, "FIRST")
    output = s._native_method_copy_source(alias)
    return {
        "base": base,
        "copy": copy,
        "builtin": var(HOST, "tuple"),
        "class": var(HOST, "Marker"),
        "method": var(CLASS, "__new__"),
        "callee": s._intern._slot_map[ids.make_call_target_slot_desc(site)],
        "argument": var(HOST, op.pos_args[0][0]),
        "host_output": alias,
        "result": output,
        "package": var("items", "FIRST"),
        "client": var("consumer", "store"),
    }


def test_only_first_application(tmp_path):
    opts = {"src": SIMPLE + LATER, "extra": {"consumer": AFTER}}
    ref = newcase(tmp_path, **opts, enable=False)
    out = newcase(tmp_path, **opts)
    s, base = out.pt_solver, ref.pt_solver
    proof = verify(out)
    assert not lines(base.call_edges())
    assert lines(CallGraphClient().extract_call_graph(ref, current=True)) == {7, 8}
    assert lines(s.call_edges()) & lines(
        CallGraphClient().extract_call_graph(out, current=True)
    ) == {7}
    assert s._vals == base._vals and s._call_evidence == base._call_evidence
    assert s._out_edges == base._out_edges and s._calls_by_stmt == base._calls_by_stmt
    assert s._intern._atoms == base._intern._atoms and s._intern._slots == base._intern._slots
    assert s._intern._ports == base._intern._ports
    val = dict(proof.inputs)
    slots = places(s, proof)
    assert set(slots.values()).issubset(val)
    assert (
        slots["callee"] == proof.event.proof.anchor
        and s._native_method_copy_source(slots["callee"]) == slots["class"]
    )
    assert s._native_method_copy_source(slots["copy"]) == slots["builtin"]
    assert s._native_method_copy_source(slots["package"]) == slots["host_output"]
    assert val[slots["base"]] == val[slots["copy"]] == val[slots["builtin"]]
    assert not val[slots["base"]].v_exact and val[slots["base"]].is_closed_exact()
    result = val[slots["result"]]
    assert not result.v_exact and {s._intern.get_port(p) for p in result.omega_open} == {
        ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, proof.event.site)
    }
    (idx,) = val[slots["method"]].v_exact
    assert s._intern.get_atom(idx) == ids.AtomDescriptor(ids.AtomKind.FUNCTION, TARGET)
    assert [st.operation for st in proof.event.proof.path] == [
        "builtin_base",
        "class_definition",
        "implicit_static",
        "class_application",
        "bind_new",
    ]
    assert dict(publication.current(s).metrics)["fresh_new_candidates"] == 2


@pytest.mark.parametrize(
    "opts",
    [
        {"src": SIMPLE.replace("tuple.__new__(cls,(key,))", "None")},
        {"src": SIMPLE.replace("return tuple.__new__(cls,(key,))", "raise ValueError()")},
        {"src": SIMPLE.replace('Marker("x")', 'Marker(key="x")')},
        {"src": SIMPLE + LATER},
        {"src": SIMPLE + LATER, "extra": {"consumer": AFTER}},
        {"src": SIMPLE + LATER, "extra": {"consumer": "import os\n" + AFTER}},
    ],
)
def test_call_without_return_claim(tmp_path, opts):
    verify(newcase(tmp_path, **opts))


def test_passive_prefix(tmp_path):
    source = "import os.path as p\nimport json\ndef helper(n):return n\n" + SIMPLE
    out = newcase(tmp_path, src=source)
    assert len(own(out.pt_solver)) == 1
    assert lines(out.pt_solver.call_edges()) == {10}


@pytest.mark.parametrize(
    "opts",
    [
        {"src": "tuple=object\n" + SIMPLE},
        {"src": "from opaque import *\n" + SIMPLE},
        {"src": "from opaque import tuple\n" + SIMPLE},
        {"src": "raise RuntimeError()\n" + SIMPLE},
        {"src": "exec(payload)\n" + SIMPLE},
        {"src": "import opaque\n" + SIMPLE},
        {"src": "import os.no_such_child\n" + SIMPLE},
        {"src": "import os as __loader__\n" + SIMPLE},
        {"src": SIMPLE.replace("def __repr__", "def __qualname__")},
        {"src": SIMPLE.replace("def __repr__", "def __classcell__")},
        {"src": SIMPLE.replace("def __repr__", "def __slots__")},
        {"src": SIMPLE.replace("def __repr__(self):", "def __repr__(self, x=modify()):")},
        {"src": SIMPLE.replace("TAG=", "data=malicious()\nTAG=")},
        {"extra": {"aux": "from sys import modules as loaded\nloaded[key]=replacement\n"}},
        {"extra": {"aux": "import os\nos.settrace(unknown)\n"}},
        {"extra": {"aux": "import items as store\nstore.core.Marker.__new__=other\n"}},
        {"src": "@wrapper\n" + SIMPLE},
        {"src": SIMPLE.replace("Marker(tuple)", "Marker(other)")},
        {"src": SIMPLE.replace("Marker(tuple)", "Marker(tuple, Other)")},
        {"src": SIMPLE.replace("Marker(tuple)", "Marker(tuple, metaclass=Meta)")},
        {"src": SIMPLE.replace("def __new__", "@staticmethod\n    def __new__")},
        {"src": SIMPLE.replace("def __new__", "@classmethod\n    def __new__")},
        {"src": SIMPLE.replace("def __new__", "seen = hook()\n    def __new__")},
        {"src": SIMPLE.replace("cls,key", "cls,key,more")},
        {"src": SIMPLE.replace("cls,key", "cls,key=side_effect()")},
        {"src": SIMPLE.replace("return tuple", "yield tuple")},
        {"src": SIMPLE.replace("    def __repr__", "    __new__=None\n    def __repr__")},
        {"src": SIMPLE.replace("TAG=", "Marker.__new__=other\nTAG=")},
        {"src": SIMPLE.replace("TAG=", "setattr(Marker,k,v)\nTAG=")},
        {"src": SIMPLE.replace("TAG=", "use(Marker)\nTAG=")},
        {"src": SIMPLE.replace("TAG=", "Alias=Marker\nTAG=")},
        {"src": SIMPLE.replace("TAG=", "if cond: pass\nTAG=")},
        {"src": SIMPLE.replace('Marker("x")', "Marker()")},
        {"src": SIMPLE.replace('Marker("x")', "Marker(*xs)")},
        {"src": SIMPLE.replace('Marker("x")', "Marker(**kw)")},
        {"src": SIMPLE.replace('Marker("x")', "Marker(run())")},
        {"src": SIMPLE.replace('Marker("x")', 'Marker("x",key=1)')},
        {"src": SIMPLE.replace('Marker("x")', "Marker(TAG)")},
        {"src": SIMPLE.replace('Marker("x")', 'Marker("x") if cond else None')},
        {"src": SIMPLE + "FIRST=None\n"},
        {"src": SIMPLE + "Marker=None\n"},
        {"package": "from .core import Marker\n"},
        {"package": "run()\n" + PACK},
        {"package": "core=1\n" + PACK},
        {"extra": {"aux": "exec(code)\n"}},
        {"extra": {"aux": "def other(): exec(code)\n"}},
        {"extra": {"aux": "import builtins\nbuiltins.tuple=bad\n"}},
        {"extra": {"aux": "from . import core\ncore.Marker.__new__=bad\n"}},
        {"extra": {"aux": "def later(obj,k,v): setattr(obj,k,v)\n"}},
        {"extra": {"aux": "def later(obj,k,v): setattr(obj,k,v)\nimport items\n"}},
        {"extra": {"aux": "if flag: import items\ndef later(obj,k,v): setattr(obj,k,v)\n"}},
        {"extra": {"aux": "import items\nsetattr(obj,key,value)\n"}},
        {"extra": {"aux": "import items\nexec(source)\n"}},
        {"extra": {"aux": "import sys\nsys.modules['items.core']=bad\n"}},
    ],
)
def test_refuse(tmp_path, opts):
    out = newcase(tmp_path, **opts)
    assert not own(out.pt_solver)
    # The ordinary engine may independently resolve the hook on some bases.
    if lines(out.pt_solver.call_edges()):
        control = newcase(tmp_path, **opts, enable=False)
        assert lines(out.pt_solver.call_edges()) == lines(control.pt_solver.call_edges())


@pytest.mark.parametrize(
    "dep",
    [
        "base",
        "copy",
        "builtin",
        "class",
        "method",
        "callee",
        "argument",
        "host_output",
        "result",
        "package",
        "client",
        "entry",
        "revision",
        "scope",
        "budget",
        "epoch",
    ],
)
def test_revoke(tmp_path, dep):
    out = newcase(tmp_path, src=SIMPLE + LATER, extra={"consumer": AFTER})
    s = out.pt_solver
    receipt = verify(out)
    slots = places(s, receipt)
    if dep in slots:
        slot = slots[dep]
        assert slot in dict(receipt.inputs)
        if dep in {"base", "copy", "builtin"}:
            s._vals[slot] = s.get_slot_val(slots["class"])
        else:
            s._vals.pop(slot)
    elif dep == "entry":
        s._calls_by_stmt.pop(receipt.event.site)
    elif dep == "revision":
        s._publication = None
    elif dep == "scope":
        uid = next(i for i, u in receipt.identity if u.qualname == "consumer")
        s._scopes[uid] = replace(s._scopes[uid])
    elif dep == "budget":
        s._budget_exhausted = True
    elif dep == "epoch":
        r = replace(receipt, fingerprint=replace(receipt.fingerprint, tamper_epoch=-1))
        s.contracts.call_witnesses = replace(publication.current(s), certificates=(r,))
    assert not tuple(s.contracts.supported_calls(s))
    assert not lines(s.call_edges())


def test_fresh_new_dred(tmp_path):
    out = newcase(tmp_path)
    s = out.pt_solver
    receipt = verify(out)
    slot = receipt.event.proof.anchor
    before = s.get_slot_val(slot)
    token = 1 + max(s._cert_index, default=0)
    s.add_base_fact(slot, before, cert_id=token)
    assert not receipt.current(s)
    s.invalidate_certificate(token)
    assert token not in s._cert_index and s.settled_publication() is not receipt.revision
    assert not own(s) and not lines(s.call_edges())
