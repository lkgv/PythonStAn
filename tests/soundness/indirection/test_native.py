"""Native replay of signed indirect-call directions, including refusal boundaries."""

from collections import Counter
from dataclasses import replace

import pytest
from tests.soundness.indirection.fixture import world

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import witness_publication_v31 as pub, witness_routes_v31 as paths
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

TABLE = """def handle(value): return value
def other(value): return value
TABLE = {"a": handle, "b": other}
def use(key, value):
    return TABLE[key](value)
"""

CALLBACK = """def run(f, x):
    return f(x)
def inc(x):
    return x+1
def caller(x):
    return run(inc,x)
"""

WRAPPER = """def relay(fn):
    def f(*a, **kw):
        return fn(*a, **kw)
    return f
@relay
def helper(x):
    return x
def entry():
    return helper(1)
"""


def options(text, channel="registry", extra=None):
    w = world(text, extra)
    count = Counter()
    result = []
    for row in paths.proposals(w, channel, None, count):
        if paths.reason(w, row) or not paths.signed_target(row):
            continue
        d, steps = paths.identify(w, channel, row)
        assert d == paths.Direction.request(d.query())
        assert steps
        result.append(d)
    return result


def native(tmp, text, opts):
    (tmp / "app.py").write_text(text)
    plan = FixpointPlan(
        positive_events=True,
        conditional_events=True,
        independent_stages=True,
        queries=tuple(d.query() for d in opts),
    )
    out = DemandDrivenOrchestrator().run_project(
        str(tmp),
        pointer_opts=PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=True),
        enable_local_refine=False,
    )
    s = out.pt_solver
    batch = pub.current(s)
    metrics = Counter(dict(batch.metrics))
    seen = set()
    for event, (site, e) in zip(batch.proof, batch.edges, strict=True):
        if not event.operation.startswith("producer_"):
            continue
        assert not event.exact and event.proof.request is not None
        assert event.receiver.ident is event.proof.anchor is event.proof.allocation is None
        assert event.proof.path[-1].site == site
        assert e.provenance == "HeuristicSeed"
        assert (site, e) in set(s.call_edges_by_statement())
        seen.add(canonical_call_pair(e.caller_scope, e.callee_qualname))
    for calls in (s.call_edges(), CallGraphClient().extract_call_graph(out, current=True)):
        assert seen <= {
            canonical_call_pair(e.caller_scope, e.callee_qualname)
            for e in calls
            if e.provenance == "HeuristicSeed"
        }
    assert metrics["producer_attempts"] == len(opts)
    assert sum(metrics["producer_" + k] for k in ("accepted", "covered", "refused")) == len(opts)
    return s, metrics, seen


def test_already_exact_is_never_republished_as_open(tmp_path):
    d, other = options(TABLE)
    s, count, seen = native(tmp_path, TABLE, [d, other])
    assert count["producer_covered"] == 2 and not seen
    assert {d.target, other.target} <= {
        e.callee_qualname for e in s.call_edges() if e.provenance == "Exact"
    }


def test_native_positive_does_not_close(tmp_path):
    code = TABLE.replace("TABLE[key]", "TABLE.get(key)")
    d, other = options(code)
    control, _, _ = native(tmp_path, code, [])
    s, count, seen = native(tmp_path, code, [d])
    assert seen == {(d.host, d.target)}, count
    assert (other.host, other.target) not in seen
    assert s._call_evidence == control._call_evidence
    assert s._frames.stats() == control._frames.stats()
    assert s._vals == control._vals
    assert count["producer_registry_native_binds"] >= 1
    assert count["producer_registry_enumerated"] == 2
    assert count["producer_registry_index_ns"] > 0
    assert count["producer_cpu_ns"] >= count["producer_registry_index_ns"]


def test_hash_and_semantic_address_are_both_required(tmp_path):
    d, other = options(TABLE)
    wrong = [
        replace(d, proof=other.proof),
        replace(d, proof="0" * 64),
        replace(d, target="app.absent"),
        replace(d, span=(2, 0, 2, 11)),
    ]
    _, count, seen = native(tmp_path, TABLE, wrong)
    assert not seen
    assert count["producer_refused"] == len(wrong)


def test_changed_source_and_conflicting_arity(tmp_path):
    d = next(d for d in options(TABLE) if d.target == "app.handle")
    broken = TABLE.replace("handle(value)", "handle(value,x)")
    assert d not in options(broken)
    _, count, seen = native(tmp_path, broken, [d])
    assert not seen and count["producer_refused"] == 1


def test_forwarded_calls_and_signed_receipts(tmp_path):
    dirs = options(CALLBACK, "relay")
    assert len(dirs) == 1
    _, counts, _ = native(tmp_path, CALLBACK, dirs)
    assert counts["producer_relay_native_binds"] >= 1
    assert counts["producer_reason_unavailable"] == 0
    assert counts["producer_relay_enumerated"] == 1


def test_numerical_ids_are_not_part_of_the_address():
    for text, channel in [(TABLE, "registry"), (CALLBACK, "relay"), (WRAPPER, "relay")]:
        assert options(text, channel) == options(
            text, channel, {"aaa.py": "class K: pass\nx=K()\n"}
        )
        assert options(text, channel)


def test_foreign_and_unbound_are_ignored():
    assert options(TABLE.replace("use(", "test_handler(")) == []
    assert not options(TABLE.replace("](value)", "](*value)"))
    assert not options(TABLE.replace("](value)", "]()"))


@pytest.mark.parametrize(
    "field,wrong",
    [
        ("host", "test_app.use"),
        ("host", "app.<locals>.__import__('x')"),
        ("proof", "a" * 63),
        ("proof", "0" * 65),
        ("proof", "z" * 64),
        ("channel", "unknown"),
        ("target", "a..b"),
        ("target", "a.__class__()"),
    ],
)
def test_untrusted_inputs(field, wrong):
    d = replace(options(TABLE)[0], **{field: wrong})
    with pytest.raises(Refused):
        paths.Direction.request(d.query())
