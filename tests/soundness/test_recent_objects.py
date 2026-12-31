"""Proof scope, alias refusal, and end-to-end method dispatch under local refinement."""
import pytest

from pythonstan.tcb_core.options import ContractKind as K, ContractQuery, FixpointPlan, SemanticRole as R
from tests.soundness.test_verified_writeback import native, observed, owned, read, run


REGISTRY = """class One:
    def act(self): return 17
class Two:
    def act(self): return 23
class Store:
    def __init__(self):
        self.data = {"a": One()}
        self.add()
    def add(self):
        self.data['b'] = Two()
    def pick(self, name):
        return self.data[name]
obj = Store()
z = obj.pick('b').act()
"""
BOX = """class Box:
    def __init__(self, item):
        self.value = item
x = Box(13)
x.value = 17
one = x.value
y = Box(23)
two = y.value
"""
QUERY = ContractQuery("example.Store.pick", K.MAP, "data", ("example.One", "example.Two"))
MAP = FixpointPlan(queries=(QUERY,))
POLICY = FixpointPlan(roles=(("example.Box.__init__", R.BUILDER),))


@pytest.mark.parametrize("local", [False, True])
def test_real_third_method_lookup_and_withdrawal(tmp_path, local):
    baseline = run(tmp_path, REGISTRY, refine=local).pt_solver
    s = run(tmp_path, REGISTRY, MAP, refine=local).pt_solver
    assert not owned(baseline, K.MAP.value)
    assert not read(baseline, "z").is_closed_exact()
    assert native(s) == {(14, "example.Two.act", "Exact")}
    assert observed(s, read(s, "z")) == {"23"} and read(s, "z").is_closed_exact()
    (owner,) = owned(s, K.MAP.value)
    assert owner.removed
    s.invalidate_certificate(owner.ident)
    assert read(s, "z").omega_open and not owned(s, K.MAP.value)


def test_only_builder_policy_schedules_recency(tmp_path):
    ctrl = run(tmp_path, BOX).pt_solver
    assert not read(ctrl, "one").is_closed_exact()
    s = run(tmp_path, BOX, POLICY).pt_solver
    assert read(s, "one").is_closed_exact() and observed(s, read(s, "one")) == {"17"}
    assert read(s, "two").is_closed_exact() and observed(s, read(s, "two")) == {"23"}
    assert len(owned(s, "BuilderRecency")) == 2
    # A strong read at x.value did not delete an older store from the shared heap.
    field = [s._slot(i) for i in range(s._intern.slot_count())
             if s._intern.get_slot(i).key_label == "value"]
    assert any({"13", "17"} <= observed(s, v) for v in field)


def test_registry_can_be_checked_on_immediate_receiver_without_a_model_value(tmp_path):
    src = REGISTRY[:REGISTRY.index("obj =")] + "z = Store().data['a'].act()\n"
    selected = ContractQuery("example.Store.add", K.MAP, "data", ("a", "b"))
    s = run(tmp_path, src, FixpointPlan(queries=(selected,))).pt_solver
    assert owned(s, K.MAP.value)
    assert read(s, "z").is_closed_exact() and observed(s, read(s, "z")) == {"17"}


def test_project_field_checked_independently_of_the_proposed_name(tmp_path):
    src = REGISTRY.replace('{"a": One()}', "One()").replace("self.add()", "pass")
    src = src.replace("self.data[name]", "self.data")
    q = ContractQuery("example.Store.pick", K.FIELD, "data", ("example.One",))
    good = run(tmp_path, src, FixpointPlan(queries=(q,))).pt_solver
    assert owned(good, K.FIELD.value)
    assert observed(good, read(good, "z")) == {"17"}
    wrong = ContractQuery("example.Store.pick", K.FIELD, "data", ("example.Two",))
    bad = run(tmp_path, src, FixpointPlan(queries=(wrong,))).pt_solver
    assert not owned(bad, K.FIELD.value)


@pytest.mark.parametrize("before,after", [
    ("self.add()", "alias = self.data\n        self.add()"),
    ("self.add()", "self.add()\n        external(self)"),
    ("self.add()", "self.add()\n        self.data[unknown] = Two()"),
    ("self.add()", "self.add()\n        self.data.update(other)"),
    ("self.add()", "if flag: self.add()"),
    ("z = obj", "expose(obj)\nz = obj"),
    ("z = obj", "obj.data['b'] = One()\nz = obj"),
    ("z = obj", "Store.pick = replacement\nz = obj"),
    ("z = obj", "setattr(obj,'pick', other)\nz = obj"),
    ("return self.data[name]", "self.data.clear()\n        return self.data[name]"),
    ("class Store:", "class Store:\n    def __getattr__(self, key): return other"),
    ("class Store:", "class Store:\n    def __new__(cls): return other"),
    ("obj.pick('b')", "obj.pick(unknown)"),
    ("def pick(self, name):", "@changing\n    def pick(self, name):"),
])
def test_never_close_an_unproved_receiver(tmp_path, before, after):
    assert before in REGISTRY
    s = run(tmp_path, REGISTRY.replace(before, after), MAP).pt_solver
    assert not owned(s, K.MAP.value)


@pytest.mark.parametrize("extra", ["leak(x)", "alias=x", "if flag: x.value = 23", "del x.value"])
def test_no_recency_across_unknown_effects(tmp_path, extra):
    bad = BOX.split("one =")[0] + extra + "\none=x.value\n"
    s = run(tmp_path, bad, POLICY).pt_solver
    assert not owned(s, "BuilderRecency")



def test_explicit_registration_in_the_fresh_prefix(tmp_path):
    src = REGISTRY.replace("self.add()", "pass").replace(
        "def add(self):", "def add(self, key, payload):"
    ).replace("self.data['b'] = Two()", "self.data[key] = payload")
    src = src.replace("z = obj", "obj.add('b', Two())\nz = obj")
    s = run(tmp_path, src, MAP).pt_solver
    assert owned(s, K.MAP.value)
    assert observed(s, read(s, "z")) == {"23"} and read(s, "z").is_closed_exact()
    src = src.replace("obj.add('b', Two())", "obj.add('b', Two())\nexpose(obj)")
    assert not owned(run(tmp_path, src, MAP).pt_solver, K.MAP.value)
