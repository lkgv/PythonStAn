"""Source-authenticated reflective dispatch on real solver slots."""
import pytest

from pythonstan.tcb_core.options import ContractKind as Kind, ContractQuery, FixpointPlan
from tests.soundness.test_verified_writeback import observed, owned, read, run


BODY = """class C:
    def run_one(self): return 1
    def run_two(self): return 2
    def send(self, k):
        return getattr(self, f'run_{k}')()
"""


def query(*names, scope="example", subject="run_"):
    return ContractQuery(scope, Kind.PREFIX, subject, tuple("example." + n for n in names))


def prove(path, src, *requests, refine=False):
    return run(path, src, FixpointPlan(queries=requests), refine=refine).pt_solver


def labels(s):
    return {(e.callee_qualname, e.provenance) for e in s.call_edges() if ".run_" in e.callee_qualname}


@pytest.mark.parametrize("refine", [False, True])
def test_literal_positive_edge_and_retractable_closure(tmp_path, refine):
    src = BODY + "z=getattr(C(),'run_one')()\n"
    ctrl = prove(tmp_path, src)
    assert labels(ctrl) == set()
    s = prove(tmp_path, src, query("C.run_one", subject="run_one"), refine=refine)
    assert labels(s) == {("example.C.run_one", "Exact")}
    assert observed(s, read(s, "z")) == {"1"} and read(s, "z").is_closed_exact()
    (owner,) = owned(s, Kind.PREFIX.value)
    assert owner.removed and owner.write.narrow
    s.invalidate_certificate(owner.ident)
    assert not labels(s) and read(s, "z").omega_open


def test_formatted_suffix_with_one_static_origin(tmp_path):
    src = BODY + "k='two'\nz=getattr(C(),f'run_{k}')()\n"
    s = prove(tmp_path, src, query("C.run_one", "C.run_two"))
    assert labels(s) == {("example.C.run_two", "Exact")}
    assert read(s, "z").omega_open
    assert owned(s, Kind.PREFIX.value)


def test_bounded_self_with_unknown_suffix_keeps_an_open_return(tmp_path):
    src = BODY + "z=C().send(unknown)\n"
    s = prove(tmp_path, src, query("C.run_one", "C.run_two", scope="example.C.send"))
    assert labels(s) == {("example.C.run_one", "Exact"), ("example.C.run_two", "Exact")}
    assert read(s, "z").omega_open
    assert all(not entry.write.narrow for entry in owned(s, Kind.PREFIX.value))


def test_lookup_honors_a_single_inherited_override(tmp_path):
    src = BODY + """class D(C):
    def run_two(self): return 20
z=getattr(D(), f'run_{unknown}')()
"""
    s = prove(tmp_path, src, query("C.run_one", "D.run_two"))
    assert labels(s) == {("example.C.run_one", "Exact"), ("example.D.run_two", "Exact")}
    assert read(s, "z").omega_open


@pytest.mark.parametrize("before", [
    "C.run_two = other",
    "setattr(C, name, other)",
    "getattr = other",
    "C.__getattribute__ = other",
    "C = opaque()",
])
def test_unknown_binding_is_not_a_registry(tmp_path, before):
    src = BODY + before + "\nz=getattr(C(),f'run_{k}')()\n"
    s = prove(tmp_path, src, query("C.run_one", "C.run_two"))
    assert not owned(s, Kind.PREFIX.value)


@pytest.mark.parametrize("args", [(), ("C.run_one",), ("C.run_one", "C.run_two", "C.fake")])
def test_a_guessed_subset_of_methods_is_not_a_proof(tmp_path, args):
    s = prove(tmp_path, BODY + "z=getattr(C(),f'run_{k}')()\n", query(*args))
    assert not owned(s, Kind.PREFIX.value) and not labels(s)
