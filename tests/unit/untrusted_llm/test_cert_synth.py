"""Check zero-token loop preflight, proof-guided certificate repair, and project caps."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from tests.fixtures.contract_mocks import StubSymbolIndexView

from pythonstan.graph.cfg_model import BlockId, ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.gates.inductive_proof_gate import InductiveProofGate
from pythonstan.tcb_core.ir_nodes import (
    IRCallStmt,
    IRGoto,
    IRScopeUnit,
    IRStoreSubscr,
    IRYieldStmt,
    ScopeKind,
)
from pythonstan.tcb_core.ir_ops import IRYieldFromStmt
from pythonstan.tcb_core.lattice.intern_table import (
    INT_TOP_ID,
    AtomDescriptor,
    AtomKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.interproc_loop_bridge import is_loop_eligible_for_certsynth
from pythonstan.tcb_core.local_refine.local_state import AllocCount, FieldSlotKey, LocalExecState
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.tcb_core.protocols import GatedLoopSummarizer, LeakageSlotDiff, RelInvProposal
from pythonstan.untrusted_llm.budget_and_cache import (
    DeterministicMockLLMClient,
    LLMProviderClient,
    LLMRequest,
    LLMResponse,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)
from pythonstan.untrusted_llm.cert_synth import (
    CertSynthAgent,
    build_certsynth_prompt,
    format_repair_feedback_prompt,
)
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet


class _Recording:
    def __init__(self, client: LLMProviderClient) -> None:
        self.client = client
        self.requests: list[LLMRequest] = []

    def complete(self, req: LLMRequest) -> LLMResponse:
        self.requests.append(req)
        return self.client.complete(req)


def _scope() -> IRScopeUnit:
    return IRScopeUnit(
        ScopeId(1),
        None,
        ScopeKind.FUNCTION,
        "transfer",
        "window",
        "window.py",
        None,
        (IRStoreSubscr(StmtId(1), SourceSpan("window.py", 2, 4), "d", "name", "item"),),
        frozenset({"d", "src", "name", "item"}),
        frozenset(),
        (),
        (),
    )


def _loop_states(intern: SessionInternTable) -> tuple[LocalExecState, LocalExecState]:
    dst = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "d", class_qualname="builtins.dict"))
    src = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "src", class_qualname="Attrs"))
    env = ImmutableMap.empty().put((ScopeId(1), "d"), ProductLatticeVal.from_exact_atom(dst))
    env = env.put((ScopeId(1), "src"), ProductLatticeVal.from_exact_atom(src))
    attrs = ImmutableMap.empty()
    val = (ProductLatticeVal.from_exact_atom(INT_TOP_ID), ImmutableSet.empty())
    for key in ("font", "fill", "size"):
        attrs = attrs.put(FieldSlotKey(src, "attr", key), val)
    entry = LocalExecState(
        env,
        attrs,
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty().put(dst, AllocCount.ONE),
        ImmutableMap.empty(),
    )
    fields = attrs
    for key in ("font", "fill", "size"):
        fields = fields.put(FieldSlotKey(dst, "const_key", repr(key)), val)
    return entry, replace(entry, heap_ver_map=fields)


def _certifying_check(
    proposal: RelInvProposal,
    states: tuple[LocalExecState, LocalExecState],
    intern: SessionInternTable,
) -> tuple[bool, tuple[LeakageSlotDiff, ...], str]:
    scope = _scope()
    entry, widened = states
    result = InductiveProofGate().verify_proposal(
        proposal,
        scope,
        scope.stmts,
        entry,
        widened,
        frozenset(),
        lambda _: (widened, widened),
        StubSymbolIndexView(),
        intern,
        ConstantQuotientNormalizer(intern),
    )
    return result.accepted, result.leakage_diffs, result.feedback_json


def test_mock_fixture_repairs_missing_size_through_real_proof_gate() -> None:
    """First incomplete payload fails, repair passes, and cached replies are proved again."""
    fixture = DeterministicMockLLMClient.from_fixture_file(
        Path("tests/fixtures/mock_llm_responses.json")
    )
    provider = _Recording(fixture)
    cache = SQLiteResponseCache(":memory:")
    budget = PriorityTokenBudgetLedger(5000)
    agent = CertSynthAgent(provider, budget, cache, "deterministic-mock")
    assert isinstance(agent, GatedLoopSummarizer)
    intern = SessionInternTable()
    states = _loop_states(intern)
    passed: list[bool] = []

    def check(candidate: RelInvProposal) -> tuple[bool, tuple[LeakageSlotDiff, ...], str]:
        result = _certifying_check(candidate, states, intern)
        passed.append(result[0])
        return result

    source = 'for name in ("font", "fill", "size"):\n    d[name] = getattr(src, name)'
    cert = agent.synthesize_verified_loop(_scope(), BlockId(1), source, check)
    assert cert is not None and "size" in cert.header_inv_dsl
    assert passed == [False, True]
    assert agent.first_rejection_counts == {"EXIT_ENTAILMENT_FAILED": 1}
    assert agent.cert_repair_rescued == 1
    first, second = [json.loads(request.user_prompt) for request in provider.requests]
    assert first["loop_source"] == source
    assert second["operation"] == "REPAIR_ROUND_1"
    assert "size" in second["feedback"]["leakage_diffs"][0]["slot_label"]
    billed = budget.tokens_used()
    assert agent.synthesize_verified_loop(_scope(), BlockId(1), source, check) == cert
    assert passed == [False, True, False, True]
    assert len(provider.requests) == 2 and budget.tokens_used() == billed
    cache.close()


def test_three_illegal_dsl_proposals_are_rejected_by_real_gate() -> None:
    """The proof lock never accepts even after two rounds of repeated invalid DSL."""
    raw = json.dumps({"header_inv": "wrong DSL", "post_summary": "wrong DSL"})
    provider = _Recording(DeterministicMockLLMClient({}, raw))
    cache = SQLiteResponseCache(":memory:")
    agent = CertSynthAgent(provider, PriorityTokenBudgetLedger(6000), cache, "deterministic-mock")
    intern = SessionInternTable()
    states = _loop_states(intern)
    outcome = agent.synthesize_verified_loop(
        _scope(), BlockId(7), "loop", lambda cert: _certifying_check(cert, states, intern)
    )
    assert outcome is None and len(provider.requests) == 3
    assert agent.first_rejection_counts == {"DSL_PARSE_ERROR": 1}
    repairs = [json.loads(request.user_prompt) for request in provider.requests[1:]]
    assert [repair["operation"] for repair in repairs] == ["REPAIR_ROUND_1", "REPAIR_ROUND_2"]
    assert all(repair["feedback"]["rejected"] == "DSL_PARSE_ERROR" for repair in repairs)
    cache.close()


def test_prompt_helpers_preserve_raw_and_structured_feedback() -> None:
    """Send repair evidence as JSON data even for incomplete diagnostics."""
    seed = RelInvProposal("x", "y")
    request = format_repair_feedback_prompt("m", seed, "not JSON", 1)
    assert json.loads(request.user_prompt)["feedback"] == "not JSON"
    assert json.loads(build_certsynth_prompt("m", "loop").user_prompt)["scope"] == "m"
    live_req = build_certsynth_prompt(
        "m:Cls.run block 2",
        "for item in items:\n    self.buf.append(item)",
        import_header="from pkg.models import Item",
        enclosing_signature="class Cls:\ndef run(self, items):",
    )
    live_payload = json.loads(live_req.user_prompt)
    assert live_payload["imports"] == "from pkg.models import Item"
    assert "DictValTypeSub" in live_req.system_prompt and "AttrTypeSub" in live_req.system_prompt
    assert "project_symbols" not in live_req.user_prompt


class _FixedProvider:
    def __init__(self, outcome: LLMResponse | Exception) -> None:
        self.outcome = outcome

    def complete(self, request: LLMRequest) -> LLMResponse:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


@pytest.mark.parametrize(
    ("response", "cap", "calls", "used"),
    [
        (LLMResponse("{}", 1, 1, False), 0, 0, 0),
        (LLMResponse("{}", 1, 1, False), 3000, 1, 2),
        (LLMResponse("[]", 1, 1, True), 3000, 1, 0),
        (LLMResponse('{"header_inv":"x","post_summary":3}', 1, 1, False), 3000, 1, 2),
        (LLMResponse("{}", 1, -1, False), 3000, 1, 0),
        (LLMResponse("{}", 1200, 1, False), 3000, 1, 1201),
        (TimeoutError("offline"), 3000, 1, 0),
    ],
)
def test_declines_unavailable_or_invalid_payload_without_checking(
    response: LLMResponse | Exception,
    cap: int,
    calls: int,
    used: int,
) -> None:
    """Unavailable proposals release reservations and never reach verification."""
    provider = _Recording(_FixedProvider(response))
    cache = SQLiteResponseCache(":memory:")
    ledger = PriorityTokenBudgetLedger(cap)
    agent = CertSynthAgent(provider, ledger, cache, "fixed")

    def wrong_check(cert: RelInvProposal) -> tuple[bool, tuple[LeakageSlotDiff, ...], str]:
        raise AssertionError("invalid payload reached proof")

    assert agent.synthesize_verified_loop(_scope(), BlockId(1), "loop", wrong_check) is None
    assert len(provider.requests) == calls and ledger.tokens_used() == used
    assert ledger.remaining_tokens() == cap - used
    with pytest.raises(ValueError, match="zero and two"):
        CertSynthAgent(provider, ledger, cache, "fixed", max_repairs=3)
    cache.close()


def test_repair_serializes_supplied_leaks_when_message_is_empty() -> None:
    """Direct leakage receipts still guide the next round without a feedback object."""
    raw = LLMResponse('{"header_inv":"a","post_summary":"b"}', 1, 1, False)
    provider = _Recording(_FixedProvider(raw))
    cache = SQLiteResponseCache(":memory:")
    agent = CertSynthAgent(provider, PriorityTokenBudgetLedger(6000), cache, "fixed", max_repairs=1)
    leak = LeakageSlotDiff("consecution", "size", ("builtins.int",), ())
    result = agent.synthesize_verified_loop(
        _scope(), BlockId(0), "loop", lambda _: (False, (leak,), "{}")
    )
    assert result is None and len(provider.requests) == 2
    data = json.loads(provider.requests[1].user_prompt)
    assert data["feedback"]["leakage_diffs"][0]["slot_label"] == "size"
    cache.close()


def test_zero_token_preflight_blocks_yield_async_opaque_and_unreplayable_loops(
    tmp_path: Path,
) -> None:
    """Ineligible and _CannotReplay loops must be intercepted with zero LLM token usage."""
    span = SourceSpan("window.py", 3, 4)
    empty_map = ImmutableMap.empty()
    empty_state = LocalExecState(empty_map, empty_map, empty_map, empty_map, empty_map, empty_map)
    base = _scope()
    barriers = (
        (*base.stmts, IRYieldStmt(StmtId(2), span, None, "d")),
        (*base.stmts, IRYieldFromStmt(StmtId(2), span, None, "d")),
        (*base.stmts, IRCallStmt(StmtId(2), span, "r", "$opaque_await", (), ())),
        (IRGoto(StmtId(2), span, BlockId(1)),),
    )
    provider = _Recording(
        _FixedProvider(LLMResponse('{"header_inv":"x","post_summary":"x"}', 50, 50, False))
    )
    cache = SQLiteResponseCache(":memory:")
    ledger = PriorityTokenBudgetLedger(10_000)
    agent = CertSynthAgent(provider, ledger, cache, "live-test")
    for stmts in barriers:
        ok, reason = is_loop_eligible_for_certsynth(replace(base, stmts=stmts), stmts, empty_state)
        assert not ok and reason
        assert (
            agent.synthesize_verified_loop(
                replace(base, stmts=stmts), BlockId(1), "while c: pass", lambda _: (True, (), "{}")
            )
            is None
        )
    assert len(provider.requests) == 0 and ledger.tokens_used() == 0

    # End-to-end check through DemandDrivenOrchestrator on an unreplayable external call loop
    (tmp_path / "unreplayable.py").write_text(
        "def external_op(box):\n    pass\n"
        "d = {'k': 1}\nflag = True\na = True\nb = False\n"
        "while flag:\n    d['k'] = 2\n    external_op(d)\n    flag = a\n    a = b\n"
        "out = d['k']\n",
        encoding="utf-8",
    )
    DemandDrivenOrchestrator().run_project(str(tmp_path), loop_summarizer=agent)
    assert len(provider.requests) == 0 and ledger.tokens_used() == 0
    assert agent.preflight_filtered >= len(barriers)
    cache.close()


def test_project_api_call_and_candidate_caps_are_enforced() -> None:
    """Per-project candidate loop cap (30) and API call cap (45) prevent runaway billing."""
    raw = LLMResponse('{"header_inv":"bad","post_summary":"bad"}', 10, 10, False)
    provider = _Recording(_FixedProvider(raw))
    cache = SQLiteResponseCache(":memory:")
    ledger = PriorityTokenBudgetLedger(500_000)
    agent = CertSynthAgent(provider, ledger, cache, "live-test", max_repairs=2)
    intern = SessionInternTable()
    states = _loop_states(intern)
    for block_idx in range(1, 50):
        agent.synthesize_verified_loop(
            _scope(),
            BlockId(block_idx),
            f"while cond_{block_idx}:\n    d['name'] = item",
            lambda cert: _certifying_check(cert, states, intern),
        )
    assert len(agent._admitted_sites) <= 30
    assert len(provider.requests) == 45 and agent.api_calls_made == 45
    cache.close()


def test_safe_opaque_helpers_pass_eligibility_while_unsafe_opaque_blocks() -> None:
    """Compiler lowering helpers ($opaque_unpack / FormattedValue / JoinedStr) are not barriers."""
    from pythonstan.tcb_core.ir_nodes import IRLoadAttr

    span = SourceSpan("window.py", 3, 4)
    empty_map = ImmutableMap.empty()
    empty_state = LocalExecState(empty_map, empty_map, empty_map, empty_map, empty_map, empty_map)
    base = _scope()
    safe_stmts = (
        IRCallStmt(StmtId(10), span, "$ir_u", "$opaque_unpack", (("pair", False),), ()),
        IRCallStmt(StmtId(11), span, "$ir_f", "$opaque_FormattedValue", (("name", False),), ()),
        IRCallStmt(StmtId(12), span, "msg", "$opaque_JoinedStr", (("$ir_f", False),), ()),
        IRLoadAttr(StmtId(13), span, "$ir_attr", "self", "registry"),
        IRStoreSubscr(StmtId(14), span, "$ir_attr", "name", "item"),
    )
    attr_scope = replace(
        base,
        stmts=(*safe_stmts, IRLoadAttr(StmtId(15), span, "out", "self", "registry")),
        local_vars=frozenset({"self", "pair", "name", "item", "msg", "out", "$ir_u", "$ir_f", "$ir_attr"}),
    )
    assert is_loop_eligible_for_certsynth(attr_scope, safe_stmts, empty_state) == (True, "")

    delete_stmts = (*safe_stmts, IRCallStmt(StmtId(16), span, None, "$opaque_Delete", (("name", False),), ()))
    assert is_loop_eligible_for_certsynth(
        replace(attr_scope, stmts=(*delete_stmts, attr_scope.stmts[-1])), delete_stmts, empty_state
    ) == (False, "opaque_or_exec_barrier")
