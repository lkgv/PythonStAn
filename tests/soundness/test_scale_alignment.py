"""Prospective display matching and exact physical child-scope identity."""
import ast
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.physical_call_v31 import lexical_calls, source_host
from pythonstan.untrusted_llm.native_links_v31 import full_span, owners
from pythonstan.untrusted_llm.response_display_v31 import exact_display

CHOICE = "suite.C.take(self, x)"
MENU = (("ID1", CHOICE), ("ID2", "suite.C.one(self)"))


def reply(value, **more):
    return dict(dict(content=json.dumps({"target": value}), status="ok", finish_reason="stop"), **more)


def test_raw_decision_survives_normalization():
    r = reply([CHOICE, "ID2"])
    amended, changed = exact_display(r, MENU)
    assert r == reply([CHOICE, "ID2"]) and changed == 1
    assert json.loads(amended["content"]) == {"target": ["ID1", "ID2"]}
    assert exact_display(amended, MENU) == (amended, 0)


@pytest.mark.parametrize("r,menu", [
    (reply([CHOICE], finish_reason="length"), MENU), (reply([CHOICE], status="failed"), MENU),
    (reply([CHOICE]), MENU + (("Z", CHOICE),)), (reply([CHOICE]), MENU + (("ID1", "x"),)),
    (reply([CHOICE]), MENU + (("bad",),)), (reply([CHOICE]), MENU[:-2]),
    (reply([CHOICE + "..."]), [["ID", CHOICE + "..."]]),
    (reply([CHOICE + "…"]), [["ID", CHOICE + "…"]]),
    (reply([CHOICE + " "]), MENU), (reply(CHOICE), MENU), (reply([1]), MENU),
    (reply([CHOICE] * 4), MENU), (reply(["suite.C"]), [["X", "suite.C"]]),
    (reply([CHOICE], content='{"target":["x"],"target":["y"]}'), MENU),
    (reply("NO_VALID_TARGET"), MENU),
])
def test_no_guessing(r, menu):
    assert exact_display(r, menu) == (r, 0)


def frontend(expression):
    text = f"def build(seq, arg, key, view):\n    result = {expression}\n    return result\n"
    tree = ast.parse(text)
    node, = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    irs, _ = IRAndCFGBuilder().build_module("demo.py", "demo", text,
                                           TACLoweringPass().lower_module(ast.parse(text)))
    return node, {scope.scope_id: scope for scope in irs}


@pytest.mark.parametrize("source", [
    "(v.take() for v in seq)", "(v.take(arg, key) for v in seq)",
    "(view[key] == arg.fetch(key, 1) for key in seq)",
    "[v.take(arg) for v in seq]",
])
def test_child_call_is_lookup_only(source):
    node, units = frontend(source)
    host, child, call = next((u, v, c) for u, v, c in lexical_calls(units)
                             if isinstance(c, ir.IRCallStmt) and v.is_comprehension)
    assert child is not host and host.qualname == "demo.build"
    symbols = SimpleNamespace(scope_ids_in_project=lambda: tuple(units), get_scope_unit=units.get)
    matches = owners(symbols, {call.stmt_id})
    assert matches[full_span(host.qualname, node)] == [(child.qualname, call.stmt_id)]
    assert not owners(symbols, set())
    assert source_host(child, {}) is child
    for comp in ("<genexpr>", "<listcomp>", "<dictcomp>", "<setcomp>"):
        synthetic = replace(child, qualname=host.qualname + ".<locals>." + comp)
        assert source_host(synthetic, units) is host
    for change in (dict(file_path="other.py"), dict(module_qualname="x"),
                   dict(parent_scope_id=child.scope_id), dict(is_comprehension=False)):
        bad = replace(child, **change)
        assert source_host(bad, units) is bad
    if source.startswith("("):
        assert any(isinstance(t, ir.IRCallStmt) and t.generator_body == child.scope_id
                   for t in host.stmts)
        assert all(st.stmt_id != call.stmt_id for st in host.stmts)
