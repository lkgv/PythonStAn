"""The method gate must not accept a forged receiver, method name, signature or closed call."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from scripts.v31.replay_binding import EXAMPLE, analyze, verify

from pythonstan.tcb_core.gates.bound_v31 import MethodAdmission, request_method, shape
from pythonstan.tcb_core.ir_nodes import ParamSigSpec
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.protocols import VerifiedSeedReceipt


def test_real_native_invocations(tmp_path):
    verify(tmp_path)


def test_proposal_cannot_supply_values_or_authority(tmp_path):
    injector, out, report, types = analyze(tmp_path, "coarse")
    (item,) = report["items"]
    assert item["action"] == "coarse"
    target = injector.decisions[0][3]
    atom = out.sym_index.resolve_qualname("example.Writer.send")
    forged = VerifiedSeedReceipt(True, target, atom, Value.from_exact_atom(atom))
    hint = request_method(forged, coarse=True)
    assert hint.injected_val is None
    assert not out.pt_solver.get_slot_val(target).v_exact
    (bound,) = out.pt_solver.get_slot_val(target).v_heur
    method = out.intern.get_atom(bound)
    descriptor = out.intern.get_atom(method.receiver_atom)
    assert descriptor.kind is ids.AtomKind.CLASS_REP
    assert descriptor.alloc_stmt_id is None and descriptor.class_qualname == "example.Writer"
    assert not types["payload"].inferred_types == ("example.Writer",)


def test_native_recheck_refuses_wrong_method_and_existing_closed_slot(tmp_path):
    src = EXAMPLE.replace("    def send", "    def other(self, payload): return 42\n    def send")
    injector, out, _, _ = analyze(tmp_path, "seen", source=src)
    target = injector.decisions[0][3]
    atom = out.sym_index.resolve_qualname("example.Writer.send")
    wrong = out.sym_index.resolve_qualname("example.Writer.other")
    hint = request_method(VerifiedSeedReceipt(True, target, atom, None), coarse=True)
    gate = MethodAdmission(out, (hint,))
    assert gate.install(replace(hint, verified_atom=wrong), wrong) == 0
    d = out.intern.get_slot(target)
    gate.values[d] = Value.from_exact_atom(atom)
    assert gate.install(hint, atom) == 0
    assert (
        gate.install(
            replace(hint, target_slot=out.intern.intern_slot(replace(d, version_tag=1))), atom
        )
        == 0
    )
    assert [v for v, _ in gate.records] == [
        "IR or signature refused",
        "closed or missing anchor",
        "not call anchor",
    ]


@pytest.mark.parametrize(
    "annotation", ["staticmethod", "classmethod", "property", "user_decorator"]
)
def test_decorated_call_not_bound_by_the_new_method_rule(tmp_path, annotation):
    src = EXAMPLE.replace("    def send", f"    @{annotation}\n    def send")
    _, out, report, _ = analyze(tmp_path, "coarse", source=src)
    assert not any(k["action"] in {"seen", "coarse"} for k in report["items"])
    assert all(
        c.event_name != "method_binding" or all(r.startswith("IR") for r, _ in c.counters)
        for c in out.telemetry_events
    )


def test_receiver_must_match_exact_owner_when_known(tmp_path):
    injector, out, _, _ = analyze(tmp_path, "seen")
    target = injector.decisions[0][3]
    atom = out.sym_index.resolve_qualname("example.Writer.send")
    hint = request_method(VerifiedSeedReceipt(True, target, atom, None), coarse=True)
    gate = MethodAdmission(out, (hint,))
    slot = out.intern.get_slot(target)
    scope, load, owner, fn = gate._method(slot, atom)
    actual = ids.SlotDescriptor(ids.SlotKind.PARAM, scope.scope_id, load.base_var)
    gate.values[actual] = Value.from_exact_atom(ids.STR_TOP_ID)
    assert gate._receiver(scope, load, owner.qualname, True) == (None, "receiver refused")
    known = out.intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.INSTANCE, owner.qualname, class_qualname=owner.qualname)
    )
    gate.values[actual] = Value.from_exact_atom(known)
    assert gate._receiver(scope, load, owner.qualname, False) == (known, "seen")


def test_native_argument_shape_with_implicit_receiver():
    sig = ParamSigSpec(("self",), ("arg",), None, ("kw",), None, (("kw", "$default"),))

    def accepted(*args, kwargs=()):
        return shape(SimpleNamespace(pos_args=args, kw_args=kwargs), sig)

    assert accepted(("x", False))
    assert accepted(kwargs=(("arg", "x"), ("kw", "y")))
    assert not accepted(("x", True))
    assert not accepted(("x", False), kwargs=(("arg", "again"),))
    assert not accepted(kwargs=((None, "d"),))
    assert not accepted()


def test_closed_shield_excludes_source_request(tmp_path):
    seed, _, report, _ = analyze(tmp_path, "coarse", closed=True)
    assert not report["items"] and seed.stats["excluded closed shield"] == 1
