import ast
import json

import pytest

from pythonstan.clients_and_eval.withdraw_v31 import withdraw
from pythonstan.frontend.semantic_index_v31 import Lens, token_id
from pythonstan.tcb_core.gates.calls_v31 import admit, shape_matches
from pythonstan.untrusted_llm.investigate_v31 import Investigator


def sample(tmp_path):
    (tmp_path / "m.py").write_text("""
class B:
    def pick(self, k, *, code): return k
class C(B):
    def pick(self, k, *, code): return k+1
class Wrong:
    def pick(self): return 2
def setup(obj):
    obj.registry = C()
    return obj.registry
def query(val):
    return val.pick(3,code=2)
def known():
    return C().pick(3,code=2)
def uncertain(obj, kw):
    return obj.pick(3,**kw)
""")
    return Lens(tmp_path)


def test_known_shapes():
    args = ast.parse("def run(x,/, y=3,*, t,**kwargs): pass").body[0].args
    assert shape_matches(args, 1, ("t", "x"))
    assert not shape_matches(args, 0, ("t", "x"))
    assert not shape_matches(args, 1, ("x",))
    assert not shape_matches(args, 2, ("t", "y"))
    assert not shape_matches(args, 3, ("t",))
    assert not shape_matches(args, 1, ("t", "t"))
    assert shape_matches(args, 1, ("t", "y", "z"))


def test_bounded_lookups_and_stable_id(tmp_path):
    lens = sample(tmp_path)
    assert "return k" in lens.peek_symbol("m.C.pick")
    assert lens.find_attr_or_key_writers("registry")[0][0] == "m.setup"
    assert lens.find_subclasses_implementing("m.B", "pick") == ("m.C.pick",)
    inv = Investigator(lens, [])
    ticket = next(t for t in inv.collect() if t.site.host.name == "m.query")
    a = inv.prompt(ticket, "native")
    b = inv.prompt(ticket, "reverse")
    assert a[0] == b[0] and a[1] != b[1]
    assert inv.prompt(ticket, "canonical", True)[1]["content"].startswith(
        inv.prompt(ticket, "canonical", False)[1]["content"] + "\n"
    )
    assert inv.choose(ticket, json.dumps({"target": token_id("m.C.pick")}))[0] == "m.C.pick"
    assert inv.choose(ticket, '{"target":"m.Nope.pick"}')[0] is None


def test_symbol_shape_and_closed_shield(tmp_path):
    lens = sample(tmp_path)
    sites = {v.host.name: v for v in lens.calls.values() if v.requested == "pick"}
    a = sites["m.query"]
    v = admit(a, "m.C.pick", lens, ports=["legacy boundary"])
    assert v.accepted and v.support == "V_H" and "legacy boundary" in v.omega
    assert not admit(a, "m.Wrong.pick", lens).accepted
    assert not admit(a, "m.C.pick", lens, closed=True).accepted
    assert not admit(sites["m.uncertain"], "m.C.pick", lens).accepted
    assert not admit(sites["m.known"], "m.Wrong.pick", lens).accepted
    assert not admit(a, "m.Nonexistent.pick", lens).accepted
    assert not admit(a, "m.C.pick", sample(tmp_path)).accepted


def test_no_annotations(tmp_path):
    (tmp_path / "m.py").write_text("def f(x: str): return x")
    with pytest.raises(ValueError):
        Lens(tmp_path)


def test_negative_withdrawal_is_transitive_but_bounded():
    hazards = {"source": "opaque call"}
    assert withdraw({"dest", "other"}, hazards, [("source", "mid"), ("mid", "dest")], [], {}) == {
        "dest": "possible predecessor mid"
    }
    assert hazards == {"source": "opaque call"}


def test_native_aligns_whole_span_and_obeys_shield(tmp_path):
    from pythonstan.untrusted_llm.native_links_v31 import LinkedSeed, full_span

    lens = sample(tmp_path)
    nested = [site for site in lens.calls.values() if site.host.name == "m.known"]
    assert len(nested) == 2
    assert len({site.location for site in nested}) == 1
    assert len({site.site for site in nested}) == 2
    a = next(site for site in nested if site.requested == "pick")
    b = next(site for site in lens.calls.values() if site.host.name == "m.query")
    assert full_span("m.known", a.node) != full_span("m.known", a.node.func.value)
    linked = LinkedSeed(lens, [(a, "m.C.pick", False), (b, "m.B.pick", True)])
    assert linked.lookup == {full_span("m.known", a.node): "m:C.pick"}
    assert linked.stats["excluded closed shield"] == 1


def test_unknown_keys_cannot_escape_via_token(tmp_path):
    lens = sample(tmp_path)
    inv = Investigator(lens, [])
    ticket = next(t for t in inv.collect() if t.site.host.name == "m.query")
    assert inv.choose(ticket, json.dumps({"target": token_id("m.Wrong.pick")}))[0] is None
    assert inv.choose(ticket, '{"target": []}')[0] is None
    assert inv.choose(ticket, "null")[0] is None
    assert inv.choose(ticket, '{"target": ""}')[1] == "abstain"


def test_spelling_and_identity_are_distinct():
    from pythonstan.untrusted_llm.native_links_v31 import spellings

    class Symbols:
        def __init__(self, table):
            self.resolve_qualname = table.get

    a, b = "pkg:f", "src.pkg:f"
    assert spellings(Symbols({a: 0, b: 0}), a) == ([a, b], True)
    assert spellings(Symbols({a: 0, b: 1}), a) == ([a, b], False)
    assert spellings(Symbols({b: 7}), a) == ([b], False)
    assert spellings(Symbols({}), a) == ([], False)
