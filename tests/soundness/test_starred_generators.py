"""Actual statement storage and exports for consumed, source-authenticated generators."""
from dataclasses import replace

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

WORKERS = """from operator import methodcaller
class Left:
    async def ping(self): return 'one'
class Right:
    async def ping(self): return 'two'
class Other:
    async def ping(self): return 'unused'
async def execute(item):
    return await methodcaller('ping')(item)
"""
DRIVER = """import workers
import asyncio
async def batch():
    pack = (workers.Left(), workers.Right())
    return await asyncio.gather(*(workers.execute(i) for i in pack))
def entry(): return asyncio.run(batch())
"""


def analyze(folder, *, source=DRIVER, workers=WORKERS, star=True, op=True, local=False, limit=8):
    (folder / "workers.py").write_text(workers)
    (folder / "main.py").write_text(source)
    opt = PointerAnalysisOptions(fixpoint=FixpointPlan(), max_tuple_exact_slots=limit,
                                 expand_starred_generators=star, literal_methodcaller=op)
    out = DemandDrivenOrchestrator().run_project(
        str(folder), enable_local_refine=local, enable_backfill=local, enable_smt=local,
        pointer_opts=opt, max_refinement_queries=200,
    )
    assert out.pt_solver.settled_publication()
    return out


def called(rows, name):
    return {canonical_call_pair(e.caller_scope, e.callee_qualname)[1]
            for e in rows if e.caller_scope == name and e.provenance == "Exact"}


def methods(s):
    return {q for q in called(s.call_edges(), "workers.execute") if q.endswith(".ping")}


def slot(s, unit, name):
    return s._variable(s._by_name[unit], name)


@pytest.mark.parametrize("local", (False, True))
def test_two_native_receivers_and_current_export(tmp_path, local):
    out = analyze(tmp_path, local=local)
    s = out.pt_solver
    expected = {"workers.Left.ping", "workers.Right.ping"}
    assert methods(s) == expected
    raw = [(sid, e) for sid, e in s.call_edges_by_statement()
           if e.caller_scope == "workers.execute" and e.callee_qualname in expected]
    assert len(raw) == 2 and len({sid for sid, _ in raw}) == 1
    assert all(e.callsite_line == 9 and e.provenance == "Exact" for _, e in raw)
    assert called(s.call_edges(), "main.batch.<locals>.<genexpr>") == {"workers.execute"}
    exported = CallGraphClient().extract_call_graph(out, current=True)
    assert expected <= called(exported, "workers.execute")
    actual = s._slot(slot(s, "workers.execute", "item"))
    assert actual.omega_open and not actual.v_heur
    assert {s._intern.get_atom(i).qualname for i in actual.v_exact} == {"workers.Left", "workers.Right"}
    assert s._slot(s._intern.intern_slot(ids.make_call_target_slot_desc(raw[0][0]))).omega_open


@pytest.mark.parametrize("star,op", [(False, False), (False, True), (True, False)])
def test_both_native_mechanisms_are_needed(tmp_path, star, op):
    s = analyze(tmp_path, star=star, op=op).pt_solver
    assert not methods(s)
    assert bool(s._resumed_generator_expressions) is star


@pytest.mark.parametrize("original,alternate", [
    ("*(workers.execute(i) for i in pack)", "(workers.execute(i) for i in pack)"),
    ("*(workers.execute(i) for i in pack)", "**(workers.execute(i) for i in pack)"),
    ("for i in pack", "for i in pack if False"),
    ("(workers.Left(), workers.Right())", "()"),
    ("(workers.Left(), workers.Right())", "[workers.Left(), workers.Right()]"),
    ("(workers.Left(), workers.Right())", "unknown()"),
    ("for i in pack", "async for i in pack"),
    ("workers.execute(i)", "workers.execute(other(i))"),
    ("workers.execute(i)", "workers.execute(item=i)"),
])
def test_other_demands_do_not_transfer_tuple_receivers(tmp_path, original, alternate):
    assert not methods(analyze(tmp_path, source=DRIVER.replace(original, alternate)).pt_solver)


def test_tuple_direction_and_cap(tmp_path):
    s = analyze(tmp_path, limit=1).pt_solver
    assert not methods(s)
    assert not s._resumed_generator_expressions


@pytest.mark.parametrize("old,new", [
    ("from operator import methodcaller", "from wrong import methodcaller"),
    ("from operator import methodcaller", "from operator import methodcaller\nmethodcaller=unknown"),
    ("'ping'", "unknown"),
    ("'ping'", "'ping', 1"),
    ("'ping'", "'__repr__'"),
    ("methodcaller('ping')(item)", "methodcaller('ping')(*item)"),
    ("methodcaller('ping')(item)", "methodcaller('ping')(obj=item)"),
    ("return await methodcaller", "methodcaller=unknown\n    return await methodcaller"),
    ("async def ping", "@decorator\n    async def ping"),
    ("async def ping", "def __getattribute__(self, name): return None\n    async def ping"),
    ("async def ping", "def __new__(cls): return None\n    async def ping"),
    ("async def ping", "async def ping(self): pass\n    async def ping"),
    ("async def ping(self)", "async def ping(self, x)"),
    ("class Left:", "class Left(Base):"),
    ("class Left:", "class Left(metaclass=Meta):"),
    ("class Left:", "@external\nclass Left:"),
    ("class Left:", "obj.ping=replacement\nclass Left:"),
])
def test_no_support_from_unsupported_receiver_or_factory(tmp_path, old, new):
    s = analyze(tmp_path, workers=WORKERS.replace(old, new)).pt_solver
    assert "workers.Left.ping" not in methods(s)


def test_live_argument_witness_loss_retracts_native_method(tmp_path):
    driver = """import workers
def entry():
    keep = workers.Left()
    return workers.execute(missing)
"""
    s = analyze(tmp_path, source=driver).pt_solver
    assert not methods(s)
    keep = s._slot(slot(s, "main.entry", "keep"))
    actual = slot(s, "workers.execute", "item")
    formal = slot(s, "workers.Left.ping", "self")
    original = s._slot(formal).v_exact
    assert keep.v_exact and set(original).isdisjoint(keep.v_exact)
    speculative = s._intern.alloc_cert_id()
    s.add_base_fact(actual, Value(v_heur=keep.v_exact), speculative)
    s.solve_to_fixpoint()
    assert not methods(s)
    s.invalidate_certificate(speculative)
    proof = s._intern.alloc_cert_id()
    s.add_base_fact(actual, Value(v_exact=keep.v_exact), proof)
    s.solve_to_fixpoint()
    assert methods(s) == {"workers.Left.ping"}
    assert s._slot(formal).v_exact == original.union(keep.v_exact)
    s.invalidate_certificate(proof)
    assert s.settled_publication() and not methods(s)
    assert s._slot(formal).v_exact == original


@pytest.mark.parametrize("option", ("expand_starred_generators", "literal_methodcaller"))
def test_flags_are_explicit_booleans(option):
    with pytest.raises((ValueError, TypeError)):
        replace(PointerAnalysisOptions(), **{option: 1})


def test_consumption_needs_its_own_evidence_and_is_retractable(tmp_path):
    source = DRIVER.replace(
        "return await asyncio.gather(*(workers.execute(i) for i in pack))",
        "saved = (workers.execute(i) for i in pack)\n    return await asyncio.gather(*absent)"
    )
    s = analyze(tmp_path, source=source).pt_solver
    saved = s._slot(slot(s, "main.batch", "saved"))
    missing = slot(s, "main", "absent")
    assert saved.v_exact and not s._resumed_generator_expressions
    feed = slot(s, "workers.execute", "item")
    original = s._slot(feed).v_exact
    for speculative in (True, False):
        cert = s._intern.alloc_cert_id()
        v = Value(v_heur=saved.v_exact) if speculative else Value(v_exact=saved.v_exact)
        s.add_base_fact(missing, v, cert)
        s.solve_to_fixpoint()
        if speculative:
            assert not methods(s)
        else:
            assert methods(s) == {"workers.Left.ping", "workers.Right.ping"}
        s.invalidate_certificate(cert)
        assert s.settled_publication() and not methods(s)
        assert s._slot(feed).v_exact == original and not s._resumed_generator_expressions


def test_original_operator_can_be_imported_with_a_local_spelling(tmp_path):
    text = WORKERS.replace("import methodcaller", "import methodcaller as invoke")
    text = text.replace("await methodcaller", "await invoke")
    s = analyze(tmp_path, workers=text).pt_solver
    assert methods(s) == {"workers.Left.ping", "workers.Right.ping"}


def test_no_forged_project_module_named_operator(tmp_path):
    (tmp_path / "operator.py").write_text("def methodcaller(name): return lambda x: None\n")
    s = analyze(tmp_path).pt_solver
    assert not s._operator_sites and not methods(s)


def test_tuple_member_reassignment_never_supplies_a_later_receiver(tmp_path):
    text = DRIVER.replace(
        "pack = (workers.Left(), workers.Right())",
        "x = workers.Left()\n    pack = (x,)\n    x = workers.Other()"
    )
    assert "workers.Other.ping" not in methods(analyze(tmp_path, source=text).pt_solver)


def test_factory_writing_the_same_method_slot_is_not_an_ordinary_read(tmp_path):
    text = WORKERS.replace("async def ping", "def __init__(self): self.ping=other\n    async def ping")
    assert not methods(analyze(tmp_path, workers=text).pt_solver)
