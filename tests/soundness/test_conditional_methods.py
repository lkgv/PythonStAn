"""One actual open-member receipt, native binding and client publication."""
from __future__ import annotations

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.untrusted_llm.native_links_v31 import LinkedSeed


def project(tmp_path, source, *, with_seed=True, mode="coarse"):
    (tmp_path / "example.py").write_text(source)
    lens = Lens(tmp_path)
    site = next(
        c for c in lens.calls.values()
        if c.host.name == "example.invoke" and c.requested == "send"
    )
    choice = [(site, "example.Writer.send", False)]
    injector = LinkedSeed(lens, choice, binding=mode, limit=1)
    out = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False,
        seed_injector=injector if with_seed else None,
        pointer_opts=PointerAnalysisOptions(fixpoint=FixpointPlan()),
    )
    assert out.pt_solver.settled_publication()
    return out, injector


SRC = """class Writer:
    def send(self, payload):
        return relay(payload)

def relay(value):
    return value

def invoke(receiver):
    return receiver.send('conditional')

independent = relay(23)
"""


def test_method_hint_reaches_body_and_clients_without_borrowing_a_clean_result(tmp_path):
    control, _ = project(tmp_path, SRC, with_seed=False)
    s0 = control.pt_solver
    ctrl = s0.get_slot_val(s0._variable(s0._by_name["example.Writer.send"], "self"))
    assert not ctrl.v_heur
    out, injector = project(tmp_path, SRC)
    solver = out.pt_solver
    assert out.activation_counters.open_seed_accepted == 1
    target = injector.decisions[0][3]
    anchor = solver.get_slot_val(target)
    assert anchor.omega_open and not anchor.v_exact
    (method,) = anchor.v_heur
    desc = out.intern.get_atom(method)
    assert desc.kind is ids.AtomKind.BOUND_METHOD and desc.qualname == "example.Writer.send"
    receiver = desc.receiver_atom
    assert out.intern.get_atom(receiver).kind is ids.AtomKind.CLASS_REP
    scope = solver._by_name[desc.qualname]
    first = solver._variable(scope, "self")
    formal = solver.get_slot_val(first)
    assert formal.omega_open and formal.v_heur.contains(receiver)
    assert not formal.v_exact.contains(receiver)
    # The library root can independently bind an exact instance before the hint.
    assert {out.intern.get_atom(a) for a in formal.v_exact} == {
        control.intern.get_atom(a) for a in ctrl.v_exact
    }
    assert not solver._slot(first).omega_open
    param = solver.get_slot_val(solver._variable(scope, "payload"))
    assert not param.v_exact
    assert {out.intern.get_atom(a).qualname for a in param.v_heur} == {"'conditional'"}
    ret = out.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, scope.scope_id, "return"))
    result = solver.get_slot_val(ret)
    assert not solver._slot(ret).v_heur
    assert result.v_heur == param.v_heur and not result.v_exact
    assert solver._frames.stats()["mixed_frames"] >= 1
    for collection in (solver.call_edges(), CallGraphClient().extract_call_graph(out, current=True)):
        assert {e.provenance for e in collection if e.callee_qualname.endswith("Writer.send")
                and e.caller_scope.endswith("invoke")} == {"HeuristicSeed"}
    records = TypeInferenceClient().extract_project_types(out, current=True)
    (clean,) = [r for r in records if r.var_location == "independent"]
    assert clean.inferred_types == ("builtins.int",) and not clean.has_open_boundary
    assert all(r.has_open_boundary for r in records if r.lexical_scope == "Writer.send")


def test_explicitly_closed_anchor_and_exact_injection_are_refused(tmp_path):
    out, _ = project(tmp_path, SRC, with_seed=False)
    solver = out.pt_solver
    slot = solver._variable(solver._by_name["example"], "independent")
    prior = solver.get_slot_val(slot)
    assert not solver.add_open_proposal(slot, Value(v_heur=prior.v_exact))
    assert not solver.add_open_proposal(slot, prior)
    assert solver.get_slot_val(slot) == prior


def test_no_receiver_evidence_leaves_unverified_open_candidate_uninstalled(tmp_path):
    out, _ = project(tmp_path, SRC, mode="seen")
    assert out.activation_counters.open_seed_accepted == 0
    assert not any(
        e.caller_scope.endswith("invoke") and e.callee_qualname.endswith("Writer.send")
        for e in out.pt_solver.call_edges()
    )
