"""Positive bridges must be grounded in complete, independently checked IR paths."""
from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q, FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from scripts.v31.fp_joint_config import CLOCKS, METERS, trace
from tests.soundness.test_initialized_member import CACHED, ONE, observed
from tests.soundness.test_property_call import HOST, SOURCE, TARGET, position, report


def solve(root, text, targets=(TARGET,), plan=None, identity=True):
    (root / "example.py").write_text(text)
    if plan is None:
        query = Q(HOST, K.PROPERTY, ".".join(map(str, position(text))), targets)
        plan = replace(ONE, queries=(query,))
    opts = PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=identity)
    stages = []
    with trace(stages):
        out = DemandDrivenOrchestrator().run_project(str(root), pointer_opts=opts, enable_local_refine=False)
    assert out.pt_solver.settled_publication() and not out.pt_solver._budget_exhausted
    for stage in stages:
        assert all(stage[k] >= 0 for k in CLOCKS + METERS)
        assert stage["property_candidates_attempted"] == (
            stage["property_candidates_refused"] + stage["property_candidates_admitted"])
        assert stage["contracts_cpu_ns"] >= stage["property_cpu_ns"]
        assert stage["contracts_cpu_ns"] + stage["commit_cpu_ns"] <= stage["propagate_cpu_ns"]
    return out, stages


def joint(out):
    raw, client, _ = report(out)
    return {q for host, q, _ in raw & client if host == HOST and q.endswith(".tune")}


def decorated(source, outer=True):
    code = "def keep(fn): return fn\n" + source.replace(
        "    def tune", "    @keep\n    @keep\n    def tune"
    )
    if outer:
        return code.replace("    def listen", "    @keep\n    def listen")
    return code


@pytest.mark.parametrize("text", [CACHED, SOURCE])
@pytest.mark.parametrize("outer", [True, False])
def test_identity_chain_owns_a_new_target(tmp_path, text, outer):
    src = decorated(text, outer)
    current, phases = solve(tmp_path, src)
    assert joint(current) == {TARGET}
    assert sum(p["property_candidates_admitted"] for p in phases) > 0
    if outer:
        assert current.pt_solver.contracts.counters["admitted_IdentityMethodEntry"] == 1
    (cert, _), = observed(current)
    assert not current.pt_solver.contracts.owned[cert].write.narrow
    current.pt_solver.invalidate_certificate(cert)
    assert not observed(current) and not joint(current)


@pytest.mark.parametrize("change", [
    "def keep(fn): return other",
    "def keep(fn):\n    fn = other\n    return fn",
    "def keep(fn):\n    if flag: return fn",
    "def keep(fn):\n    if flag: return other\n    return fn",
    "def keep(fn): return lambda _: fn",
    "async def keep(fn): return fn",
    "def keep(fn): return fn\nkeep = other",
])
def test_bad_identity_claims(tmp_path, change):
    src = decorated(CACHED, False).replace("def keep(fn): return fn", change)
    assert not observed(solve(tmp_path, src)[0])


def test_identity_disabled(tmp_path):
    assert not observed(solve(tmp_path, decorated(CACHED, False), identity=False)[0])


@pytest.mark.parametrize("extra, accept", [
    ("class Other:\n    def __init__(self): self.tune = 42\nOther()", True),
    ("class Other:\n    def __init__(self): self.tune = 42", True),
    ("class Other(Speaker):\n    def __init__(self): self.tune = 42\nOther()", False),
    ("obj = Speaker()\nref = obj\nref.tune = replacement", False),
    ("class Other:\n    def f(self, obj): obj.tune = cb", False),
    ("class Other:\n    def f(self): self.tune = 0\nOther.f(Speaker())", False),
    ("Speaker.tune = replacement", False),
    ("def overwrite(obj): obj.tune = replacement", False),
    ("def remove(obj): del obj.tune", False),
])
def test_disjoint_and_overlapping_writers(tmp_path, extra, accept):
    current, phases = solve(tmp_path, CACHED + "\n" + extra + "\n")
    assert bool(observed(current)) is accept
    assert bool(joint(current)) is accept
    if not accept:
        assert any(p["property_candidates_refused"] for p in phases)


def alternatives(n):
    roots = ["Speaker"] + ["Left" + str(i) for i in range(1, n)]
    classes = "".join(f"class {name}(Speaker):\n    def tune(self, channel): return {i}\n"
                      for i, name in enumerate(roots[1:], 1))
    tree = "".join(f"{name}() if flag{i} else " for i, name in enumerate(roots[:-1])) + roots[-1] + "()"
    src = CACHED.replace("class Cabinet:", classes + "class Cabinet:").replace("= Speaker()", "= " + tree)
    return src, tuple(f"example.{name}.tune" for name in roots)


@pytest.mark.parametrize("n", [2, 3, 4])
def test_all_concrete_overrides_checked_and_retracted(tmp_path, n):
    src, names = alternatives(n)
    result, stages = solve(tmp_path, src, names)
    assert joint(result) == set(names) and stages
    (cert, family), = observed(result)
    assert family == "RequestedCachedInvocation"
    w = result.pt_solver.contracts.owned[cert].write
    assert len(w.uses) == len(w.exact.v_exact) == n and not w.narrow
    result.pt_solver.invalidate_certificate(cert)
    assert not observed(result) and not joint(result)


@pytest.mark.parametrize("kind", ["subset", "superset", "too_many", "arity", "replace", "unknown"])
def test_no_partial_polymorphic_proof(tmp_path, kind):
    src, names = alternatives(5 if kind == "too_many" else 2)
    if kind == "subset":
        names = names[:1]
    elif kind == "superset":
        names += ("example.Ghost.tune",)
    elif kind == "arity":
        src = src.replace("tune(self, channel): return 1", "tune(self): return 1")
    elif kind == "replace":
        src += "Left1.tune = other\n"
    elif kind == "unknown":
        src = src.replace("else Left1()", "else unknown")
    out, _ = solve(tmp_path, src, names)
    assert not observed(out)


def test_cold_enumeration_has_a_measurable_cost(tmp_path):
    src, names = alternatives(2)
    off, _ = solve(tmp_path, src, plan=FixpointPlan(stage_one=False, independent_stages=True))
    baseline, _ = solve(tmp_path, src, plan=ONE)
    scan, stages = solve(tmp_path, src, plan=replace(ONE, enumerate_property_calls=True))
    assert not joint(off) and not joint(baseline)
    assert joint(scan) == set(names)
    assert any(p["property_candidates_admitted"] for p in stages)
    assert sum(p["property_cpu_ns"] for p in stages) > 0
    assert all(not p["property_directed_attempts"] for p in stages)
    assert observed(scan)[0][1] == "EnumeratedCachedInvocation"
