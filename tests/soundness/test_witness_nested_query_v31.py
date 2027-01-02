"""Synthetic end-to-end controls for opt-in nested class requests."""

from __future__ import annotations

import ast
from dataclasses import replace
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import (
    witness_nested_query_v31 as nested,
    witness_publication_v31 as pub,
)
from pythonstan.tcb_core.options import (
    ContractKind as K,
    ContractQuery as Q,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

SOURCE = """class A:
    def send(self, value):
        return value
    @property
    def state(self):
        return 1

class B:
    def send(self, value):
        return None
    def state(self):
        return False

class Bad:
    def send(self, value, second):
        return value
    @property
    def state(self, invalid):
        return invalid

def outer(items):
    def handler(x):
        return x.send(1)
    def getter(x):
        return x.state
    deferred = (v.send(1) for v in items)
    return handler, getter, deferred
"""
PREFIX = "app.outer.<locals>."
HANDLER = PREFIX + "handler"
GETTER = PREFIX + "getter"
GEN = PREFIX + "<genexpr>"
A = "app.A"
B = "app.B"
BAD = "app.Bad"
SEND = (HANDLER, A + ".send")
SECOND = (HANDLER, B + ".send")
READ = (GETTER, A + ".state")
DEFERRED = (GEN, A + ".send")


def locate(expr):
    source = ast.parse(SOURCE)
    [n] = [
        n
        for n in ast.walk(source)
        if isinstance(n, (ast.Call, ast.Attribute)) and ast.unparse(n) == expr
    ]
    return ".".join(map(str, (n.lineno, n.col_offset, n.end_lineno, n.end_col_offset)))


SEND_AT = locate("x.send(1)")
STATE_AT = locate("x.state")
GEN_AT = locate("v.send(1)")


def choose(classes=(A,), scope=HANDLER, subject=SEND_AT):
    return Q(scope, K.NESTED_EVENT, subject, classes)


def run(folder, *queries, source=SOURCE, enabled=True, positive=True, stage=True):
    (folder / "app.py").write_text(source)
    opts = PointerAnalysisOptions(
        fixpoint=FixpointPlan(
            queries=queries,
            stage_one=stage,
            independent_stages=stage,
            positive_events=positive,
            conditional_events=enabled,
        ),
        separate_decorator_returns=True,
    )
    result = DemandDrivenOrchestrator().run_project(
        str(folder), pointer_opts=opts, enable_local_refine=False
    )
    assert result.pt_solver.settled_publication() and not result.pt_solver._budget_exhausted
    return result


def views(out, level):
    api = out.pt_solver.call_edges()
    exported = CallGraphClient().extract_call_graph(out, current=True)
    return tuple(
        {
            canonical_call_pair(e.caller_scope, e.callee_qualname)
            for e in edges
            if e.provenance == level
        }
        for edges in (api, exported)
    )


def stats(out):
    records = pub.current(out.pt_solver)
    return {k: v for k, v in records.metrics if k.startswith("nested_")} if records else {}


def emissions(out):
    records = pub.current(out.pt_solver)
    return (
        [e for e in records.proof if e.operation in ("inner_method", "inner_getter")]
        if records
        else []
    )


def snapshot(table):
    return (
        {k: dict(v) for k, v in table.values.items()},
        {k: dict(v) for k, v in table.links.items()},
        tuple(table.pending),
        set(table.seen),
        {k: tuple(v) for k, v in table.watch.items()},
    )


def test_nested_events_reach_both_native_and_export_without_changing_exact_facts(tmp_path):
    before = run(tmp_path)
    assert not stats(before)
    wanted = {SEND, SECOND, READ, DEFERRED}
    baseline = nested.release
    checks = []

    def verify(engine, plan):
        table = engine.table
        initial = snapshot(table)
        events = dict(table.events)
        metrics = baseline(engine, plan)
        assert snapshot(table) == initial
        assert all(table.events[key] is event for key, event in events.items())
        first = dict(table.events)
        assert baseline(engine, plan)["emitted"] == 0
        assert all(table.events[key] is event for key, event in first.items())
        assert snapshot(table) == initial
        checks.append(metrics)
        return metrics

    with patch.object(nested, "release", verify):
        out = run(
            tmp_path, choose((B, A)), choose((A,), GETTER, STATE_AT), choose((A,), GEN, GEN_AT)
        )
    assert len(checks) == 1
    assert checks[0]["selected"] == checks[0]["emitted"] == 4
    assert checks[0]["accepted_sites"] == 3
    assert checks[0]["binders"] >= 4
    assert all(
        not e.exact
        and e.proof.request is not None
        and e.proof.allocation is None
        and e.proof.anchor is None
        and e.receiver.ident is None
        for e in emissions(out)
    )
    assert len(emissions(out)) == 4
    solver = out.pt_solver
    base = before.pt_solver
    assert solver._vals == base._vals
    assert solver._call_evidence == base._call_evidence
    assert solver._intern.slot_count() == base._intern.slot_count()
    assert solver._frames.stats() == base._frames.stats()
    assert views(out, "Exact") == views(before, "Exact")
    for prev, got in zip(views(before, "HeuristicSeed"), views(out, "HeuristicSeed"), strict=True):
        assert prev <= got and got - prev == wanted


def test_retraction_and_fresh_plan(tmp_path):
    out = run(tmp_path, choose())
    assert all(SEND in pairs and SECOND not in pairs for pairs in views(out, "HeuristicSeed"))
    s = out.pt_solver
    old = pub.current(s)
    key = next(k for k, v in s._vals.items() if v.v_exact)
    s._rederive((key,))
    assert pub.current(s) is None
    s.solve_to_fixpoint()
    assert s.settled_publication() and s.settled_publication() is not old.revision
    assert pub.current(s) is None
    assert all(SEND not in pairs for pairs in views(out, "HeuristicSeed"))
    after = run(tmp_path, choose((B,)))
    assert all(SECOND in pairs and SEND not in pairs for pairs in views(after, "HeuristicSeed"))


@pytest.mark.parametrize(
    "bad",
    [
        (A, "app.NotAClass"),
        (A, BAD),
        (A, "app.A.send"),
        (A, "src.app.B"),
        (A, "test_data.B"),
        (A, "A"),
        (A, "app.B\u202e"),
        ("app.A,app.B",),
    ],
)
def test_entire_invalid_site_refused_but_another_site_is_independent(tmp_path, bad):
    if not all(s.isprintable() for s in bad):
        with pytest.raises(ValueError):
            choose(bad)
        return
    out = run(tmp_path, choose(bad), choose((A,), GETTER, STATE_AT))
    assert len(emissions(out)) == 1
    assert all(READ in v and SEND not in v and SECOND not in v for v in views(out, "HeuristicSeed"))
    assert stats(out)["nested_accepted_sites"] == 1


@pytest.mark.parametrize(
    "subject",
    [
        "1.0.1.1",
        "1.0.1.0",
        "1.0.1",
        "1.2.3.4.5",
        "1..2.3",
        "1.-1.2.3",
        "1.0.3.\uff12",
        "1.0.3.9999999999",
        "0.0.0.5",
        "0" + SEND_AT,
        STATE_AT,
        GEN_AT,
    ],
)
def test_invalid_or_unaligned_span(tmp_path, subject):
    out = run(tmp_path, choose(subject=subject))
    assert not emissions(out)
    assert all(SEND not in v for v in views(out, "HeuristicSeed"))


@pytest.mark.parametrize(
    "other",
    [
        choose(),
        choose((B,)),
        choose(()),
        choose((BAD,)),
        choose(scope="src." + HANDLER),
        choose(subject="0" + SEND_AT),
    ],
)
def test_duplicate_site_is_inert_even_if_one_record_was_valid(tmp_path, other):
    out = run(tmp_path, choose(), other)
    assert not emissions(out)
    assert stats(out)["nested_duplicate_site"] == 1


@pytest.mark.parametrize(
    "scope",
    [
        GETTER,
        GEN,
        "app.outer.handler",
        "app.outer",
        "other.outer.<locals>.handler",
        "tests." + HANDLER,
        "src." + HANDLER,
    ],
)
def test_wrong_scope(tmp_path, scope):
    assert not emissions(run(tmp_path, choose(scope=scope)))


def test_changed_source_cannot_reuse_an_old_request(tmp_path):
    out = run(tmp_path, choose(), source="\n" + SOURCE)
    assert not emissions(out)
    stale = SOURCE.replace("def send(self, value):", "def send(self, value, added):", 1)
    assert not emissions(run(tmp_path, choose(), source=stale))


def test_duplicate_lexical_definition(tmp_path):
    code = SOURCE.replace("    def getter(x):", "    def handler(y): return y\n    def getter(x):")
    assert not emissions(run(tmp_path, choose(), source=code))


def test_query_metadata_limits_and_duplicate_classes():
    with pytest.raises(ValueError):
        choose((A, A))
    with pytest.raises(ValueError):
        choose([A])
    for n in (17, 22, 32):
        xs = tuple(f"app.Option{k}" for k in range(n))
        assert choose(xs).members == xs
        assert Q(HANDLER, K.FAMILY_EVENT, SEND_AT, xs).members == xs
        for kind in (K.METHOD_EVENT, K.ACCESS_EVENT):
            with pytest.raises(ValueError):
                Q(HANDLER, kind, SEND_AT, xs)
    with pytest.raises(ValueError):
        choose(tuple(f"app.Option{k}" for k in range(33)))
    family = tuple(f"app.Option{k}" for k in range(48))
    assert Q(HANDLER, K.FAMILY_EVENT, SEND_AT, family).members == family
    with pytest.raises(ValueError):
        Q(HANDLER, K.FAMILY_EVENT, SEND_AT, family + ("app.Overflow",))
    with pytest.raises(ValueError):
        Q(HANDLER, K.FAMILY_EVENT, SEND_AT, family[:-1] + family[:1])


def test_exhaustive_wide_query_is_one_atomic_site(tmp_path):
    names = tuple(f"app.Option{k}" for k in range(22))
    src = SOURCE + "".join(
        f"\nclass Option{k}:\n    def send(self,value): return value\n" for k in range(22)
    )
    out = run(tmp_path, choose(names), source=src)
    assert len(emissions(out)) == 22
    assert stats(out)["nested_accepted_sites"] == 1
    assert stats(out)["nested_selected"] == 22


def test_closed_mask_and_stopped_table(tmp_path):
    base = nested.release

    def verify(engine, plan):
        saved = engine.ev
        engine.ev = replace(engine.ev, closed=frozenset(engine.world.layout))
        assert base(engine, plan)["emitted"] == 0
        engine.ev = saved
        engine.table.stop = True
        assert not base(engine, plan)
        engine.table.stop = False
        assert base(engine, plan, allow=lambda name: name != A)["emitted"] == 0

    with patch.object(nested, "release", verify):
        out = run(tmp_path, choose())
    assert not emissions(out)


def test_inactive_without_opt_in(tmp_path):
    assert not emissions(run(tmp_path, choose(), enabled=False))
    assert not emissions(run(tmp_path, choose(), stage=False))
    assert not emissions(run(tmp_path, choose(), enabled=False, positive=False))
    assert not emissions(run(tmp_path, choose(())))
    assert not stats(run(tmp_path, Q(HANDLER, K.FAMILY_EVENT, SEND_AT, (A,))))


def test_no_partial_processing_above_gate_budget(tmp_path):
    out = run(tmp_path, *([choose()] * 4097))
    assert not emissions(out)
    assert stats(out)["nested_over_request_cap"] == 1
