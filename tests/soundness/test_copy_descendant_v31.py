"""A local class is a possible descendant even when the lens has no module-level key."""

from __future__ import annotations

import pytest
from tests.soundness.test_convergence_interference import native

from pythonstan.tcb_core.gates import (
    copy_descendant_v31 as lexical,
    fresh_local_copy_v31 as copies,
    property_families_v31 as families,
    property_guard_v31 as guard,
)
from pythonstan.tcb_core.gates.recent_object_v31 import Refused

MODEL = """class Cloneable:
    def duplicate(self):
        other = object.__new__(self.__class__)
        other.__dict__.update(self.__dict__)
        return other

class Service:
    def make(self):
        return Product(self)

class Product:
    def __init__(self, arg):
        self.state = arg
"""

CLIENT = """from subject import Cloneable
def entered(look):
    class Nested(Cloneable):
        def get(self):
            return look()
    return [Nested() for _ in range(2)]
"""


def local(ctx):
    family = families.descendants(ctx, "subject.Cloneable")
    (child,) = family
    watch = {}
    entity = lexical.local(ctx, child, "subject.Cloneable", watch)
    with guard.sweep(ctx):
        copies.check(ctx, ("subject.Service",), "make", watch)
    return entity, watch


def test_use_a_signed_single_base_and_watch_its_import(tmp_path):
    ctx = native(tmp_path, MODEL, modules={"caller.py": CLIENT})
    subject, inputs = local(ctx)
    assert subject.qualname == "caller.entered.<locals>.Nested"
    slot = families.existing_slot(ctx, ctx.module["caller"], "Cloneable")
    assert inputs[slot] == ctx.s.get_slot_val(slot)
    ctx.residuals = frozenset({"caller"})
    with pytest.raises(Refused):
        local(ctx)


@pytest.mark.parametrize(
    "edit",
    [
        ("class Nested(Cloneable):", "class Nested(Cloneable, object):"),
        ("class Nested(Cloneable):", "class Nested(Cloneable, metaclass=meta):"),
        ("class Nested", "@decorate\n    class Nested"),
        ("def get(self):", "def __getattribute__(self, key):"),
        ("def get(self):", "@property\n        def __dict__(self):"),
        ("def get(self):", "__class__ = fake\n        def get(self):"),
        ("def entered(look):", "def entered(look, Cloneable):"),
        ("return [Nested()", "alias = Nested\n    return [Nested()"),
        ("return [Nested()", "class Other(Nested): pass\n    return [Nested()"),
        ("return [Nested()", "return [Nested.__new__()"),
    ],
)
def test_local_class_has_no_syntactic_exemption(tmp_path, edit):
    ctx = native(tmp_path, MODEL, modules={"caller.py": CLIENT.replace(*edit)})
    with pytest.raises(Refused):
        local(ctx)


def test_literal_type_constructor_never_substitutes_for_signed_class(tmp_path):
    ctx = native(
        tmp_path,
        MODEL,
        modules={
            "caller.py": "from subject import Cloneable\nK = type('Other', (Cloneable,), {})\n"
        },
    )
    with pytest.raises(Refused):
        local(ctx)
