"""Hierarchy separation, scope-local reflection and closed-envelope boundaries."""
import pytest

from pythonstan.tcb_core.options import ContractKind as K, ContractQuery, FixpointPlan
from tests.soundness import test_class_sets as envelopes
from tests.soundness.test_initialized_member import CACHED, ask, observed
from tests.soundness.test_property_call import TARGET, run
from tests.soundness.test_s2r_property import joint
from tests.soundness.test_s6c_positive import only
from tests.soundness.test_verified_writeback import owned, read, run as native

UNRELATED = """
class Origin: pass
class Another(Origin):
    def __init__(self):
        self._part = 0
Another()
"""


@pytest.mark.parametrize("extra", [
    UNRELATED,
    "\nclass Other: pass\nclass Child(Other): pass\nx = Child()\nx._part = 1\n",
    "\nclass Helper:\n    def noise(self): self.__dict__['scratch'] = 1\n",
    "\nclass Helper:\n    def noise(self): self.__dict__['tune'] = 1\n",
    "\ndef unrelated():\n    global count\n    count = 0\n",
    "\nclass Helper:\n    def noise(self, key): setattr(self, key, 0)\n",
])
def test_independent_hierarchy_does_not_veto_another_chain(tmp_path, extra):
    only(CACHED + extra, tmp_path)


@pytest.mark.parametrize("extra", [
    UNRELATED.replace("Another(Origin)", "Another(Cabinet)"),
    UNRELATED.replace("Another(Origin)", "Another(Unknown)"),
    UNRELATED + "class Shares(Cabinet, Another): pass\n",
    "\nclass Other:\n    def noise(self): self._part = 0\nOther.noise(Cabinet())\n",
    "\nclass Other:\n    def noise(self, alias): alias.__dict__['tune'] = 0\n",
    "\nclass Other:\n    def noise(self, key): setattr(Speaker, key, 0)\n",
    "\nclass Other:\n    def noise(self): del Speaker.tune\n",
    "\ndef replace():\n    global Speaker\n    Speaker = 0\n",
    "\nref = Speaker\nref.__dict__['tune'] = fake\n",
])
def test_hierarchy_overlap_or_unaccounted_mutation(tmp_path, extra):
    code = CACHED + extra
    assert not observed(run(tmp_path, code, False, ask(code)))


@pytest.mark.parametrize("header,clazz", [
    ("from abc import ABCMeta", "class Speaker(metaclass=ABCMeta):"),
    ("import abc", "class Speaker(metaclass=abc.ABCMeta):"),
    ("from abc import ABCMeta as Meta", "class Speaker(metaclass=Meta):"),
    ("def keep(cls): return cls", "@keep\nclass Speaker:"),
    ("from typing import final", "@final\nclass Speaker:"),
])
def test_identity_or_standard_metaclass_does_not_erase_method(tmp_path, header, clazz):
    code = header + "\n" + CACHED.replace("class Speaker:", clazz)
    only(code, tmp_path)


@pytest.mark.parametrize("header,clazz", [
    ("from substitute import ABCMeta", "class Speaker(metaclass=ABCMeta):"),
    ("import abc\nabc.ABCMeta = replacement", "class Speaker(metaclass=abc.ABCMeta):"),
    ("def keep(cls): return replaced", "@keep\nclass Speaker:"),
    ("def keep(cls):\n    cls.tune = other\n    return cls", "@keep\nclass Speaker:"),
    ("def keep(cls): return cls\nkeep = other", "@keep\nclass Speaker:"),
    ("from typing import final\nfinal = fake", "@final\nclass Speaker:"),
])
def test_do_not_trust_lookalike_metaclasses_or_class_replacement(tmp_path, header, clazz):
    code = header + "\n" + CACHED.replace("class Speaker:", clazz)
    assert not observed(run(tmp_path, code, False, ask(code)))


@pytest.mark.parametrize("alias", ["parts", "library"])
def test_qualified_base_uses_real_module_binding(tmp_path, alias):
    (tmp_path / "parts.py").write_text("class Parent: pass\n")
    src = f"import parts as {alias}\n" + CACHED.replace("class Speaker:", f"class Speaker({alias}.Parent):")
    only(src, tmp_path)
    broken = src.replace("class Speaker(", f"{alias} = fake\nclass Speaker(")
    assert not observed(run(tmp_path, broken, False, ask(broken)))


def test_missing_external_row_only_licenses_a_leaf_positive(tmp_path):
    code = "from external_api import UnknownBase\n" + CACHED.replace("class Speaker:", "class Speaker(UnknownBase):")
    out, cert = only(code, tmp_path)
    assert out.pt_solver.contracts.owned[cert].write.open_dispatch
    assert joint(out) == {TARGET}
    src = code.replace("def tune(self, channel)", "def other(self, channel)")
    assert not observed(run(tmp_path, src, False, ask(src)))


def test_qualified_base_closed_envelope_and_retraction(tmp_path):
    (tmp_path / "roots.py").write_text("class Root: pass\n")
    body = "import roots\n" + envelopes.CODE.replace("class Base:", "class Base(roots.Root):")
    body += "\nclass Separate:\n    def reset(self): self.__dict__['memo'] = 0\n"
    s = envelopes.checked(tmp_path, body)
    claims = tuple(owned(s, K.ENVELOPE.value))
    assert len(claims) == 2 and read(s, "y").is_closed_exact()
    for claim in claims:
        if claim.ident in s.contracts.owned:
            s.invalidate_certificate(claim.ident)
    assert read(s, "y").omega_open


FIELD = """class Leaf:
    def f(self): return 3
class Parent:
    def __init__(self):
        self.component = Leaf()
    def read(self):
        return self.component
class Child(Parent):
    pass
inst = Child()
value = inst.read()
"""
Q = ContractQuery("example.Parent.read", K.FIELD, "component", ("example.Leaf",))


def test_fresh_read_inherited_member_has_complete_path(tmp_path):
    s = native(tmp_path, FIELD, FixpointPlan(queries=(Q,))).pt_solver
    claims = tuple(owned(s, K.FIELD.value))
    assert len(claims) == 1 and read(s, "value").is_closed_exact()
    s.invalidate_certificate(claims[0].ident)
    assert read(s, "value").omega_open


@pytest.mark.parametrize("extra", [
    "    component = external_descriptor", "    def __getattr__(self, name): return fake",
    "    def __setattr__(self, key, val): pass", "    def __new__(cls): return other",
])
def test_no_closed_envelope_with_an_intercepting_subclass(tmp_path, extra):
    bad = FIELD.replace("    pass\ninst", extra + "\ninst")
    s = native(tmp_path, bad, FixpointPlan(queries=(Q,))).pt_solver
    assert not owned(s, K.FIELD.value)



CLONE = """
class Base: pass
class Wrapper(Base):
    def clone(self):
        fresh = object.__new__(self.__class__)
        fresh.__dict__.update(self.__dict__)
        return fresh
"""


@pytest.mark.parametrize("extra", [
    CLONE,
    UNRELATED.replace("Another(Origin)", "Another(Origin, metaclass=ABCMeta)").replace(
        "class Origin", "from abc import ABCMeta\nclass Origin"),
    UNRELATED.replace("class Another", "from typing import final\n@final\nclass Another"),
    UNRELATED.replace("_part", "part"),
])
def test_disjoint_metadata_does_not_block_a_field(tmp_path, extra):
    only(CACHED + extra, tmp_path)


@pytest.mark.parametrize("extra", [
    CLONE.replace("Wrapper(Base)", "Wrapper(Cabinet)"),
    CLONE.replace("object.__new__(self.__class__)", "other"),
    CLONE.replace("def clone(self):", "def clone(self, object):"),
    CLONE.replace("return fresh", "fresh.__dict__['tune'] = fake\n        return fresh"),
    CLONE + "Wrapper.clone(Cabinet())\n",
    CLONE + "\n    def silence(self):\n        def overwrite(self): self.__dict__['tune'] = fake\n",
])
def test_shallow_copy_exception_is_local_and_lexical(tmp_path, extra):
    code = CACHED + extra
    assert not observed(run(tmp_path, code, False, ask(code)))
