"""Class namespace copies and ambiguous protocol implementations carry distinct evidence."""

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from tests.soundness.test_verified_writeback import run


ALIASES = """class Base:
    def __str__(self):
        return 'msg'
    __unicode__ = __str__
    say = __unicode__
x = Base()
a = x.__unicode__()
b = x.say()
c = str(x)
class Rev:
    def __unicode__(self):
        return 'other'
    __str__ = __unicode__
d = str(Rev())
"""


def records(out):
    rows = TypeInferenceClient().extract_project_types(out, current=True)
    return {(r.lexical_scope, r.var_location): r for r in rows}


def pairs(out):
    return {(*canonical_call_pair(e.caller_scope, e.callee_qualname), e.provenance)
            for e in CallGraphClient().extract_call_graph(out, current=True)}


@pytest.mark.parametrize("refine", (False, True))
def test_class_suite_aliases_have_real_targets(tmp_path, refine):
    out = run(tmp_path, ALIASES, refine=refine)
    rec = records(out)
    for key in [("Base", "__unicode__"), ("Base", "say"), ("Rev", "__str__"),
                ("<module>", "x.say"), ("<module>", "x.__unicode__")]:
        assert rec[key].inferred_types == ("typing.Callable",)
        assert rec[key].has_open_boundary
    for name in ("Base.__str__", "Rev.__unicode__"):
        assert rec[name, "self"].inferred_types == ("example." + name.split(".")[0],)
        assert ("example", "example." + name, "Exact") in pairs(out)
    assert ("Base.__unicode__", "self") not in rec
    assert not any(t == "example.Base.__unicode__" for _, t, _ in pairs(out))


CONDITIONAL = """class Mix(object):
    if version:
        def __str__(self): return self.render()
    else:
        def __str__(self): return self.render().upper()
class Other(object):
    pass
class Actual(Other, Mix):
    def render(self): return "text"
x = Actual()
answer = str(x)
"""


@pytest.mark.parametrize("refine", (False, True))
def test_guarded_protocol_propagates_two_open_receivers(tmp_path, refine):
    out = run(tmp_path, CONDITIONAL, refine=refine)
    s = out.pt_solver
    arms = [u for u in s._scopes.values() if u.qualname == "example.Mix.__str__"]
    assert len(arms) == 2
    for fn in arms + [s._by_name["example.Actual.render"]]:
        value = s.get_slot_val(s._variable(fn, "self"))
        assert not value.v_exact and value.v_heur
        assert {out.intern.get_atom(a).class_qualname for a in value.v_heur} == {"example.Actual"}
        assert fn.scope_id in s._frames.active and fn.scope_id not in s._frames.clean
    record = records(out)["Actual.render", "self"]
    assert record.has_open_boundary and record.inferred_types == ("example.Actual",)
    expected = {
        ("example", "example.Mix.__str__", "HeuristicSeed"),
        ("example.Mix.__str__", "example.Actual.render", "HeuristicSeed"),
    }
    raw = {(e.caller_scope, e.callee_qualname, e.provenance) for e in s.call_edges()}
    for edges in (raw, pairs(out)):
        assert expected <= edges
        assert not any((a, b, "Exact") in edges for a, b, _ in expected)


@pytest.mark.parametrize("change", [
    ("class Other(object):", "class Other(object):\n    __str__ = constant"),
    ("def __str__(self): return self.render()", "@custom\n        def __str__(self): return self.render()"),
    ("answer = str(x)", "answer = str(x, 'utf8')"),
    ("answer = str(x)", "answer = str(opaque)"),
])
def test_no_branch_invention(tmp_path, change):
    out = run(tmp_path, CONDITIONAL.replace(*change))
    assert not any(e.callee_qualname == "example.Mix.__str__" for e in out.pt_solver.call_edges())


@pytest.mark.parametrize("extra", ("    say = 2", "    say = opaque"))
def test_alias_overwrite_suppresses_namespace_claim(tmp_path, extra):
    out = run(tmp_path, ALIASES.replace("x = Base()", extra + "\nx = Base()"))
    assert ("Base", "say") not in records(out)
