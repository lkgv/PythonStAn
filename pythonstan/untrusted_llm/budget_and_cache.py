"""Offline LLM request replay, token reservations, and WAL response persistence."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, Protocol, TypeAlias, runtime_checkable

LLMTaskKind: TypeAlias = Literal["CertSynth", "GaloisStrat", "OpenSeed", "PureLLM"]
_TASK_KINDS: Final = ("CertSynth", "GaloisStrat", "OpenSeed", "PureLLM")
_HEX_DIGITS: Final = frozenset("0123456789abcdef")
_MOCK_MODEL_ID: Final = "deterministic-mock"
_PROMPT_KEY_SCHEMA: Final = "prompt-key-v1"
_PROMPT_KEY_MEMO_CAP: Final = 4096
_PROMPT_KEY_SITE_TEXT_CAP: Final = 256
_EXTRA_CACHE_COLUMNS: Final[tuple[tuple[str, str], ...]] = (
    ("cold_latency_ms", "REAL NOT NULL DEFAULT 0.0"),
    ("model_id", "TEXT NOT NULL DEFAULT ''"),
    ("from_real_api", "INTEGER NOT NULL DEFAULT 0"),
)


@dataclass(frozen=True, slots=True)
class LLMRequest:
    """Describe one completion request with the parameters used for cache identity."""

    task_kind: LLMTaskKind
    system_prompt: str
    user_prompt: str
    max_output_tokens: int
    temperature: float = 0.0


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """Carry a completion, token counts, and provider metadata."""

    raw_text: str
    prompt_tokens: int
    completion_tokens: int
    from_cache: bool
    cold_latency_ms: float = 0.0
    model_id: str = ""
    from_real_api: bool = False


@runtime_checkable
class LLMProviderClient(Protocol):
    """Define completion without depending on any provider's transport."""

    def complete(self, req: LLMRequest) -> LLMResponse:
        """Return completion text and provider token accounting for a request."""
        ...


def compute_prompt_cache_key(model_id: str, req: LLMRequest) -> str:
    """Hash the normalized identity of a model request."""
    identity = (
        model_id,
        req.task_kind,
        req.system_prompt,
        req.user_prompt,
        req.max_output_tokens,
        round(req.temperature, 4),
    )
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class _PromptCacheKeyStream:
    """Reuse the fixed pieces of an existing cache key's JSON preimage."""

    def __init__(
        self, model_id: str, request: LLMRequest, head: str, tail: str, pack_prefix_digest: str
    ) -> None:
        """Bind request metadata and the fixed parts of the user prompt."""
        start = json.dumps(
            (model_id, request.task_kind, request.system_prompt),
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        end = json.dumps(
            (request.max_output_tokens, round(request.temperature, 4)),
            separators=(",", ":"),
            allow_nan=False,
        )
        self._prefix = hashlib.sha256((start[:-1] + ',"' + _escape_json_text(head)).encode("utf-8"))
        self._suffix = (_escape_json_text(tail) + '",' + end[1:]).encode("utf-8")
        identity = (_PROMPT_KEY_SCHEMA, model_id, request.task_kind, pack_prefix_digest)
        self.partition_key = hashlib.sha256(
            json.dumps(identity, separators=(",", ":")).encode("ascii")
        ).digest()

    def digest(self, local_text: str) -> str:
        """Insert the quoted site and hash the exact legacy byte stream."""
        state = self._prefix.copy()
        state.update(_escape_json_text(local_text).encode("utf-8"))
        state.update(self._suffix)
        return state.hexdigest()


def _escape_json_text(text: str) -> str:
    return json.encoder.encode_basestring(text)[1:-1]


class _PromptCacheKeyMemo:
    """Cache legacy lookup keys by pack, slot coordinate, and window digest."""

    def __init__(self) -> None:
        self._sites: OrderedDict[bytes, tuple[str, int]] = OrderedDict()
        self._windows: OrderedDict[bytes, tuple[str, int]] = OrderedDict()

    def lookup(
        self,
        stream: _PromptCacheKeyStream,
        coordinate: tuple[int, int],
        snippet: str,
        minimum_estimate: int,
    ) -> tuple[str, int]:
        """Share exact request bytes across slots within each pack partition."""
        quoted = json.encoder.encode_basestring(snippet)
        window_bytes = quoted.encode("utf-8")
        estimate = minimum_estimate + len(window_bytes) - 2
        if len(snippet) > _PROMPT_KEY_SITE_TEXT_CAP:
            return stream.digest(quoted), estimate

        window_digest = hashlib.sha256(window_bytes).digest()
        site_state = hashlib.sha256(stream.partition_key)
        site_state.update(f"{coordinate[0]}:{coordinate[1]}:".encode("ascii"))
        site_state.update(window_digest)
        site_key = site_state.digest()
        entry = self._sites.get(site_key)
        if entry is not None:
            self._sites.move_to_end(site_key)
            return entry

        window_key = stream.partition_key + window_digest
        entry = self._windows.get(window_key)
        if entry is None:
            entry = stream.digest(quoted), estimate
        self._remember(self._windows, window_key, entry)
        self._remember(self._sites, site_key, entry)
        return entry

    @staticmethod
    def _remember(
        table: OrderedDict[bytes, tuple[str, int]], key: bytes, entry: tuple[str, int]
    ) -> None:
        table[key] = entry
        table.move_to_end(key)
        if len(table) > _PROMPT_KEY_MEMO_CAP:
            table.popitem(last=False)


@dataclass(frozen=True, slots=True)
class _KeywordRoute:
    task_kind: LLMTaskKind
    keyword: str
    response: str

    @classmethod
    def parse(cls, entry: object) -> _KeywordRoute:
        if not isinstance(entry, dict):
            raise ValueError("Each keyword route must be an object")
        kind: object = entry.get("task_kind")
        keyword: object = entry.get("match_substring")
        response: object = entry.get("raw_response")
        if kind not in _TASK_KINDS:
            raise ValueError("Invalid task_kind in replay route")
        if not isinstance(keyword, str) or not keyword or not isinstance(response, str):
            raise ValueError("Replay routes require a nonempty keyword and response text")
        return cls(kind, keyword, response)


class DeterministicMockLLMClient(LLMProviderClient):
    """Replay fixed completions entirely in memory for offline analysis tests."""

    def __init__(
        self,
        fixture_map: Mapping[str, str],
        default_reply: str = "{}",
        *,
        model_id: str = _MOCK_MODEL_ID,
    ) -> None:
        """Copy exact digests and substring replies for the selected model."""
        self._fixture_map = dict(fixture_map)
        self._keywords = tuple(
            sorted(
                (key for key in self._fixture_map if not _is_digest(key)),
                key=lambda key: (-len(key), key),
            )
        )
        self._routes: tuple[_KeywordRoute, ...] = ()
        self._default_reply = default_reply
        self._model_id = model_id

    @classmethod
    def from_fixture_file(
        cls,
        fixture_path: str | Path,
        *,
        model_id: str = _MOCK_MODEL_ID,
        fixture_map: Mapping[str, str] | None = None,
    ) -> DeterministicMockLLMClient:
        """Load ordered keyword routes from the version 1.0 replay fixture."""
        data: object = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != "1.0":
            raise ValueError("Unsupported replay fixture schema")
        routes: object = data.get("keyword_routes")
        if not isinstance(routes, list):
            raise ValueError("Replay fixtures require an ordered keyword_routes list")
        client = cls({} if fixture_map is None else fixture_map, model_id=model_id)
        client._routes = tuple(_KeywordRoute.parse(route) for route in routes)
        return client

    def complete(self, req: LLMRequest) -> LLMResponse:
        """Replay a completion with deterministic subword token estimates."""
        text = self._resolve(req)
        return LLMResponse(
            text,
            _estimate_tokens(req.system_prompt) + _estimate_tokens(req.user_prompt),
            _estimate_tokens(text),
            from_cache=False,
        )

    def _resolve(self, req: LLMRequest) -> str:
        exact = self._fixture_map.get(compute_prompt_cache_key(self._model_id, req))
        if exact is not None:
            return exact
        for route in self._routes:
            if route.task_kind == req.task_kind and route.keyword in req.user_prompt:
                return route.response
        for keyword in self._keywords:
            if keyword in req.user_prompt:
                return self._fixture_map[keyword]
        return self._default_reply


def _is_digest(key: str) -> bool:
    return len(key) == 64 and _HEX_DIGITS.issuperset(key)


def _estimate_tokens(text: str) -> int:
    """Approximate subword tokens using a 4-character-per-token floor."""
    return max(1, (len(text) + 3) // 4)


class PriorityTokenBudgetLedger:
    """Account for reservations and actual completion costs within one analysis."""

    def __init__(self, total_token_cap: int = 50_000) -> None:
        """Start with an empty ledger and a nonnegative total token cap."""
        if total_token_cap < 0:
            raise ValueError("Total token cap must be nonnegative")
        self._total_cap = total_token_cap
        self._used = 0
        self._reserved = 0
        self._pending: dict[int, int] = {}

    @property
    def total_token_cap(self) -> int:
        """Return the configured project-wide token ceiling."""
        return self._total_cap

    def remaining_tokens(self) -> int:
        """Return the unreserved balance available to new requests."""
        return max(0, self._total_cap - self._used - self._reserved)

    def tokens_used(self) -> int:
        """Return settled usage clamped smoothly to the configured cap."""
        return self._used

    def try_reserve(self, estimated_tokens: int) -> bool:
        """Reserve a positive estimate when it fits within the available balance."""
        if estimated_tokens <= 0 or estimated_tokens > self.remaining_tokens():
            return False
        self._pending[estimated_tokens] = self._pending.get(estimated_tokens, 0) + 1
        self._reserved += estimated_tokens
        return True

    def commit_usage(self, reserved_tokens: int, actual_tokens: int) -> None:
        """Settle one matching reservation without rejecting over-estimate actual usage."""
        pending = self._pending.get(reserved_tokens, 0)
        if pending == 0 or actual_tokens < 0:
            raise ValueError("Settlement requires a matching reservation and nonnegative usage")
        if pending == 1:
            del self._pending[reserved_tokens]
        else:
            self._pending[reserved_tokens] = pending - 1
        self._reserved -= reserved_tokens
        self._used = min(self._total_cap, self._used + actual_tokens)


def _ensure_response_columns(conn: sqlite3.Connection) -> None:
    existing = {str(row[1]) for row in conn.execute("PRAGMA table_info(responses)").fetchall()}
    for col_name, col_ddl in _EXTRA_CACHE_COLUMNS:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE responses ADD COLUMN {col_name} {col_ddl}")


class SQLiteResponseCache:
    """Store exact response payloads in a WAL-enabled SQLite cache."""

    def __init__(self, db_path: str) -> None:
        """Open a SQLite database in WAL mode and migrate telemetry columns if needed."""
        self._private = db_path == ":memory:"
        self._connection = sqlite3.connect(db_path, timeout=15.0)
        self._connection.execute("PRAGMA busy_timeout=15000")
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA synchronous=NORMAL")
        with self._connection:
            self._connection.execute(
                """CREATE TABLE IF NOT EXISTS responses (
                    cache_key TEXT PRIMARY KEY,
                    raw_text TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL,
                    completion_tokens INTEGER NOT NULL,
                    cold_latency_ms REAL NOT NULL DEFAULT 0.0,
                    model_id TEXT NOT NULL DEFAULT '',
                    from_real_api INTEGER NOT NULL DEFAULT 0
                )"""
            )
            _ensure_response_columns(self._connection)

    def is_empty_private_cache(self) -> bool:
        """Check for an empty in-memory cache that external writers cannot populate."""
        return (
            self._private
            and self._connection.execute("SELECT 1 FROM responses LIMIT 1").fetchone() is None
        )

    def get(self, cache_key: str) -> LLMResponse | None:
        """Return persisted content, token counts, and provider metadata."""
        row: tuple[str, int, int, float, str, int] | None = self._connection.execute(
            """SELECT raw_text, prompt_tokens, completion_tokens,
                      cold_latency_ms, model_id, from_real_api
               FROM responses WHERE cache_key = ?""",
            (cache_key,),
        ).fetchone()
        if row is None:
            return None
        return LLMResponse(
            row[0],
            int(row[1]),
            int(row[2]),
            from_cache=True,
            cold_latency_ms=float(row[3]),
            model_id=str(row[4]),
            from_real_api=bool(row[5]),
        )

    def put(self, cache_key: str, resp: LLMResponse) -> None:
        """Persist a response atomically, replacing any prior response for the key."""
        with self._connection:
            self._connection.execute(
                """INSERT INTO responses (
                       cache_key, raw_text, prompt_tokens, completion_tokens,
                       cold_latency_ms, model_id, from_real_api
                   ) VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(cache_key) DO UPDATE SET
                       raw_text = excluded.raw_text,
                       prompt_tokens = excluded.prompt_tokens,
                       completion_tokens = excluded.completion_tokens,
                       cold_latency_ms = excluded.cold_latency_ms,
                       model_id = excluded.model_id,
                       from_real_api = excluded.from_real_api""",
                (
                    cache_key,
                    resp.raw_text,
                    resp.prompt_tokens,
                    resp.completion_tokens,
                    resp.cold_latency_ms,
                    resp.model_id,
                    int(resp.from_real_api),
                ),
            )

    def close(self) -> None:
        """Close the connection after the analysis has finished with its cache."""
        self._connection.close()
