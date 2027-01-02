"""Real native publication and withdrawal checks for dynamic class reads."""

from collections import Counter
from dataclasses import replace

import pytest
from test_convergence_registered_descriptor import PROGRAM, SOURCE, generated, proof

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.tcb_core.gates import witness_publication_v31 as pub
from pythonstan.tcb_core.gates.indirection_v31 import class_use
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.options import (
    EntryPointDiscoveryMode,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


def items(src):
    w = generated({"entry": src})
    return w, list(class_use.Scanner(w).scan())


def only(src=SOURCE):
    w, rows = items(src)
    assert len(rows) == 1
    return w, rows[0]


def test_one_path():
    w, r = only()
    d, steps = class_use.identify(w, r)
    assert d.host == "entry.unresolved" and d.target == "entry.Slot.__get__"
    assert r.event.proof.anchor is None and not r.event.exact and r.event.receiver.ident is None
    assert {
        "bind",
        "conditional_contribution",
        "operand_formal",
        "conditional_setattr",
        "possible_registered_class",
    } <= set(x[0] for x in steps)
    assert class_use.routes.Direction.request(d.query()) == d
    assert class_use._resolve(w, {d}, Counter())[d] == r
    assert not class_use._resolve(w, {replace(d, proof="1" * 64)}, Counter())
    assert not class_use._resolve(w, {replace(d, target="entry.Other.__get__")}, Counter())


@pytest.mark.parametrize(
    "read", ['getattr(t, "table")', 'hasattr(t, "table")', "t.table", "t.child.table", "t[0].table"]
)
def test_class_surface(read):
    w, r = only(SOURCE.replace("return t.table", "return " + read))
    assert w.units[r.event.target].qualname == "entry.Slot.__get__"


@pytest.mark.parametrize(
    "read",
    [
        "t.unknown",
        "getattr(t, t)",
        'getattr(t, "missing")',
        "t.__get__",
        "[].table",
        "Other.table",
        "Other().table",
    ],
)
def test_missing_or_known(read):
    assert not items(SOURCE.replace("return t.table", "return " + read))[1]


def test_independent_class_and_store_guards():
    w, r = only()
    ev = proof(r)

    def take(v, allow=True):
        return class_use.check(Search(w, v), r, lambda *args: allow)

    assert take(ev) == "admitted"
    assert take(ev, False) == "class_unavailable"
    assert take(replace(ev, exact=frozenset())) == "missing_call"
    assert take(replace(ev, anchors={})) == "unsupported_field"
    assert take(replace(ev, allocations={})) == "missing_allocation"
    for key in ("known", "blocked"):
        for v in r.root.uses:
            assert take(replace(ev, **{key: frozenset((v,))})) == "operand"
    assert take(replace(ev, closed=frozenset((r.event.site,)))) == "duplicate_or_closed"
    assert take(replace(ev, polluted=frozenset(("entry",)))) == "stale"


PROJECT = PROGRAM + "def dynamic(model):return model.records\n"


def run(folder, query=None, enabled=True, src=PROJECT):
    folder.mkdir()
    (folder / "entry.py").write_text(src)
    plan = FixpointPlan(
        positive_events=True,
        conditional_events=True,
        independent_stages=True,
        contributed_descriptors=enabled,
        queries=(query,) if query else (),
    )
    opts = PointerAnalysisOptions(
        fixpoint=plan, entry_point_discovery=EntryPointDiscoveryMode.MODULE_TOP_ONLY
    )
    out = DemandDrivenOrchestrator().run_project(
        str(folder),
        enable_local_refine=False,
        enable_smt=False,
        enable_backfill=False,
        pointer_opts=opts,
    )
    s = out.pt_solver

    def key(e):
        return (e.caller_scope, e.callee_qualname.replace(":", "."), e.provenance)

    client = frozenset(map(key, CallGraphClient().extract_call_graph(out, current=True)))
    raw = frozenset(map(key, s.call_edges()))
    snapshot = (
        dict(s._vals),
        tuple(s._intern._ports),
        s._intern.atom_count(),
        s._intern.slot_count(),
    )
    return raw, client, pub.current(s), snapshot


def test_native_dynamic(tmp_path):
    w, r = only(PROJECT)
    d, _ = class_use.identify(w, r)
    base, prior, _, states = run(tmp_path / "baseline")
    raw, client, batch, after = run(tmp_path / "checked", d.query())
    expected = {("entry.dynamic", "entry.Slot.__get__", "HeuristicSeed")}
    assert raw - base == client - prior == expected, dict(batch.metrics)
    assert base <= raw and prior <= client and states == after
    (event,) = [e for e in batch.proof if e.operation == "conditional_classuse"]
    assert (
        event.proof.anchor is None
        and event.receiver.ident is None
        and event.proof.request == 0
        and not event.exact
    )
    for i, (key, enabled, src) in enumerate(
        (
            (d, False, PROJECT),
            (replace(d, proof="9" * 64), True, PROJECT),
            (d, True, PROJECT.replace("model.records", "model.other")),
        )
    ):
        no_use, graph, _, _ = run(tmp_path / str(i), key.query(), enabled, src)
        assert not (expected & (no_use | graph))
