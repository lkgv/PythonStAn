"""Unit tests for S9 300-edge precision auditor, missed-edge taxonomy, 5-table exporter, and 18/18 gates."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from scripts.export_pl_topvenue_tables import TABLE1B_STEM, TABLE_STEMS, export_all_s9_artifacts
from scripts.s9_precision_and_taxonomy import (
    AUDIT_CSV_COLUMNS,
    DEFAULT_SAMPLE_SEED,
    TARGET_SAMPLE_SIZE,
    audit_sampled_polymorphic_edges,
    classify_missed_dynamic_edges,
)
from scripts.s9_table_formatters import FORBIDDEN_PLACEHOLDERS


def _make_sample_repo(base: Path) -> Path:
    repo = base / "demo_pkg"
    pkg = repo / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "service.py").write_text(
        "class Worker:\n"
        "    def run(self, x: int) -> int:\n"
        "        return x + 1\n\n"
        "class Other:\n"
        "    def ping(self) -> int:\n"
        "        return 0\n\n"
        "def dead_helper(a: int, b: int, c: int) -> int:\n"
        "    return a + b + c\n\n"
        "def dispatch(flag: bool) -> int:\n"
        "    w = Worker()\n"
        "    return w.run(5)\n\n"
        "def dynamic_loader(mod_name: str) -> object:\n"
        "    return eval(mod_name)\n",
        encoding="utf-8",
    )
    return repo


def test_300_edge_precision_auditor_deterministic_and_complete(tmp_path: Path) -> None:
    repo_dir = _make_sample_repo(tmp_path)
    roots = {"demo_pkg": repo_dir}
    tools = ("pycg2", "jarvis", "pysa", "Target-0", "Target-1B", "Target-Full")
    poly_edges: dict[str, dict[str, list[tuple[str, str]]]] = {}
    for tool in tools:
        edges: list[tuple[str, str]] = []
        for idx in range(60):
            if idx % 3 == 0 and tool != "Target-Full":
                edges.append(("demo.service.dispatch", f"demo.service.dead_helper_{idx}"))
            else:
                edges.append(("demo.service.dispatch", "demo.service.Worker.run"))
        poly_edges[tool] = {"demo_pkg": edges}

    out_csv_1 = tmp_path / "audit_1.csv"
    out_csv_2 = tmp_path / "audit_2.csv"
    p1 = audit_sampled_polymorphic_edges(poly_edges, roots, out_csv_1, seed=DEFAULT_SAMPLE_SEED)
    p2 = audit_sampled_polymorphic_edges(poly_edges, roots, out_csv_2, seed=DEFAULT_SAMPLE_SEED)
    assert p1 == p2
    assert out_csv_1.read_text(encoding="utf-8") == out_csv_2.read_text(encoding="utf-8")
    assert p1["Target-Full"] > p1["pycg2"]

    with out_csv_1.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == TARGET_SAMPLE_SIZE == 300
    for row in rows:
        assert tuple(row.keys()) == AUDIT_CSV_COLUMNS
        for val in row.values():
            assert val is not None and val.strip() not in FORBIDDEN_PLACEHOLDERS


def test_missed_edge_taxonomy_sums_to_100_percent(tmp_path: Path) -> None:
    repo_dir = _make_sample_repo(tmp_path)
    missed = {
        "demo_pkg": [
            ("demo.service.dispatch", "builtins. sorted"),
            ("demo.service.dynamic_loader", "demo.service.Other.ping"),
            ("tests.test_service.test_hook", "demo.service.Worker.run"),
            ("demo.service.dispatch", "demo.service.Worker.run"),
            ("demo.service.monkey_patch_env", "demo.service.custom_ dynamic"),
        ]
    }
    tax_csv = tmp_path / "table_missed_edge_taxonomy.csv"
    rows = classify_missed_dynamic_edges(
        missed, {"demo_pkg": repo_dir}, tax_csv, truncated_repos=frozenset({"demo_pkg"})
    )
    assert len(rows) == 6
    cats = rows[:-1]
    tot = rows[-1]
    assert tot["category_id"] == "TOTAL"
    assert tot["missed_edges"] == 5
    assert sum(int(r["missed_edges"]) for r in cats) == 5
    assert abs(sum(float(r["share_pct"]) for r in cats) - 100.0) <= 0.01


def _write_synthetic_s9_cohort(base: Path) -> tuple[Path, Path, Path, Path, Path, dict[str, Path]]:
    repo_dir = _make_sample_repo(base)
    gem_dir = base / "gem_runs"
    ds_dir = base / "ds_runs"
    ext_dir = base / "ext39"
    truth_dir = base / "truth39"
    (gem_dir / "cells").mkdir(parents=True)
    (ds_dir / "cells").mkdir(parents=True)
    (gem_dir / "masked_types").mkdir(parents=True)
    (ds_dir / "masked_types").mkdir(parents=True)
    truth_dir.mkdir(parents=True)

    truth_edges = [
        ["demo.service.dispatch", "demo.service.Worker.run"],
        ["demo.service.dispatch", "demo.service.Other.ping"],
        ["demo.service.dynamic_loader", "demo.service.Worker.run"],
        ["tests.test_demo", "demo.service.dispatch"],
    ]
    (truth_dir / "demo_pkg.json").write_text(
        json.dumps({"project_id": "demo_pkg", "dynamic_call_edges": truth_edges}), encoding="utf-8"
    )

    for tool, n_edges in (("pycg2", 1), ("jarvis", 1), ("pysa", 1), ("poto", 1)):
        tdir = ext_dir / tool
        tdir.mkdir(parents=True)
        (tdir / "demo_pkg.json").write_text(
            json.dumps(
                {
                    "tool_name": tool,
                    "tool_version": "1.0",
                    "project_id": "demo_pkg",
                    "status": "OK",
                    "wall_sec": 2.5,
                    "peak_rss_mb": 120.0,
                    "call_edges": truth_edges[:n_edges] + [["demo.service.dispatch", "demo.service.dead_x"]],
                    "callsite_targets": {"service.py:12": ["demo.service.Worker.run"]},
                }
            ),
            encoding="utf-8",
        )
    for ttool in ("pytype", "pyright", "pyre"):
        tdir = ext_dir / ttool
        tdir.mkdir(parents=True)
        (tdir / "demo_pkg.json").write_text(
            json.dumps(
                {
                    "tool_name": ttool,
                    "tool_version": "1.0",
                    "project_id": "demo_pkg",
                    "status": "OK",
                    "wall_sec": 3.0,
                    "peak_rss_mb": 180.0,
                    "revealed_types": [],
                }
            ),
            encoding="utf-8",
        )

    preset_specs = (
        ("Target-0", 1, 10),
        ("Target-0+", 1, 11),
        ("Target-1B", 2, 15),
        ("Target-1B-NoBackfill", 2, 13),
        ("Target-2A", 3, 16),
        ("Target-2B", 2, 16),
        ("Target-2C", 2, 17),
        ("Target-Full", 3, 18),
        ("Ungated-Slice-LLM", 1, 9),
        ("Ablation-Exhaustive-AI", 2, 15),
        ("Ablation-Weak-Update", 2, 12),
        ("Ablation-Heuristic-Fixed", 2, 15),
        ("Ablation-Uniform-Full", 2, 17),
    )
    for rdir in (gem_dir, ds_dir):
        for preset, hit_k, mono_k in preset_specs:
            cell = {
                "project_id": "demo_pkg",
                "preset": preset,
                "status": "OK",
                "project_loc": 4200,
                "static_edges": truth_edges[:hit_k] + [["demo.service.dispatch", "demo.service.Worker.run"]],
                "static_edge_count": hit_k + 1,
                "mono_callsite_count": mono_k,
                "poly_callsite_count": 3,
                "slice_ratio": 0.08,
                "per_query_cpu_ms": 12.5,
                "analysis_cpu_sec": 1.4,
                "peak_rss_mb": 95.0,
                "llm_online_wait_sec": 0.6 if "Full" in preset else 0.0,
                "estimated_cost_usd": 0.012 if "Full" in preset else 0.0,
                "closed_fn_bugs": 0,
            }
            (rdir / "cells" / f"demo_pkg__{preset}.json").write_text(json.dumps(cell), encoding="utf-8")
            msum = {
                "preset": preset,
                "solved_projects": 39,
                "coverage_pct": 72.5,
                "exact_match_covered_pct": 64.0,
                "sound_subset_match_covered_pct": 71.0,
                "partial_base_match_covered_pct": 85.0,
                "overall_base_recall_pct": 61.6,
                "mean_type_width": 1.18,
            }
            (rdir / "masked_types" / f"summary_{preset}.json").write_text(json.dumps(msum), encoding="utf-8")

    def _cg_block(f1: float, fp: int, c3_fp: int, c6_fp: int) -> dict[str, object]:
        cats = {
            f"C{i}": {"f1_pct": f1, "fp": (c3_fp if i == 3 else (c6_fp if i == 6 else 1)), "tp": 20, "fn": 0}
            for i in range(1, 8)
        }
        return {
            "overall": {
                "num_cases": 160,
                "tp": 500,
                "fp": fp,
                "fn": 0,
                "closed_world_fn": 0,
                "precision_pct": round(100.0 * 500 / (500 + fp), 2),
                "recall_pct": 100.0,
                "f1_pct": f1,
            },
            "by_category": cats,
        }

    pydy_json = base / "pydysem_160_results.json"
    pydy_payload = {
        "external": {
            "callgraph_baselines": {
                t: {"solved_cases": 160, "callgraph": _cg_block(78.0, 60, 12, 18)}
                for t in ("pycg2", "jarvis", "pysa", "poto")
            },
            "type_baselines": {},
        },
        "deterministic_presets": {
            "Target-0": {"callgraph": _cg_block(84.0, 50, 22, 36)},
            "Target-1B": {"callgraph": _cg_block(92.0, 30, 16, 38)},
            "Ablation-Weak-Update": {"callgraph": _cg_block(90.0, 36, 22, 38)},
        },
        "llm_presets": {
            m: {
                "Ungated-Slice-LLM": {"callgraph": _cg_block(82.0, 55, 20, 35)},
                "Target-2B": {"callgraph": _cg_block(94.0, 22, 16, 28)},
                "Target-2C": {"callgraph": _cg_block(93.5, 24, 16, 34)},
                "Target-Full": {"callgraph": _cg_block(96.5, 14, 16, 24)},
            }
            for m in ("gemini-3.8-flash", "deepseek-flash")
        },
        "c6_post_loop_and_context_fp_reduced": {
            "gemini-3.8-flash:Target-2B": 10,
            "gemini-3.8-flash:Target-2C": 4,
            "gemini-3.8-flash:Target-Full": 14,
        },
    }
    pydy_json.write_text(json.dumps(pydy_payload), encoding="utf-8")
    return gem_dir, ds_dir, ext_dir, pydy_json, truth_dir, {"demo_pkg": repo_dir}


def test_five_tables_export_zero_placeholders_and_18_gates_green(tmp_path: Path) -> None:
    gem_dir, ds_dir, ext_dir, pydy_json, truth_dir, roots = _write_synthetic_s9_cohort(tmp_path)
    out_dir = tmp_path / "tables_out"
    verdict = export_all_s9_artifacts(
        gemini_runs_dir=gem_dir,
        deepseek_runs_dir=ds_dir,
        ext_39_dir=ext_dir,
        pydysem_json=pydy_json,
        truth_dir=truth_dir,
        out_dir=out_dir,
        repo_roots=roots,
    )
    assert verdict["total_gates"] == 18
    assert verdict["passed_count"] == 18, [g for g in verdict["gates"] if not g["passed"]]
    assert verdict["all_green"] is True

    for stem in (*TABLE_STEMS, TABLE1B_STEM):
        for ext in ("csv", "md", "tex"):
            p = out_dir / f"{stem}.{ext}"
            assert p.is_file(), p
            content = p.read_text(encoding="utf-8")
            assert len(content) > 50
        with (out_dir / f"{stem}.csv").open("r", encoding="utf-8", newline="") as fh:
            for row in csv.reader(fh):
                for cell in row:
                    assert cell.strip() not in FORBIDDEN_PLACEHOLDERS, (stem, row)


def test_nested_dypybench39_schema_eval_root_and_table3_external_types(tmp_path: Path) -> None:
    _, _, _, pydy_json, _, _ = _write_synthetic_s9_cohort(tmp_path / "seed")
    eval_root = tmp_path / "eval_root"
    (eval_root / "projects" / "project1" / "demo").mkdir(parents=True)
    src_repo = _make_sample_repo(tmp_path / "src")
    (eval_root / "projects" / "project1" / "demo" / "__init__.py").write_text("", encoding="utf-8")
    (eval_root / "projects" / "project1" / "demo" / "service.py").write_text(
        (src_repo / "demo" / "service.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    truth_edges = [
        ["demo.service.dispatch", "demo.service.Worker.run"],
        ["demo.service.dispatch", "demo.service.Other.ping"],
        ["demo.service.dynamic_loader", "demo.service.Worker.run"],
        ["tests.test_demo", "demo.service.dispatch"],
    ]
    (eval_root / "selection.json").write_text(json.dumps({"paper_project_ids": [1]}), encoding="utf-8")
    (eval_root / "manifest.json").write_text(
        json.dumps(
            {
                "projects": [
                    {
                        "project_id": 1,
                        "project_name": "nested_demo_repo",
                        "loc": 6400,
                        "source_root": "projects/project1",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (eval_root / "canonical_call_truth.json").write_text(json.dumps({"1": truth_edges}), encoding="utf-8")

    ext_dir = tmp_path / "ext_nested" / "dypybench39"
    (ext_dir / "callgraph" / "p1").mkdir(parents=True)
    (ext_dir / "poto" / "p1").mkdir(parents=True)
    (ext_dir / "reveal_type" / "p1").mkdir(parents=True)
    for tool in ("pycg2", "jarvis", "pysa"):
        (ext_dir / "callgraph" / "p1" / f"{tool}.json").write_text(
            json.dumps(
                {
                    "project_name": "p1",
                    "tool_name": tool,
                    "status": "OK",
                    "loc": 6400,
                    "wall_time_sec": 2.4,
                    "cpu_time_sec": 1.9,
                    "peak_rss_mb": 110.0,
                    "edges": [
                        {"caller_scope": "demo.service.dispatch", "callee_qualname": "demo.service.Worker.run"},
                        {"caller_scope": "demo.service.dispatch", "callee_qualname": "demo.service.dead_helper"},
                    ],
                    "fanout_summary": {"mono_calls": 5, "poly_calls": 1, "call_edges": 2},
                }
            ),
            encoding="utf-8",
        )
    (ext_dir / "poto" / "p1" / "poto.json").write_text(
        json.dumps(
            {
                "project_name": "nested_demo_repo",
                "tool_name": "poto",
                "status": "OK",
                "wall_time_sec": 3.1,
                "cpu_time_sec": 2.7,
                "peak_rss_mb": 135.0,
                "edges": [{"caller_scope": "demo.service.dispatch", "callee_qualname": "demo.service.Worker.run"}],
                "fanout_summary": {"mono_calls": 4, "poly_calls": 0, "call_edges": 1},
            }
        ),
        encoding="utf-8",
    )
    for ttool, cov_r, ex_r in (("pytype", 0.75, 0.60), ("pyright", 0.85, 0.72), ("pyre", 0.68, 0.55)):
        (ext_dir / "reveal_type" / "p1" / f"{ttool}.json").write_text(
            json.dumps(
                {
                    "project_name": "p1",
                    "tool_name": ttool,
                    "status": "OK",
                    "wall_time_sec": 2.0,
                    "cpu_time_sec": 1.5,
                    "peak_rss_mb": 150.0,
                    "total_target_sites": 20,
                    "covered_site_count": int(round(20 * cov_r)),
                    "masked_eval_summary": {
                        "evaluated_sites": 20.0,
                        "non_trivial_coverage": cov_r,
                        "coverage_pct": cov_r,
                        "exact_match_covered": ex_r,
                        "sound_subset_match_covered": ex_r + 0.08,
                        "partial_base_match_covered": ex_r + 0.16,
                        "overall_exact_recall": cov_r * ex_r,
                        "overall_base_recall": cov_r * (ex_r + 0.16),
                        "mean_type_width": 1.12,
                    },
                }
            ),
            encoding="utf-8",
        )

    gem_dir = tmp_path / "gem_live"
    ds_dir = tmp_path / "ds_live"
    (gem_dir / "latest" / "cells").mkdir(parents=True)
    (ds_dir / "latest" / "cells").mkdir(parents=True)
    preset_specs = (
        ("Target-0", 1, 10),
        ("Target-0+", 1, 11),
        ("Target-1B", 2, 15),
        ("Target-1B-NoBackfill", 2, 13),
        ("Target-2A", 3, 16),
        ("Target-2B", 2, 16),
        ("Target-2C", 2, 17),
        ("Target-Full", 3, 19),
        ("Ungated-Slice-LLM", 1, 9),
        ("Ablation-Exhaustive-AI", 2, 15),
        ("Ablation-Weak-Update", 2, 12),
        ("Ablation-Heuristic-Fixed", 2, 15),
        ("Ablation-Uniform-Full", 2, 17),
    )
    agg_masked: dict[str, object] = {}
    for preset, hit_k, mono_k in preset_specs:
        for rdir in (gem_dir, ds_dir):
            cell = {
                "project_id": 1,
                "project_name": "nested_demo_repo",
                "cohort": "Holdout-33",
                "loc": 6400,
                "preset": preset,
                "status": "OK",
                "static_edges": truth_edges[:hit_k] + [["demo.service.dispatch", "demo.service.Worker.run"]],
                "total_exported_edges": hit_k + 1,
                "mono_callsite_count": mono_k,
                "poly_callsite_count": 2,
                "slice_ratio": 0.07,
                "per_query_cpu_ms": 9.5,
                "analysis_cpu_sec": 1.2,
                "peak_rss_mb": 88.0,
                "llm_api_cold_sec": 0.4,
                "estimated_cost_usd": 0.0045,
                "closed_fn_bugs": 0,
                "stage_activation_counters": {"smt_branches_pruned": 6, "watchdog_state_merges": 1},
            }
            (rdir / "latest" / "cells" / f"cell_p1_{preset}.json").write_text(json.dumps(cell), encoding="utf-8")
        agg_masked[preset] = {
            "coverage_pct": 88.0,
            "exact_match_covered_pct": 76.0,
            "sound_subset_match_covered_pct": 82.0,
            "partial_base_match_covered_pct": 91.0,
            "overall_base_recall_pct": 80.08,
            "mean_type_width": 1.15,
        }
    for rdir in (gem_dir, ds_dir):
        (rdir / "latest" / "masked_types_39.json").write_text(
            json.dumps({"aggregates": agg_masked}), encoding="utf-8"
        )
    (gem_dir / "latest" / "rq4_adversarial_soundness.json").write_text(
        json.dumps(
            {
                "cases": [{"case_name": "adv1"}, {"case_name": "adv2"}],
                "summary": {
                    "AbsorbingTop": {"mean_cg_recall": 0.55, "total_closed_fn_bugs": 0, "total_open_gaps": 8, "all_passed_soundness": True},
                    "NaiveLLMReplaceAndPrune": {"mean_cg_recall": 0.62, "total_closed_fn_bugs": 3, "total_open_gaps": 0, "all_passed_soundness": False},
                    "OursProductLattice": {"mean_cg_recall": 0.95, "total_closed_fn_bugs": 0, "total_open_gaps": 2, "all_passed_soundness": True},
                },
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "nested_tables_out"
    verdict = export_all_s9_artifacts(
        gemini_runs_dir=gem_dir,
        deepseek_runs_dir=ds_dir,
        ext_39_dir=ext_dir,
        pydysem_json=pydy_json,
        truth_dir=tmp_path / "nonexistent_truth_dir",
        out_dir=out_dir,
        eval_root=eval_root,
    )
    assert verdict["all_green"] is True, [g for g in verdict["gates"] if not g["passed"]]
    with (out_dir / "table3_zero_leakage_types.csv").open("r", encoding="utf-8", newline="") as fh:
        t3_rows = {row[0]: row for row in csv.reader(fh)}
    assert float(t3_rows["Pyright (Microsoft)"][2]) == 85.0
    assert float(t3_rows["Pyright (Microsoft)"][3]) == 72.0
    with (out_dir / "table4_pl_mechanisms_and_gates.csv").open("r", encoding="utf-8", newline="") as fh:
        t4_arms = {row[0] for row in csv.reader(fh)}
    assert "Panel C: RQ4 OursProductLattice (Sound)" in t4_arms
    assert "Panel B2: GaloisStrat Sandwich Stats" in t4_arms
    assert "Panel D: Holdout-33 Blind Dual-Model Delta" in t4_arms


def test_clean_matrix_cell_fields_and_g02_g15_g16_strict_enforcement(tmp_path: Path) -> None:
    from scripts.run_paper39_clean_matrix import MASKED_PRESETS, _base_cell, _est_cost
    from scripts.s9_table_formatters import verify_frozen_23_sha256

    for req in ("Target-2B", "Target-2C", "Ablation-Heuristic-Fixed", "Ablation-Uniform-Full"):
        assert req in MASKED_PRESETS
    cell0 = _base_cell(
        {
            "pid": 10,
            "preset": "Target-Full",
            "tree_sha": "abc",
            "project_name": "demo_pkg",
            "soft_timeout": 120.0,
            "model_id": "gemini-3.8-flash",
            "call_truth": [["a.f", "b.g"]],
        },
        "OK",
        1.0,
    )
    assert cell0["static_edges"] == []
    assert cell0["estimated_cost_usd"] == 0.0
    assert _est_cost("Target-1B", "gemini-3.8-flash", 10_000, 5_000) == 0.0
    assert _est_cost("Target-Full", "gemini-3.8-flash", 1_000_000, 1_000_000) == 0.75
    assert _est_cost("Target-Full", "deepseek-chat", 1_000_000, 1_000_000) == 0.42

    ok_real, msg_real = verify_frozen_23_sha256()
    assert ok_real is True and "11/11" in msg_real and "5 algebraic laws" in msg_real
    fake_manifest = tmp_path / "scripts" / "frozen_manifest.json"
    fake_manifest.parent.mkdir(parents=True)
    fake_manifest.write_text(json.dumps({"frozen_readonly_sha256": {"missing.py": "0" * 64}}), encoding="utf-8")
    ok_fake, _ = verify_frozen_23_sha256(fake_manifest)
    assert ok_fake is False

    from shutil import copyfile
    from scripts.s9_table_formatters import DEFAULT_FROZEN_MANIFEST
    from scripts.lint_surgical_redlines import LAWS

    src = DEFAULT_FROZEN_MANIFEST.parents[1]
    copyfile(DEFAULT_FROZEN_MANIFEST, fake_manifest)
    files = list(json.loads(fake_manifest.read_text())["frozen_readonly_sha256"])
    assert len(files) == 11
    for rel in files + [LAWS]:
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(src / rel, target)
    (tmp_path / files[0]).write_text("# tampered", encoding="utf-8")
    ok_corrupt, msg_corrupt = verify_frozen_23_sha256(fake_manifest)
    assert not ok_corrupt and "mismatch" in msg_corrupt

    gem_dir, ds_dir, ext_dir, pydy_json, truth_dir, roots = _write_synthetic_s9_cohort(tmp_path / "strict_g")
    ds_full_path = ds_dir / "cells" / "demo_pkg__Target-Full.json"
    ds_full = json.loads(ds_full_path.read_text(encoding="utf-8"))
    ds_full["cohort"] = "Holdout-33"
    ds_full["closed_fn_bugs"] = 1
    ds_full["static_edges"] = []
    ds_full_path.write_text(json.dumps(ds_full), encoding="utf-8")
    gem_full_path = gem_dir / "cells" / "demo_pkg__Target-Full.json"
    gem_full = json.loads(gem_full_path.read_text(encoding="utf-8"))
    gem_full["cohort"] = "Holdout-33"
    gem_full_path.write_text(json.dumps(gem_full), encoding="utf-8")

    verdict = export_all_s9_artifacts(
        gemini_runs_dir=gem_dir,
        deepseek_runs_dir=ds_dir,
        ext_39_dir=ext_dir,
        pydysem_json=pydy_json,
        truth_dir=truth_dir,
        out_dir=tmp_path / "strict_out",
        repo_roots=roots,
    )
    by_id = {g["gate_id"]: g["passed"] for g in verdict["gates"]}
    assert by_id["G15_HOLDOUT33_ZERO_CLOSED_FN"] is False
    assert by_id["G16_DUAL_MODEL_CONVERGENCE"] is False
