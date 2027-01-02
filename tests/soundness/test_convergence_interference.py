"""Native, source-only tests for class-scoped exact interference guards."""
from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

import pytest

from pythonstan.tcb_core.gates import interference_v31 as check, property_families_v31 as families
from pythonstan.tcb_core.gates.fixpoint_v31 import AdmittedContracts
from pythonstan.tcb_core.gates.recent_object_v31 import Refused
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import (
    EntryPointDiscoveryMode as Roots,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

SOURCE = """class Child:
    def run(self): return 1

class Base:
    def __init__(self):
        self._payload = Child()
    @property
    def payload(self):
        return self._payload

class Host(Base):
    def consume(self):
        return self.payload.run()

host = Host()
host.consume()
"""

OTHER = """class Other:
    def __init__(self):
        self._payload = 10

other = Other()
"""


def native(folder, text=SOURCE, *, modules=None, roots=Roots.MODULE_TOP_ONLY):
    """Use the actual parser and proof index of a settled native solve."""
    for name, src in {"subject.py": text, **(modules or {})}.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(src)
    seen = []
    original = AdmittedContracts.propagate

    def capture(checker):
        seen.append(checker.ctx)
        return original(checker)

    opts = PointerAnalysisOptions(
        fixpoint=FixpointPlan(independent_stages=True),
        entry_point_discovery=roots,
        separate_decorator_returns=True,
    )
    with patch.object(AdmittedContracts, "propagate", capture):
        out = DemandDrivenOrchestrator().run_project(
            str(folder), pointer_opts=opts, enable_local_refine=False,
        )
    assert seen and seen[-1].s is out.pt_solver
    assert out.pt_solver.settled_publication() and not out.pt_solver._budget_exhausted
    return seen[-1]


def path(ctx, name="subject.Host"):
    watch = {}
    seq = check.order(ctx, name, watch)
    check.member(ctx, seq, "payload", watch)
    return check.field(ctx, seq, "_payload", watch), watch


def test_read_only_guard_never_interns_or_trusts_the_caller(tmp_path):
    ctx = native(tmp_path)
    before = ctx.slots.slot_count(), ctx.slots.atom_count(), tuple(ctx.s._vals.items())
    seq = check.order(ctx, "subject.Host", {})
    assert seq == ("subject.Host", "subject.Base")
    store, watch = path(ctx)
    assert ctx.by_stmt[store.stmt_id][0].qualname == "subject.Base.__init__"
    assert check.field(ctx, seq, "_payload", {}, expected=store) is store
    with pytest.raises(Refused):
        check.field(ctx, seq, "_payload", {}, expected=replace(store))
    with pytest.raises(Refused):
        check.field(ctx, seq[:1], "_payload", {})
    with pytest.raises(Refused):
        check.member(ctx, seq[::-1], "payload", {})
    with pytest.raises(Refused):
        check.order(ctx, "absent.Host", {})
    assert any(ctx.slots.get_slot(s).kind is ids.SlotKind.TUPLE_IDX for s in watch)
    assert all(ctx.s.get_slot_val(s) == v and not v.v_heur for s, v in watch.items())
    assert before == (ctx.slots.slot_count(), ctx.slots.atom_count(), tuple(ctx.s._vals.items()))


def test_signed_c3_rejects_conflicting_native_base_after_publication(tmp_path):
    ctx = native(tmp_path)
    _, watch = path(ctx)
    slot = next(s for s in watch if ctx.slots.get_slot(s).kind is ids.SlotKind.TUPLE_IDX)
    alien = ctx.slots._atom_map[ids.AtomDescriptor(ids.AtomKind.CLASS, "subject.Child")]
    ctx.s.add_base_fact(slot, Value.from_exact_atom(alien))
    with pytest.raises(Refused):
        path(ctx)
    ctx.s.solve_to_fixpoint()
    assert ctx.s.settled_publication()
    with pytest.raises(Refused):
        path(ctx)


def test_signed_c3_left_to_right_precedence(tmp_path):
    src = SOURCE.replace("class Host(Base):", """class Left(Base): pass
class Right(Base): pass
class Host(Left, Right):""")
    ctx = native(tmp_path, src)
    assert check.order(ctx, "subject.Host", {}) == (
        "subject.Host", "subject.Left", "subject.Right", "subject.Base",
    )
    path(ctx)


@pytest.mark.parametrize("decl", [
    "class Host(Base, Base): pass",
    "class Host(Missing): pass",
    "class Host(transform(Base)): pass",
    "class Host(abc.Base): pass",
    "class Left(Base): pass\nclass Host(Base, Left): pass",
    "Base = fake\nclass Host(Base): pass",
    "class Host(Base):\n    def __getattribute__(self, key): return fake",
    "class Host(Base):\n    def __new__(cls): return replacement",
    "class Host(Base):\n    __slots__ = ('_payload',)",
    "class Host(Base):\n    def __setattr__(self, k, v): pass",
])
def test_unverified_bases_or_hooks(tmp_path, decl):
    ctx = native(tmp_path, SOURCE.split("class Host(")[0] + decl + "\n")
    with pytest.raises(Refused):
        path(ctx)


@pytest.mark.parametrize("before,base", [
    ("import abc\nimport six", "@six.add_metaclass(abc.ABCMeta)\nclass Base:"),
    ("from six import add_metaclass as join\nfrom abc import ABCMeta as Meta",
     "@join(Meta)\nclass Base:"),
    ("import abc as model", "class Base(metaclass=model.ABCMeta):"),
    ("from abc import ABCMeta as Meta", "class Base(metaclass=Meta):"),
    ("def retain(value): return value", "@retain\nclass Base:"),
])
def test_signed_ancestor_metaclass_or_identity(tmp_path, before, base):
    ctx = native(tmp_path, before + "\n" + SOURCE.replace("class Base:", base))
    path(ctx)


@pytest.mark.parametrize("before,base", [
    ("import abc\nimport six\nsix.add_metaclass = other",
     "@six.add_metaclass(abc.ABCMeta)\nclass Base:"),
    ("import abc\nimport six\nabc.ABCMeta = other",
     "@six.add_metaclass(abc.ABCMeta)\nclass Base:"),
    ("import abc\nimport six\nsix = other", "@six.add_metaclass(abc.ABCMeta)\nclass Base:"),
    ("import abc\nimport evil as six", "@six.add_metaclass(abc.ABCMeta)\nclass Base:"),
    ("from hostile import ABCMeta", "class Base(metaclass=ABCMeta):"),
    ("def retain(value): return replacement", "@retain\nclass Base:"),
    ("def retain(value):\n    value.payload = 0\n    return value", "@retain\nclass Base:"),
    ("def retain(value): return value\nretain = fake", "@retain\nclass Base:"),
    ("import abc\nimport six", "@six.add_metaclass(abc.ABCMeta, bad)\nclass Base:"),
])
def test_hostile_metaclass_or_decorator(tmp_path, before, base):
    ctx = native(tmp_path, before + "\n" + SOURCE.replace("class Base:", base))
    with pytest.raises(Refused):
        path(ctx)


def test_project_shadows_standard_metaclass_module(tmp_path):
    text = "import abc\n" + SOURCE.replace("class Base:", "class Base(metaclass=abc.ABCMeta):")
    ctx = native(tmp_path, text, modules={"abc.py": "class ABCMeta: pass\n"})
    with pytest.raises(Refused):
        path(ctx)


@pytest.mark.parametrize("qual,imports", [
    ("api.Base", "import foundation as api"),
    ("Parent", "from foundation import Base as Parent"),
    ("api.Parent", "import bridge as api"),
    ("Parent", "from bridge import Parent"),
    ("api.Parent", "import library as api"),
])
def test_qualified_and_explicitly_reexported_parent(tmp_path, qual, imports):
    modules = {
        "foundation.py": SOURCE.split("class Host")[0],
        "bridge.py": "from foundation import Base as Parent\n",
        "library/__init__.py": "from .types import Parent\n",
        "library/types.py": "from foundation import Base as Parent\n",
    }
    text = f"{imports}\nclass Host({qual}): pass\nhost = Host()\n"
    ctx = native(tmp_path, text, modules=modules)
    assert check.order(ctx, "subject.Host", {}) == ("subject.Host", "foundation.Base")
    path(ctx)


@pytest.mark.parametrize("change", [
    "Parent = external", "from elsewhere import *", "def __getattr__(key): return external",
])
def test_modified_reexport_is_not_a_signed_base(tmp_path, change):
    ctx = native(tmp_path, "import bridge as q\nclass Host(q.Parent): pass\n", modules={
        "foundation.py": SOURCE.split("class Host")[0],
        "bridge.py": "from foundation import Base as Parent\n" + change + "\n",
    })
    with pytest.raises(Refused):
        check.order(ctx, "subject.Host", {})


@pytest.mark.parametrize("extra", [
    "host._payload = 0",
    "Host.payload = replacement",
    "Host.__bases__ = (Child,)",
    "class Descendant(Host):\n    def touch(self): self._payload = None",
    "class Sibling(Base):\n    def touch(self): self._payload = None",
    OTHER + "class Both(Host, Other): pass",
    OTHER + "Alias = Other\nclass Both(Host, Alias): pass",
    OTHER + "class Extended(Other): pass\nclass Both(Base, Extended): pass",
    OTHER + "class Both(Host, unknown()): pass",
    OTHER + "Both = type('Both', (Host, Other), {})",
    "def reset(o): o._payload = Child()",
    "def reset(o): del o.payload",
    "def reset(o): o.__dict__['_payload'] = None",
    "def reset(o): vars(o)['_payload'] = None",
    "def reset(o): setattr(o, '_payload', None)",
    "def reset(o, k): setattr(o, k, None)",
    "def reset(o): object.__setattr__(o, '_payload', None)",
    "def reset(o): getattr(o, '__setattr__')('_payload', None)",
    "def reset(o): delattr(o, '_payload')",
    "from builtins import setattr as update\nupdate(host, '_payload', None)",
])
def test_competing_or_opaque_store(tmp_path, extra):
    ctx = native(tmp_path, SOURCE + extra + "\n")
    with pytest.raises(Refused):
        path(ctx)


def test_reexported_sides_of_common_diamond(tmp_path):
    ctx = native(tmp_path, SOURCE, modules={
        "separate.py": OTHER,
        "bridge.py": "from subject import Host as First\nfrom separate import Other as Second\n",
        "merge.py": "import bridge as b\nclass Both(b.First, b.Second): pass\n",
    })
    with pytest.raises(Refused):
        path(ctx)


@pytest.mark.parametrize("body", [
    "    _payload = descriptor()",
    "    @property\n    def _payload(self): return replacement",
    "    def __getattr__(self, key): return replacement",
])
def test_backing_field_cannot_be_intercepted(tmp_path, body):
    ctx = native(tmp_path, SOURCE.replace("class Host(Base):", "class Host(Base):\n" + body))
    with pytest.raises(Refused):
        path(ctx)


def test_remote_unknown_dynamic_writer_is_not_ignored(tmp_path):
    ctx = native(tmp_path, modules={"other.py": "def change(o): setattr(o, '_payload', 0)\n"})
    with pytest.raises(Refused):
        path(ctx)


def test_unrelated_module_class_and_attribute_do_not_block(tmp_path):
    ctx = native(tmp_path, modules={
        "other.py": OTHER.replace("Other", "Base") + """
def update(o):
    global Host
    Host = 4
    setattr(o, 'different', 0)
""",
    })
    store, watch = path(ctx)
    assert ctx.by_stmt[store.stmt_id][0].qualname == "subject.Base.__init__"
    writer = ctx.signed("other.Base.__init__")
    slot = families.existing_slot(ctx, writer, "self")
    assert slot in watch and watch[slot].v_exact and not watch[slot].omega_open


def test_open_competing_receiver_refuses_even_with_disjoint_nominal_atom(tmp_path):
    ctx = native(tmp_path, SOURCE + OTHER, roots=Roots.FRAMEWORK_AWARE_ROOTS)
    writer = ctx.signed("subject.Other.__init__")
    value = ctx.s.get_slot_val(families.existing_slot(ctx, writer, "self"))
    assert value.v_exact and value.omega_open
    with pytest.raises(Refused):
        path(ctx)


def test_late_open_port_revokes_disjointness(tmp_path):
    ctx = native(tmp_path, SOURCE + OTHER)
    _, watch = path(ctx)
    writer = ctx.signed("subject.Other.__init__")
    slot = families.existing_slot(ctx, writer, "self")
    assert slot in watch and not watch[slot].omega_open
    ctx.s.add_base_fact(slot, ctx.s._open(51))
    ctx.s.solve_to_fixpoint()
    assert ctx.s.get_slot_val(slot).omega_open
    with pytest.raises(Refused):
        path(ctx)


@pytest.mark.parametrize("snippet", [
    "self.__class__ = Host",
    "setattr(self, '__class__', Host)",
    "object.__setattr__(self, '__class__', Host)",
    "setattr(self, key, Host)",
    "self.__dict__ = host.__dict__",
])
def test_an_independent_writer_cannot_change_into_the_receiver(tmp_path, snippet):
    source = SOURCE + f"""class Other:
    def change(self, key):
        {snippet}
    def replace(self):
        self._payload = 0

other = Other()
other.change('__class__')
other.replace()
"""
    ctx = native(tmp_path, source)
    with pytest.raises(Refused):
        path(ctx)


@pytest.mark.parametrize("source", [
    "import builtins\nbuiltins.property = replacement",
    "from builtins import getattr as fetch\nfetch(host, '__setattr__')('_payload', 0)",
    "import builtins\nbuiltins.getattr(host, '__setattr__')('_payload', 0)",
    "lookup = getattr\nlookup(host, '__setattr__')('_payload', 0)",
])
def test_alias_or_replacement_of_reflective_builtin(tmp_path, source):
    ctx = native(tmp_path, SOURCE + source + "\n")
    with pytest.raises(Refused):
        path(ctx)


def test_star_imports_can_only_veto_a_common_descendant(tmp_path):
    ctx = native(tmp_path, modules={
        "other.py": OTHER,
        "merge.py": "from subject import *\nfrom other import *\nclass Both(Host, Other): pass\n",
    })
    with pytest.raises(Refused):
        path(ctx)


def test_same_attribute_on_a_different_module_is_separate(tmp_path):
    ctx = native(tmp_path, modules={
        "noise.py": "import remote\nremote.Host = None\n",
        "remote.py": "class Host: pass\n",
    })
    path(ctx)


@pytest.mark.parametrize("call", [
    "Other.write(self)", "alias = Other.write\n        alias(self)",
    "getattr(Other, 'write')(self)", "Other.write(unknown)",
])
def test_a_class_qualified_method_is_not_an_isolated_self_writer(tmp_path, call):
    ctx = native(tmp_path, SOURCE + f"""class Other:
    def write(self):
        self._payload = 0
    def launch(self):
        {call}

Other().launch()
""")
    with pytest.raises(Refused):
        path(ctx)


def test_unrelated_ordinary_bound_method_can_be_checked(tmp_path):
    ctx = native(tmp_path, SOURCE + """class Other:
    def write(self):
        self._payload = 0

Other().write()
""")
    path(ctx)


def test_new_unexplained_base_port_defeats_signed_c3(tmp_path):
    ctx = native(tmp_path)
    _, watch = path(ctx)
    slot = next(s for s in watch if ctx.slots.get_slot(s).kind is ids.SlotKind.TUPLE_IDX)
    ctx.s.add_base_fact(slot, ctx.s._open(300))
    ctx.s.solve_to_fixpoint()
    with pytest.raises(Refused):
        path(ctx)


@pytest.mark.parametrize("decl", [
    "class Base(metaclass=abc.ABCMeta):",
    "@six.add_metaclass(abc.ABCMeta)\nclass Base:",
])
def test_new_metaclass_or_decorator_target_defeats_identity(tmp_path, decl):
    source = "import abc\nimport six\n" + SOURCE.replace("class Base:", decl)
    ctx = native(tmp_path, source)
    _, watch = path(ctx)
    owner = ctx.signed("subject.Base")
    module, definition = ctx.class_nodes[owner.scope_id]
    key = definition.metaclass_var or definition.decorator_vars[0]
    slot = families.existing_slot(ctx, module, key)
    assert slot in watch
    alien = ctx.slots._atom_map[ids.AtomDescriptor(ids.AtomKind.CLASS, "subject.Child")]
    ctx.s.add_base_fact(slot, Value.from_exact_atom(alien))
    ctx.s.solve_to_fixpoint()
    with pytest.raises(Refused):
        path(ctx)


@pytest.mark.parametrize("expr", [
    "o.__dict__['_payload']",
    "vars(o)['_payload']",
    "setattr(o, 'ABCMeta', 0)",
])
def test_local_read_or_irrelevant_slot_has_no_interference(tmp_path, expr):
    ctx = native(tmp_path, SOURCE + f"def observe(o): return {expr}\n")
    path(ctx)


@pytest.mark.parametrize("key", ["__call__", "__prepare__", "mro"])
def test_metaclass_operation_replacement(tmp_path, key):
    source = "import abc\n" + SOURCE.replace("class Base:", "class Base(metaclass=abc.ABCMeta):")
    ctx = native(tmp_path, source + f"abc.ABCMeta.{key} = unknown\n")
    with pytest.raises(Refused):
        path(ctx)


def test_exact_api_never_discounts_an_open_adjacent_allocation(tmp_path):
    text = SOURCE + "class Other: pass\nother = Other()\nother._payload = 0\n"
    ctx = native(tmp_path, text, roots=Roots.FRAMEWORK_AWARE_ROOTS)
    slot = families.existing_slot(ctx, ctx.module["subject"], "other")
    assert ctx.s.get_slot_val(slot).omega_open
    with pytest.raises(Refused):
        path(ctx)


@pytest.mark.parametrize("dictionary", ["Other.__dict__", "vars(Other)"])
def test_direct_lookup_of_a_writer_is_an_unbound_reference(tmp_path, dictionary):
    source = SOURCE + f"""class Other:
    def change(self): self._payload = 0

{dictionary}['change'](host)
"""
    ctx = native(tmp_path, source)
    with pytest.raises(Refused):
        path(ctx)


def test_cached_descriptor_alias_still_depends_on_real_provider(tmp_path):
    prefix = "from functools import cached_property as cache\nimport functools\n"
    source = prefix + SOURCE.replace("@property", "@cache")
    source += "setattr(functools, 'cached_property', other)\n"
    ctx = native(tmp_path, source)
    with pytest.raises(Refused):
        path(ctx)
