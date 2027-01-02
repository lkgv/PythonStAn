"""A separate exhaustive weak search must never feed positive-use authority."""

from dataclasses import replace

import pytest
from tests.soundness.test_convergence_demand_v31 import solve
from tests.soundness.test_verified_alias import DRIVER, HOST, PRODUCER, SRC, TARGET, receipts
from tests.soundness.test_witness_nested_query_v31 import SECOND, SEND, SOURCE, A, B, choose

from pythonstan.tcb_core.gates import witness_publication_v31 as pub
from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q, FixpointPlan


def _view(out):
    edges = out.pt_solver.call_edges()
    return {(e.caller_scope, e.callee_qualname) for e in edges if e.provenance == "HeuristicSeed"}


def _solve(path, primary=(), extra=(), **kw):
    return solve(path, SOURCE, conditional_events=True, queries=primary, open_expansion=extra, **kw)


@pytest.mark.parametrize("bad", [None, (), [], (None,), (42,), ("1",)])
def test_open_queue_requires_an_explicit_valid_plan(bad):
    if bad == ():
        assert FixpointPlan(open_expansion=bad)
        return
    with pytest.raises(ValueError):
        FixpointPlan(open_expansion=bad)


def test_unsupported_open_policies():
    with pytest.raises(ValueError):
        FixpointPlan(open_expansion=(choose(),))
    with pytest.raises(ValueError):
        FixpointPlan(enumerate_alias_uses=1)
    with pytest.raises(ValueError):
        FixpointPlan(enumerate_alias_uses=True)
    plan = FixpointPlan(
        independent_stages=True,
        positive_events=True,
        conditional_events=True,
        demand_property_calls=True,
        open_expansion=(choose(),),
    )
    for kw in (
        dict(split_provenance=False),
        dict(conditional_events=False),
        dict(open_expansion=(Q(HOST, K.PROPERTY, "a", (TARGET,)),)),
    ):
        with pytest.raises(ValueError):
            replace(plan, **kw)


def test_only_extra_weak_calls_can_cross(tmp_path):
    normal = _solve(tmp_path / "normal", (choose((A,)),))
    expanded = _solve(tmp_path / "extra", (choose((A,)),), (choose((B,)),))
    assert SEND in _view(normal) and SECOND not in _view(normal)
    assert {SEND, SECOND} <= _view(expanded)
    current, prior = expanded.pt_solver, normal.pt_solver
    batch = pub.current(current)
    first = pub.current(prior)
    assert batch.directions == first.directions
    assert first.open_only == frozenset()
    assert batch.open_only
    assert {e for e in batch.proof if (e.site, e.target) not in batch.open_only} == set(first.proof)
    assert batch.descriptor_conflicts == first.descriptor_conflicts
    assert current._vals == prior._vals and current._frames.routes == prior._frames.routes
    assert current._calls_by_stmt == prior._calls_by_stmt
    assert all(not e.exact for e in batch.proof if (e.site, e.target) in batch.open_only)
    assert dict(batch.metrics)["expanded_cpu_ns"] > 0
    bad = replace(batch, open_only=frozenset({(-1, -1)}))
    with pytest.raises(ValueError):
        current.contracts.commit_calls(current, bad)
    assert pub.current(current) is batch


def test_extra_member_cannot_trigger_authority(tmp_path):
    import ast

    from pythonstan.tcb_core.gates.proof_index_v31 import _span

    fn = next(n for n in ast.walk(ast.parse(SRC)) if isinstance(n, ast.Call))
    q = Q(HOST, K.METHOD_EVENT, ".".join(map(str, _span(fn))), (TARGET,))
    files = {
        "pkg/__init__.py": "",
        "pkg/backend.py": PRODUCER,
        "pkg/interface.py": SRC,
        "test_driver.py": DRIVER,
    }
    for label, primary, extra, enum in (
        ("guided", (q,), (), False),
        ("repeated", (q,), (q,), False),
        ("extra", (), (q,), False),
        ("enumerate", (q,), (), True),
    ):
        out = solve(
            tmp_path / label,
            "",
            files,
            conditional_events=True,
            queries=primary,
            open_expansion=extra,
            enumerate_alias_uses=enum,
        )
        batch = pub.current(out.pt_solver)
        assert len(receipts(out)) == int(bool(primary))
        if label == "extra":
            assert (HOST, TARGET) in _view(out)
        if enum:
            assert dict(batch.metrics)["alias_enumerated"] > 0
        elif primary:
            assert dict(batch.metrics)["alias_enumerated"] == 0
