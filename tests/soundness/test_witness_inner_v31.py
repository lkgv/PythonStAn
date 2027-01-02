"""Synthetic IR-role and non-interference checks for lexically nested conditional calls."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import (
    witness_inner_v31 as inner,
    witness_search_v31 as search,
)
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

SOURCE = """class Asset:
    def report(self,x):return x
    def open(self, values):
        def read(key):
            return self.report(key)
        alt=lambda x:self.report(x)
        deferred=(self.report(x) for x in values)
        eager=[self.report(x) for x in values]
        def dispatch():
            class View:
                def get(self,asset):return asset.report(1)
            return read(1)
        return dispatch()

def plain(x):
    def view(y):
        return x.report(y)
    return view
"""


def _view(out, kind):
    native = out.pt_solver.call_edges()
    client = CallGraphClient().extract_call_graph(out, current=True)
    return tuple(
        {
            canonical_call_pair(e.caller_scope, e.callee_qualname)
            for e in source
            if e.provenance == kind
        }
        for source in (native, client)
    )


def _tamper(e, table, menus, tamper):
    if tamper == "closed":
        e.ev = replace(e.ev, closed=frozenset(e.world.layout))
    if tamper == "stop":
        table.stop = True
    if tamper == "duplicate":
        for d, _ in menus:
            e.world.keys[d.host.qualname].append(d.host)
    if tamper == "eager":
        for d, _ in menus:
            e.world.units[d.host.scope_id] = replace(
                d.host, eager_call_owner=d.host.parent_scope_id
            )
    if tamper == "foreign":
        for d, _ in menus:
            e.world.units[d.host.scope_id] = replace(d.host, file_path="changed")
    if tamper == "cell":
        for d, _ in menus:
            e.world.units[d.host.scope_id] = replace(d.host, free_bindings=())


def _run(folder, src=SOURCE, *, arm="all", choose=None, tamper=None, skip=False, permitted=None):
    old = search.Search.run
    audit = {}

    def hook(e, questions, **kwargs):
        table = old(e, questions, **kwargs)
        before = dict(table.events)
        initial = tuple((k, tuple(v.items())) for k, v in table.values.items())
        routes = inner.Routes(e, inner.family._public)
        menus = tuple(routes.menus())
        picks = choose(menus) if choose else None
        _tamper(e, table, menus, tamper)
        if not skip:
            stats = inner.release(e, arm=arm, selected=picks, allow=permitted)
            assert not inner.release(e, arm=arm, selected=picks, allow=permitted)["emitted"]
        else:
            stats = {}
        assert initial == tuple((k, tuple(v.items())) for k, v in table.values.items())
        assert all(table.events[k] is v for k, v in before.items())
        extra = [v for k, v in table.events.items() if k not in before]
        assert all(
            not v.exact
            and v.proof.anchor is None
            and v.proof.allocation is None
            and v.receiver.ident is None
            and v.site not in e.ev.closed
            for v in extra
        )
        assert all((v.proof.request is not None) == (arm == "chosen") for v in extra)
        assert all(e.world.units[v.host].eager_call_owner is None for v in extra)
        audit.update(
            events=extra,
            pairs={
                (e.world.units[v.host].qualname, e.world.units[v.target].qualname) for v in extra
            },
            keys={d.key for d, _ in menus},
            stats=stats,
        )
        return table

    options = PointerAnalysisOptions(
        fixpoint=FixpointPlan(independent_stages=True, positive_events=True),
        separate_decorator_returns=True,
    )
    with patch.object(search.Search, "run", hook):
        (folder / "sample.py").write_text(src)
        out = DemandDrivenOrchestrator().run_project(
            str(folder), pointer_opts=options, enable_local_refine=False
        )
    assert out.pt_solver.settled_publication() and not out.pt_solver._budget_exhausted
    return out, audit


INNER = "sample.Asset.open.<locals>."
GEN = INNER + "<genexpr>"
ITEM = INNER + "dispatch.<locals>.View.get"
PLAIN = "sample.plain.<locals>.view"
TARGET = "sample.Asset.report"


def test_inner_and_generator_coordinates_are_native_and_retractable(tmp_path):
    before, _ = _run(tmp_path, skip=True)
    out, a = _run(tmp_path)
    expected = {(GEN, TARGET), (PLAIN, TARGET), (ITEM, TARGET)}
    assert a["pairs"] == expected
    assert {k[0] for k in a["keys"]} == {GEN, PLAIN, ITEM, INNER + "read"}
    assert _view(before, "Exact") == _view(out, "Exact")
    for prev, current in zip(
        _view(before, "HeuristicSeed"), _view(out, "HeuristicSeed"), strict=True
    ):
        assert prev <= current and current - prev == expected
    s = out.pt_solver
    assert s._vals == before.pt_solver._vals and s._call_evidence == before.pt_solver._call_evidence
    assert s._frames.stats() == before.pt_solver._frames.stats()
    witness = s.contracts.call_witnesses
    key = next(k for k, slot in s._vals.items() if slot.v_exact)
    s._rederive((key,))
    assert not s._settled_property_calls()
    s.solve_to_fixpoint()
    assert s.settled_publication() and s.settled_publication() is not witness.revision
    assert all(not expected.intersection(v) for v in _view(out, "HeuristicSeed"))


def select(menus):
    return {d.key: ("sample.Asset",) for d, _ in menus if d.host.qualname == PLAIN}


def test_choice_is_scoped(tmp_path):
    _, a = _run(tmp_path, arm="chosen", choose=select)
    assert a["pairs"] == {(PLAIN, TARGET)}
    assert a["stats"]["selected"] == 1


@pytest.mark.parametrize(
    "bad",
    [
        None,
        False,
        {},
        "wrong",
        {"bogus": []},
        {(PLAIN, (17, 15, 17, 26)): ("sample.Unknown",)},
        {(PLAIN, (17, 15, 17, 26)): ("sample.Asset", "sample.Asset")},
        {(PLAIN, (17, 15, 17, 26)): ["sample.Asset"]},
        {(PLAIN, (17, 15, 17, 26)): ("sample:Asset",)},
        {(PLAIN, (17, 15, 17, 26)): ("sample.Asset.__class__",)},
        {(PLAIN, (17, 15, 17, 26)): ("sample.Asset",) * 35},
        {(PLAIN, (17, 15, 17, 27)): ("sample.Asset",)},
        {(PLAIN.replace(".<locals>.", "."), (17, 15, 17, 26)): ("sample.Asset",)},
        {(PLAIN.replace("<locals>", "<fake>"), (17, 15, 17, 26)): ("sample.Asset",)},
        {(PLAIN, (True, 15, 17, 26)): ("sample.Asset",)},
    ],
)
def test_malformed_payloads(tmp_path, bad):
    _, a = _run(tmp_path, arm="chosen", choose=lambda _: bad)
    assert not a["events"]


@pytest.mark.parametrize("toggle", ["closed", "stop", "foreign", "duplicate", "eager"])
def test_ineligible_units(tmp_path, toggle):
    _, a = _run(tmp_path, tamper=toggle)
    assert not a["events"]


def test_missing_cell_loses_lexical_support(tmp_path):
    _, good = _run(tmp_path, arm="source")
    _, broken = _run(tmp_path, arm="source", tamper="cell")
    assert (GEN, TARGET) in good["pairs"] and (GEN, TARGET) not in broken["pairs"]


@pytest.mark.parametrize("q", ["sample.plain", "sample.Asset", "sample.Asset.report"])
def test_allowlist_required(tmp_path, q):
    _, a = _run(tmp_path, arm="chosen", choose=select, permitted=lambda name: name != q)
    assert not a["events"]


@pytest.mark.parametrize("args", ["", "1,2", "x=1,y=2", "wrong=1", "**other", "*a"])
def test_bad_shape(tmp_path, args):
    _, a = _run(tmp_path, SOURCE.replace("return x.report(y)", f"return x.report({args})"))
    assert (PLAIN, TARGET) not in a["pairs"]


def test_non_call_property_read_only(tmp_path):
    src = SOURCE.replace(
        "    def report", "    @property\n    def flag(self): return True\n    def report"
    )
    src = src.replace("return x.report(y)", "return x.flag")
    _, a = _run(tmp_path, src)
    assert (PLAIN, "sample.Asset.flag") in a["pairs"]
    _, called = _run(tmp_path, src.replace("return x.flag", "return x.flag()"))
    assert (PLAIN, "sample.Asset.flag") not in called["pairs"]


def test_local_variable_named_like_outer_has_no_cell_claim(tmp_path):
    src = SOURCE.replace("def read(key):", "def read(self):").replace(
        "return self.report(key)", "return self.report(1)"
    )
    _, a = _run(tmp_path, src, arm="source")
    assert (INNER + "read", TARGET) not in a["pairs"]


@pytest.mark.parametrize(
    "payload",
    [
        "sample.Asset.open.<locals>.too.<fake>",
        "sample.Asset.open.<locals>.<locals>.dup",
        "sample.Asset.open.<locals>.dir.!!",
        "sample.Asset.open.<locals>.<genexpr>.children",
        "sample.Asset.open.<locals>.fixture_helper",
        "sample.Asset.open.<locals>.tests",
        "sample.Asset.open.<locals>.<lambda>",
        "sample.Asset.open.<locals>.<listcomp>",
        "sample.<locals>.broken" + " .<locals>.more" * 10,
    ],
)
def test_inadmissible_local_names(payload):
    assert not inner.permitted(payload, inner.family._public)


def test_declared_getter_signature(tmp_path):
    src = SOURCE.replace(
        "    def report", "    @property\n    def flag(self,x): return x\n    def report"
    )
    src = src.replace("return x.report(y)", "return x.flag")
    _, record = _run(tmp_path, src)
    assert (PLAIN, "sample.Asset.flag") not in record["pairs"]
