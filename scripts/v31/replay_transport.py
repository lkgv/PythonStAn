"""Exercise failure, recovery and exact cache reuse without a provider or a socket."""

from io import BytesIO
from unittest.mock import patch

from pythonstan.untrusted_llm import live_api_adapter as api
from pythonstan.untrusted_llm.budget_and_cache import (
    LLMRequest,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)


class LateBody(BytesIO):
    def read(self, size=-1):
        assert size == 1024
        raise TimeoutError("diagnostic timeout")


def replay():
    endpoint = "https://example.invalid"
    config = api.LLMProviderConfig("fixture", endpoint, "offline", max_retries=0)
    request = LLMRequest("OpenSeed", "return JSON", "fixture", 20)
    diagnostic = LateBody()
    failed = api.HTTPError(endpoint, 500, "server error", {}, diagnostic)
    success = BytesIO(
        b'{"choices":[{"message":{"content":"{\\"candidates\\":[]}"}}],'
        b'"usage":{"prompt_tokens":5,"completion_tokens":2}}'
    )
    ledger = PriorityTokenBudgetLedger(100)
    cache = SQLiteResponseCache(":memory:")
    try:
        client = api.OpenAICompatibleLiveLLMClient(config, budget=ledger, cache=cache)
        with patch.object(api, "urlopen", side_effect=[failed, success]) as connection:
            first = client.complete(request)
            assert first.raw_text == "{}" and not first.from_cache
            assert diagnostic.closed and cache.is_empty_private_cache()
            assert "500" in client.last_error and "diagnostic timeout" not in client.last_error
            assert ledger.remaining_tokens() == 100 and client.consecutive_failures == 1
            second = client.complete(request)
            assert second.raw_text == '{"candidates":[]}' and not second.from_cache
            assert success.closed and not client.last_error and client.consecutive_failures == 0
            third = client.complete(request)
            assert third.from_cache and third.raw_text == second.raw_text
            assert ledger.tokens_used() == 7 and ledger.remaining_tokens() == 93
            assert connection.call_count == 2
    finally:
        cache.close()


if __name__ == "__main__":
    replay()
    print("Offline transport check passed. One rejected response, one accepted, one cache hit.")
