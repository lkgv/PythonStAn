"""Separate signed accessors without adding any authority to receiver proposals."""

import pytest
from tests.soundness.test_witness_additions_v31 import run, tables

from pythonstan.tcb_core.gates import witness_publication_v31 as pub

PROGRAM = """
class Parent:
    def read(self): return 1
    def write(self, v): pass
class Target(Parent):
    @property
    def channel(self):
        return self.read()
    @channel.setter
    def channel(self, v):
        self.write(v)
"""


def events(out):
    data = pub.current(out.pt_solver)
    metrics = dict(data.metrics)
    found = {}
    for (site, edge), w in zip(data.edges, data.proof, strict=True):
        if not any(t.operation in ("getter_body", "setter_body") for t in w.proof.path):
            continue
        assert not w.exact and w.receiver.ident is None and w.proof.anchor is None
        assert site == w.site and edge.provenance == "HeuristicSeed"
        found[edge.callsite_line] = edge.callee_qualname
    return metrics, found


def test_accessor_direction(tmp_path):
    control = run(tmp_path, False, PROGRAM)
    out = run(tmp_path, True, PROGRAM)
    metrics, found = events(out)
    assert metrics.get("accessor_pairs") == metrics.get("accessor_accepted_pairs") == 1
    assert metrics.get("accessor_emitted") == 2
    assert found == {8: "app.Parent.read", 11: "app.Parent.write"}
    assert control.pt_solver._vals == out.pt_solver._vals
    assert not events(control)[1]
    for a, b in zip(tables(control), tables(out), strict=True):
        assert a <= b
        assert {t for t in a if t[-1] == "Exact"} == {t for t in b if t[-1] == "Exact"}
        assert {(t[2], t[1]) for t in b - a} == set(found.items())


@pytest.mark.parametrize(
    "before,after",
    [
        ("@channel.setter", "@other.setter"),
        ("@property", "@opaque"),
        ("@channel.setter", "@channel.getter"),
        ("def channel(self, v)", "def channel(self, v, extra)"),
        ("def channel(self):", "def channel(self, extra):"),
        ("return self.read()", "self=object()\n        return self.read()"),
        ("return self.read()", "yield self.read()"),
        ("self.write(v)", "self.write(v)\n    def channel(self): pass"),
    ],
)
def test_no_ambiguous_source(tmp_path, before, after):
    result = run(tmp_path, True, PROGRAM.replace(before, after))
    assert not events(result)[1]


def test_each_inner_receiver_call_is_checked(tmp_path):
    _m, ev = events(run(tmp_path, True, PROGRAM.replace("self.write(v)", "self.write()")))
    assert ev == {8: "app.Parent.read"}


def test_accessor_field_has_no_followup(tmp_path):
    src = PROGRAM.replace("return self.read()", "return self.data").replace(
        "self.write(v)", "self.data = v"
    )
    sol = run(tmp_path, True, src)
    m, ev = events(sol)
    assert not ev and m.get("accessor_skipped_links") == 2
    assert not m.get("accessor_updates")
