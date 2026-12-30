import json

import pytest

from pythonstan.frontend.config_cues_v31 import cues
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.reflect_v31 import check
from pythonstan.untrusted_llm.dispatch_v31 import Dynamics, tokens
from pythonstan.untrusted_llm.entry_prompt_v31 import closure, prompt, structure


def setup(tmp_path, protected=False):
    (tmp_path / "m.py").write_text("""
from operator import methodcaller
class A:
    def perform(self,x): return 10
class BDecoy:
    def perform(self,x): return -1
class Bad:
    def perform(self): return 2
def invoke(obj):
    return methodcaller("perform", 3)(obj)
def start():
    return invoke(A())
""")
    (tmp_path / "deploy.toml").write_text(
        '# obsolete "m:Bad"\\nroute="m:A"\\n'.replace("\\n", "\n")
    )
    lens = Lens(tmp_path)
    target = next(c for c in lens.calls.values() if c.kind == "operator")
    n = target.node
    meta = dict(
        scope=target.host.name,
        line=n.lineno,
        col=n.col_offset,
        endline=n.end_lineno,
        endcol=n.end_col_offset,
        open=True,
        protected=protected,
    )
    engine = Dynamics(lens, cues(tmp_path.iterdir()), [], [meta])
    return engine, target


def test_full_span_and_arity(tmp_path):
    engine, site = setup(tmp_path)
    assert len(engine.cues) == 1 and engine.cues[0].value == "m:A"
    p = engine.opportunities()[0]
    assert p.choices == ("m.A.perform", "m.BDecoy.perform")
    assert structure(engine, p) == p.named == ("m.A.perform",)
    res = check(site, "m.A.perform", engine.lens, engine.cues, ports=("dependency",))
    assert res.accepted and res.support == "V_H" and "dependency" in res.omega
    assert not check(site, "m.Bad.perform", engine.lens, engine.cues).accepted
    assert not check(site, "m.Missing.perform", engine.lens, engine.cues).accepted
    assert not check(site, "m.A.perform", engine.lens, engine.cues, closed=True).accepted
    assert not setup(tmp_path, True)[0].opportunities()


def test_anon_and_model_untrusted(tmp_path):
    engine, _ = setup(tmp_path)
    p = engine.opportunities()[0]
    old = engine.prompt(p)
    full = prompt(engine, p, "m.start")
    assert "QUERY_SITE(" in full[1]["content"]
    assert "decoy" not in json.dumps(full).lower() and "-1" not in full[1]["content"]
    assert engine.prompt(p) == old
    assert prompt(engine, p, "m.start") == full
    v = next(iter(tokens(p.choices)))
    assert engine.choose(p, json.dumps({"picks": [v]})) == (p.choices[:1], "heuristic")
    for data in ("not json", '{"picks":[12]}', '{"picks":["arbitrary"]}', '{"picks":"x"}', "{}"):
        assert engine.choose(p, data)[0] == ()
    assert engine.choose(p, '{"picks":[]}') == ((), "abstain")


def test_ephemeral_selector_keeps_base_edges():
    graph = {("root", "load"), ("outside", "z")}
    extras = {("load", "apply"), ("apply", "emit"), ("z", "should_not_enter")}
    assert closure(graph, "root", extras) == graph | {("load", "apply"), ("apply", "emit")}
    assert graph == {("root", "load"), ("outside", "z")}


@pytest.mark.parametrize("text", ["!!python/object:os.system {}", "a: &r [*r]", "f: !call 0"])
def test_yaml_is_data_only(tmp_path, text):
    p = tmp_path / "m.yaml"
    p.write_text(text)
    assert not cues([p])


def test_symbol_alias_needs_real_import(tmp_path):
    engine, site = setup(tmp_path)
    engine.lens.imports["m"].clear()
    assert not check(site, "m.A.perform", engine.lens, engine.cues).accepted


def test_reflective_function_needs_bound_assignment_and_config(tmp_path):
    (tmp_path / "m.py").write_text("""
def store(x): return x
def run():
    callback = lookup()
    return callback(3)
""")
    (tmp_path / "settings.json").write_text('{"route":"m:store"}')
    index = Lens(tmp_path)
    site = next(c for c in index.calls.values() if c.requested == "callback")
    assert check(site, "m.store", index, cues(tmp_path.iterdir())).accepted
    assert not check(site, "m.store", index, ()).accepted
