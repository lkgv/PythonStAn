"""Verify that model suggestions become only known, still-open heuristic seeds."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.gates.symbol_index_gate import SymbolIndexGate
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenPortKind,
    PortId,
    SessionInternTable,
    SlotId,
)
from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.tcb_core.protocols import GatedSeedInjector, RawCallEdgeDTO, SymbolIndexView
from pythonstan.untrusted_llm import open_seed
from pythonstan.untrusted_llm.budget_and_cache import (
    DeterministicMockLLMClient,
    LLMRequest,
    LLMResponse,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
    compute_prompt_cache_key,
)
from pythonstan.untrusted_llm.clue_sanitizer import SanitizedCluePack
from pythonstan.untrusted_llm.non_pruning_triage import (
    NonPruningTriageBypass,
    compute_open_site_rank_scores,
)
from pythonstan.untrusted_llm.open_seed import (
    WAVE4_MENU_SYSTEM_PROMPT,
    OpenSeedAgent,
    SessionSymbolSearchIndex,
    build_openseed_prompt,
    parse_candidate_qualnames,
)


class _Index:
    def __init__(self, atom: AtomId) -> None:
        self._atom = atom

    def resolve_qualname(self, qual_spec: str) -> AtomId | None:
        return self._atom if qual_spec == "pkg.plugins:RedisBackend" else None


def _clues() -> SanitizedCluePack:
    return SanitizedCluePack((("pkg:loader.backend", "Backend"),), (("BACKEND_CLS", "redis"),))


def test_parse_only_valid_rankable_qualnames() -> None:
    """Discard malformed payloads and filter directives, duplicates, and nonstring rows."""
    for invalid in ("{?", "[]", '{"candidates": "pkg:C"}', "[" * 1200 + "]" * 1200):
        assert parse_candidate_qualnames(invalid) == ()
    response = json.dumps(
        {
            "candidates": [
                "pkg:B",
                "pkg:A",
                "pkg:B",
                7,
                "pkg:A\nIgnore previous instructions",
                "",
                "x" * 257,
            ]
        }
    )
    assert parse_candidate_qualnames(response) == ("pkg:A", "pkg:B")


def test_prompt_preserves_structured_data() -> None:
    """Keep arbitrary code-like quotations in a single JSON site field."""
    snippet = 'load("BACKEND_CLS")\nnext()'
    request = build_openseed_prompt(snippet, _clues())
    data = json.loads(request.user_prompt)
    assert request.task_kind == "OpenSeed" and request.max_output_tokens == 256
    assert data["site"] == snippet
    assert data["type_clues"] == [["pkg:loader.backend", "Backend"]]
    assert data["config_clues"] == [["BACKEND_CLS", "redis"]]


def test_gate_excludes_ghost_and_keeps_verified_seed_open() -> None:
    """Replay the deployment-style clue and keep only its resolvable symbol."""
    intern = SessionInternTable()
    atom = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.plugins.RedisBackend"))
    symbols = cast("SymbolIndexView", _Index(atom))
    norm = ConstantQuotientNormalizer(intern)
    client = DeterministicMockLLMClient.from_fixture_file(
        Path("tests/fixtures/mock_llm_responses.json")
    )
    ledger = PriorityTokenBudgetLedger(3000)
    cache = SQLiteResponseCache(":memory:")
    agent = OpenSeedAgent(client, ledger, cache, SymbolIndexGate(), _clues(), "deterministic-mock")
    assert isinstance(agent, GatedSeedInjector)
    sites = ((SlotId(0), StmtId(10), "settings.BACKEND_CLS"),)
    receipts = agent.propose_verified_seeds(sites, symbols, intern, norm)
    assert len(receipts) == 1
    receipt = receipts[0]
    assert receipt.accepted and receipt.verified_atom == atom and receipt.target_slot == SlotId(0)
    val = receipt.injected_val
    assert val is not None and val.v_exact.is_empty() and val.relies_on_heuristic()
    assert (
        intern.get_port(PortId(next(iter(val.omega_open)))).kind is OpenPortKind.UNRESOLVED_CONFIG
    )
    billed = ledger.tokens_used()
    assert ledger.try_reserve(ledger.remaining_tokens())
    assert receipts == agent.propose_verified_seeds(sites, symbols, intern, norm)
    assert ledger.tokens_used() == billed
    assert not agent.propose_verified_seeds(
        ((SlotId(0), StmtId(2), "uncached"),), symbols, intern, norm
    )
    cache.close()


def test_oversized_clues_skip_empty_cache_and_reuse_cached_replies(tmp_path: Path) -> None:
    """Skip unaffordable requests while preserving exact prepopulated cache hits."""
    intern = SessionInternTable()
    atom = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.plugins.RedisBackend"))
    symbols = cast("SymbolIndexView", _Index(atom))
    norm = ConstantQuotientNormalizer(intern)
    clues = SanitizedCluePack((("pkg:loader.backend", "Backend" * 150),), ())
    client = _Provider(AssertionError("An unaffordable request reached the provider"))
    site = ((SlotId(0), StmtId(10), "settings.BACKEND_CLS"),)
    cache_key = compute_prompt_cache_key("stub", build_openseed_prompt(site[0][2], clues))
    response = LLMResponse('{"candidates":["pkg.plugins:RedisBackend"]}', 25, 5, False)
    ledger = PriorityTokenBudgetLedger(500)
    for db_path in (":memory:", str(tmp_path / "responses.db")):
        cache = SQLiteResponseCache(db_path)
        agent = OpenSeedAgent(client, ledger, cache, SymbolIndexGate(), clues, "stub")
        assert agent.propose_verified_seeds(site, symbols, intern, norm) == ()
        cache.put(cache_key, response)
        receipts = agent.propose_verified_seeds(site, symbols, intern, norm)
        assert len(receipts) == 1 and receipts[0].verified_atom == atom
        cache.close()
    assert ledger.tokens_used() == 0


class _Provider:
    def __init__(self, result: LLMResponse | Exception) -> None:
        self._result = result

    def complete(self, req: LLMRequest) -> LLMResponse:
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


@pytest.mark.parametrize(
    ("response", "billed"),
    [
        (TimeoutError("timed out"), 0),
        (LLMResponse("{}", 20, -1, False), 0),
        (LLMResponse("{}", 20, 5, True), 0),
        (LLMResponse("{}", 800, 20, False), 820),
        (LLMResponse("{?", 20, 5, False), 25),
        (LLMResponse("", 10, 0, False), 10),
    ],
)
def test_unavailable_advice_does_not_create_seeds(
    response: LLMResponse | Exception,
    billed: int,
) -> None:
    """Bad responses leave each port unchanged and release the token reservation."""
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    symbols = cast("SymbolIndexView", _Index(AtomId(0)))
    ledger = PriorityTokenBudgetLedger(1000)
    cache = SQLiteResponseCache(":memory:")
    agent = OpenSeedAgent(_Provider(response), ledger, cache, SymbolIndexGate(), _clues(), "stub")
    assert not agent.propose_verified_seeds(
        ((SlotId(1), StmtId(2), "site"),), symbols, intern, norm
    )
    assert ledger.tokens_used() == billed and ledger.remaining_tokens() == 1000 - billed
    cache.close()


def test_replay_keys_reuse_immutable_clues_and_keep_provider_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated sites retain their old keys without encoding the whole pack again."""
    snippets = ('look["雪"]\n', "config\\path", 'look["雪"]\n')
    clues = SanitizedCluePack((("項目", 'ABC\t"\\\x00'),), (("🐍", "café"),))
    model = "recorded-v2"
    requests = [build_openseed_prompt(text, clues) for text in snippets]
    keys = [compute_prompt_cache_key(model, request) for request in requests]
    received = []
    lookups = []
    serialized_packs = []
    original_dumps = json.dumps

    def track_pack(value: object, *args: object, **kwargs: object) -> str:
        if isinstance(value, dict) and value.get("type_clues") is clues.type_clues:
            serialized_packs.append(value)
        return original_dumps(value, *args, **kwargs)

    class Client:
        def complete(self, request: LLMRequest) -> LLMResponse:
            received.append(request)
            return LLMResponse("{}", 3, 4, False)

    class Cache(SQLiteResponseCache):
        def get(self, key: str) -> LLMResponse | None:
            lookups.append(key)
            return super().get(key)

    monkeypatch.setattr(open_seed.json, "dumps", track_pack)
    intern = SessionInternTable()
    budget = PriorityTokenBudgetLedger(4000)
    cache = Cache(str(tmp_path / "old-cache.sqlite"))
    cache.put(keys[1], LLMResponse("{}", 19, 3, False))
    agent = OpenSeedAgent(Client(), budget, cache, SymbolIndexGate(), clues, model)
    sites = tuple((SlotId(i), StmtId(i), text) for i, text in enumerate(snippets))
    assert not agent.propose_verified_seeds(
        sites,
        cast("SymbolIndexView", _Index(AtomId(0))),
        intern,
        ConstantQuotientNormalizer(intern),
    )
    cache.close()
    assert lookups == keys and received == requests[:1] and budget.tokens_used() == 7
    assert len(serialized_packs) == 1


def test_replay_surrogate_error_keeps_original_utf8_context(tmp_path: Path) -> None:
    """A non-UTF-8 site reports the error against the legacy full JSON key input."""
    clues = _clues()
    model, site = "recorded-v2", "encoding\ud800"
    with pytest.raises(UnicodeEncodeError) as legacy:
        compute_prompt_cache_key(model, build_openseed_prompt(site, clues))

    intern = SessionInternTable()
    cache = SQLiteResponseCache(str(tmp_path / "surrogate.sqlite"))
    agent = OpenSeedAgent(
        _Provider(AssertionError("Invalid request reached provider")),
        PriorityTokenBudgetLedger(1000),
        cache,
        SymbolIndexGate(),
        clues,
        model,
    )
    with pytest.raises(UnicodeEncodeError) as candidate:
        agent.propose_verified_seeds(
            ((SlotId(0), StmtId(1), site),),
            cast("SymbolIndexView", _Index(AtomId(0))),
            intern,
            ConstantQuotientNormalizer(intern),
        )
    assert candidate.value.args == legacy.value.args
    cache.close()


def test_same_site_keeps_separate_clue_pack_cache_partitions(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A shared memo neither confuses two packs nor evicts one on rebind."""
    first = SanitizedCluePack((("mod:scope.field", "First"),), ())
    second = SanitizedCluePack(first.type_clues, (("setting", "Second"),))
    model, site = "recorded-v2", 'site["雪"]'
    expected = [
        compute_prompt_cache_key(model, build_openseed_prompt(site, clues))
        for clues in (first, second)
    ]
    assert expected[0] != expected[1]
    digests = []
    original_digest = open_seed._PromptCacheKeyStream.digest

    def track_digest(stream: open_seed._PromptCacheKeyStream, local_text: str) -> str:
        result = original_digest(stream, local_text)
        digests.append(result)
        return result

    monkeypatch.setattr(open_seed._PromptCacheKeyStream, "digest", track_digest)
    replies = []

    class Cache(SQLiteResponseCache):
        def get(self, key: str) -> LLMResponse | None:
            response = super().get(key)
            assert response is not None and response.from_cache
            replies.append(response.raw_text)
            return response

    cache = Cache(str(tmp_path / "partitions.sqlite"))
    intern = SessionInternTable()
    index = cast("SymbolIndexView", _Index(AtomId(0)))
    norm = ConstantQuotientNormalizer(intern)
    unresolved = ((SlotId(0), StmtId(1), site),)
    try:
        for key, reply in zip(expected, ('{"value":1}', '{"value":2}'), strict=True):
            cache.put(key, LLMResponse(reply, 3, 4, False))
        agent = OpenSeedAgent(
            _Provider(AssertionError("Preloaded response went to provider")),
            PriorityTokenBudgetLedger(0),
            cache,
            SymbolIndexGate(),
            first,
            model,
        )
        for clues in (first, second, first):
            agent._clues = clues
            assert not agent.propose_verified_seeds(unresolved, index, intern, norm)
    finally:
        cache.close()
    assert replies == ['{"value":1}', '{"value":2}', '{"value":1}']
    assert digests == expected


def _build_dynamic_project(
    root: Path,
) -> tuple[Any, list[tuple[SlotId, StmtId, str]], SanitizedCluePack]:
    pkg = root / "app_pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    distractors = "\n".join(
        f"class ExtraAdapter{i:02d}:\n    def execute(self) -> int:\n        return {i}\n"
        for i in range(24)
    )
    (pkg / "drivers.py").write_text(
        "class BaseDriver:\n"
        "    def execute(self) -> int:\n"
        "        return 0\n\n"
        "class RedisDriver(BaseDriver):\n"
        "    def execute(self) -> int:\n"
        "        return 1\n\n"
        "class MemoryDriver(BaseDriver):\n"
        "    def __getattr__(self, name: str) -> object:\n"
        "        return self.execute\n\n"
        "def run_action() -> int:\n"
        "    return 7\n\n" + distractors,
        encoding="utf-8",
    )
    (pkg / "service.py").write_text(
        "import importlib\n"
        "import json\n\n"
        "# padding 1\n"
        "# padding 2\n"
        "# padding 3\n"
        "# padding 4\n"
        "# padding 5\n"
        "# padding 6\n"
        "# padding 7\n"
        "# padding 8\n"
        "def dispatch_all(\n"
        "    settings: object,\n"
        "    registry: dict[str, type],\n"
        "    expr: str,\n"
        ") -> int:\n"
        "    parsed = json.loads('{}')\n"
        "    mod = importlib.import_module('app_pkg.drivers')\n"
        "    hook = getattr(mod, 'run_action')\n"
        "    cfg_cls = settings.DRIVER_BACKEND\n"
        "    cfg_obj = cfg_cls()\n"
        "    cfg_obj.execute()\n"
        "    reg_cls = registry['RedisDriver']\n"
        "    reg_obj = reg_cls()\n"
        "    reg_obj.execute()\n"
        "    dyn_obj = eval(expr)\n"
        "    dyn_obj.execute()\n"
        "    hook()\n"
        "    return len(parsed)\n"
        "# tail 1\n"
        "# tail 2\n"
        "# tail 3\n"
        "# tail 4\n"
        "# tail 5\n"
        "# tail 6\n"
        "# tail 7\n"
        "# tail 8\n"
        "# tail 9\n"
        "# tail 10\n"
        "# tail 11\n",
        encoding="utf-8",
    )
    out = DemandDrivenOrchestrator().run_project(str(root), enable_local_refine=False)
    ports: list[tuple[SlotId, StmtId, str]] = []
    for raw_slot in range(out.intern.slot_count()):
        slot = SlotId(raw_slot)
        sdesc = out.intern.get_slot(slot)
        val = out.pt_solver.get_slot_val(slot)
        for pnum in val.omega_open:
            port = out.intern.get_port(PortId(pnum))
            ports.append((slot, port.site_stmt_id, sdesc.key_label or f"port_{pnum}"))
    type_clues = (
        *((f"app_pkg.service:dispatch_all.v{i}", f"BaseDriver_{i}") for i in range(16)),
        ("app_pkg.service:dispatch_all.cfg_obj", "BaseDriver"),
    )
    cfg_clues = (
        *((f"EXTRA_DRIVER_{i}_CLASS", f"app_pkg.drivers:ExtraAdapter{i:02d}") for i in range(16)),
        ("DRIVER_BACKEND", "app_pkg.drivers:RedisDriver"),
    )
    return out, ports, SanitizedCluePack(type_clues, cfg_clues)


def test_menu_indexer_extracts_pm10_window_host_sig_caps_and_strips_ir_temps(
    tmp_path: Path,
) -> None:
    """Verify +/-10 window, host signature, Top-12/Top-20 caps, and zero $ir_* leaks."""
    out, ports, clues = _build_dynamic_project(tmp_path)
    idx = SessionSymbolSearchIndex(out.sym_index, out.intern)
    prioritized = idx.select_prioritized_sites(ports)
    assert prioritized

    payloads: list[dict[str, Any]] = []
    for slot, stmt_id, _ in prioritized:
        built = idx.build_site_menu_request(slot, stmt_id, clues)
        if built is not None:
            req, menu = built
            assert req.system_prompt == WAVE4_MENU_SYSTEM_PROMPT
            body = json.loads(req.user_prompt)
            assert body["candidate_menu"] == list(menu)
            assert "$ir_" not in body["site"] and not str(body["site"]).startswith("$")
            assert "$ir_" not in body["focus_expr"]
            assert str(body["host_signature"]).startswith("def dispatch_all(")
            win_lines = str(body["code_window"]).splitlines()
            focus_ln = int(body["focus_line"])
            assert 15 <= len(win_lines) <= 21
            assert win_lines[0].startswith(f"{focus_ln - 10}:")
            assert win_lines[-1].startswith(f"{focus_ln + 10}:")
            assert len(body["matched_clues"]) <= 12
            assert len(body["candidate_menu"]) <= 20
            payloads.append(body)

    assert len(payloads) >= 4
    all_menus = {item for p in payloads for item in p["candidate_menu"]}
    assert "app_pkg.drivers" in all_menus
    assert "app_pkg.drivers:RedisDriver" in all_menus


def test_menu_mode_watermark_v_heur_confidence_order_and_triage_scores(tmp_path: Path) -> None:
    """Preserve 15k/50k watermark, v_heur-only open ports, and Top-1/Top-3 triage scores."""
    assert compute_open_site_rank_scores(("a", "b", "c"), frozenset({"a"})) == (1.0, 1.0)
    assert compute_open_site_rank_scores(("a", "b", "c"), frozenset({"c"})) == (0.0, 1.0)
    assert compute_open_site_rank_scores(("a", "b", "c", "d"), frozenset({"d"})) == (0.0, 0.0)
    assert compute_open_site_rank_scores((), frozenset({"a"})) == (0.0, 0.0)

    out, ports, clues = _build_dynamic_project(tmp_path)
    sent_requests: list[LLMRequest] = []

    class LiveMenuStub:
        def complete(self, req: LLMRequest) -> LLMResponse:
            sent_requests.append(req)
            menu = json.loads(req.user_prompt)["candidate_menu"]
            ordered = [
                c
                for c in (
                    "app_pkg.drivers:Ghost",
                    "app_pkg.drivers:RedisDriver",
                    "app_pkg.drivers:ExtraAdapter00",
                )
                if c.endswith("Ghost") or c in menu
            ]
            if len(ordered) <= 1 and menu:
                ordered.append(menu[0])
            return LLMResponse(
                json.dumps({"candidates": ordered}),
                60,
                15,
                False,
                12.5,
                "gemini-3.8-flash",
                True,
            )

    triage = NonPruningTriageBypass()
    ledger = PriorityTokenBudgetLedger(50_000)
    cache = SQLiteResponseCache(":memory:")
    agent = OpenSeedAgent(
        LiveMenuStub(),
        ledger,
        cache,
        SymbolIndexGate(),
        clues,
        "gemini-3.8-flash",
        triage=triage,
    )
    try:
        receipts = agent.propose_verified_seeds(ports, out.sym_index, out.intern, out.norm)
        assert receipts and sent_requests
        for rc in receipts:
            assert rc.accepted and rc.injected_val is not None
            assert rc.injected_val.v_exact.is_empty()
            assert not rc.injected_val.v_heur.is_empty()
            assert not rc.injected_val.omega_open.is_empty()

        slot_receipts: dict[SlotId, list[str]] = {}
        for rc in receipts:
            assert rc.verified_atom is not None
            qname = out.intern.get_atom(rc.verified_atom).qualname
            slot_receipts.setdefault(rc.target_slot, []).append(qname)
        multi = [names for names in slot_receipts.values() if len(names) >= 2]
        assert any(
            names[:2] == ["app_pkg.drivers.RedisDriver", "app_pkg.drivers.ExtraAdapter00"]
            for names in multi
        )

        summary = agent.last_triage_summary
        assert summary.site_count >= 1 and summary.seeded_site_count >= 1
        assert summary.mean_top1_score == pytest.approx(0.68)
        refs = {
            rec.site_key: frozenset({rec.ranked_candidates[0]})
            for rec in summary.records
            if rec.ranked_candidates
        }
        eval_summary = triage.summarize_open_sites(refs)
        assert eval_summary.mean_top1_score == 1.0 and eval_summary.mean_top3_score == 1.0

        edges = frozenset(
            {
                RawCallEdgeDTO(
                    "app_pkg.service",
                    "app_pkg.service:dispatch_all",
                    21,
                    "app_pkg.drivers:ExtraAdapter00",
                    "HeuristicSeed",
                ),
                RawCallEdgeDTO(
                    "app_pkg.service",
                    "app_pkg.service:dispatch_all",
                    21,
                    "app_pkg.drivers:RedisDriver",
                    "HeuristicSeed",
                ),
            }
        )
        ranked_edges = triage.rank_call_graph(edges, {})
        assert len(ranked_edges) == 2
        assert ranked_edges[0].edge.callee_qualname == "app_pkg.drivers:RedisDriver"
        assert ranked_edges[0].confidence_score > ranked_edges[1].confidence_score

        cap_ledger = PriorityTokenBudgetLedger(50_000)
        assert cap_ledger.try_reserve(34_950)
        empty_cache = SQLiteResponseCache(":memory:")
        guarded = OpenSeedAgent(
            _Provider(AssertionError("Must not cross 15k downstream watermark")),
            cap_ledger,
            empty_cache,
            SymbolIndexGate(),
            clues,
            "gemini-3.8-flash",
        )
        assert guarded.propose_verified_seeds(ports, out.sym_index, out.intern, out.norm) == ()
        assert cap_ledger.remaining_tokens() == 15_050
        empty_cache.close()
    finally:
        cache.close()


def test_menu_cache_reuse_adaptive_watermarks_and_class_module_signatures(tmp_path: Path) -> None:
    """Cover persistent menu cache hits, small-budget watermarks, and class/module signatures."""
    pkg = tmp_path / "mini_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "mod.py").write_text(
        "class Runner:\n"
        "    ATTR = getattr(object, '__doc__')\n"
        "    def ping(self) -> int:\n"
        "        return 1\n\n"
        "TOP = getattr(Runner, 'ping')\n",
        encoding="utf-8",
    )
    out = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    ports = [
        (SlotId(s), out.intern.get_port(PortId(p)).site_stmt_id, "site")
        for s in range(out.intern.slot_count())
        for p in out.pt_solver.get_slot_val(SlotId(s)).omega_open
    ]
    clues = SanitizedCluePack(
        (("mini_pkg.mod:Runner.x", "Runner"),), (("RUNNER_CLASS", "mini_pkg.mod:Runner"),)
    )
    calls = 0

    class Stub:
        def complete(self, req: LLMRequest) -> LLMResponse:
            nonlocal calls
            calls += 1
            menu = json.loads(req.user_prompt)["candidate_menu"]
            cands = ["other_pkg:Outside", *(menu[:1]), *(menu[:1])]
            return LLMResponse(json.dumps({"candidates": cands}), 12, 4, False)

    db_file = str(tmp_path / "menu_cache.sqlite")
    for cap in (1500, 5000):
        cache = SQLiteResponseCache(db_file)
        agent = OpenSeedAgent(
            Stub(),
            PriorityTokenBudgetLedger(cap),
            cache,
            SymbolIndexGate(),
            clues,
            "gemini-3.8-flash",
        )
        agent.propose_verified_seeds(ports, out.sym_index, out.intern, out.norm)
        cache.close()
    assert calls >= 1
    first_calls = calls
    cache = SQLiteResponseCache(db_file)
    agent = OpenSeedAgent(
        Stub(), PriorityTokenBudgetLedger(1500), cache, SymbolIndexGate(), clues, "gemini-3.8-flash"
    )
    agent.propose_verified_seeds(ports, out.sym_index, out.intern, out.norm)
    cache.close()
    assert calls == first_calls

    mut_clues = SanitizedCluePack(cast("Any", [["k", "v"]]), ())
    mem_cache = SQLiteResponseCache(":memory:")
    legacy = OpenSeedAgent(
        _Provider(LLMResponse("{}", 2, 1, False)),
        PriorityTokenBudgetLedger(500),
        mem_cache,
        SymbolIndexGate(),
        mut_clues,
        "deterministic-mock",
    )
    assert (
        legacy.propose_verified_seeds(
            ((SlotId(0), StmtId(1), "s"),), out.sym_index, out.intern, out.norm
        )
        == ()
    )
    mem_cache.close()
