"""Independent evidence for a question-selected, module-bound method use."""

from __future__ import annotations

import ast
from dataclasses import replace

import pytest
from tests.soundness.test_convergence_demand_v31 import solve
from tests.soundness.test_verified_reflection_v31 import exact

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.tcb_core.gates import witness_publication_v31 as publication
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.options import ContractKind, ContractQuery

SRC = """from . import backend
class Reader:
    def __init__(self, verbose=False):
        self.verbose = verbose
    def process(self, data, option=True, **options):
        return backend.process(data, option=option)
"""
DRIVER = """from pkg.interface import Reader
class Sub(Reader):
    pass
def test_use():
    values = {}
    result = Sub().process(values, option=False)
"""
PRODUCER = """class Worker:
    def __init__(self):
        self.x = 5
    def process(self, data, *, option=False):
        return data
worker = Worker()
process = worker.process
"""
HOST = "pkg.interface.Reader.process"
TARGET = "pkg.backend.Worker.process"
PAIR = HOST, TARGET


def invoke(
    path,
    *,
    host=SRC,
    producer=PRODUCER,
    driver=DRIVER,
    question=True,
    target=TARGET,
    address=None,
    enabled=True,
    split=True,
    package="",
):
    expr = next(
        x
        for x in ast.walk(ast.parse(host))
        if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute)
    )
    subject = address or ".".join(map(str, _span(expr)))
    requests = (
        (ContractQuery(HOST, ContractKind.METHOD_EVENT, subject, (target,)),) if question else ()
    )
    files = {
        "pkg/__init__.py": package,
        "pkg/interface.py": host,
        "pkg/backend.py": producer,
        "test_driver.py": driver,
    }
    return solve(
        path,
        "",
        files,
        enabled=enabled,
        split_provenance=split,
        conditional_events=True,
        queries=requests,
    )


def receipts(out):
    return [
        x
        for x in publication.current(out.pt_solver).certificates
        if x.family == "bound_module_alias"
    ]


@pytest.mark.parametrize("split", [False, True])
def test_signed_module_alias(tmp_path, split):
    base = invoke(tmp_path / "base", enabled=False, split=split)
    guided = invoke(tmp_path / "guided", split=split)
    s = guided.pt_solver
    error = {k: n for k, n in publication.current(s).metrics if k.startswith("alias")}
    assert len(receipts(guided)) == 1, (
        error,
        [(r.operation, r.proof.request) for r in publication.current(s).proof][:16],
    )
    cert = receipts(guided)[0]
    event = cert.event
    assert event.proof.request == 0 and cert.current(s)
    assert cert.driver and cert.driver.owner.qualname == "test_driver.test_use"
    assert s._intern.get_atom(event.receiver.ident).alloc_stmt_id == event.proof.allocation
    assert s.get_slot_val(event.proof.anchor).v_exact.contains(event.receiver.ident)
    assert PAIR in exact(s.call_edges()) and PAIR in exact(
        CallGraphClient().extract_call_graph(guided, current=True)
    )
    assert PAIR not in exact(base.pt_solver.call_edges())
    assert not s._call_evidence[event.host, event.site].callee_closed
    for key in ("_vals", "_calls_by_stmt", "_out_edges", "_call_evidence"):
        assert getattr(s, key) == getattr(base.pt_solver, key)
    assert s._intern._ports == base.pt_solver._intern._ports
    assert not any(v.v_heur for _, v in cert.inputs)


@pytest.mark.parametrize(
    "options",
    [
        dict(question=False),
        dict(enabled=False),
        dict(target="pkg.interface.Reader.process"),
        dict(address="0.0.0.0"),
        dict(driver=""),
        dict(driver=DRIVER.replace("test_use()", "test_use(unverified)")),
        dict(
            driver=DRIVER.replace(
                "    pass", "    def process(self, data, option=True): return None"
            )
        ),
        dict(host=SRC.replace("data, option=True, **options", "data, option=True")),
        dict(host=SRC.replace("data, option=option", "data, data, option=option")),
        dict(
            host=SRC.replace(
                "return backend.process", "backend = choose()\n        return backend.process"
            )
        ),
        dict(
            host=SRC.replace(
                "return backend.process", "if False:\n            return backend.process"
            )
        ),
        dict(host=SRC + "backend.process = changed\n"),
        dict(host=SRC + "setattr(opaque, field, replacement)\n"),
        dict(producer=PRODUCER.replace("def process", "@staticmethod\n    def process")),
        dict(producer=PRODUCER.replace("self.x = 5", "self.process = changed")),
        dict(producer=PRODUCER.replace("worker = Worker()", "worker = build()")),
        dict(producer=PRODUCER + "Worker.process = changed\n"),
        dict(producer=PRODUCER + "worker.process = changed\n"),
        dict(producer=PRODUCER + "process = worker.process\n"),
        dict(producer=PRODUCER + "worker = Worker()\n"),
        dict(producer=PRODUCER + "def __getattr__(key): return unknown\n"),
        dict(
            producer=PRODUCER.replace(
                "def __init__(self):",
                "def __getattribute__(self, key): return other\n    def __init__(self):",
            )
        ),
        dict(producer=PRODUCER.replace("class Worker:", "class Worker(Unknown):")),
        dict(producer=PRODUCER + "process = another\n"),
        dict(package="backend = unknown\n"),
    ],
)
def test_independent_premises(tmp_path, options):
    assert not receipts(invoke(tmp_path, **options))


@pytest.mark.parametrize(
    "stale",
    [
        "slot",
        "driver",
        "publication",
        "edge",
        "allocation",
        "root_index",
        "root_evidence",
        "source",
        "destination",
    ],
)
def test_revoked_alias_authority(tmp_path, stale):
    out = invoke(tmp_path)
    s = out.pt_solver
    (receipt,) = receipts(out)
    assert receipt.current(s)
    if stale == "slot":
        s._vals[receipt.event.proof.anchor] = ProductLatticeVal.bottom()
    elif stale == "driver":
        key = receipt.driver.ordinal
        s._dynamic[key] = replace(s._dynamic[key])
    elif stale in ("root_index", "root_evidence"):
        marker = receipt.driver.marker
        if stale == "root_index":
            s._entry_calls_by_callee.pop(marker.src_slot)
        else:
            s._entry_evidence.pop((marker.scope_id, marker.stmt_id))
    elif stale in ("source", "destination"):
        ((source, target),) = receipt.driver.bindings
        if stale == "source":
            s._dependencies[source].remove(target)
        else:
            s._incoming_sources[target].pop(source)
        # The token itself is unchanged and still has its original identity.
        assert all(s.get_slot_val(i) == value for i, value in receipt.inputs)
    elif stale == "publication":
        s._publication = None
    elif stale == "edge":
        s._calls_by_stmt.pop(receipt.frames[-1][-1])
    else:
        s._calls_by_stmt.pop(receipt.event.proof.allocation)
    assert not receipt.current(s)
    batch = publication.current(s)
    assert batch is None or (receipt not in batch.certificates and receipt.event not in batch.proof)
