"""Fresh direct receiver, ordinary method path and a use-local class binding."""

from __future__ import annotations

from dataclasses import replace

import pytest
from tests.soundness.test_convergence_demand_v31 import solve
from tests.soundness.test_verified_initializer_v31 import receipts
from tests.soundness.test_verified_reflection_v31 import exact

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.tcb_core.gates import witness_publication_v31 as publication
from pythonstan.tcb_core.options import ContractKind, ContractQuery, EntryPointDiscoveryMode

ERROR = """class Problem(Exception):
    pass
class Failure(Problem):
    def __init__(self, detail):
        self.detail = detail
"""
SOURCE = """from errors import Failure
class Reader:
    def __init__(self, verbose=False):
        self.verbose=verbose
    def decode(self, data, flag=True, **options):
        values=dict(data)
        self.check(values,flag)
    def check(self, data, flag, **rules):
        self.ensure(data,flag)
    def ensure(self, data, flag):
        if flag is None:
            return
        if 'item' not in data:
            raise Failure('item')
"""
DRIVER = """from app import Reader
class Item(Reader):
    pass
def test_sample():
    source = {}
    result = Item().decode(source, flag=True)
"""
PAIR = ("app.Reader.ensure", "errors.Failure.__init__")


def run(
    path,
    source=SOURCE,
    driver=DRIVER,
    error=ERROR,
    *,
    enabled=True,
    split=True,
    roots=None,
    offer=False,
):
    queries = ()
    if offer:
        queries = (ContractQuery(PAIR[0], ContractKind.METHOD_EVENT, "14.18.14.33", (PAIR[1],)),)
    return solve(
        path,
        source,
        {"errors.py": error, "test_driver.py": driver},
        enabled=enabled,
        roots=roots,
        split_provenance=split,
        conditional_events=True,
        queries=queries,
    )


def own(out):
    return [r for r in receipts(out) if r.driver]


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("offer", [False, True])
def test_input_free_driver(tmp_path, split, offer):
    base = run(tmp_path, enabled=False, split=split, offer=offer)
    out = run(tmp_path, split=split, offer=offer)
    s = out.pt_solver
    rows = own(out)
    assert len(rows) == 1, {k: v for k, v in publication.current(s).metrics if "init_" in k}
    r = rows[0]
    assert r.current(s) and len(r.frames) == 3
    assert r.event.proof.request == (0 if offer else None)
    assert PAIR in exact(s.call_edges())
    assert PAIR in exact(CallGraphClient().extract_call_graph(out, current=True))
    assert [step.operation for step in r.event.proof.path[:4]] == [
        "driver_allocation",
        "activation",
        "activation",
        "activation",
    ]
    assert all(bit == -1 and site >= 0 for host, bit, site in r.frames)
    assert len({host for host, bit, site in r.frames}) == 3
    assert len(r.allocation) == 3 and r.driver.owner.qualname == "test_driver.test_sample"
    assert not own(base) and PAIR not in exact(base.pt_solver.call_edges())
    assert not s._call_evidence[r.event.host, r.event.site].callee_closed
    assert not any(v.v_heur for k, v in r.inputs)
    assert s._vals == base.pt_solver._vals and s._out_edges == base.pt_solver._out_edges
    assert s._calls_by_stmt == base.pt_solver._calls_by_stmt
    assert s._call_evidence == base.pt_solver._call_evidence
    assert s._intern._atoms == base.pt_solver._intern._atoms
    assert s._intern._ports == base.pt_solver._intern._ports
    assert s._intern._slots == base.pt_solver._intern._slots


@pytest.mark.parametrize(
    "body",
    [
        """        if 'item' not in data or not data['item']:
            raise Failure('item')
""",
        """        for field in flag['fields']:
            if data.get(field) is None:
                raise Failure(field)
""",
        """        if 'item' not in data:
            raise Failure('item')
        flag = []
""",
    ],
)
def test_guarded_use(tmp_path, body):
    prefix = SOURCE.partition("        if flag is None:")[0]
    driver = DRIVER.replace("flag=True", "flag={'fields':['item']}")
    out = run(tmp_path, prefix + body, driver)
    (r,) = own(out)
    assert r.current(out.pt_solver)


def test_mixed_intermediate_is_not_independent(tmp_path):
    source = SOURCE.replace(", **rules", "").replace(", **options", "")
    out = run(tmp_path, source)
    assert out.pt_solver._frames.active
    assert not own(out)


def test_unconfigured_caller(tmp_path):
    out = run(tmp_path, roots=EntryPointDiscoveryMode.MODULE_TOP_ONLY)
    assert not own(out)


@pytest.mark.parametrize(
    "driver",
    [
        DRIVER.replace("def test_sample():", "def test_sample(arg):"),
        DRIVER.replace("def test_sample():", "def _unused():"),
        DRIVER.replace("def test_sample():", "@opaque\ndef test_sample():"),
        DRIVER.replace("Item().decode", "external().decode"),
        DRIVER.replace("Item().decode", "registry.read().decode"),
        DRIVER.replace("    result", "    return\n    result"),
        DRIVER.replace("    result", "    if False:\n        result"),
        DRIVER.replace("Item().decode(source, flag=True)", "Item().decode()"),
        DRIVER.replace("source = {}", "source = external()"),
        DRIVER.replace("    pass", "    def __new__(cls): return other()"),
        DRIVER.replace("    pass", "    def __getattribute__(self,name): return other()"),
        DRIVER.replace("    pass", "    def check(self,*a): return other()"),
        DRIVER + "Item.__bases__ = (object,)\n",
        DRIVER + "Item.ensure = other\n",
    ],
)
def test_wrong_driver_or_receiver(tmp_path, driver):
    assert not own(run(tmp_path, driver=driver))


@pytest.mark.parametrize(
    "source",
    [
        SOURCE.replace("self.check(values,flag)", "other.check(values,flag)"),
        SOURCE.replace("self.ensure(data,flag)", "self.ensure(data)"),
        SOURCE.replace("self.ensure(data,flag)", "self.ensure(*data)"),
        SOURCE.replace("self.ensure(data,flag)", "if False:\n            self.ensure(data,flag)"),
        SOURCE.replace(
            "self.ensure(data,flag)", "if True:\n            return\n        self.ensure(data,flag)"
        ),
        SOURCE.replace(
            "self.ensure(data,flag)",
            "if data['x']:\n            return\n"
            "        if data['x']:\n            self.ensure(data,flag)",
        ),
        SOURCE.replace("self.ensure(data,flag)", "self = other\n        self.ensure(data,flag)"),
        SOURCE.replace("self.ensure(data,flag)", "alias = self\n        alias.ensure(data,flag)"),
        SOURCE.replace("self.ensure(data,flag)", "self.ensure(data,flag,flag=True)"),
        SOURCE.replace("if 'item' not in data:", "if flag is None:"),
        SOURCE.replace("if 'item' not in data:", "if False:"),
        SOURCE.replace("if 'item' not in data:", "if flag and not flag:"),
        SOURCE.replace("if 'item' not in data:", "if 1 == 2:"),
        SOURCE.replace("if 'item' not in data:", "if 'x' not in {'x': True}:"),
        SOURCE.replace("raise Failure('item')", "raise Failure()"),
        SOURCE.replace("raise Failure('item')", "raise Failure(*data)"),
        SOURCE.replace("raise Failure('item')", "raise Failure(data, other)"),
        SOURCE.replace("raise Failure('item')", "raise other.Failure('item')"),
        SOURCE.replace("    def ensure", "    @staticmethod\n    def ensure"),
        SOURCE + "Reader.__init__ = changed\n",
        SOURCE + "Failure.__new__ = changed\n",
        SOURCE + "setattr(Reader,'ensure',changed)\n",
    ],
)
def test_wrong_chain_or_use(tmp_path, source):
    assert not own(run(tmp_path, source))


@pytest.mark.parametrize(
    "change",
    [
        "root",
        "marker",
        "declaration",
        "host",
        "caller",
        "entry",
        "class",
        "inputs",
        "revision",
        "epoch",
        "limit",
    ],
)
def test_expired_driver_or_path(tmp_path, change):
    out = run(tmp_path)
    s = out.pt_solver
    (r,) = own(out)
    uid = r.driver.owner.scope_id
    if change == "root":
        s._frames.external = s._frames.external | {uid}
    elif change == "marker":
        s._dynamic[r.driver.ordinal] = replace(r.driver.marker, synthetic_entry=False)
    elif change == "declaration":
        s._scopes[uid] = replace(s._scopes[uid])
    elif change == "host":
        s._frames.external = s._frames.external | {r.frames[-1][0]}
    elif change == "caller":
        s._frames.scopes.add(r.frames[0][0])
    elif change == "entry":
        del s._calls_by_stmt[r.frames[1][2]]
    elif change == "class":
        del s._calls_by_stmt[r.allocation[1][0]]
    elif change == "inputs":
        s._vals[r.event.proof.anchor] = None
    elif change == "revision":
        s._publication = None
    elif change == "epoch":
        assert not replace(r, fingerprint=replace(r.fingerprint, tamper_epoch=-1)).current(s)
        return
    else:
        s._budget_exhausted = True
    assert not r.current(s)
    assert PAIR not in exact(s.call_edges())
