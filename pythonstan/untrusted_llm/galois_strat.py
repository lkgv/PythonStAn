"""Request compact partition advice and route it through the abstraction gate."""

from __future__ import annotations

import json
from typing import Final

from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.protocols import (
    GatedPartitionAdvisor,
    PartitionStrategy,
    SliceTelemetryDTO,
)
from pythonstan.untrusted_llm.budget_and_cache import (
    LLMProviderClient,
    LLMRequest,
    LLMResponse,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
    compute_prompt_cache_key,
)

_SYSTEM: Final = (
    'Return {"strategy":name}. Choose 1-RecvCls+ConstKey, 1-RecvCls, ConstKey, '
    "1-CallSite, ArgOrigin, or 0-Insensitive. Data: hotspot, signature, width, "
    "constant key ratio, attribute ratio, states, budget."
)
_MAX_OUTPUT: Final = 64
_FRAMING_ALLOWANCE: Final = 32


def _short(text: str) -> str:
    printable = "".join(char for char in text if char.isprintable())
    return printable.encode("utf-8")[:40].decode("utf-8", errors="ignore")


def _count(value: int) -> int:
    return max(0, min(999_999, value))


def _ratio(value: float) -> float:
    return round(min(1.0, max(0.0, value)), 3)


def compress_slice_telemetry_prompt(dto: SliceTelemetryDTO) -> LLMRequest:
    """Build a bounded request containing a compact, data-only vector of slice features.

    Invariants:
        The UTF-8 prompt byte length plus framing allowance is less than 512.
    """
    vector = (
        _short(dto.hotspot_qualname[-40:]),
        _short(dto.signature_snippet[:40]),
        _count(dto.max_candidate_width),
        _ratio(dto.const_str_arg_ratio),
        _ratio(dto.attr_dict_op_ratio),
        _count(dto.current_state_count),
        _count(dto.state_budget),
    )
    return LLMRequest(
        "GaloisStrat",
        _SYSTEM,
        json.dumps(vector, ensure_ascii=False, separators=(",", ":")),
        _MAX_OUTPUT,
    )


def fallback_deterministic_strategy(dto: SliceTelemetryDTO) -> PartitionStrategy:
    """Select a partition using the constant-key and attribute-use thresholds."""
    if dto.const_str_arg_ratio >= 0.25:
        return PartitionStrategy.CONST_KEY
    if dto.attr_dict_op_ratio >= 0.30:
        return PartitionStrategy.ONE_RECV_CLS
    return PartitionStrategy.ZERO_INSENSITIVE


def _strategy(raw: str) -> str | None:
    try:
        payload: object = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    result = payload.get("strategy")
    return result if isinstance(result, str) else None


class GaloisStratAgent(GatedPartitionAdvisor):
    """Request budgeted strategy hints and validate any returned strategy name."""

    def __init__(
        self,
        client: LLMProviderClient,
        budget: PriorityTokenBudgetLedger,
        cache: SQLiteResponseCache,
        gate: SoundAbstractionGate,
        model_id: str,
    ) -> None:
        """Use the shared project ledger, response cache, and trusted strategy gate."""
        self._client = client
        self._budget = budget
        self._cache = cache
        self._gate = gate
        self._model_id = model_id

    def select_strategy(self, telemetry: SliceTelemetryDTO) -> PartitionStrategy:
        """Skip LLM calls on monomorphic slices; request verified advice only when ambiguous."""
        if _is_trivial_slice(telemetry):
            return PartitionStrategy.ZERO_INSENSITIVE
        response = self._complete(compress_slice_telemetry_prompt(telemetry))
        strategy = _strategy(response.raw_text) if response is not None else None
        if strategy is None:
            return fallback_deterministic_strategy(telemetry)
        return self._gate.validate_initial_strategy(strategy)

    def _complete(self, request: LLMRequest) -> LLMResponse | None:
        key = compute_prompt_cache_key(self._model_id, request)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        estimate = (
            len(request.system_prompt.encode("utf-8"))
            + len(request.user_prompt.encode("utf-8"))
            + _FRAMING_ALLOWANCE
            + request.max_output_tokens
        )
        if not self._budget.try_reserve(estimate):
            return None
        response: LLMResponse | None = None
        try:
            response = self._client.complete(request)
        except (ConnectionError, TimeoutError):
            return None
        finally:
            if response is None:
                self._budget.commit_usage(estimate, 0)
        if min(response.prompt_tokens, response.completion_tokens) < 0:
            self._budget.commit_usage(estimate, 0)
            return None
        used = 0 if response.from_cache else response.prompt_tokens + response.completion_tokens
        self._budget.commit_usage(estimate, used)
        if used > estimate:
            return None
        self._cache.put(key, response)
        return response


def _is_trivial_slice(telemetry: SliceTelemetryDTO) -> bool:
    if telemetry.max_candidate_width > 1:
        return False
    if telemetry.const_str_arg_ratio != 0.0 or telemetry.attr_dict_op_ratio != 0.0:
        return False
    sig = telemetry.signature_snippet
    return (
        "(0 conditional branches, 0 loop headers)" in sig
        or "branches=0 natural_loop_depth=0" in sig
    )
