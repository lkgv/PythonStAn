"""Transport failures must release reservations and leave the answer cache empty."""

from __future__ import annotations

from io import BytesIO
from unittest.mock import Mock

import pytest

from pythonstan.untrusted_llm import live_api_adapter as api
from pythonstan.untrusted_llm.budget_and_cache import (
    LLMRequest,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)


class BadFraming(Exception):
    """An incomplete response that is not an OS-level timeout."""


class TimedOut(BytesIO):
    def __init__(self, error=TimeoutError):
        super().__init__()
        self.error = error

    def read(self, limit=-1):
        assert limit == 1024
        raise self.error("transport sentinel")


def failure(stream, code=500):
    return api.HTTPError("https://example.invalid", code, "server error", {}, stream)


def config(retries=0):
    return api.LLMProviderConfig(
        "test", "https://example.invalid", "offline", max_retries=retries, backoff_seconds=0
    )


def fixture():
    return LLMRequest("OpenSeed", "system", "test", 20)


def test_error_body_timeout_releases_reservation_and_never_caches(monkeypatch):
    streams = [TimedOut(), TimedOut()]
    backend = Mock(side_effect=[failure(s) for s in streams])
    monkeypatch.setattr(api, "urlopen", backend)
    budget = PriorityTokenBudgetLedger(100)
    cache = SQLiteResponseCache(":memory:")
    try:
        client = api.OpenAICompatibleLiveLLMClient(config(), budget=budget, cache=cache)
        for i in range(2):
            reply = client.complete(fixture())
            assert reply.raw_text == "{}" and not reply.from_cache
            assert streams[i].closed and client.consecutive_failures == i + 1
            assert budget.tokens_used() == 0 and budget.remaining_tokens() == 100
            assert "500" in client.last_error and "transport sentinel" not in client.last_error
        assert backend.call_count == 2
    finally:
        cache.close()


@pytest.mark.parametrize("error", [TimeoutError, OSError, BadFraming])
def test_secondary_read_failures_are_transport_errors(monkeypatch, error):
    stream = TimedOut(error)
    backend = Mock(side_effect=failure(stream, 400))
    monkeypatch.setattr(api, "urlopen", backend)
    client = api.OpenAICompatibleLiveLLMClient(config(2))
    with pytest.raises(api.LLMTransportUnavailableError, match="HTTP 400"):
        client.complete(fixture())
    assert backend.call_count == 1 and stream.closed


def test_retry_on_transient_status_after_diagnostic_timeout(monkeypatch):
    stream = TimedOut()
    result = BytesIO(b"response")
    backend = Mock(side_effect=[failure(stream, 503), result])
    monkeypatch.setattr(api, "urlopen", backend)
    payload, _ = api._send_retries(config(1), lambda: object(), False)
    assert payload == b"response" and backend.call_count == 2
    assert stream.closed and result.closed


def test_daily_limit_is_retained_without_echoing_response_content(monkeypatch):
    stream = BytesIO(b'{"error":"quota_per_day","body":"opaque sentinel"}')
    backend = Mock(side_effect=failure(stream, 429))
    monkeypatch.setattr(api, "urlopen", backend)
    client = api.OpenAICompatibleLiveLLMClient(config(3))
    with pytest.raises(api.LLMTransportUnavailableError, match="per_day"):
        client.complete(fixture())
    assert backend.call_count == 1 and stream.closed
    assert "opaque sentinel" not in client.last_error


def test_body_limit_and_bounded_retry(monkeypatch):
    bodies = [BytesIO(b"a" * 1024 + b"per_day") for _ in range(3)]
    backend = Mock(side_effect=[failure(x, 502) for x in bodies])
    monkeypatch.setattr(api, "urlopen", backend)
    client = api.OpenAICompatibleLiveLLMClient(config(2))
    with pytest.raises(api.LLMTransportUnavailableError, match="HTTP 502"):
        client.complete(fixture())
    assert backend.call_count == 3 and all(x.closed for x in bodies)
    assert len(client.last_error) < 100


def test_protocol_failure_while_reading_success_is_not_reissued(monkeypatch):
    stream = BytesIO()
    stream.read = Mock(side_effect=BadFraming("opaque sentinel"))
    backend = Mock(return_value=stream)
    monkeypatch.setattr(api, "urlopen", backend)
    client = api.OpenAICompatibleLiveLLMClient(config(3))
    with pytest.raises(api.LLMTransportUnavailableError, match="BadFraming"):
        client.complete(fixture())
    assert backend.call_count == 1 and stream.closed and "opaque sentinel" not in client.last_error
