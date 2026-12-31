"""The callee must receive the pre-decoration object, never its own output."""
from __future__ import annotations

import pytest

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.constraints_decorators import decorator_stage
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import FixpointPlan
from tests.soundness.test_verified_dispatch import report, solve

FACTORY = """def metadata(**fields):
    def assign(func):
        for k,v in fields.items():
            setattr(func,k,v)
        return func
    return assign

@metadata(topic='news')
def archive(x):
    return x

def entry():
    return archive("item")
"""
REGISTRY = """ROUTES = {}
def install(namespace):
    def register(handler):
        ROUTES[namespace + handler.__name__] = handler
        return handler
    return register

@install("asset.")
def archive(item):
    return item

def entry():
    return archive(1)
"""
IDENTITY = """def leave(item):
    return item
"""
REPLACE = """def alternative(item):
    return item + 7

def adapt(original):
    return alternative
"""
WRAPPER = """def adapt(original):
    def dispatch(item):
        return 15
    return dispatch
"""
TAIL = """def archive(item):
    return item

def entry():
    return archive(3)
"""


def targets(out, scope="example.entry"):
    raw, exported, _ = report(out)
    return tuple({callee for caller, callee, _ in group if caller == scope}
                 for group in (raw, exported))


def slots(s, name):
    lookup = s._intern
    return [(lookup.get_slot(k), s.get_slot_val(k)) for k in range(lookup.slot_count())
            if lookup.get_slot(k).key_label == name and not lookup.get_slot(k).version_tag]


def stage(s, label, index):
    unit, = [u for u in s._scopes.values() if u.qualname == "example"]
    definition, = [st for st in unit.stmts if isinstance(st, ir.IRFuncDef) and st.target_var == label]
    role = decorator_stage(definition.stmt_id, index)
    (_, val), = slots(s, role)
    return {s._intern.get_atom(ids.AtomId(i)).qualname for i in val.v_exact}


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("rules", [None, FixpointPlan()])
@pytest.mark.parametrize("src", [FACTORY, REGISTRY, IDENTITY + "@leave\n" + TAIL])
def test_identity_through_actual_parameter(tmp_path, local, rules, src):
    out = solve(tmp_path, src, rules, local)
    assert all(names == {"example.archive"} for names in targets(out))
    assert stage(out.pt_solver, "archive", 0) == {"example.archive"}
    # The external name may denote a rebound module variable. Its spelling is
    # insufficient for returning a function identity.
    atom = out.sym_index.resolve_qualname("example.archive")
    assert out.intern.get_atom(atom).kind is ids.AtomKind.INSTANCE
    assert any(v.omega_open for _, v in slots(out.pt_solver, "archive")) or "leave" in src


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("src,target", [
    (REPLACE, "example.alternative"),
    (WRAPPER, "example.adapt.<locals>.dispatch"),
])
def test_replacement_not_relabelled_as_identity(tmp_path, local, src, target):
    out = solve(tmp_path, src + "@adapt\n" + TAIL, FixpointPlan(), local)
    assert stage(out.pt_solver, "archive", 0) == {"example.archive"}
    for names in targets(out):
        assert target in names and "example.archive" not in names


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("layers,middle", [
    ("@leave\n@adapt\n", "example.alternative"),
    ("@adapt\n@leave\n", "example.archive"),
])
def test_intermediate_stage_obeys_evaluation_order(tmp_path, local, layers, middle):
    out = solve(tmp_path, IDENTITY + REPLACE + layers + TAIL, FixpointPlan(), local)
    assert stage(out.pt_solver, "archive", 0) == {"example.archive"}
    assert stage(out.pt_solver, "archive", 1) == {middle}
    assert all(names == {"example.alternative"} for names in targets(out))


def test_open_replacement_does_not_grant_identity(tmp_path):
    src = "def adapt(original):\n    return foreign(original)\n@adapt\n" + TAIL
    out = solve(tmp_path, src, FixpointPlan(), False)
    assert all("example.archive" not in names for names in targets(out))
    assert any(v.omega_open for _, v in slots(out.pt_solver, "archive"))


def test_labels_are_distinct_for_private_steps_and_functions(tmp_path):
    src = IDENTITY + "@leave\ndef before(x):\n    return x\n@leave\n" + TAIL
    out = solve(tmp_path, src, FixpointPlan(), False)
    for name in ("before", "archive"):
        assert stage(out.pt_solver, name, 0) == {"example." + name}
    assert decorator_stage(1, 23) != decorator_stage(12, 3)


def test_same_spelling_across_scopes(tmp_path):
    (tmp_path / "other.py").write_text(IDENTITY + "@leave\n" + TAIL)
    out = solve(tmp_path, IDENTITY + "@leave\n" + TAIL, FixpointPlan(), True)
    for module in ("other", "example"):
        assert all(names == {module + ".archive"} for names in targets(out, module + ".entry"))
