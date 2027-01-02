"""Two-sided dispatch with an explicitly open, withdrawable second tier."""
from dataclasses import replace

import pytest

from pythonstan.tcb_core.gates import property_call_v31
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from scripts.v31.s3_project import dispatch
from tests.soundness.test_initialized_member import BASE, CACHED, ONE, ask, observed
from tests.soundness.test_property_call import HOST, TARGET, position, report, run
from tests.soundness.test_s2r_property import joint, solve

FACTORY = CACHED.replace("self._part = Speaker()", "pass").replace("return self._part", "return Speaker()")
PLAIN = FACTORY.replace("@cached_property", "@property")
INJECT = CACHED.replace("__init__(self)", "__init__(self, part)").replace(
    "self._part = Speaker()", "self._part = part").replace(
    "Cabinet().listen()", "Cabinet(Speaker()).listen()")


def only(src, tmp_path):
    out, phases = solve(tmp_path, src)
    assert phases and out.pt_solver.settled_publication()
    assert joint(out) == {TARGET}
    (cert, _), = observed(out)
    return out, cert


@pytest.mark.parametrize("src", [FACTORY, INJECT, CACHED])
def test_possible_dispatch_does_not_issue_a_closure_or_return_proof(tmp_path, src):
    before, _ = solve(tmp_path, src, plan=ONE)
    after, cid = only(src, tmp_path)
    s = after.pt_solver
    entry = s.contracts.owned[cid]
    w = entry.write
    assert w.open_dispatch and not entry.removed and not w.narrow
    link, = w.uses
    for slot in (w.slot, link.anchor, link.operand):
        assert s.get_slot_val(slot).omega_open
    row, = [r for r in dispatch(s) if r["stmt"] == link.site]
    assert row["opaque"] and not (row["closed"] or row["mono"])
    assert TARGET in row["exact"] and row["owned"]
    unit = s._by_name[HOST]
    call, = [st for st in unit.stmts if st.stmt_id == link.site]
    assert s.get_slot_val(s._variable(unit, call.target)).omega_open
    assert (HOST, TARGET, position(src)[0]) in set.intersection(*report(after)[:2])
    s.invalidate_certificate(cid)
    assert s.settled_publication() and not observed(after)
    assert report(before)[:2] == report(after)[:2]


@pytest.mark.parametrize("src", [
    FACTORY, PLAIN, FACTORY.replace("Speaker()", "Speaker(17)").replace(
        "class Speaker:", "class Speaker:\n    def __init__(self, kind): self.k = kind"),
])
def test_factory_may_already_have_a_native_edge(tmp_path, src, monkeypatch):
    accepted = []
    original = property_call_v31._verify

    def inspect(*args):
        result = original(*args)
        accepted.append(result)
        return result

    monkeypatch.setattr(property_call_v31, "_verify", inspect)
    out = run(tmp_path, src, False, ask(src))
    assert joint(out) == {TARGET}
    assert accepted and all(w.open_dispatch and not w.narrow for w in accepted)


@pytest.mark.parametrize("src", [
    FACTORY.replace("from functools", "from werkzeug.utils"),
    FACTORY.replace("from functools", "from kombu.utils.objects"),
    FACTORY.replace("from functools", "from kombu.utils"),
    FACTORY.replace("from functools import cached_property", "def cached_property(f): return property(f)"),
    FACTORY.replace("from functools import cached_property", "class cached_property:\n"
                    "    def __init__(self, f): self.func = f\n"
                    "    def __get__(self, obj, owner=None): return self.func(obj)"),
    FACTORY.replace("from functools import cached_property", "import functools\n"
                    "class cached_property(functools.cached_property): pass"),
    FACTORY.replace("cached_property\n", "cached_property as memo\n", 1).replace("@cached_property", "@memo"),
])
def test_cache_protocol_and_import_identity(tmp_path, src):
    after, cert = only(src, tmp_path)
    assert after.pt_solver.contracts.owned[cert].write.open_dispatch


@pytest.mark.parametrize("src", [
    FACTORY.replace("from functools", "from untrusted"),
    FACTORY.replace("from functools import cached_property", "def cached_property(f): return other(f)"),
    FACTORY.replace("return Speaker()", "return change(Speaker())"),
    FACTORY.replace("return Speaker()", "return Speaker"),
    FACTORY.replace("return Speaker()", "return Speaker(flag)"),
    FACTORY.replace("return Speaker()", "return Speaker(*args)"),
    FACTORY.replace("return Speaker()", "Speaker = other\n        return Speaker()"),
    FACTORY.replace("return Speaker()", "if flag: return Speaker()"),
    FACTORY.replace("def tune(self, channel)", "def tune(self, *, channel)"),
    FACTORY.replace("class Speaker:", "class Speaker:\n    def __new__(cls): return other"),
    FACTORY.replace("class Speaker:", "class Speaker:\n    def __init__(self, required): pass"),
    FACTORY.replace("self.power = True", "self.part = other"),
    FACTORY.replace("self.power = True", "setattr(self, 'part', other)"),
    FACTORY.replace("Cabinet().listen()", "Cabinet()"),
    FACTORY + "Speaker.tune = lambda *xs: 0\n",
    FACTORY + "alias = Speaker\nsetattr(alias, 'tune', other)\n",
    FACTORY + "del Speaker.tune\n",
])
def test_refuse_deceptive_getters_and_incompatible_calls(tmp_path, src):
    assert not observed(run(tmp_path, src, False, ask(src)))


def test_wrong_directions_cannot_create_a_witness(tmp_path):
    assert not observed(run(tmp_path, FACTORY, False, ask(FACTORY, "example.NoSuch.tune")))


def test_new_fact_in_receiver_invalidates_the_open_owner(tmp_path):
    out, cid = only(FACTORY, tmp_path)
    s = out.pt_solver
    w = s.contracts.owned[cid].write
    slot = s._variable(s._by_name[HOST], "self")
    assert slot in dict(w.inputs)
    fake = s._intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, "foreign.Other"))
    s.add_base_fact(slot, Value(v_heur=Value.from_exact_atom(fake).v_exact))
    s.solve_to_fixpoint()
    assert cid not in s.contracts.owned and not joint(out)


def test_separate_costs_real_extra_search(tmp_path):
    src = FACTORY + "\n" + BASE.replace("Speaker", "Phone").replace("Cabinet", "Other")
    req = ask(FACTORY)
    a, _ = solve(tmp_path, src, plan=ONE)
    b, _ = solve(tmp_path, src, plan=req)
    c, _ = solve(tmp_path, src, plan=replace(ONE, enumerate_property_calls=True))
    for out in (a, b, c):
        counts = out.pt_solver.contracts.counters
        assert counts["property_primary_attempts"] > 0
        for tier in ("primary", "extension"):
            def get(k):
                return counts.get("property_" + tier + "_" + k, 0)
            assert get("attempts") == get("admitted") + get("refused")
    assert "property_extension_attempts" not in a.pt_solver.contracts.counters
    assert b.pt_solver.contracts.counters["property_extension_attempts"] > 0
    assert c.pt_solver.contracts.counters["property_extension_attempts"] > 0
