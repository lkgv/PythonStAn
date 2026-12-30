"""PyDySem-2.0 sidecar type table, consolidated LaTeX bundle, matrix CSV, and master audit ledger."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import csv
import json
from pathlib import Path
from typing import Final

from scripts.run_paper39_clean_matrix import compute_analyzer_tree_sha256

TABLE1C_STEM: Final = "table1c_pydysem_v2_sidecar_types"
_SIDECAR_SPECS: Final = (
    ("Pytype (Google)", "ext_ty", "pytype", ""),
    ("Pyright (Microsoft)", "ext_ty", "pyright", ""),
    ("Pyre (Meta)", "ext_ty", "pyre", ""),
    ("Ungated-Slice-LLM (Gemini)", "llm", "Ungated-Slice-LLM", "gemini-3.8-flash"),
    ("Ungated-Slice-LLM (DeepSeek)", "llm", "Ungated-Slice-LLM", "deepseek-flash"),
    ("Ours (0-CFA / Target-0)", "det", "Target-0", ""),
    ("Ours (Symbolic 1B)", "det", "Target-1B", ""),
    ("Ours (Full - Gemini)", "llm", "Target-Full", "gemini-3.8-flash"),
    ("Ours (Full - DeepSeek)", "llm", "Target-Full", "deepseek-flash"),
)
_CSV_HEADER: Final = (
    "arm_group", "tool_or_preset", "model_id", "anchor_24_recall_pct", "core_2hop_136_recall_pct",
    "closed_d1_d6_recall_pct", "overall_tp", "overall_fp", "overall_fn",
    "target_hop_precision_pct", "target_hop_recall_pct", "target_hop_f1_pct", "exact_case_pass_pct",
    "whole_precision_pct", "whole_recall_pct", "whole_f1_pct",
    "D1_f1", "D2_f1", "D3_f1", "D4_f1", "D5_f1", "D6_f1", "D7_f1", "D8_f1",
    "type_coverage_pct", "type_exact_covered_pct", "type_overall_exact_recall_pct",
)


def _sub(parent: object, key: str) -> Mapping[str, object]:
    if isinstance(parent, Mapping):
        val = parent.get(key, {})
        if isinstance(val, Mapping):
            return val
    return {}


def _entry(pydy: Mapping[str, object], kind: str, key: str, model: str) -> Mapping[str, object]:
    if kind == "ext_ty":
        return _sub(_sub(_sub(pydy, "external"), "type_baselines"), key)
    if kind == "det":
        return _sub(_sub(pydy, "deterministic_presets"), key)
    return _sub(_sub(_sub(pydy, "llm_presets"), model), key)


def build_pydysem_sidecar_type_rows(pydy: Mapping[str, object]) -> list[list[object]]:
    """Build PyDySem-2.0 unannotated types_sidecar (791 sites) comparison rows."""
    rows: list[list[object]] = []
    for label, kind, key, model in _SIDECAR_SPECS:
        ent = _entry(pydy, kind, key, model)
        ty = _sub(ent, "types")
        if not ty:
            continue
        slv = f"{int(ent.get('solved_cases', 160))}/160"  # type: ignore[call-overload]
        rows.append([
            label,
            slv,
            int(float(ty.get("evaluated_sites", 791))),  # type: ignore[arg-type]
            float(ty.get("coverage_pct", 0.0)),  # type: ignore[arg-type]
            float(ty.get("exact_match_covered_pct", 0.0)),  # type: ignore[arg-type]
            float(ty.get("sound_subset_match_covered_pct", 0.0)),  # type: ignore[arg-type]
            float(ty.get("partial_base_match_covered_pct", 0.0)),  # type: ignore[arg-type]
            float(ty.get("overall_exact_recall_pct", 0.0)),  # type: ignore[arg-type]
            float(ty.get("overall_base_recall_pct", 0.0)),  # type: ignore[arg-type]
            float(ty.get("mean_type_width", 0.0)),  # type: ignore[arg-type]
        ])
    return rows


def read_git_head_sha(repo_root: Path) -> str:
    """Read current Git HEAD SHA directly from .git without spawning subprocesses."""
    git_dir = repo_root / ".git"
    head_file = git_dir / "HEAD"
    if not head_file.is_file():
        return "unknown"
    raw = head_file.read_text(encoding="utf-8").strip()
    if not raw.startswith("ref:"):
        return raw
    ref_path = git_dir / raw.split(":", 1)[1].strip()
    return ref_path.read_text(encoding="utf-8").strip() if ref_path.is_file() else "unknown"


def _arm_csv_row(grp: str, name: str, mid: str, ent: Mapping[str, object]) -> list[object] | None:
    cg = _sub(ent, "callgraph")
    if not cg:
        return None
    ov, an, co = _sub(cg, "overall"), _sub(cg, "anchor_tier"), _sub(cg, "core_2hop_tier")
    cl, bc, ty = _sub(cg, "closed_world_d1_d6"), _sub(cg, "by_category"), _sub(ent, "types")
    d_f1s = [float(_sub(bc, f"D{i}").get("f1_pct", 0.0)) for i in range(1, 9)]  # type: ignore[arg-type]
    return [
        grp, name, mid,
        an.get("recall_pct", 0.0), co.get("recall_pct", 0.0), cl.get("recall_pct", 0.0),
        ov.get("tp", 0), ov.get("fp", 0), ov.get("fn", 0),
        ov.get("precision_pct", 0.0), ov.get("recall_pct", 0.0), ov.get("f1_pct", 0.0), ov.get("exact_pass_pct", 0.0),
        ov.get("whole_precision_pct", 0.0), ov.get("whole_recall_pct", 0.0), ov.get("whole_f1_pct", 0.0),
        *d_f1s,
        ty.get("coverage_pct", 0.0), ty.get("exact_match_covered_pct", 0.0), ty.get("overall_exact_recall_pct", 0.0),
    ]


def _collect_matrix_csv_rows(pydy: Mapping[str, object]) -> list[list[object]]:
    rows: list[list[object]] = []
    for t, ent in _sub(_sub(pydy, "external"), "callgraph_baselines").items():
        if isinstance(ent, Mapping) and (r := _arm_csv_row("external_callgraph", str(t), "static", ent)):
            rows.append(r)
    for p, ent in _sub(pydy, "deterministic_presets").items():
        if isinstance(ent, Mapping) and (r := _arm_csv_row("ours_deterministic", str(p), "0-LLM", ent)):
            rows.append(r)
    for m, pdict in _sub(pydy, "llm_presets").items():
        if isinstance(pdict, Mapping):
            for p, ent in pdict.items():
                if isinstance(ent, Mapping) and (r := _arm_csv_row("ours_llm", str(p), str(m), ent)):
                    rows.append(r)
    return rows


def write_v2_consolidated_deliverables(
    out_dir: Path,
    table_stems: Sequence[str],
    pydy: Mapping[str, object],
    gate_inputs: Mapping[str, object],
    verdict: Mapping[str, object],
) -> None:
    """Write PyDySem_v2_TopVenue_Tables.tex, PyDySem_v2_Matrix_Summary.csv, and PyDySem_v2_Master_Audit_Ledger.json."""
    tex_chunks = [
        "% Auto-generated under single locked tree_sha256 by scripts/export_pl_topvenue_tables.py",
        "% Requires \\usepackage{booktabs}",
        "",
    ]
    for st in table_stems:
        p = out_dir / f"{st}.tex"
        if p.is_file():
            tex_chunks.append(p.read_text(encoding="utf-8").strip())
            tex_chunks.append("")
    (out_dir / "PyDySem_v2_TopVenue_Tables.tex").write_text("\n".join(tex_chunks), encoding="utf-8")

    with (out_dir / "PyDySem_v2_Matrix_Summary.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(_CSV_HEADER)
        w.writerows(_collect_matrix_csv_rows(pydy))

    repo_root = Path(__file__).resolve().parents[1]
    ledger = {
        "locked_tree_sha256": compute_analyzer_tree_sha256(repo_root),
        "git_commit": read_git_head_sha(repo_root),
        "pydysem_v2_tree_sha256": pydy.get("analyzer_tree_sha256", ""),
        "pydysem_v2_matrix": pydy,
        "dypybench39_gate_summary": gate_inputs.get("dypy39", {}),
        "s9_exit_gates_verdict": verdict,
    }
    (out_dir / "PyDySem_v2_Master_Audit_Ledger.json").write_text(
        json.dumps(ledger, indent=2, sort_keys=True), encoding="utf-8"
    )
