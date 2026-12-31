"""Receiver closure must not raise the certainty of another argument or call."""
import pytest

from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from pythonstan.tcb_core.options import FixpointPlan
from tests.soundness.test_verified_writeback import run


SOURCE = """class Item:
    def _read(self, arg):
        return arg
v=Item()
r=v._read(3)
unrelated = unknown()
"""


def project(path, src, plan=FixpointPlan()):
    out = run(path, src, plan)
    records = TypeInferenceClient().extract_project_types(out, current=True)
    values = {
        row.var_location: row for row in records if row.lexical_scope == "Item._read"
    }
    return out.pt_solver, values


def test_private_method_can_prove_the_receiver_only(tmp_path):
    _, old = project(tmp_path, SOURCE, None)
    s, rows = project(tmp_path, SOURCE)
    uid = s._by_name["example.Item._read"].scope_id
    assert not s.is_all_callers_closed(uid)
    assert old["self"].has_open_boundary and not rows["self"].has_open_boundary
    assert rows["self"].inferred_types == ("example.Item",)
    assert rows["arg"].has_open_boundary


def test_arity_does_not_assume_a_bound_method_with_an_optional_second_argument(tmp_path):
    _, rows = project(tmp_path, SOURCE.replace("_read(self, arg)", "_read(self, arg=0)"))
    assert rows["self"].has_open_boundary


@pytest.mark.parametrize("extra", [
    "Item._read(fake, 4)",
    "other = Item._read",
    "expose(v._read)",
    "alias = getattr(Item, '_read')",
    "x = unknown._read(1)",
    "Item._read = replacement",
    "external(v._read)",
    "v._read(1,2)",
    "v._read(*unknown)",
    "v.__class__ = Other",
    "alias = getattr(Item, dynamic_name)",
    "external(Item)",
    "unbound = Item.__dict__[computed]",
    "unbound = v._read.__func__",
])
def test_unknown_uses_cannot_close_a_formal(tmp_path, extra):
    _, rows = project(tmp_path, SOURCE + extra + "\n")
    assert rows["self"].has_open_boundary


def test_reassigned_parameter_cannot_use_the_receiver_rule(tmp_path):
    _, rows = project(tmp_path, SOURCE.replace("return arg", "self = arg\n        return self"))
    assert rows["self"].has_open_boundary
