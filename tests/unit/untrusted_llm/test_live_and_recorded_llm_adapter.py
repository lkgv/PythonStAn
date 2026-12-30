"""Exercise OpenAI-compatible, DeepSeek, native Gemini v1beta, and recorded replay transports."""

from __future__ import annotations

import ast
import csv
import hashlib
import json
import os
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import pytest
from scripts import (
    export_paper_tables_and_audit as export_mod,
    run_paper39_clean_matrix as matrix_mod,
)

from pythonstan.clients_and_eval.dypybench_runner import _loaded, _seed_clues
from pythonstan.frontend.ast_loader import discover_project_py_files, load_python_ast
from pythonstan.frontend.symbol_index import module_qualname_from_path
from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.relinv_dsl import parse_relinv_dsl
from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.gates.symbol_index_gate import SymbolIndexGate
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.tcb_core.protocols import SliceTelemetryDTO
from pythonstan.untrusted_llm.budget_and_cache import (
    LLMProviderClient,
    LLMRequest,
    LLMResponse,
    LLMTaskKind,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
    compute_prompt_cache_key,
)
from pythonstan.untrusted_llm.cert_synth import build_certsynth_prompt
from pythonstan.untrusted_llm.galois_strat import (
    GaloisStratAgent,
    compress_slice_telemetry_prompt,
)
from pythonstan.untrusted_llm.live_api_adapter import (
    _DEEPSEEK_URL,
    _RECORDED_V2_CERTSYNTH_SYSTEM,
    LLMProviderConfig,
    LLMTransportUnavailableError,
    OpenAICompatibleLiveLLMClient,
    _deepseek_messages,
    _gemini_schema,
    _is_deepseek,
    _is_gemini,
    _response_schema,
    create_llm_client_from_config,
)
from pythonstan.untrusted_llm.open_seed import OpenSeedAgent, build_openseed_prompt
from pythonstan.untrusted_llm.pure_llm_baseline import PureLLMBaselineRunner

_REQUEST = LLMRequest("OpenSeed", "System", "project fixture", 20, temperature=0.9)
_EXPECTED_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)


@pytest.fixture
def local_provider() -> Iterator[tuple[str, list[dict[str, object]]]]:
    received: list[dict[str, object]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            data["authorization"] = self.headers.get("Authorization")
            received.append(data)
            if self.path == "/timeout":
                time.sleep(0.1)
                return
            if self.path == "/error":
                self.send_error(500)
                return
            content = "not JSON" if self.path == "/malformed" else '{"candidates":[]}'
            payload = json.dumps(
                {
                    "choices": [{"message": {"content": content}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 7},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            return

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", received
        finally:
            server.shutdown()
            thread.join()


def test_provider_charges_actual_usage_and_reads_persisted_cache(
    tmp_path: Path, local_provider: tuple[str, list[dict[str, object]]]
) -> None:
    endpoint, received = local_provider
    config = LLMProviderConfig("test", endpoint, "local-only-test-key")
    assert "local-only-test-key" not in repr(config)
    budget = PriorityTokenBudgetLedger(100)
    path = str(tmp_path / "cache.sqlite")
    cache = SQLiteResponseCache(path)
    try:
        result = OpenAICompatibleLiveLLMClient(config, budget=budget, cache=cache).complete(
            _REQUEST
        )
    finally:
        cache.close()
    assert (result.prompt_tokens, result.completion_tokens, result.from_cache) == (5, 7, False)
    assert result.from_real_api is True and result.model_id == "test"
    assert budget.tokens_used() == 12
    assert received[0]["temperature"] == 0
    response_format = received[0]["response_format"]
    assert isinstance(response_format, dict) and response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    assert response_format["json_schema"]["schema"]["required"] == ["candidates"]
    assert received[0]["authorization"] == "Bearer local-only-test-key"
    cache = SQLiteResponseCache(path)
    try:
        cached = OpenAICompatibleLiveLLMClient(config, budget=budget, cache=cache).complete(
            _REQUEST
        )
    finally:
        cache.close()
    assert cached.raw_text == result.raw_text and cached.from_cache
    assert cached.from_real_api is True and cached.model_id == "test"
    assert len(received) == 1
    assert budget.tokens_used() == 12


@pytest.mark.parametrize("path", ("/error", "/timeout"))
def test_failures_release_reservations_and_can_be_retried(
    path: str, local_provider: tuple[str, list[dict[str, object]]]
) -> None:
    endpoint, received = local_provider
    budget = PriorityTokenBudgetLedger(100)
    cache = SQLiteResponseCache(":memory:")
    try:
        config = LLMProviderConfig("test", endpoint + path, "loopback", timeout_seconds=0.04)
        standalone = OpenAICompatibleLiveLLMClient(config, budget=budget, cache=cache)
        assert standalone.complete(_REQUEST).raw_text == "{}"
        assert standalone.complete(_REQUEST).raw_text == "{}"
        assert len(received) == 2
        assert (budget.tokens_used(), budget.remaining_tokens()) == (0, 100)
        with pytest.raises(ConnectionError, match="unavailable"):
            create_llm_client_from_config(config).complete(_REQUEST)
    finally:
        cache.close()


def test_exhausted_budget_never_sends_a_request(
    local_provider: tuple[str, list[dict[str, object]]],
) -> None:
    endpoint, received = local_provider
    cache = SQLiteResponseCache(":memory:")
    try:
        provider = OpenAICompatibleLiveLLMClient(
            LLMProviderConfig("test", endpoint, "loopback"),
            budget=PriorityTokenBudgetLedger(1),
            cache=cache,
        )
        assert provider.complete(_REQUEST).raw_text == "{}"
        assert not received
    finally:
        cache.close()


def test_invalid_content_is_charged_but_does_not_poison_cache(
    local_provider: tuple[str, list[dict[str, object]]],
) -> None:
    endpoint, received = local_provider
    cache = SQLiteResponseCache(":memory:")
    budget = PriorityTokenBudgetLedger(150)
    try:
        provider = OpenAICompatibleLiveLLMClient(
            LLMProviderConfig("test", endpoint + "/malformed", "loopback"),
            budget=budget,
            cache=cache,
        )
        assert provider.complete(_REQUEST).raw_text == "{}"
        assert provider.complete(_REQUEST).raw_text == "{}"
        assert len(received) == 2
        assert budget.tokens_used() == 24
    finally:
        cache.close()


def _assert_no_additional_props(node: object) -> None:
    if isinstance(node, dict):
        assert "additionalProperties" not in node
        for value in node.values():
            _assert_no_additional_props(value)
    elif isinstance(node, list):
        for item in node:
            _assert_no_additional_props(item)


def test_gemini_v1beta_native_protocol_schema_and_over_reserve_retention(tmp_path: Path) -> None:
    """Route gemini-3.8-flash to native v1beta REST and retain paid over-reserve replies."""
    all_kinds: tuple[LLMTaskKind, ...] = ("OpenSeed", "CertSynth", "GaloisStrat", "PureLLM")
    for kind in all_kinds:
        _assert_no_additional_props(_gemini_schema(kind))

    captured: list[dict[str, object]] = []
    outcomes: list[int] = [429, 503, 200]

    class GeminiHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            captured.append(
                {
                    "path": self.path,
                    "content_type": self.headers.get("Content-Type"),
                    "accept": self.headers.get("Accept"),
                    "api_key": self.headers.get("X-goog-api-key"),
                    "user_agent": self.headers.get("User-Agent"),
                    "body": body,
                }
            )
            status = outcomes.pop(0) if outcomes else 400
            if status != 200:
                err = json.dumps({"error": {"code": status}}).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            payload = json.dumps(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"thought": True, "text": "internal scratchpad"},
                                    {"text": '{"candidates":["pkg:Handler"]}'},
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 75,
                        "candidatesTokenCount": 14,
                        "thoughtsTokenCount": 6,
                    },
                    "modelVersion": "gemini-3.8-flash",
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            return

    with ThreadingHTTPServer(("127.0.0.1", 0), GeminiHandler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}/v1beta"
        try:
            cfg = LLMProviderConfig(
                "gemini-3.8-flash",
                base,
                "ephemeral-local-key",
                max_retries=3,
                backoff_seconds=0.005,
            )
            assert _is_gemini(cfg)
            budget = PriorityTokenBudgetLedger(90)
            cache = SQLiteResponseCache(str(tmp_path / "gemini_cache.sqlite"))
            client = OpenAICompatibleLiveLLMClient(cfg, budget=budget, cache=cache)
            try:
                resp = client.complete(_REQUEST)
                assert len(captured) == 3
                assert resp.raw_text == '{"candidates":["pkg:Handler"]}'
                assert (resp.prompt_tokens, resp.completion_tokens) == (75, 20)
                assert resp.model_id == "gemini-3.8-flash" and resp.from_real_api is True
                assert resp.cold_latency_ms >= 0.0 and resp.from_cache is False
                assert budget.tokens_used() == 90 and budget.remaining_tokens() == 0
                assert client.consecutive_failures == 0 and client.last_error == ""

                hit = captured[0]
                assert hit["path"] == "/v1beta/models/gemini-3.8-flash:generateContent"
                assert hit["content_type"] == "application/json"
                assert hit["accept"] == "application/json"
                assert hit["api_key"] == "ephemeral-local-key"
                assert hit["user_agent"] == _EXPECTED_UA
                req_body = cast("dict[str, Any]", hit["body"])
                assert req_body["systemInstruction"] == {"parts": [{"text": "System"}]}
                assert req_body["contents"] == [{"parts": [{"text": "project fixture"}]}]
                gen_cfg = req_body["generationConfig"]
                assert gen_cfg["temperature"] == 0.0
                assert gen_cfg["maxOutputTokens"] == 256
                assert gen_cfg["responseMimeType"] == "application/json"
                assert gen_cfg["thinkingConfig"] == {"thinkingBudget": 0}
                _assert_no_additional_props(gen_cfg["responseSchema"])

                cached = client.complete(_REQUEST)
                assert cached.from_cache is True and cached.raw_text == resp.raw_text
                assert len(captured) == 3
            finally:
                cache.close()

            direct_url = f"{base}/models/gemini-3.8-flash:generateContent"
            fail_client = OpenAICompatibleLiveLLMClient(
                LLMProviderConfig("gemini-3.8-flash", direct_url, "ephemeral-local-key")
            )
            with pytest.raises(LLMTransportUnavailableError, match="HTTP 400"):
                fail_client.complete(replace(_REQUEST, system_prompt=""))
            assert len(captured) == 4
            assert "systemInstruction" not in cast("dict[str, Any]", captured[-1]["body"])
            assert fail_client.consecutive_failures == 1 and "400" in fail_client.last_error
        finally:
            server.shutdown()
            thread.join()


def test_environment_config_and_validation_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve Gemini and custom environment variables without hardcoded secrets."""
    for name in (
        "PYTHONSTAN_LLM_API_KEY",
        "GEMINI_API_KEY",
        "PYTHONSTAN_LLM_ENDPOINT",
        "GEMINI_API_BASE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "env-gem-token")
    cfg = LLMProviderConfig.from_environment()
    assert cfg.model_id == "gemini-3.8-flash"
    assert cfg.endpoint == "https://generativelanguage.googleapis.com/v1beta"
    assert _is_gemini(cfg)
    assert not _is_gemini(
        LLMProviderConfig(
            "gemini-3.8-flash", "https://generativelanguage.googleapis.com/v1beta/openai/"
        )
    )
    monkeypatch.setenv("PYTHONSTAN_LLM_ENDPOINT", "https://api.example.test/v1/chat/completions")
    monkeypatch.setenv("PYTHONSTAN_LLM_API_KEY", "override-token")
    custom = LLMProviderConfig.from_environment("gpt-test")
    assert custom.endpoint == "https://api.example.test/v1/chat/completions"
    assert not _is_gemini(custom)

    with pytest.raises(ValueError, match="HTTPS or local loopback"):
        LLMProviderConfig("gemini-3.8-flash", "http://example.com/v1beta", "k")
    with pytest.raises(ValueError, match="retries/backoff"):
        LLMProviderConfig("gemini-3.8-flash", max_retries=-1)
    with pytest.raises(ValueError, match="selected together"):
        OpenAICompatibleLiveLLMClient(cfg, budget=PriorityTokenBudgetLedger(10))
    with pytest.raises(LLMTransportUnavailableError, match="credentials are unavailable"):
        OpenAICompatibleLiveLLMClient(LLMProviderConfig("gemini-3.8-flash")).complete(_REQUEST)


def test_recorded_replay_prioritizes_exact_then_task_fingerprint(tmp_path: Path) -> None:
    fingerprint = hashlib.sha256(_REQUEST.user_prompt.encode()).hexdigest()[:14]
    fixture = tmp_path / "enrolled.json"
    fixture.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "exact_responses": {
                    compute_prompt_cache_key("recorded-v2", _REQUEST): '{"record":"exact"}'
                },
                "task_fingerprint_prefixes": {"OpenSeed": {fingerprint: '{"record":"prefix"}'}},
                "keyword_routes": [],
            }
        ),
        encoding="utf-8",
    )
    client = create_llm_client_from_config(LLMProviderConfig("recorded-v2", fixture_path=fixture))
    assert client.complete(_REQUEST).raw_text == '{"record":"exact"}'
    prefix = LLMRequest("OpenSeed", "other system", _REQUEST.user_prompt, 20)
    assert client.complete(prefix).raw_text == '{"record":"prefix"}'
    other_task = LLMRequest("CertSynth", "other system", _REQUEST.user_prompt, 20)
    assert client.complete(other_task).raw_text == "{}"


_CORPUS = Path(__file__).resolve().parents[3] / "benchmark/fixtures/dypybench_recorded_llm_v2.json"


@pytest.fixture(scope="module")
def recorded_corpus() -> dict[str, Any]:
    return cast("dict[str, Any]", json.loads(_CORPUS.read_text(encoding="utf-8")))


def _check_schema(data: Any, schema: dict[str, Any]) -> None:
    kind = schema["type"]
    if kind == "object":
        assert isinstance(data, dict) and set(data) == set(schema["required"])
        for name, nested in schema["properties"].items():
            _check_schema(data[name], nested)
    elif kind == "array":
        assert isinstance(data, list)
        for item in data:
            _check_schema(item, schema["items"])
    elif kind == "string":
        assert isinstance(data, str) and data
    else:
        assert kind == "integer" and type(data) is int


def test_recorded_pass_corpus_schema_and_policy_gate(recorded_corpus: dict[str, Any]) -> None:
    cases = recorded_corpus["source_cases"]
    exact = recorded_corpus["exact_responses"]
    fingerprints = [case["request_sha256"] for case in cases]
    assert len(set(fingerprints)) == len(fingerprints) == len(exact)
    assert set(fingerprints) == set(exact)
    assert recorded_corpus["provenance"]["runtime_truth_used"] is False
    assert recorded_corpus["provenance"]["live_provider_called"] is False
    client = create_llm_client_from_config(LLMProviderConfig("recorded-v2", fixture_path=_CORPUS))
    cache = SQLiteResponseCache(":memory:")
    gate = SoundAbstractionGate()
    agent = GaloisStratAgent(client, PriorityTokenBudgetLedger(50_000), cache, gate, "recorded-v2")
    try:
        for case in cases:
            kind: LLMTaskKind = case["task_kind"]
            fingerprint = case["request_sha256"]
            reply = json.loads(exact[fingerprint])
            _check_schema(reply, _response_schema(kind))
            if kind == "CertSynth":
                site = f"{case['module']}:{case['scope']} block {case['header_block']}"
                cert = build_certsynth_prompt(site, case["scope"])
                valid_hashes = {
                    compute_prompt_cache_key("recorded-v2", cert),
                    compute_prompt_cache_key(
                        "recorded-v2", replace(cert, system_prompt=_RECORDED_V2_CERTSYNTH_SYSTEM)
                    ),
                }
                assert fingerprint in valid_hashes
                assert json.loads(client.complete(cert).raw_text) == reply
                assert all(parse_relinv_dsl(text).clauses for text in reply.values())
            if kind != "GaloisStrat":
                continue
            dto = SliceTelemetryDTO(**case["telemetry"])
            request = compress_slice_telemetry_prompt(dto)
            assert compute_prompt_cache_key("recorded-v2", request) == fingerprint
            assert json.loads(client.complete(request).raw_text) == reply
            assert dto.max_candidate_width >= 2
            assert agent.select_strategy(dto).value == reply["strategy"]
    finally:
        cache.close()


def test_recorded_corpus_has_forty_entries_and_all_four_task_kinds(
    recorded_corpus: dict[str, Any],
) -> None:
    assert len(recorded_corpus["source_cases"]) >= 40
    assert {case["task_kind"] for case in recorded_corpus["source_cases"]} == {
        "OpenSeed",
        "CertSynth",
        "GaloisStrat",
        "PureLLM",
    }


@pytest.fixture(scope="module")
def staged_pass_sources(recorded_corpus: dict[str, Any]) -> Path:
    root = Path(
        os.environ.get("DYPYBENCH_STAGED_ROOT", "/mnt/data_big/DyPyBench-main/pythonstan_v2_inputs")
    )
    path = root / "manifest.json"
    if not path.is_file():
        pytest.skip("The independently staged DyPyBench PASS inputs are unavailable")
    raw = path.read_bytes()
    assert (
        hashlib.sha256(raw).hexdigest() == recorded_corpus["provenance"]["staged_manifest_sha256"]
    )
    manifest = json.loads(raw)
    archived = {item["project_id"]: item for item in manifest["projects"]}
    for case in recorded_corpus["source_cases"]:
        project = archived[case["project"]]
        assert project["commit"] == case["upstream_commit"]
        source = root / project["source_root"] / case["path"]
        assert hashlib.sha256(source.read_bytes()).hexdigest() == case["source_sha256"]
    return root


class _ExactReplayAudit:
    def __init__(self, provider: LLMProviderClient, enrolled: dict[str, str]) -> None:
        self.provider = provider
        self.enrolled = enrolled
        self.observed: set[str] = set()

    def complete(self, request: LLMRequest) -> LLMResponse:
        response = self.provider.complete(request)
        fingerprint = compute_prompt_cache_key("recorded-v2", request)
        if fingerprint in self.enrolled:
            assert response.raw_text == self.enrolled[fingerprint]
            self.observed.add(fingerprint)
        return response


def _source_operators(tree: ast.Module) -> dict[int, set[str]]:
    by_line: dict[int, set[str]] = {}
    for item in ast.walk(tree):
        if not isinstance(item, ast.Call):
            continue
        match item.func:
            case ast.Name(id=name) | ast.Attribute(attr=name):
                by_line.setdefault(item.lineno, set()).add(name)
    return by_line


def test_archived_pure_chunks_replay_through_production_client(
    recorded_corpus: dict[str, Any], staged_pass_sources: Path
) -> None:
    cases = [row for row in recorded_corpus["source_cases"] if row["task_kind"] == "PureLLM"]
    exact = recorded_corpus["exact_responses"]
    enrolled = {row["request_sha256"]: exact[row["request_sha256"]] for row in cases}
    provider = create_llm_client_from_config(LLMProviderConfig("recorded-v2", fixture_path=_CORPUS))
    client = _ExactReplayAudit(provider, enrolled)
    files = {(row["project"], row["path"]) for row in cases}
    for pid, relpath in sorted(files):
        root = staged_pass_sources / "projects" / f"project{pid}"
        path = str(root / relpath)
        file = load_python_ast(path, module_qualname_from_path(str(root), path))
        operators = _source_operators(file.ast_tree)
        cache = SQLiteResponseCache(":memory:")
        try:
            runner = PureLLMBaselineRunner(
                client, PriorityTokenBudgetLedger(500_000), cache, "recorded-v2"
            )
            types, edges = runner.infer_project_directly([file])
            assert types or edges
            for edge in edges:
                assert edge.provenance == "HeuristicSeed"
                leaf = edge.callee_qualname.replace(":", ".").rsplit(".", 1)[-1]
                assert leaf in operators[edge.callsite_line]
        finally:
            cache.close()
    assert client.observed == set(enrolled)


def _archived_seed_site(
    output: SessionOutput, root: Path, case: dict[str, Any]
) -> tuple[ids.SlotId, StmtId, str]:
    coordinates = {(root / location["path"], location["line"]) for location in case["locations"]}
    sites = {
        stmt.stmt_id
        for sid in output.sym_index.scope_ids_in_project()
        for scope in (output.sym_index.get_scope_unit(sid),)
        for stmt in scope.stmts
        for _ in (0,)
        if isinstance(stmt, ir.IRCallStmt)
        and (Path(scope.file_path), stmt.span.start_line) in coordinates
    }
    for raw in range(output.intern.slot_count()):
        slot = ids.SlotId(raw)
        if output.intern.get_slot(slot).key_label != case["site_key"]:
            continue
        value = output.pt_solver.get_slot_val(slot)
        for number in value.omega_open:
            port = output.intern.get_port(ids.PortId(number))
            if port.site_stmt_id in sites:
                return slot, port.site_stmt_id, case["site_key"]
    raise AssertionError("No real open slot matches the enrolled source coordinate")


def test_archived_openseed_replay_preserves_actual_boundary(
    recorded_corpus: dict[str, Any], staged_pass_sources: Path
) -> None:
    cases = [row for row in recorded_corpus["source_cases"] if row["task_kind"] == "OpenSeed"]
    client = create_llm_client_from_config(LLMProviderConfig("recorded-v2", fixture_path=_CORPUS))
    for pid in sorted({row["project"] for row in cases}):
        root = staged_pass_sources / "projects" / f"project{pid}"
        output = DemandDrivenOrchestrator().run_project(str(root), enable_local_refine=False)
        clues = _seed_clues(root, _loaded(root, discover_project_py_files(str(root))))
        cache = SQLiteResponseCache(":memory:")
        agent = OpenSeedAgent(
            client,
            PriorityTokenBudgetLedger(500_000),
            cache,
            SymbolIndexGate(),
            clues,
            "recorded-v2",
        )
        try:
            for case in (row for row in cases if row["project"] == pid):
                site = _archived_seed_site(output, root, case)
                request = build_openseed_prompt(site[2], clues)
                fingerprint = compute_prompt_cache_key("recorded-v2", request)
                assert fingerprint == case["request_sha256"]
                (receipt,) = agent.propose_verified_seeds(
                    [site], output.sym_index, output.intern, output.norm
                )
                assert receipt.accepted and receipt.injected_val is not None
                assert receipt.injected_val.v_heur and receipt.injected_val.omega_open
                assert receipt.verified_atom is not None
                atom = output.intern.get_atom(receipt.verified_atom)
                assert atom.kind is ids.AtomKind.MODULE
                for location in case["locations"]:
                    text = (root / location["path"]).read_text(encoding="utf-8")
                    import_line = text.splitlines()[location["line"] - 1]
                    assert "import_module" in import_line and atom.qualname in import_line
        finally:
            cache.close()


def test_transport_retry_exhaustion_and_payload_guards(
    tmp_path: Path, local_provider: tuple[str, list[dict[str, object]]]
) -> None:
    """Retry transient errors up to max_retries and reject malformed provider/fixture payloads."""
    endpoint, received = local_provider
    retry_cfg = LLMProviderConfig(
        "test",
        endpoint + "/error",
        "loopback-key",
        timeout_seconds=0.05,
        max_retries=1,
        backoff_seconds=0.002,
    )
    client = OpenAICompatibleLiveLLMClient(retry_cfg)
    with pytest.raises(LLMTransportUnavailableError, match="unavailable"):
        client.complete(_REQUEST)
    assert len(received) == 2 and client.consecutive_failures == 1

    bad_fixture = tmp_path / "bad_replay.json"
    bad_fixture.write_text(
        json.dumps(
            {"schema_version": "1.0", "exact_responses": {"bad_hex": "{}"}, "keyword_routes": []}
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Invalid replay fingerprint"):
        create_llm_client_from_config(LLMProviderConfig("recorded-v2", fixture_path=bad_fixture))


_PURE_TRUNC = (
    '{"types":[{"lexical_scope":"<module>","var_location":"x",'
    '"inferred_types":["builtins.int"]}],"call_edges":[{"caller_scope":"m.f"'
)


def _start_truncated_server() -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    replies = {
        "fenced": f"```json\n{_PURE_TRUNC}",
        "complete_fenced": '```json\n{"types":[],"call_edges":[]}\n```\n',
        "bad_fence": "```json",
        "non_obj": "[1, 2",
        "openseed_trunc": '{"candidates":["pkg:Handler"',
    }

    class TruncatedHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            req_json = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if ":generateContent" in self.path:
                prompt = str(req_json["contents"][0]["parts"][0]["text"])
                text = replies.get(prompt, _PURE_TRUNC)
                body: dict[str, object] = {
                    "candidates": [
                        {"content": {"parts": [{"text": text}]}, "finishReason": "MAX_TOKENS"}
                    ],
                    "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 2048},
                    "modelVersion": "gemini-3.8-flash",
                }
            else:
                prompt = str(req_json["messages"][1]["content"])
                text = replies.get(prompt, _PURE_TRUNC)
                body = {
                    "model": "gpt-test",
                    "choices": [{"message": {"content": text}, "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 2048},
                }
            raw = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), TruncatedHandler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_port}"


def test_purellm_truncated_json_preserved_on_gemini_and_openai() -> None:
    """Keep unwrapped truncated PureLLM JSON objects on Gemini/OpenAI; clear OpenSeed."""
    strict_kinds: tuple[LLMTaskKind, ...] = ("OpenSeed", "CertSynth", "GaloisStrat")
    server, thread, base = _start_truncated_server()
    try:
        gem_cfg = LLMProviderConfig("gemini-3.8-flash", f"{base}/v1beta", "local-key")
        oai_cfg = LLMProviderConfig("gpt-test", f"{base}/v1/chat/completions", "local-key")
        for cfg in (gem_cfg, oai_cfg):
            client = OpenAICompatibleLiveLLMClient(cfg)
            assert (
                client.complete(LLMRequest("PureLLM", "sys", "src", 2048)).raw_text == _PURE_TRUNC
            )
            fenced = client.complete(LLMRequest("PureLLM", "sys", "fenced", 2048))
            assert fenced.raw_text == _PURE_TRUNC
            ok_fenced = client.complete(LLMRequest("PureLLM", "sys", "complete_fenced", 2048))
            assert ok_fenced.raw_text == '{"types":[],"call_edges":[]}'
            for bad_prompt in ("bad_fence", "non_obj"):
                bad_req = LLMRequest("PureLLM", "sys", bad_prompt, 2048)
                assert client.complete(bad_req).raw_text == ""
            for strict_kind in strict_kinds:
                strict_req = LLMRequest(strict_kind, "sys", "openseed_trunc", 256)
                assert client.complete(strict_req).raw_text == ""
    finally:
        server.shutdown()
        thread.join()


def test_purellm_truncated_json_cache_guard_and_salvage_pipeline(tmp_path: Path) -> None:
    """Cache non-empty truncated PureLLM replies, skip empty OpenSeed, and salvage predictions."""
    server, thread, base = _start_truncated_server()
    cache = SQLiteResponseCache(":memory:")
    try:
        gem_cfg = LLMProviderConfig("gemini-3.8-flash", f"{base}/v1beta", "local-key")
        managed = OpenAICompatibleLiveLLMClient(
            gem_cfg, budget=PriorityTokenBudgetLedger(20_000), cache=cache
        )
        pure_req = LLMRequest("PureLLM", "sys", "src", 2048)
        seed_req = LLMRequest("OpenSeed", "sys", "openseed_trunc", 256)
        assert managed.complete(pure_req).raw_text == _PURE_TRUNC
        tag = f"{gem_cfg.endpoint}#{gem_cfg.model_id}"
        assert (
            cache.get(compute_prompt_cache_key(tag, replace(pure_req, temperature=0.0))) is not None
        )
        assert managed.complete(seed_req).raw_text == "{}"
        assert cache.get(compute_prompt_cache_key(tag, replace(seed_req, temperature=0.0))) is None

        mod = tmp_path / "m.py"
        mod.write_text("x = 1\n", encoding="utf-8")
        loaded = load_python_ast(str(mod), "m")
        runner = PureLLMBaselineRunner(
            OpenAICompatibleLiveLLMClient(gem_cfg),
            PriorityTokenBudgetLedger(20_000),
            cache,
            "gemini-3.8-flash",
        )
        inferred_types, inferred_edges = runner.infer_project_directly((loaded,))
        assert inferred_types == (("m", "<module>", "x", ("builtins.int",)),)
        assert inferred_edges == ()
    finally:
        cache.close()
        server.shutdown()
        thread.join()


def test_deepseek_environment_and_matrix_config_normalization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Normalize DeepSeek endpoints and apply 60s timeout across env and creds_file loaders."""
    for name in (
        "PYTHONSTAN_LLM_API_KEY",
        "PYTHONSTAN_LLM_ENDPOINT",
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_API_BASE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-env-key")
    cfg = LLMProviderConfig.from_environment("deepseek-flash")
    assert cfg.endpoint == _DEEPSEEK_URL
    assert cfg.timeout_seconds == 60.0
    assert _is_deepseek(cfg) and not _is_gemini(cfg)

    monkeypatch.setenv("DEEPSEEK_API_BASE", "https://api.deepseek.com/")
    cfg_base = LLMProviderConfig.from_environment("deepseek-flash")
    assert cfg_base.endpoint == "https://api.deepseek.com/chat/completions"

    monkeypatch.setenv("DEEPSEEK_API_BASE", "https://api.deepseek.com/chat/completions/")
    cfg_full = LLMProviderConfig.from_environment("deepseek-flash")
    assert cfg_full.endpoint == "https://api.deepseek.com/chat/completions"

    creds_path = tmp_path / "ds_creds.json"
    creds_path.write_text(
        json.dumps({"api_key": "ds-file-key", "endpoint": "https://api.deepseek.com"}),
        encoding="utf-8",
    )
    loaded_cfg = matrix_mod._load_llm_config("deepseek-flash", str(creds_path))
    assert loaded_cfg.endpoint == "https://api.deepseek.com/chat/completions"
    assert loaded_cfg.timeout_seconds == 60.0


def _start_deepseek_server() -> tuple[
    ThreadingHTTPServer, threading.Thread, str, list[dict[str, Any]]
]:
    captured: list[dict[str, Any]] = []
    cert_calls = 0

    class DeepSeekHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            nonlocal cert_calls
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            captured.append({"path": self.path, "body": body})
            thinking = body.get("thinking", {})
            sys_text = str(body["messages"][0]["content"])
            if "header_inv" in sys_text:
                cert_calls += 1
                time.sleep(0.005)
                if cert_calls == 1 and thinking == {"type": "enabled"}:
                    msg: dict[str, object] = {
                        "content": "",
                        "reasoning_content": "exhausted token budget while thinking",
                    }
                    usage = {
                        "prompt_tokens": 90,
                        "completion_tokens": 4096,
                        "completion_tokens_details": {"reasoning_tokens": 4096},
                    }
                else:
                    msg = {
                        "content": (
                            '```json\n{"header_inv":"VarSub(x,{\\"pkg:C\\"})",'
                            '"post_summary":"VarSub(x,{\\"pkg:C\\"})"}\n```'
                        ),
                        "reasoning_content": "fallback concise proof",
                    }
                    usage = {
                        "prompt_tokens": 90,
                        "completion_tokens": 900,
                        "completion_tokens_details": {"reasoning_tokens": 600},
                    }
            elif "strategy" in sys_text:
                msg = {"content": '```json\n{"strategy":"ConstKey"}\n```'}
                usage = {
                    "prompt_tokens": 40,
                    "completion_tokens": 180,
                    "completion_tokens_details": {"reasoning_tokens": 90},
                }
            else:
                msg = {"content": '```json\n{"candidates":["pkg.mod:Handler"]}\n```'}
                usage = {"prompt_tokens": 35, "completion_tokens": 18}
            raw = json.dumps({"model": "deepseek-flash", "choices": [{"message": msg}], "usage": usage}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), DeepSeekHandler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_port}", captured


def test_deepseek_transport_shaping_fences_billing_and_certsynth_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify DeepSeek Trap 1-3 defenses: json_object, prompt shaping, billing cap, fallback."""
    trace_log = tmp_path / "traces" / "deepseek_reasoning.jsonl"
    monkeypatch.setenv("PYTHONSTAN_REASONING_LOG", str(trace_log))
    server, thread, base, captured = _start_deepseek_server()
    try:
        cfg = LLMProviderConfig("deepseek-flash", base, "local-ds-key", timeout_seconds=60.0)
        client = OpenAICompatibleLiveLLMClient(cfg)

        seed_resp = client.complete(LLMRequest("OpenSeed", "Resolve seed.", "slot x", 128))
        assert seed_resp.raw_text == '{"candidates":["pkg.mod:Handler"]}'
        assert (seed_resp.prompt_tokens, seed_resp.completion_tokens) == (35, 18)
        seed_hit = captured[0]
        assert seed_hit["path"] == "/chat/completions"
        assert seed_hit["body"]["response_format"] == {"type": "json_object"}
        assert seed_hit["body"]["stream"] is False
        assert seed_hit["body"]["thinking"] == {"type": "disabled"}
        assert seed_hit["body"]["max_tokens"] == 512

        dto = SliceTelemetryDTO("pkg.mod:fn", "def fn(x)", 3, 0.5, 0.25, 4, 64)
        gal_req = compress_slice_telemetry_prompt(dto)
        gal_resp = client.complete(gal_req)
        assert gal_resp.raw_text == '{"strategy":"ConstKey"}'
        assert (gal_resp.prompt_tokens, gal_resp.completion_tokens) == (40, 64)
        gal_body = captured[1]["body"]
        seed_sys = str(seed_hit["body"]["messages"][0]["content"])
        assert "BACKEND/ENGINE/CLASS/HANDLER/DRIVER/PLUGIN" in seed_sys
        assert "up to 5 verbatim candidate_menu items" in seed_sys
        assert gal_body["thinking"] == {"type": "disabled"}
        assert gal_body["max_tokens"] == 512
        gal_sys = str(gal_body["messages"][0]["content"])
        assert "Prefer 0-Insensitive when width<=2 or states>=budget/4" in gal_sys
        assert "const_key_ratio>=0.3, attr_ratio>=0.3, and states<budget/4" in gal_sys
        assert json.loads(gal_body["messages"][1]["content"]) == {
            "hotspot": "pkg.mod:fn",
            "signature": "def fn(x)",
            "width": 3,
            "const_key_ratio": 0.5,
            "attr_ratio": 0.25,
            "states": 4,
            "budget": 64,
        }

        short_gal = client.complete(LLMRequest("GaloisStrat", "Pick.", "[1,2,3]", 64))
        assert short_gal.raw_text == '{"strategy":"ConstKey"}'
        assert captured[2]["body"]["messages"][1]["content"] == "[1,2,3]"

        cert_req = LLMRequest("CertSynth", "Synthesize.", "loop site", 256)
        cert_resp = client.complete(cert_req)
        assert json.loads(cert_resp.raw_text)["header_inv"] == 'VarSub(x,{"pkg:C"})'
        assert (cert_resp.prompt_tokens, cert_resp.completion_tokens) == (90, 256)
        assert cert_resp.cold_latency_ms >= 5.0
        assert len(captured) == 5
        first_cert, retry_cert = captured[3]["body"], captured[4]["body"]
        cert_sys = str(first_cert["messages"][0]["content"])
        assert 'DictEntrySub second argument MUST be a double-quoted string literal "k"' in cert_sys
        assert "(use IterProgress for loop variable keys)" in cert_sys
        assert first_cert["thinking"] == {"type": "enabled"}
        assert first_cert["reasoning_effort"] == "high"
        assert first_cert["max_tokens"] == 4096
        assert retry_cert["thinking"] == {"type": "disabled"}
        assert retry_cert["max_tokens"] == 512

        lines = [json.loads(ln) for ln in trace_log.read_text(encoding="utf-8").splitlines()]
        assert len(lines) == 2
        assert lines[0]["reasoning_tokens"] == 4096
        assert lines[1]["completion_tokens"] == 256 and lines[1]["reasoning_tokens"] == 600
    finally:
        server.shutdown()
        thread.join()


def test_cross_backbone_table5_exporter_isolates_hashes(tmp_path: Path) -> None:
    """Export table5_cross_backbone_generalization.{csv,md} without mixing DeepSeek tree hashes."""
    gem_dir, ds_dir = tmp_path / "gem_run", tmp_path / "ds_run"
    (gem_dir / "cells").mkdir(parents=True)
    (ds_dir / "cells").mkdir(parents=True)
    base_cell = {
        "project_id": 10,
        "project_name": "proj10",
        "status": "OK",
        "loc": 1200,
        "truth_edges": 10,
        "hit_edges": 8,
        "cg_recall": 0.8,
        "matched_truth_pairs": [["a", "b"]],
        "closed_fn_bugs": 0,
        "callsite_fanouts": {"m|f|1": 4},
        "anchor_fanouts": {"a1": 4},
        "stage_activation_counters": {
            "open_seed_accepted": 2,
            "inductive_gate_accepted": 1,
            "galois_partitions_applied": 3,
        },
        "prompt_tokens": 120,
        "completion_tokens": 45,
        "analysis_cpu_sec": 1.0,
        "llm_api_cold_sec": 0.2,
        "peak_rss_mb": 50.0,
        "llm_cache_keys_used": 1,
        "from_real_api": True,
    }
    for pr in ("Target-0", "Target-Full"):
        fan = 4 if pr == "Target-0" else 2
        g_cell = {**base_cell, "analyzer_tree_sha256": "sha_gem", "preset": pr, "callsite_fanouts": {"m|f|1": fan}, "anchor_fanouts": {"a1": fan}}
        d_cell = {**g_cell, "analyzer_tree_sha256": "sha_ds", "hit_edges": 9 if pr == "Target-Full" else 8, "cg_recall": 0.9 if pr == "Target-Full" else 0.8}
        (gem_dir / "cells" / f"cell_p10_{pr}.json").write_text(json.dumps(g_cell), encoding="utf-8")
        (ds_dir / "cells" / f"cell_p10_{pr}.json").write_text(json.dumps(d_cell), encoding="utf-8")
    (ds_dir / "masked_types_39.json").write_text(
        json.dumps({"analyzer_tree_sha256": "sha_ds", "aggregates": {"Target-Full": {"macro_exact_narrow_match_rate": 0.75}}}),
        encoding="utf-8",
    )
    rc = export_mod.main(["--run-dir", str(gem_dir), "--compare-deepseek-dir", str(ds_dir)])
    assert rc == 0
    t5_csv = gem_dir / "paper_artifacts" / "table5_cross_backbone_generalization.csv"
    t5_md = gem_dir / "paper_artifacts" / "table5_cross_backbone_generalization.md"
    assert t5_csv.is_file() and t5_md.is_file()
    with t5_csv.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    assert tuple(rows[0]) == export_mod.CROSS_HEADERS
    assert [(r[0], r[1], r[3], r[8]) for r in rows[1:]] == [
        ("gemini-3.8-flash", "Target-0", "0.8000", "1.0000"),
        ("gemini-3.8-flash", "Target-Full", "0.8000", "0.5000"),
        ("deepseek-flash", "Target-0", "0.8000", "1.0000"),
        ("deepseek-flash", "Target-Full", "0.9000", "0.5000"),
    ]
    verdict = json.loads((gem_dir / "paper_artifacts" / "exit_gates_verdict.json").read_text(encoding="utf-8"))
    assert verdict["analyzer_tree_sha256"] == "sha_gem"
    assert verdict["summary"]["unique_analyzer_tree_hashes"] == 1


def test_deepseek_messages_dev6_symptom_suffixes_and_isolation(
    local_provider: tuple[str, list[dict[str, object]]],
) -> None:
    """Verify refined OpenSeed, CertSynth, and GaloisStrat suffixes stay DeepSeek-scoped."""
    seed_msgs = _deepseek_messages(LLMRequest("OpenSeed", "BaseSeed.", "u", 64))
    assert seed_msgs[0]["content"] == (
        "BaseSeed. When focus_line imports or accesses an external service, proxy, registry, or "
        "factory and matched_clues specify a project BACKEND/ENGINE/CLASS/HANDLER/DRIVER/PLUGIN "
        "target present in candidate_menu, include those matching module:Class or module:func "
        'entries (up to 5 verbatim candidate_menu items). Output raw JSON '
        '{"candidates":["module:qualname"]} only without markdown fences.'
    )
    cert_msgs = _deepseek_messages(LLMRequest("CertSynth", "BaseCert.", "u", 64))
    assert cert_msgs[0]["content"] == (
        'BaseCert. Output raw JSON {"header_inv":"...","post_summary":"..."} only; never use '
        'Python and/or/==/isinstance, DictEntrySub second argument MUST be a double-quoted string '
        'literal "k" (use IterProgress for loop variable keys), use semicolon-separated '
        "RelInv-DSL clauses only, and weaken header_inv on CONSECUTION_FAIL."
    )
    gal_msgs = _deepseek_messages(LLMRequest("GaloisStrat", "BaseGal.", "u", 64))
    assert gal_msgs[0]["content"] == (
        "BaseGal. Prefer 0-Insensitive when width<=2 or states>=budget/4; select "
        "1-RecvCls+ConstKey ONLY when const_key_ratio>=0.3, attr_ratio>=0.3, and states<budget/4. "
        'Output raw JSON {"strategy":"..."} only without markdown fences.'
    )
    pure_msgs = _deepseek_messages(LLMRequest("PureLLM", "BasePure.", "u", 64))
    assert pure_msgs[0]["content"] == "BasePure. Output raw JSON only without markdown fences."

    endpoint, received = local_provider
    OpenAICompatibleLiveLLMClient(LLMProviderConfig("gpt-test", endpoint, "k")).complete(_REQUEST)
    oai_messages = cast("list[dict[str, str]]", received[-1]["messages"])
    assert oai_messages[0]["content"] == "System"
