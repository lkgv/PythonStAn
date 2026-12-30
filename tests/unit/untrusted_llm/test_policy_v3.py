import ast
import json

import pytest
from scripts.v3.arms import configuration, solve

from pythonstan.tcb_core.gates.policy_v3 import admit_policy, unary_return
from pythonstan.tcb_core.protocols import PartitionStrategy
from pythonstan.untrusted_llm.schedule_v3 import Ticket, decode_roles, ident, role_jobs


def test_invalid_policy_cannot_add_an_atom():
    assert admit_policy({"v_exact": ["guessed"]}) == admit_policy("other")
    assert admit_policy("router").partition == PartitionStrategy.RECV_AND_CONST_KEY


def test_literal_sieve_does_not_assume_annotations_or_wrappers():
    for code in [
        "def f()->str: return x",
        "@wrapper\ndef f(): return 1",
        'def f():\n if unknown: return 1\n return "s"',
        "async def f(): return 1",
    ]:
        assert unary_return(ast.parse(code).body[0]) is None
    assert unary_return(ast.parse("def f(): return True").body[0]) == "bool"


def test_unary_removed_before_role_prompts():
    rows = [Ticket("m.f", 8, "other", "...", "int"), Ticket("m.g", 5, "router", "...", None)]
    [(block, _)] = role_jobs(rows)
    assert block == rows[1:]
    r = decode_roles(json.dumps({"roles": {ident("m.f"): "loop", ident("m.g"): "builder"}}), block)
    assert r == {"m.g": "builder"}
    assert not decode_roles('{"roles":42}', block)


def test_budget_matched_and_missing_avo_refused(tmp_path):
    assert configuration("B", 50).enable_local_refine is False
    for a in ("U", "H", "AVO"):
        assert configuration(a, 50).max_refinement_queries == 50
    with pytest.raises(ValueError):
        solve(tmp_path, "AVO")
