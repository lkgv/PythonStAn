"""Proof locality, single-version lifetimes and conservative shadowing."""
from dataclasses import replace

import pytest

from tests.soundness.test_initialized_member import CACHED, DIRECT, ONE, ask, observed
from tests.soundness.test_property_call import HOST, SOURCE, TARGET, position, report, run

OTHER = "\nclass Unrelated: pass\nother = Unrelated()\n"
PURE = CACHED.replace("        self.power = True\n", "")


def admitted(tmp_path, source):
    out = run(tmp_path, source, False, ask(source))
    expected = HOST, TARGET, position(source)[0]
    a, b, links = report(out)
    assert expected in a & b
    (cert, _), = observed(out)
    assert any(c == cert for c, *_ in links)
    return out, cert


def test_only_independently_supported_version_receives_the_additive_dispatch(tmp_path):
    out, cert = admitted(tmp_path, PURE)
    solver = out.pt_solver
    write = solver.contracts.owned[cert].write
    uid = solver._by_name[HOST].scope_id
    assert (uid, 1) == write.entry[:2] and uid in solver._frames.supported
    assert uid in solver._frames.active and uid not in solver._frames.clean and not write.narrow
    originals = {b: a for a, b in solver._frames.mapping.items()}
    for link in write.uses:
        for slot in (link.anchor, link.operand, write.slot):
            assert solver._frames.owner[originals[slot]] == uid
        assert solver.contracts._live(solver, cert, link)
    solver.invalidate_certificate(cert)
    assert not observed(out)
    raw, exported, _ = report(out)
    assert (HOST, TARGET, position(PURE)[0]) not in raw | exported


def test_even_an_empty_new_peer_expires_a_single_version_proof(tmp_path):
    out, cert = admitted(tmp_path, PURE)
    s = out.pt_solver
    w = s.contracts.owned[cert].write
    assert w.inputs_current(s)
    s._frames.clean.add(w.entry[0])
    # Identical public values cannot mask the activation. No edge is usable
    # while the native invalidation pass is pending.
    assert not w.inputs_current(s)
    assert cert in s.contracts.expired(s)
    assert all(not s.contracts._live(s, cert, link) for link in w.uses)
    s.solve_to_fixpoint()
    assert not observed(out)


@pytest.mark.parametrize("action", ["none", "dormant", "speculative", "mixed", "external", "route", "caller"])
def test_frame_preconditions(tmp_path, action):
    out, cert = admitted(tmp_path, PURE)
    s = out.pt_solver
    w = s.contracts.owned[cert].write
    uid, bit, site = w.entry
    if action == "dormant":
        s._frames.active.discard(uid)
    if action == "speculative":
        s._frames.supported.discard(uid)
    if action == "mixed":
        s._frames.clean.add(uid)
    if action == "route":
        s._frames.routes.discard((uid, site, bit))
    if action == "external":
        s._frames.external = frozenset((uid,))
    if action == "caller":
        s._calls_by_stmt.pop(site)
    if action == "none":
        s._frames.scopes.remove(uid)
    assert not w.frame_current(s)


def test_unreached_caller_stays_unreached(tmp_path):
    code = PURE.replace("Cabinet().listen()", "Cabinet()")
    assert not observed(run(tmp_path, code, False, ask(code)))


def test_no_directed_or_scan_request_no_cached_search(tmp_path):
    assert not observed(run(tmp_path, PURE, False, ONE))
    out = run(tmp_path, PURE, False, replace(ONE, enumerate_property_calls=True))
    assert any(k == "EnumeratedCachedInvocation" for _, k in observed(out))


def test_implicit_root_does_not_depend_on_the_name_object(tmp_path):
    source = CACHED + """
class Holder:
    def __init__(self, value):
        self.object = value
    def __getattr__(self, name):
        return getattr(self.object, name)
"""
    admitted(tmp_path, source)


@pytest.mark.parametrize("key", ["object", "ABCMeta", "add_metaclass", "_part"])
def test_closed_independent_instance_store(tmp_path, key):
    source = SOURCE + OTHER + "other." + key + " = 17\n"
    out, cert = admitted(tmp_path, source)
    w = out.pt_solver.contracts.owned[cert].write
    s = out.pt_solver
    other = s._variable(s._by_name["example"], "other")
    assert other in dict(w.inputs) and not w.narrow


@pytest.mark.parametrize("extra", [
    "unknown.object = 17", "unknown._part = fake", "import builtins\nbuiltins.object = fake",
    "six.add_metaclass = replacement", "abc.ABCMeta = something",
    "self = unknown\nself._part = 1", "instance = Cabinet()\ninstance._part = replacement",
    "other = Cabinet()\nother.__class__ = Spoof", "setattr(Cabinet, key, value)",
    "other = Cabinet()\nother._part = another", "alias = Cabinet\nalias._part = other",
    "class X:\n    def __setattr__(self, k, v): pass\nx = X()\nx.object = 1",
])
def test_unproved_store_is_not_disjoint(tmp_path, extra):
    src = SOURCE + extra + "\n"
    assert not observed(run(tmp_path, src, False, ask(src)))


@pytest.mark.parametrize("literal", ["0", "False", "None"])
def test_inert_class_default_is_not_a_descriptor(tmp_path, literal):
    source = DIRECT.replace("class Cabinet:", "class Cabinet:\n    _part = " + literal)
    out = run(tmp_path, source, False, ONE)
    s = out.pt_solver
    assert s.contracts.counters.get("property_candidates_admitted", 0) > 0
    raw, exported, _ = report(out)
    assert (HOST, TARGET, position(source)[0]) in raw & exported


@pytest.mark.parametrize("rhs", ["descriptor()", "computed", "0\n    _part = None"])
def test_nonliteral_or_duplicate_class_write_refused(tmp_path, rhs):
    source = DIRECT.replace("class Cabinet:", "class Cabinet:\n    _part = " + rhs)
    assert not observed(run(tmp_path, source, False, ask(source)))

INJECTED = PURE.replace("__init__(self)", "__init__(self, component)").replace(
    "self._part = Speaker()", "self._part = component").replace(
    "Cabinet().listen()", "Cabinet(Speaker()).listen()")


@pytest.mark.parametrize("code", [
    INJECTED,
    INJECTED.replace("Cabinet(Speaker())", "Cabinet(component=Speaker())"),
    INJECTED.replace("Cabinet(Speaker())", "radio = Speaker()\nCabinet(radio)"),
    INJECTED.replace("self, component", "self, component, /"),
    INJECTED.replace("self, component", "self, *, component").replace(
        "Cabinet(Speaker())", "Cabinet(component=Speaker())"),
    INJECTED.replace("self, component", "self, n, component").replace(
        "Cabinet(Speaker())", "Cabinet(3, Speaker())"),
])
def test_argument_must_bind_a_real_allocation(tmp_path, code):
    out, cert = admitted(tmp_path, code)
    s = out.pt_solver
    w = s.contracts.owned[cert].write
    assert not w.narrow and w.family == "RequestedCachedInvocation"
    unit = s._by_name["example.Cabinet.__init__"]
    formal = s._variable(unit, "component")
    assert formal in dict(w.inputs) and s.get_slot_val(formal).omega_open
    s.invalidate_certificate(cert)
    assert not observed(out)
    raw, exported, _ = report(out)
    assert (HOST, TARGET, position(code)[0]) not in raw | exported


def test_injection_is_not_an_unbudgeted_baseline_search(tmp_path):
    assert not observed(run(tmp_path, INJECTED, False, ONE))
    result = run(tmp_path, INJECTED, False, replace(ONE, enumerate_property_calls=True))
    assert any(k == "EnumeratedCachedInvocation" for _, k in observed(result))


@pytest.mark.parametrize("code", [
    INJECTED.replace("Cabinet(Speaker())", "Cabinet(unknown)"),
    INJECTED.replace("Cabinet(Speaker())", "def run(component):\n    Cabinet(component)"),
    INJECTED.replace("Cabinet(Speaker())", "Cabinet(*[Speaker()])"),
    INJECTED.replace("Cabinet(Speaker())", "Cabinet(**{'component':Speaker()})"),
    INJECTED.replace("Cabinet(Speaker())", "Cabinet(wrong=Speaker())"),
    INJECTED.replace("Cabinet(Speaker())", "Cabinet(Speaker(), 5)"),
    INJECTED.replace("self, component", "self, component=Speaker()").replace(
        "Cabinet(Speaker())", "Cabinet()"),
    INJECTED.replace("self._part = component", "component = other\n        self._part = component"),
    INJECTED.replace("self._part = component", "if cond: self._part = component"),
    INJECTED.replace("self._part = component", "self._part = transform(component)"),
    INJECTED.replace("Cabinet(Speaker())", "radio = Speaker()\nradio = unknown\nCabinet(radio)"),
    INJECTED.replace("Cabinet(Speaker())", "Cabinet(Speaker(1))"),
    INJECTED.replace("class Speaker:", "class Speaker:\n    def __init__(self, x): pass"),
    INJECTED.replace("class Cabinet:", "class Cabinet:\n    _part = descriptor()"),
    INJECTED.replace("def __init__(self, component):", "@unknown\n    def __init__(self, component):"),
    INJECTED.replace("Cabinet(Speaker())", "x = Cabinet(Speaker())\nx._part = other\nx"),
])
def test_annotation_or_pooled_parameter_cannot_supply_an_actual(tmp_path, code):
    assert not observed(run(tmp_path, code, False, ask(code)))

@pytest.mark.parametrize("code", [
    INJECTED.replace("self._part = component", "if cond: return\n        self._part = component"),
    INJECTED.replace("self._part = component", "self._part = component\n        yield self"),
    INJECTED.replace("Cabinet(Speaker())", "Cabinet.__init__ = custom\nCabinet(Speaker())"),
    INJECTED.replace("Cabinet(Speaker())", "Speaker.__init__ = custom\nCabinet(Speaker())"),
    INJECTED.replace("Cabinet(Speaker())", "x = Cabinet(Speaker())\ndel x._part\nx"),
    SOURCE + "del abc.ABCMeta\n",
])
def test_unstable_constructor_or_deletion_prevents_admission(tmp_path, code):
    assert not observed(run(tmp_path, code, False, ask(code)))
