"""Check deterministic replay, response caching, WAL pragmas, and actual token settlement."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from pythonstan.untrusted_llm import budget_and_cache
from pythonstan.untrusted_llm.budget_and_cache import (
    DeterministicMockLLMClient,
    LLMProviderClient,
    LLMRequest,
    LLMResponse,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
    compute_prompt_cache_key,
)


def test_prompt_key_memo_bounds_entries_and_reuses_identical_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = LLMRequest("OpenSeed", "system", "", 14)
    stream = budget_and_cache._PromptCacheKeyStream("model", request, '{"site":', "}", "a" * 64)
    memo = budget_and_cache._PromptCacheKeyMemo()
    monkeypatch.setattr(budget_and_cache, "_PROMPT_KEY_MEMO_CAP", 1)
    calls = []
    original_digest = budget_and_cache._PromptCacheKeyStream.digest

    def track_digest(keys: budget_and_cache._PromptCacheKeyStream, text: str) -> str:
        calls.append(text)
        return original_digest(keys, text)

    monkeypatch.setattr(budget_and_cache._PromptCacheKeyStream, "digest", track_digest)
    first = compute_prompt_cache_key("model", replace(request, user_prompt='{"site":"雪"}'))
    second = compute_prompt_cache_key("model", replace(request, user_prompt='{"site":"x"}'))

    assert memo.lookup(stream, (1, 2), "雪", 100) == (first, 103)
    assert memo.lookup(stream, (1, 3), "雪", 100) == (first, 103)
    assert memo.lookup(stream, (1, 3), "x", 100) == (second, 101)
    assert memo.lookup(stream, (1, 2), "雪", 100) == (first, 103)
    assert calls == ['"雪"', '"x"', '"雪"']


def test_subword_token_estimation_eliminates_utf8_byte_overcharge() -> None:
    """Estimate tokens via subword characters rather than raw UTF-8 byte counts."""
    assert budget_and_cache._estimate_tokens("") == 1
    assert budget_and_cache._estimate_tokens("abcd") == 1
    assert budget_and_cache._estimate_tokens("abcde") == 2
    multibyte = "雪" * 40
    assert len(multibyte.encode("utf-8")) == 120
    assert budget_and_cache._estimate_tokens(multibyte) == 10


def test_ledger_charges_actual_and_rejects_unaffordable_budget() -> None:
    """An actual charge above the estimate clamps smoothly to total capacity without error."""
    ledger = PriorityTokenBudgetLedger(100)
    assert ledger.total_token_cap == 100
    assert ledger.try_reserve(80)
    assert ledger.remaining_tokens() == 20
    ledger.commit_usage(80, 90)
    assert ledger.tokens_used() == 90
    assert ledger.remaining_tokens() == 10
    assert not ledger.try_reserve(20)
    assert not ledger.try_reserve(0)
    assert not ledger.try_reserve(-1)
    assert ledger.try_reserve(10)
    ledger.commit_usage(10, 15)
    assert ledger.tokens_used() == 100
    assert ledger.remaining_tokens() == 0
    assert not ledger.try_reserve(1)


def test_duplicate_reservations_and_invalid_settlements() -> None:
    """Same-sized requests settle independently and rejected settlements are atomic."""
    with pytest.raises(ValueError, match="nonnegative"):
        PriorityTokenBudgetLedger(-1)
    ledger = PriorityTokenBudgetLedger(8)
    assert ledger.try_reserve(4)
    assert ledger.try_reserve(4)
    with pytest.raises(ValueError, match="matching reservation"):
        ledger.commit_usage(3, 3)
    with pytest.raises(ValueError, match="nonnegative usage"):
        ledger.commit_usage(4, -1)
    assert ledger.remaining_tokens() == 0
    ledger.commit_usage(4, 0)
    ledger.commit_usage(4, 2)
    assert ledger.remaining_tokens() == 6
    assert ledger.tokens_used() == 2
    with pytest.raises(ValueError, match="matching reservation"):
        ledger.commit_usage(4, 2)


@pytest.mark.parametrize("persistent", [False, True])
def test_cache_round_trip_and_idempotence(tmp_path: Path, persistent: bool) -> None:
    """Cache round trips preserve response text and avoid billing a repeat request."""
    database = str(tmp_path / "responses.sqlite") if persistent else ":memory:"
    cache = SQLiteResponseCache(database)
    assert cache.is_empty_private_cache() is (not persistent)
    ledger = PriorityTokenBudgetLedger(12)
    response = LLMResponse('{"text":"列"}', 3, 2, from_cache=False)
    key = "quote'; --"
    assert cache.get(key) is None
    assert ledger.try_reserve(5)
    ledger.commit_usage(5, response.prompt_tokens + response.completion_tokens)
    cache.put(key, response)
    cache.put(key, response)
    assert cache.is_empty_private_cache() is False
    if persistent:
        cache.close()
        cache = SQLiteResponseCache(database)
    assert cache.get(key) == replace(response, from_cache=True)
    assert ledger.tokens_used() == 5
    updated = replace(
        response,
        raw_text="a new response",
        cold_latency_ms=142.75,
        model_id="gemini-3.8-flash",
        from_real_api=True,
    )
    cache.put(key, updated)
    loaded = cache.get(key)
    assert loaded == replace(updated, from_cache=True)
    assert loaded is not None and loaded.from_real_api is True
    assert loaded.model_id == "gemini-3.8-flash" and loaded.cold_latency_ms == 142.75
    cache.close()


def test_sqlite_wal_pragmas_and_legacy_four_column_migration(tmp_path: Path) -> None:
    """Legacy 4-column caches auto-migrate to 7 columns under WAL + NORMAL + busy_timeout."""
    db_file = tmp_path / "legacy.sqlite"
    with sqlite3.connect(db_file) as raw_conn:
        raw_conn.execute(
            "CREATE TABLE responses ("
            "cache_key TEXT PRIMARY KEY, "
            "raw_text TEXT NOT NULL, "
            "prompt_tokens INTEGER NOT NULL, "
            "completion_tokens INTEGER NOT NULL)"
        )
        raw_conn.execute("INSERT INTO responses VALUES (?, ?, ?, ?)", ("k0", '{"ok":1}', 7, 3))
        raw_conn.commit()

    cache = SQLiteResponseCache(str(db_file))
    try:
        j_mode = cache._connection.execute("PRAGMA journal_mode").fetchone()[0]
        sync_mode = cache._connection.execute("PRAGMA synchronous").fetchone()[0]
        busy_ms = cache._connection.execute("PRAGMA busy_timeout").fetchone()[0]
        assert str(j_mode).lower() == "wal"
        assert int(sync_mode) == 1
        assert int(busy_ms) == 15000
        migrated = cache.get("k0")
        assert migrated == LLMResponse('{"ok":1}', 7, 3, True, 0.0, "", False)
        live_resp = LLMResponse('{"ok":2}', 18, 9, False, 215.4, "gemini-3.8-flash", True)
        cache.put("k1", live_resp)
    finally:
        cache.close()

    reopened = SQLiteResponseCache(str(db_file))
    try:
        assert reopened.get("k1") == replace(live_resp, from_cache=True)
    finally:
        reopened.close()


def test_cache_key_uses_all_fields_and_rounds_temperature() -> None:
    """Keys retain prompt identity while normalizing insignificant temperature digits."""
    request = LLMRequest("CertSynth", "system", "字", 256, 0.23451)
    key = compute_prompt_cache_key("m", request)
    assert len(key) == 64
    assert compute_prompt_cache_key("m", replace(request, temperature=0.23454)) == key
    variants = (
        replace(request, task_kind="OpenSeed"),
        replace(request, system_prompt="different"),
        replace(request, user_prompt="字 "),
        replace(request, max_output_tokens=257),
        replace(request, temperature=0.2346),
    )
    assert all(compute_prompt_cache_key("m", variant) != key for variant in variants)
    assert compute_prompt_cache_key("other", request) != key


def test_mock_uses_fixture_order_task_kind_and_exact_key() -> None:
    """Replay distinguishes the first CertSynth request from its repair round."""
    fixture = Path("tests/fixtures/mock_llm_responses.json")
    first = LLMRequest("CertSynth", "system", "font", 256)
    repair = replace(first, user_prompt="font REPAIR_ROUND_1")
    client = DeterministicMockLLMClient.from_fixture_file(fixture)
    assert isinstance(client, LLMProviderClient)
    initial = client.complete(first)
    assert "'size'" not in initial.raw_text
    assert "'font'" in initial.raw_text
    assert "'size'" in client.complete(repair).raw_text
    assert client.complete(replace(first, task_kind="OpenSeed")).raw_text == "{}"
    assert initial == client.complete(first)
    assert initial.prompt_tokens > 0
    assert initial.completion_tokens > 0
    assert not initial.from_cache

    client = DeterministicMockLLMClient.from_fixture_file(
        fixture,
        model_id="replay",
        fixture_map={compute_prompt_cache_key("replay", repair): ""},
    )
    assert client.complete(repair).raw_text == ""


def test_direct_mock_keywords_and_default() -> None:
    """Direct maps prioritize specific keywords and ignore nonmatching digest keys."""
    request = LLMRequest("PureLLM", "", "font REPAIR font", 10)
    key = compute_prompt_cache_key("deterministic-mock", request)
    fixture = {"font": "first", "REPAIR font": "repair", key: "exact"}
    client = DeterministicMockLLMClient(fixture, "default")
    fixture[key] = "changed after creation"
    assert client.complete(request).raw_text == "exact"
    assert client.complete(replace(request, user_prompt="REPAIR font")).raw_text == "repair"
    assert client.complete(replace(request, user_prompt="font")).raw_text == "first"
    assert client.complete(replace(request, user_prompt=key)).raw_text == "default"


@pytest.mark.parametrize(
    "data",
    [
        [],
        {"schema_version": "2.0"},
        {"schema_version": "1.0", "keyword_routes": {}},
        {"schema_version": "1.0", "keyword_routes": [0]},
        {"schema_version": "1.0", "keyword_routes": [{"task_kind": "typo"}]},
        {"schema_version": "1.0", "keyword_routes": [{"task_kind": "CertSynth"}]},
        {
            "schema_version": "1.0",
            "keyword_routes": [{"task_kind": "CertSynth", "match_substring": ""}],
        },
        {
            "schema_version": "1.0",
            "keyword_routes": [{"task_kind": "CertSynth", "match_substring": "font"}],
        },
    ],
)
def test_replay_loader_rejects_malformed_fixtures(tmp_path: Path, data: object) -> None:
    """Invalid fixture versions and route shapes fail before a request is tested."""
    file = tmp_path / "fixture.json"
    file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match=r"schema|keyword|task_kind"):
        DeterministicMockLLMClient.from_fixture_file(file)
