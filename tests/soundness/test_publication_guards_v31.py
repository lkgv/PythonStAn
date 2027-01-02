"""Projection must justify every closed arm without changing any solver facts."""
import pytest
from tests.soundness.test_verified_writeback import run

from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient


def project(tmp_path, source):
    out = run(tmp_path, source)
    snap = out.pt_solver.settled_publication()
    facts = out.pt_solver.call_edges()
    client = TypeInferenceClient()
    rows = client.extract_project_types(out, current=True)
    assert rows == client.extract_project_types(out, current=True)
    assert snap is out.pt_solver.settled_publication()
    assert facts == out.pt_solver.call_edges()
    return {(r.lexical_scope, r.var_location): r for r in rows if r.module == "example"}


@pytest.mark.parametrize("handler, include", [
    ("pass", True), ("return 3", False), ("raise", False),
    ("if x: return 7", True),
])
def test_handled_exception_can_complete_normally(tmp_path, handler, include):
    rows = project(tmp_path, f"""def read(x):
    try:
        external(x)
        return 1
    except ValueError:
        {handler}
read(3)
""")
    row = rows["read", "<return>"]
    assert "builtins.int" in row.inferred_types
    assert ("NoneType" in row.inferred_types) == include


def test_unhandled_exception_does_not_rejoin(tmp_path):
    rows = project(tmp_path, """def read(x):
    external(x)
    return 1
read(3)
""")
    assert rows["read", "<return>"].inferred_types == ("builtins.int",)


def test_generator_resume_can_fall_through_but_explicit_return_does_not(tmp_path):
    rows = project(tmp_path, """def walk():
    yield 3
def emit():
    yield 3
    return "done"
list(walk())
list(emit())
""")
    assert "NoneType" in rows["walk", "<return>"].inferred_types
    assert rows["emit", "<return>"].inferred_types == ("builtins.str",)


def test_mixed_assignment_retains_known_arm_and_marks_open(tmp_path):
    rows = project(tmp_path, """def make(obj, flag):
    result = None
    if flag:
        result = obj.callback
    def saved():
        return result
    return saved
""")
    row = rows["make", "result"]
    assert "NoneType" in row.inferred_types and row.has_open_boundary
    assert rows["make.<locals>.saved", "result"].has_open_boundary


def test_known_local_join_stays_closed(tmp_path):
    rows = project(tmp_path, """def pick(x):
    answer = None
    if x:
        answer = "ok"
    return answer
pick(True)
""")
    row = rows["pick", "answer"]
    assert set(row.inferred_types) == {"NoneType", "builtins.str"} and not row.has_open_boundary


def test_captured_formal_does_not_gain_a_caller_proof(tmp_path):
    rows = project(tmp_path, """def factory(items):
    items = items or (1, 2)
    def extract():
        return items
    escape(extract)
    return extract
escape(factory)
factory((1,))
""")
    assert rows["factory", "items"].has_open_boundary
    assert rows["factory.<locals>.extract", "items"].has_open_boundary
    assert rows["factory.<locals>.extract", "<return>"].has_open_boundary


def test_late_import_and_its_aliases_stay_open_across_capture(tmp_path):
    (tmp_path / "part.py").write_text("def hook(): return 1\n")
    rows = project(tmp_path, """def delayed():
    import part
    alias = part.hook
    def use():
        return alias
    return use
delayed()()
""")
    for key in [("delayed", "part"), ("delayed", "alias"), ("delayed.<locals>.use", "alias"),
                ("delayed.<locals>.use", "<return>")]:
        assert rows[key].has_open_boundary
    assert "typing.Callable" in rows["delayed.<locals>.use", "alias"].inferred_types


def test_direct_local_from_import_preserves_identity_as_a_possibility(tmp_path):
    (tmp_path / "part.py").write_text("class Builder: pass\n")
    rows = project(tmp_path, """def call():
    from part import Builder
    return Builder
alias = call()
""")
    for key in [("call", "Builder"), ("call", "<return>"), ("<module>", "alias")]:
        row = rows[key]
        assert row.has_open_boundary and "builtins.type[part.Builder]" in row.inferred_types


def test_plain_and_custom_inherited_metaclasses(tmp_path):
    rows = project(tmp_path, """class Root: pass
class Meta(type): pass
class Custom(metaclass=Meta): pass
def install():
    class Derived(Custom): pass
    class Plain(Root): pass
    return Derived, Plain
install()
""")
    assert rows["install", "Derived"].has_open_boundary
    assert rows["<module>", "Custom"].has_open_boundary
    assert not rows["install", "Plain"].has_open_boundary


def test_dynamic_base_lacks_metaclass_evidence(tmp_path):
    rows = project(tmp_path, """def make(base):
    class Result(base): pass
    return Result
escape(make)
""")
    assert rows["make", "Result"].has_open_boundary
