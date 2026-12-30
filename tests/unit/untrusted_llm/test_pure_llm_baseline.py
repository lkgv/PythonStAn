"""Test static source chunking, 2048-token budget accounting, and truncated JSON salvage."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pythonstan.frontend.ast_loader import LoadedSourceFile, load_python_ast
from pythonstan.tcb_core.protocols import RawCallEdgeDTO
from pythonstan.untrusted_llm.budget_and_cache import (
    LLMRequest,
    LLMResponse,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)
from pythonstan.untrusted_llm.pure_llm_baseline import (
    _MAX_OUTPUT_TOKENS,
    PureLLMBaselineRunner,
    _decode_predictions,
    chunk_source_under_token_budget,
)


class _Provider:
    def __init__(self, *outcomes: LLMResponse | Exception) -> None:
        self.requests: list[LLMRequest] = []
        self._outcomes = iter(outcomes)

    def complete(self, req: LLMRequest) -> LLMResponse:
        self.requests.append(req)
        outcome = next(self._outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _source(root: Path, name: str, text: str) -> LoadedSourceFile:
    file = root / f"{name}.py"
    file.write_text(text, encoding="utf-8")
    return load_python_ast(str(file), name)


def test_chunk_boundary_and_oversized_source(tmp_path: Path) -> None:
    """Sort files stably, preserve decorators, and split long statements losslessly."""
    first = _source(tmp_path, "a", "@dec\ndef f():\n    return 1\n\nclass C:\n    pass\n")
    second = _source(tmp_path, "b", 'x = "' + "x" * 90 + '"\nprint(x)\n')
    empty = _source(tmp_path, "c", "")
    chunks = chunk_source_under_token_budget((second, empty, first), 28)
    assert chunks[:2] == (
        ("a", "@dec\ndef f():\n    return 1\n\n"),
        ("a", "class C:\n    pass\n"),
    )
    assert all(len(code) <= 28 and module == "b" for module, code in chunks[2:])
    assert "".join(code for _, code in chunks[2:]) == second.source_code
    with pytest.raises(ValueError, match="positive"):
        chunk_source_under_token_budget((first,), 0)


def test_budget_exhaustion_uses_cached_predictions_without_another_charge(tmp_path: Path) -> None:
    """One costly request leaves insufficient quota, and cached results are reusable."""
    assert _MAX_OUTPUT_TOKENS == 2048
    type_row = {"lexical_scope": "f", "var_location": "x", "inferred_types": ["builtins.int"]}
    edge_row = {"caller_scope": "f", "callsite_line": 5, "callee_qualname": "b:g"}
    raw = json.dumps({"types": [type_row], "call_edges": [edge_row]})
    provider = _Provider(LLMResponse(raw, 500, 1900, False))
    ledger = PriorityTokenBudgetLedger(3000)
    cache = SQLiteResponseCache(":memory:")
    runner = PureLLMBaselineRunner(provider, ledger, cache, "fixture")
    files = (_source(tmp_path, "a", "x = 2\n"), _source(tmp_path, "b", "y = 3\n"))
    expected = (
        (("a", "f", "x", ("builtins.int",)),),
        (RawCallEdgeDTO("a", "f", 5, "b:g", "HeuristicSeed"),),
    )
    assert runner.infer_project_directly(files) == expected
    assert runner.infer_project_directly(files) == expected
    assert len(provider.requests) == 1
    assert provider.requests[0].task_kind == "PureLLM"
    assert provider.requests[0].max_output_tokens == 2048
    assert json.loads(provider.requests[0].user_prompt)["first_line"] == 1
    assert ledger.tokens_used() == 2400 and ledger.remaining_tokens() == 600
    cache.close()


def test_rejects_malformed_model_rows_and_normalizes_deduplication(tmp_path: Path) -> None:
    """Only typed rows enter the result, and repeated names and edges are deduplicated."""
    ty = {"lexical_scope": "f", "var_location": "x", "inferred_types": ["z", "a", "z", 7, ""]}
    edge = {"caller_scope": "f", "callsite_line": 2, "callee_qualname": "p:g"}
    raw = json.dumps(
        {
            "types": [2, {}, ty, dict(ty, var_location=0), dict(ty, inferred_types=None)],
            "call_edges": [
                {},
                edge,
                edge,
                dict(edge, callsite_line=False),
                dict(edge, callsite_line=0),
                dict(edge, callee_qualname=3),
            ],
        }
    )
    ledger = PriorityTokenBudgetLedger(5000)
    provider = _Provider(
        LLMResponse("{broken", 20, 1, False),
        LLMResponse("[]", 20, 1, False),
        LLMResponse(raw, 20, 100, True),
    )
    cache = SQLiteResponseCache(":memory:")
    files = tuple(_source(tmp_path, module, "pass\n") for module in ("a", "b", "c"))
    output = PureLLMBaselineRunner(provider, ledger, cache, "fixture").infer_project_directly(files)
    assert output[0] == (("c", "f", "x", ("a", "z")),)
    assert output[1] == (RawCallEdgeDTO("c", "f", 2, "p:g", "HeuristicSeed"),)
    assert ledger.tokens_used() == 42
    cache.close()


@pytest.mark.parametrize(
    ("outcome", "expected_usage", "failure"),
    [
        (TimeoutError("timeout"), 0, None),
        (LLMResponse("{}", 1, -1, False), 0, "negative"),
        (LLMResponse("{}", 3000, 1, False), 3001, "exceeded"),
    ],
)
def test_provider_failures_release_pending_budget(
    tmp_path: Path,
    outcome: LLMResponse | Exception,
    expected_usage: int,
    failure: str | None,
) -> None:
    """Failures leave no pending reservation and preserve actual billed evidence."""
    provider = _Provider(outcome)
    ledger = PriorityTokenBudgetLedger(4000)
    cache = SQLiteResponseCache(":memory:")
    runner = PureLLMBaselineRunner(provider, ledger, cache, "fixture")
    files = (_source(tmp_path, "m", "pass\n"),)
    if failure is None:
        assert runner.infer_project_directly(files) == ((), ())
    else:
        with pytest.raises(ValueError, match=failure):
            runner.infer_project_directly(files)
    assert ledger.tokens_used() == expected_usage
    assert ledger.remaining_tokens() == 4000 - expected_usage
    cache.close()


def test_truncated_json_salvage_and_relative_scope_coordinate_normalization(
    tmp_path: Path,
) -> None:
    """Salvage complete objects from unclosed JSON arrays and normalize scope coordinates."""
    truncated_mid_edges = (
        '{"types":['
        '{"lexical_scope":"pkg.mod.Worker.run","var_location":"self.count","inferred_types":["builtins.int"]},'
        '{"lexical_scope":"pkg.mod.<module>","var_location":"FLAG","inferred_types":["builtins.bool"]},'
        '{"lexical_scope":"pkg.mod:helper","var_location":"return","inferred_types":["builtins.str"]}'
        '],"call_edges":['
        '{"caller_scope":"pkg.mod.Worker.run","callsite_line":8,"callee_qualname":"pkg.mod:helper"},'
        '{"caller_scope":"pkg.mod.Worker.run","callsite_line":12,"callee_qu'
    )
    truncated_mid_types = (
        '{"types":['
        '{"lexical_scope":"helper","var_location":"x","inferred_types":["builtins.int"]},'
        '{"lexical_scope":"helper","var_loc'
    )
    decoded_a = _decode_predictions(truncated_mid_edges)
    assert isinstance(decoded_a.get("types"), list) and len(decoded_a["types"]) == 3
    assert isinstance(decoded_a.get("call_edges"), list) and len(decoded_a["call_edges"]) == 1
    decoded_b = _decode_predictions(truncated_mid_types)
    assert isinstance(decoded_b.get("types"), list) and len(decoded_b["types"]) == 1

    pkg_dir = tmp_path / "pkg"
    pkg_dir.mkdir()
    mod_path = pkg_dir / "mod.py"
    mod_path.write_text("FLAG = True\n", encoding="utf-8")
    loaded = load_python_ast(str(mod_path), "pkg.mod")

    provider = _Provider(LLMResponse(truncated_mid_edges, 120, 2048, False))
    ledger = PriorityTokenBudgetLedger(10_000)
    cache = SQLiteResponseCache(":memory:")
    runner = PureLLMBaselineRunner(provider, ledger, cache, "live-fixture")
    inferred_types, inferred_edges = runner.infer_project_directly((loaded,))
    assert inferred_types == (
        ("pkg.mod", "<module>", "FLAG", ("builtins.bool",)),
        ("pkg.mod", "Worker.run", "self.count", ("builtins.int",)),
        ("pkg.mod", "helper", "<return>", ("builtins.str",)),
    )
    assert inferred_edges == (
        RawCallEdgeDTO("pkg.mod", "pkg.mod.Worker.run", 8, "pkg.mod:helper", "HeuristicSeed"),
    )
    sys_prompt = provider.requests[0].system_prompt
    assert "lexical_scope" in sys_prompt and "<module>" in sys_prompt and "<return>" in sys_prompt
    cache.close()


def test_live_model_compact_chunking_interleaving_and_empty_cache_guard(tmp_path: Path) -> None:
    """Live models use 2200-char chunks, <=14 high-density interleaved chunks, call_edges-first prompt, and skip empty cache puts."""
    assert chunk_source_under_token_budget.__defaults__ == (6000,)
    big_body = "".join(f"def fn_{i}(x):\n    return fn_{(i + 1) % 80}(x)\n\n" for i in range(80))
    lib_files = [
        _source(tmp_path, f"mod_{idx}", big_body if idx < 3 else f"def helper_{idx}(v):\n    return v\n")
        for idx in range(12)
    ]
    test_files = [
        _source(tmp_path, f"test_mod_{idx}", f"def test_{idx}():\n    return helper_{idx}(1)\n")
        for idx in range(8)
    ]
    all_files = (*lib_files, *test_files)

    edge_first_truncated = (
        '{"call_edges":[{"caller_scope":"mod_0.fn_0","callsite_line":2,'
        '"callee_qualname":"mod_0:fn_1"}],"types":[{"lexical_scope":"fn_0",'
        '"var_location":"<return>","inferred_types":["builtins.int"]},{"lexical_sc'
    )
    outcomes = [LLMResponse("   \n  ", 20, 0, False)] + [
        LLMResponse(edge_first_truncated, 80, 120, False) for _ in range(20)
    ]
    provider = _Provider(*outcomes)
    cache = SQLiteResponseCache(":memory:")
    runner = PureLLMBaselineRunner(
        provider, PriorityTokenBudgetLedger(200_000), cache, "gemini-3.8-flash"
    )
    inferred_types, inferred_edges = runner.infer_project_directly(all_files)
    assert len(provider.requests) == 14
    live_sys = provider.requests[0].system_prompt
    assert live_sys.index('"call_edges"') < live_sys.index('"types"')
    payloads = [json.loads(req.user_prompt) for req in provider.requests]
    assert all(len(str(p["source"])) <= 2200 for p in payloads)
    assert any(str(p["module"]).startswith("test_mod_") for p in payloads)
    assert any(int(p["first_line"]) > 1 for p in payloads if p["module"] == "mod_0")
    assert inferred_edges and inferred_types

    # Empty whitespace response on chunk 0 was NOT cached, so a second run re-queries chunk 0 only.
    provider_retry = _Provider(LLMResponse("{}", 20, 5, False))
    runner_retry = PureLLMBaselineRunner(
        provider_retry, PriorityTokenBudgetLedger(200_000), cache, "gemini-3.8-flash"
    )
    runner_retry.infer_project_directly(all_files)
    assert len(provider_retry.requests) == 1

    # Offline recorded-v2 preserves original 6000-char chunking and types-first _SYSTEM_PROMPT.
    off_provider = _Provider(LLMResponse("{}", 10, 5, False))
    PureLLMBaselineRunner(
        off_provider, PriorityTokenBudgetLedger(50_000), SQLiteResponseCache(":memory:"), "recorded-v2"
    ).infer_project_directly((lib_files[0],))
    assert len(off_provider.requests) == 1
    off_sys = off_provider.requests[0].system_prompt
    assert off_sys.index('"types"') < off_sys.index('"call_edges"')
    cache.close()
