"""Unit tests for S9 external static baseline runners, zero-leakage reveal_type, and adapters."""

from __future__ import annotations

import json
from pathlib import Path

from benchmark.external_runners.common import (
    PYCG2_EXPECTED_SHA256,
    POTO_EXPECTED_COMMIT,
    build_project_symbol_map,
    collect_tool_receipt,
    compute_callsite_fanout_summary,
    expand_constructor_companions,
    normalize_project_qualname,
    stage_project_sources,
)
from benchmark.external_runners.run_callgraph_baselines import (
    _parse_jarvis_output,
    _parse_pycg2_output,
    _parse_pysa_call_graph,
)
from benchmark.external_runners.run_reveal_type_baselines import (
    _parse_pyre_stdout,
    _parse_pyright_json,
    _parse_pytype_diagnostics,
    instrument_masked_tree_for_reveal_type,
    normalize_revealed_type_string,
    verify_zero_annotation_leakage,
)
from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
from pythonstan.clients_and_eval.external_baseline_adapters import (
    adapt_external_baseline_output,
    export_manual_precision_sample_cards,
    fold_external_constructor_companions,
    load_external_baseline_report,
    load_external_cohort_reports,
    normalize_poto_plus_type_label,
)
from pythonstan.clients_and_eval.masked_type_evaluator import (
    extract_and_mask_pep484_annotations,
    write_masked_project_tree,
)
from pythonstan.frontend.ast_loader import discover_project_py_files, load_python_ast
from pythonstan.frontend.symbol_index import module_qualname_from_path


def test_poto_plus_type_label_normalization_rules() -> None:
    """Verify Union, Optional, Literal, containers, Self@Cls, and Any/Unknown/nothing/object -> ()."""
    for trivial in (
        "Any",
        "typing.Any",
        "typing_extensions.Any",
        "Unknown",
        "nothing",
        "NoReturn",
        "typing.NoReturn",
        "Never",
        "object",
        "builtins.object",
        "Optional[Any]",
        "Optional[Unknown]",
        "T",
        "_KT",
        "~T",
        "T@make",
    ):
        assert normalize_poto_plus_type_label(trivial, "pkg.mod", "Box") == ()
        assert normalize_revealed_type_string(trivial, site_module="pkg.mod", enclosing_class="Box") == ()

    assert normalize_poto_plus_type_label("Union[int, str]", "pkg.mod") == (
        "builtins.int",
        "builtins.str",
    )
    assert normalize_poto_plus_type_label("int | str | None", "pkg.mod") == (
        "NoneType",
        "builtins.int",
        "builtins.str",
    )
    assert normalize_poto_plus_type_label("Optional[Box]", "pkg.mod") == (
        "NoneType",
        "pkg.mod.Box",
    )
    assert normalize_poto_plus_type_label("Unknown | int", "pkg.mod") == ("builtins.int",)

    assert normalize_poto_plus_type_label("Literal[1, 2]", "pkg.mod") == ("builtins.int",)
    assert normalize_poto_plus_type_label("Literal['a', 'b|c']", "pkg.mod") == ("builtins.str",)
    assert normalize_poto_plus_type_label("typing.Literal[True, False]", "pkg.mod") == ("builtins.bool",)
    assert normalize_poto_plus_type_label("Literal[1, 'x', None]", "pkg.mod") == (
        "NoneType",
        "builtins.int",
        "builtins.str",
    )

    assert normalize_poto_plus_type_label("List[int]", "pkg.mod") == ("builtins.list",)
    assert normalize_poto_plus_type_label("typing.Dict[str, Any]", "pkg.mod") == ("builtins.dict",)
    assert normalize_poto_plus_type_label("Tuple[int, str]", "pkg.mod") == ("builtins.tuple",)
    assert normalize_poto_plus_type_label("type[Box]", "pkg.mod") == ("builtins.type",)
    assert normalize_poto_plus_type_label("Self@_AtomicFile", "pkg.mod", "_AtomicFile") == (
        "pkg.mod._AtomicFile",
    )
    assert normalize_poto_plus_type_label("(x: Unknown, y: int) -> str", "pkg.mod") == (
        "typing.Callable",
    )
    assert normalize_poto_plus_type_label(
        "BoundMethod[typing.Callable(Box.get)[[Named(self, Box)], int], Box]", "pkg.mod"
    ) == ("typing.Callable",)


def test_constructor_companion_folding_and_src_locals_canonicalization(tmp_path: Path) -> None:
    """Verify src.<pkg> remapping, .<locals>. restoration, and constructor companion folding."""
    src_pkg = tmp_path / "src" / "mypkg"
    src_pkg.mkdir(parents=True)
    (src_pkg / "__init__.py").write_text("from .core import Runner\n", encoding="utf-8")
    (src_pkg / "core.py").write_text(
        "class Runner:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "    def invoke(self) -> int:\n"
        "        return 1\n",
        encoding="utf-8",
    )
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_cli.py").write_text(
        "import mypkg\n"
        "def test_entry():\n"
        "    def nested_cmd():\n"
        "        r = mypkg.Runner()\n"
        "        return r.invoke()\n"
        "    return nested_cmd()\n",
        encoding="utf-8",
    )

    sym_map = build_project_symbol_map(tmp_path)
    stage_dir = tmp_path / "_staged_check"
    staged_map = stage_project_sources(sym_map, stage_dir, flatten_src_layout=True)
    assert (stage_dir / "mypkg" / "core.py").is_file()
    assert "src.mypkg.core" in staged_map.values()

    c1, in1 = normalize_project_qualname("mypkg.core.Runner.invoke", sym_map)
    assert (c1, in1) == ("src.mypkg.core.Runner.invoke", True)

    c2, in2 = normalize_project_qualname("tests.test_cli.test_entry.nested_cmd", sym_map)
    assert (c2, in2) == ("tests.test_cli.test_entry.<locals>.nested_cmd", True)

    c3, in3 = normalize_project_qualname("mypkg.Runner", sym_map)
    assert (c3, in3) == ("src.mypkg.core.Runner", True)

    c4, in4 = normalize_project_qualname("mypkg.core.$toplevel", sym_map)
    assert (c4, in4) == ("src.mypkg.core", True)

    comps = expand_constructor_companions(
        "tests.test_cli.test_entry.<locals>.nested_cmd",
        4,
        "src.mypkg.core.Runner.__init__",
        sym_map,
    )
    assert set(comps) == {"src.mypkg.core.Runner", "src.mypkg.core.Runner.__init__"}
    assert fold_external_constructor_companions(comps) == ("src.mypkg.core.Runner",)


def test_pysa_top_level_package_repo_prefix_normalization(tmp_path: Path) -> None:
    """Verify Pysa/Pyrefly 'repo.<mod>.<fn>' scratch prefix stripping when root __init__.py exists."""
    top_pkg = tmp_path / "top_pkg_case"
    top_pkg.mkdir()
    (top_pkg / "__init__.py").write_text(
        "def pkg_boot() -> int:\n    return 1\n",
        encoding="utf-8",
    )
    (top_pkg / "handlers.py").write_text(
        "class Base:\n    def handle(self) -> int:\n        return 1\n"
        "class Sub(Base):\n    def handle(self) -> int:\n        return 2\n",
        encoding="utf-8",
    )
    (top_pkg / "main.py").write_text(
        "from handlers import Base, Sub\n"
        "def entry(h: Base) -> int:\n"
        "    s = Sub()\n"
        "    return h.handle() + s.handle()\n",
        encoding="utf-8",
    )
    sym_map = build_project_symbol_map(top_pkg)
    assert normalize_project_qualname("repo.main.entry", sym_map) == ("main.entry", True)
    assert normalize_project_qualname("repo.handlers.Sub.handle", sym_map) == (
        "handlers.Sub.handle",
        True,
    )
    assert normalize_project_qualname("repo.$toplevel", sym_map) == ("top_pkg_case", True)
    assert normalize_project_qualname("repo.pkg_boot", sym_map) == ("top_pkg_case.pkg_boot", True)

    pysa_cg = tmp_path / "top_pysa_cg.json"
    pysa_cg.write_text(
        json.dumps(
            {
                "kind": "call_graph",
                "data": {
                    "filename": "main.py",
                    "callable": "repo.main.entry",
                    "calls": {
                        "3:8-3:13": {
                            "call": {
                                "init_calls": [
                                    {
                                        "target": "builtins.object.__init__",
                                        "receiver_class": "repo.handlers.Sub",
                                    }
                                ]
                            }
                        },
                        "4:11-4:21": {
                            "call": {"calls": [{"target": "Override[repo.handlers.Base.handle]"}]}
                        },
                    },
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    edges, _, rows = _parse_pysa_call_graph(
        pysa_cg,
        {"repo.handlers.Base.handle": ("repo.handlers.Sub.handle",)},
        sym_map,
    )
    assert rows == 1
    pairs = {canonical_call_pair(e.caller_scope, e.callee_qualname) for e in edges}
    assert pairs == {
        ("main.entry", "handlers.Sub"),
        ("main.entry", "handlers.Base.handle"),
        ("main.entry", "handlers.Sub.handle"),
    }


def test_zero_leakage_reveal_type_instrumentation_and_diagnostic_parsers(tmp_path: Path) -> None:
    """Verify 100% annotation stripping, class private-name mangling handling, and async gen safety."""
    pkg = tmp_path / "demo"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "service.py").write_text(
        "from typing import AsyncGenerator, Iterator, Optional\n\n"
        "GLOBAL_TAG: str = 'v1'\n\n"
        "class Box:\n"
        "    label: str\n"
        "    count: int = 0\n"
        "    def __init__(self, label: str) -> None:\n"
        "        self.label = label\n"
        "    def fetch(self, scale: int) -> Optional[int]:\n"
        "        if scale > 0:\n"
        "            res: int = scale * 2\n"
        "            return res\n"
        "        return None\n"
        "    def iter_items(self) -> Iterator[str]:\n"
        "        yield self.label\n"
        "    async def astream(self) -> AsyncGenerator[str, None]:\n"
        "        yield self.label\n",
        encoding="utf-8",
    )

    sym_map = build_project_symbol_map(tmp_path)
    loaded = [
        load_python_ast(fp, module_qualname_from_path(str(tmp_path), fp))
        for fp in discover_project_py_files(str(tmp_path))
    ]
    bench = extract_and_mask_pep484_annotations(loaded)
    assert bench.total_annotations >= 8

    masked_dir = tmp_path / "_masked"
    write_masked_project_tree(tmp_path, bench.masked_files, masked_dir)
    assert verify_zero_annotation_leakage(masked_dir) is True

    sites = tuple(sorted(bench.ground_truth.keys()))
    plan = instrument_masked_tree_for_reveal_type(masked_dir, sites, sym_map)
    assert plan.zero_leakage_verified is True
    assert plan.instrumented_site_count == len(sites)

    inst_code = (masked_dir / "demo" / "service.py").read_text(encoding="utf-8")
    compile(inst_code, "service.py", "exec")
    assert "reveal_type(___rt_" in inst_code

    pyre_out = (
        "demo/service.py:10:8 Revealed type [-1]: Revealed type for `_Box___rt_0` is `str`.\n"
        "demo/service.py:14:4 Revealed type [-1]: Revealed type for `___rt_2` is `typing.Optional[int]`.\n"
    )
    parsed_pyre = _parse_pyre_stdout(pyre_out)
    assert parsed_pyre[0] == ["str"]
    assert parsed_pyre[2] == ["typing.Optional[int]"]

    pyright_out = json.dumps(
        {
            "generalDiagnostics": [
                {"message": 'Type of "_Box___rt_0" is "Literal[\'v1\']"'},
                {"message": 'Type of "___rt_2" is "int | None"'},
            ]
        }
    )
    parsed_pyright = _parse_pyright_json(pyright_out)
    assert parsed_pyright[0] == ["Literal['v1']"]
    assert parsed_pyright[2] == ["int | None"]

    inst_lines = inst_code.splitlines()
    rt0_line = next(i + 1 for i, ln in enumerate(inst_lines) if "reveal_type(___rt_0)" in ln)
    pytype_out = f"{masked_dir / 'demo' / 'service.py'}:{rt0_line}:5: error: in <module>: str [reveal-type]\n"
    parsed_pytype = _parse_pytype_diagnostics(pytype_out, masked_dir)
    assert parsed_pytype[0] == ["str"]


def test_callgraph_parsers_and_static_report_adapter(tmp_path: Path) -> None:
    """Verify PyCG2/Jarvis/Pysa parsing, fanout summaries, precision sample cards, and JSON loader."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "app.py").write_text(
        "class Alpha:\n"
        "    def run(self):\n"
        "        return 1\n"
        "class Beta:\n"
        "    def run(self):\n"
        "        return 2\n"
        "def dispatch(x):\n"
        "    a = Alpha()\n"
        "    return x.run() + a.run()\n",
        encoding="utf-8",
    )
    sym_map = build_project_symbol_map(proj)

    pycg_raw = {
        "calls": {
            "app.dispatch": [
                {"line": 8, "col": 8, "callees": ["app.Alpha"]},
                {"line": 9, "col": 11, "callees": ["app.Alpha.run", "app.Beta.run"]},
                {"line": 9, "col": 21, "callees": ["app.Alpha.run"]},
            ]
        }
    }
    edges_pycg, sites_pycg = _parse_pycg2_output(pycg_raw, sym_map)
    fanout_pycg = compute_callsite_fanout_summary(sites_pycg, edges_pycg)
    assert fanout_pycg["mono_calls"] == 2
    assert fanout_pycg["poly_calls"] == 1
    assert fanout_pycg["call_edges"] == 3

    jarvis_raw = {"app.dispatch": ["app.Alpha", "app.Alpha.run", "app.Beta.run"]}
    edges_jarvis, sites_jarvis = _parse_jarvis_output(jarvis_raw, sym_map)
    assert {canonical_call_pair(e.caller_scope, e.callee_qualname) for e in edges_jarvis} == {
        ("app.dispatch", "app.Alpha"),
        ("app.dispatch", "app.Alpha.run"),
        ("app.dispatch", "app.Beta.run"),
    }
    assert all(e.callsite_line in (8, 9) for e in edges_jarvis)
    assert len(sites_jarvis) >= 2

    pysa_cg = tmp_path / "call-graph.json"
    pysa_cg.write_text(
        json.dumps(
            {
                "kind": "call_graph",
                "data": {
                    "filename": "app.py",
                    "callable": "app.dispatch",
                    "calls": {
                        "8:8-8:15": {
                            "call": {
                                "init_calls": [
                                    {"target": "builtins.object.__init__", "receiver_class": "app.Alpha"}
                                ]
                            }
                        },
                        "9:11-9:18": {
                            "call": {"calls": [{"target": "Override[app.Alpha.run]"}]}
                        },
                    },
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    edges_pysa, sites_pysa, rows_pysa = _parse_pysa_call_graph(
        pysa_cg, {"app.Alpha.run": ("app.Beta.run",)}, sym_map
    )
    assert rows_pysa == 1
    fanout_pysa = compute_callsite_fanout_summary(sites_pysa, edges_pysa)
    assert fanout_pysa["mono_calls"] == 1
    assert fanout_pysa["poly_calls"] == 1

    out_dir = tmp_path / "reports"
    out_dir.mkdir()
    for tool in ("pycg2", "jarvis", "pysa", "poto", "pytype", "pyright", "pyre"):
        report_json = out_dir / f"proj_{tool}.json"
        payload = {
            "schema_version": "s9_external_baseline_v1",
            "project_name": "proj",
            "tool_name": tool,
            "status": "OK",
            "loc": 9,
            "wall_time_sec": 1.25,
            "cpu_time_sec": 0.95,
            "peak_rss_mb": 64.5,
            "tool_receipt": {
                "tool_name": tool,
                "version": "1.0",
                "path": f"/bin/{tool}",
                "sha256_or_commit": "abc123",
            },
            "edges": [
                {
                    "caller_module": "app",
                    "caller_scope": "app.dispatch",
                    "callsite_line": 9,
                    "callee_qualname": "app.Alpha.run",
                    "provenance": "Exact",
                },
                {
                    "caller_module": "app",
                    "caller_scope": "app.dispatch",
                    "callsite_line": 9,
                    "callee_qualname": "app.Beta.run",
                    "provenance": "Exact",
                },
            ],
            "callsite_targets": {
                "app.dispatch@8:8": ["app.Alpha", "app.Alpha.__init__"],
                "app.dispatch@9:11": ["app.Alpha.run", "app.Beta.run"],
            },
            "types": [
                {
                    "module": "app",
                    "lexical_scope": "dispatch",
                    "var_location": "a",
                    "inferred_types": ["app.Alpha"],
                },
                {
                    "module": "app",
                    "lexical_scope": "dispatch",
                    "var_location": "x",
                    "inferred_types": ["Unknown"],
                },
            ],
            "poto_dynamic_exec_count": 17 if tool == "poto" else 0,
            "poto_guarded_file_exec": 0,
            "zero_annotation_leakage_verified": tool in ("pytype", "pyright", "pyre"),
        }
        report_json.write_text(json.dumps(payload), encoding="utf-8")

        types_ev, edges_ev = adapt_external_baseline_output(tool, str(report_json))
        assert len(edges_ev) == 2
        assert types_ev[0].inferred_types == ("app.Alpha",)
        assert types_ev[1].inferred_types == ()

        rep = load_external_baseline_report(report_json)
        assert rep.status == "OK"
        assert rep.fanout.mono_calls == 1
        assert rep.fanout.poly_calls == 1
        assert rep.fanout.call_edges == 2
        assert rep.covered_site_count == 1
        assert rep.receipt is not None and rep.receipt.sha256_or_commit == "abc123"
        if tool == "poto":
            assert rep.poto_dynamic_exec_count == 17
            assert rep.poto_guarded_file_exec == 0

        truth = DynamicTraceBundle("proj", frozenset({("app.dispatch", "app.Alpha.run")}), {}, 0, False)
        cards = export_manual_precision_sample_cards(rep.edges, truth, sample_size=10, seed=42)
        assert "app.Beta.run" in cards

    cohort = load_external_cohort_reports(out_dir)
    assert len(cohort) == 7
    assert len(load_external_cohort_reports(out_dir, tool_name="pycg2")) == 1


def test_installed_tool_provenance_receipts() -> None:
    """Verify SHA-256 and commit pins on installed host binaries/repos."""
    pycg2_rec = collect_tool_receipt("pycg2")
    assert pycg2_rec.sha256_or_commit == PYCG2_EXPECTED_SHA256
    poto_rec = collect_tool_receipt("poto")
    assert poto_rec.sha256_or_commit == POTO_EXPECTED_COMMIT
    for name in ("jarvis", "pysa", "pytype", "pyright", "pyre"):
        rec = collect_tool_receipt(name)
        assert rec.version and rec.sha256_or_commit
