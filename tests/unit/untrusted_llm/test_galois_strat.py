"""Check bounded telemetry requests, gate validation, and deterministic fallback."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.protocols import PartitionStrategy, SliceTelemetryDTO
from pythonstan.untrusted_llm.budget_and_cache import (
    DeterministicMockLLMClient,
    LLMRequest,
    LLMResponse,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)
from pythonstan.untrusted_llm.galois_strat import (
    GaloisStratAgent,
    compress_slice_telemetry_prompt,
    fallback_deterministic_strategy,
)


def _telemetry() -> SliceTelemetryDTO:
    return SliceTelemetryDTO("pkg.registry_get", "(key)", 5, 0.25, 0.30, 2, 256)


def test_prompt_byte_ceiling_for_worst_case_escaped_features() -> None:
    """Escaped punctuation and multibyte inputs fit the compact token bound."""
    for string in ('\\"' * 500, "名" * 500):
        record = replace(
            _telemetry(),
            hotspot_qualname=string,
            signature_snippet=string,
            max_candidate_width=10**500,
            const_str_arg_ratio=float("nan"),
            attr_dict_op_ratio=float("inf"),
            current_state_count=10**500,
        )
        req = compress_slice_telemetry_prompt(record)
        assert req.task_kind == "GaloisStrat" and req.max_output_tokens == 64
        assert len((req.system_prompt + req.user_prompt).encode("utf-8")) + 32 < 512


def test_successful_advice_replays_after_budget_runs_out() -> None:
    """The recorded result passes the gate and caches without an extra charge."""
    client = DeterministicMockLLMClient.from_fixture_file(
        Path("tests/fixtures/mock_llm_responses.json")
    )
    budget = PriorityTokenBudgetLedger(1000)
    cache = SQLiteResponseCache(":memory:")
    agent = GaloisStratAgent(client, budget, cache, SoundAbstractionGate(), "deterministic-mock")
    telemetry = replace(_telemetry(), const_str_arg_ratio=0.0, attr_dict_op_ratio=0.0)
    assert agent.select_strategy(telemetry) is PartitionStrategy.CONST_KEY
    billed = budget.tokens_used()
    assert billed > 0
    remaining = budget.remaining_tokens()
    assert budget.try_reserve(remaining)
    assert agent.select_strategy(telemetry) is PartitionStrategy.CONST_KEY
    assert budget.tokens_used() == billed
    assert agent.select_strategy(replace(telemetry, hotspot_qualname="other")) is (
        PartitionStrategy.ZERO_INSENSITIVE
    )
    cache.close()


def test_default_strategy_thresholds() -> None:
    """Constant keys take priority over receiver information at inclusive thresholds."""
    dto = _telemetry()
    assert fallback_deterministic_strategy(dto) is PartitionStrategy.CONST_KEY
    low_keys = replace(dto, const_str_arg_ratio=0.24)
    assert fallback_deterministic_strategy(low_keys) is PartitionStrategy.ONE_RECV_CLS
    assert fallback_deterministic_strategy(replace(low_keys, attr_dict_op_ratio=0.29)) is (
        PartitionStrategy.ZERO_INSENSITIVE
    )


class _Provider:
    def __init__(self, outcome: LLMResponse | Exception) -> None:
        self._outcome = outcome

    def complete(self, req: LLMRequest) -> LLMResponse:
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (
            LLMResponse('{"strategy":"2-CFA-Magic"}', 20, 5, False),
            PartitionStrategy.ZERO_INSENSITIVE,
        ),
        (LLMResponse("{bad", 20, 5, False), PartitionStrategy.CONST_KEY),
        (LLMResponse("[]", 20, 5, False), PartitionStrategy.CONST_KEY),
        (LLMResponse("{}", 20, 5, False), PartitionStrategy.CONST_KEY),
        (LLMResponse("{}", 20, -1, False), PartitionStrategy.CONST_KEY),
        (LLMResponse("{}", 800, 20, False), PartitionStrategy.CONST_KEY),
        (LLMResponse('{"strategy":"ArgOrigin"}', 20, 5, True), PartitionStrategy.ARG_ORIGIN),
        (TimeoutError("timed out"), PartitionStrategy.CONST_KEY),
    ],
)
def test_model_outcomes_fall_back_or_pass_the_gate(
    response: LLMResponse | Exception,
    expected: PartitionStrategy,
) -> None:
    """Hallucinations use the gate default and unusable replies use the static fallback."""
    budget = PriorityTokenBudgetLedger(1000)
    cache = SQLiteResponseCache(":memory:")
    agent = GaloisStratAgent(_Provider(response), budget, cache, SoundAbstractionGate(), "test")
    assert agent.select_strategy(_telemetry()) is expected
    assert budget.remaining_tokens() == 1000 - budget.tokens_used()
    cache.close()
