"""Bounded positive facts are derived from actual operands and retired with them."""
from __future__ import annotations

import ast
from dataclasses import replace
import runpy

import pytest

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import ContractKind, ContractQuery, FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from tests.soundness.test_verified_dispatch import report

REGISTRY = """__all__ = ["entry"]
from operator import methodcaller

class Small:
    ACTIVE = True
    KEY = "small"
    def report(self):
        return 12

class Large:
    ACTIVE = True
    KEY = "large"
    def report(self):
        return 65

def build():
    result = {}
    for worker in (Small(), Large()):
        if worker.ACTIVE:
            result[worker.KEY] = worker
    return result

def choose(mapping, tag):
    return mapping[tag]

def handle(mapping):
    worker = choose(mapping, "small")
    return methodcaller("report")(worker)

def entry():
    registry = build()
    _ = choose(registry, "large")
    return handle(registry)
"""

INDIRECT = REGISTRY.replace('worker = choose(mapping, "small")', 'worker = mapping["small"]')
COMPUTED = REGISTRY.replace('    worker = choose(mapping, "small")\n', '').replace(
    '("report")(worker)', '("report")(mapping["small"])')
ALIAS = """class Data:
    pass

class One:
    def run(self, key):
        return key + 1

class Two:
    def run(self, key):
        return key + 2

def build():
    data = Data()
    for key, value in zip(("one", "two"), (One(), Two())):
        setattr(data, "handle_" + key, value.run)
    return data

def handle(data, label, x):
    use = getattr(data, "handle_" + label)
    return use(x)

def entry():
    return handle(build(), "two", 8)
"""
ROOT = "example.entry"
TARGET = "example.Small.report"


def asks(src=REGISTRY, target=TARGET):
    node, = [t for t in ast.parse(src).body if isinstance(t, ast.FunctionDef) and t.name == "handle"]
    call = node.body[-1].value
    address = ".".join(map(str, _span(call)))
    return ContractQuery("example.handle", ContractKind.FINITE_METHOD, address, (target,))


def run(tmp, src=REGISTRY, *, root=ROOT, requests=(), scan=True, local=False, operator=True):
    (tmp / "example.py").write_text(src)
    plan = FixpointPlan(queries=requests, finite_root=root, enumerate_finite_methods=scan)
    pointer = PointerAnalysisOptions(fixpoint=plan, literal_methodcaller=operator)
    return DemandDrivenOrchestrator().run_project(
        str(tmp), enable_local_refine=local, enable_backfill=local, enable_smt=local,
        pointer_opts=pointer, max_refinement_queries=200,
    )


def records(out):
    s = out.pt_solver
    raw, exported, links = report(out)
    records = []
    for ident, site, e in links:
        receipt = s.contracts.owned[ident]
        if receipt.write.family.endswith("FiniteMethod"):
            records.append((ident, site, e, receipt))
    return raw, exported, records


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("routed", [False, True])
@pytest.mark.parametrize("src,target,result", [
    (REGISTRY, TARGET, 12), (COMPUTED, TARGET, 12), (INDIRECT, TARGET, 12), (ALIAS, "example.Two.run", 10),
])
def test_real_binding_and_independent_retirement(tmp_path, src, target, result, local, routed):
    baseline = run(tmp_path, src, root=None, scan=False, local=local)
    raw0, graph0, empty = records(baseline)
    assert not empty
    q = asks(src, target)
    out = run(tmp_path, src, requests=(q,) if routed else (), scan=not routed, local=local)
    assert runpy.run_path(str(tmp_path / "example.py"))["entry"]() == result
    raw, graph, published = records(out)
    s = out.pt_solver
    (cert, site, e, owner), = published
    assert e.caller_scope == "example.handle" and e.callee_qualname == target
    assert e.provenance == "Exact"
    coord = (e.caller_scope, target, e.callsite_line)
    assert coord in raw & graph
    assert coord not in raw0
    assert not owner.removed and not owner.write.narrow and owner.write.inputs_current(s)
    assert owner.write.family == ("Requested" if routed else "Enumerated") + "FiniteMethod"
    use, = owner.write.uses
    assert use.observe_only == (src != ALIAS)
    assert all(not v.v_heur for _, v in owner.write.inputs)
    assert any(s._intern.get_atom(ids.AtomId(i)).kind is ids.AtomKind.INSTANCE
               for _, v in owner.write.inputs for i in v.v_exact)
    old = s.get_slot_val(use.anchor)
    if use.observe_only:
        assert s.contracts.dispatch(s, use.anchor, old) == old
    s.invalidate_certificate(cert)
    raw2, graph2, retired = records(out)
    assert cert not in s.contracts.owned and not retired
    assert coord not in raw2
    assert raw2 == raw0 and graph2 == graph0


@pytest.mark.parametrize("edit", [
    dict(scope="example.entry"), dict(subject="1.1.1.1"), dict(kind=ContractKind.PROPERTY),
    dict(members=("example.Large.report",)), dict(members=(TARGET, "example.Large.report")),
    dict(members=()),
])
def test_untrusted_request_must_prove_the_exact_choice(tmp_path, edit):
    out = run(tmp_path, scan=False, requests=(replace(asks(), **edit),))
    assert not records(out)[2]


@pytest.mark.parametrize("root", ["example", "example.choose", "example.missing", "main.entry",
                                  "example.Small.report", "example.handle", "example.build"])
def test_no_substitute_entry(tmp_path, root):
    assert not records(run(tmp_path, root=root))[2]


@pytest.mark.parametrize("source", [
    REGISTRY.replace('return handle(registry)', 'value = handle(registry)\n    return missing(value)'),
    REGISTRY.replace('return handle(registry)', 'handle(registry)\n    while True:\n        pass'),
    REGISTRY.replace("return handle(registry)", "raise RuntimeError()"),
    REGISTRY.replace('return handle(registry)', 'return handle(external)'),
    REGISTRY.replace('return handle(registry)', 'return 7'),
    REGISTRY.replace("def entry()", "async def entry()"),
    REGISTRY.replace("def report(self):", "def report(self, n):"),
    REGISTRY.replace('worker = choose(mapping, "small")', 'worker = unknown'),
    REGISTRY.replace("class Small:", "class Small(object):"),
    REGISTRY.replace("class Small:", "class Small:\n    def __getattr__(self, name): return 4"),
    REGISTRY + "\nSmall.report = Large.report\n",
    REGISTRY + "\ndef later(): yield 1\n",
    REGISTRY.replace('    return methodcaller("report")(worker)',
                     '    worker = Large()\n    return methodcaller("report")(worker)'),
    REGISTRY + "\nfrom pathlib import Path\n",
])
def test_refuse_unsupported_paths(tmp_path, source):
    if source.endswith("from pathlib import Path\n"):
        source = source.replace("return handle(registry)", "handle(registry)\n    return Path('in').read_text()")
    out = run(tmp_path, source)
    assert not records(out)[2]


@pytest.mark.parametrize("src", [REGISTRY, INDIRECT, COMPUTED])
def test_synthetic_public_callers_keep_the_mixed_frame_quarantined(tmp_path, src):
    src = src.split("\n", 1)[1]
    out = run(tmp_path, src, scan=False, requests=(asks(src),))
    s = out.pt_solver
    host = s._by_name["example.handle"].scope_id
    assert host in (s._frames.clean & s._frames.active)
    assert not records(out)[2]
    assert not any(w.write.family.endswith("FiniteMethod") for w in s.contracts.owned.values())


def test_late_input_growth_expires(tmp_path):
    out = run(tmp_path)
    s = out.pt_solver
    (_, _, e, owner), = records(out)[2]
    key = owner.write.inputs[0][0]
    s.add_base_fact(key, s._open(StmtId(321)), 321)
    assert not tuple(s.contracts.supported_edges(s))
    s.solve_to_fixpoint()
    assert owner.ident not in s.contracts.owned
    assert not records(out)[2] and e not in s.call_edges()


def test_never_install_operands_without_the_binder(tmp_path):
    assert not records(run(tmp_path, operator=False))[2]


@pytest.mark.parametrize("kw", [
    {"finite_root": True}, {"finite_root": ""}, {"enumerate_finite_methods": True},
    {"finite_root": ROOT, "enumerate_finite_methods": 1},
])
def test_strict_policy(kw):
    with pytest.raises(ValueError):
        FixpointPlan(**kw)
