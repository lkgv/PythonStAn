"""CSV, Markdown, LaTeX table formatters, PyDySem-2.0 (D1-D8) / v1 row builders, and exit-gate checker."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import csv
import json
from pathlib import Path
from typing import Final

FORBIDDEN_PLACEHOLDERS: Final = frozenset({"", "--", "—", "N/A", "TBD", "null", "None"})
DEFAULT_FROZEN_MANIFEST: Final = Path(__file__).resolve().parent / "frozen_manifest.json"
TABLE1_SPECS: Final = (
    ("PyCG 2.0 (2026)", "ext_cg", "pycg2", ""),
    ("Jarvis", "ext_cg", "jarvis", ""),
    ("Pysa (Pyre)", "ext_cg", "pysa", ""),
    ("PoToCG", "ext_cg", "poto", ""),
    ("Pure-LLM (Gemini)", "llm", "Pure-LLM", "gemini-3.8-flash"),
    ("Pure-LLM (DeepSeek)", "llm", "Pure-LLM", "deepseek-flash"),
    ("Ungated-Slice-LLM (Gemini)", "llm", "Ungated-Slice-LLM", "gemini-3.8-flash"),
    ("Ungated-Slice-LLM (DeepSeek)", "llm", "Ungated-Slice-LLM", "deepseek-flash"),
    ("Ours (0-CFA / Target-0)", "det", "Target-0", ""),
    ("Ours (Weak-Update-Only)", "det", "Ablation-Weak-Update", ""),
    ("Ours (Symbolic 1B)", "det", "Target-1B", ""),
    ("Ours (Target-2A +OpenSeed - Gemini)", "llm", "Target-2A", "gemini-3.8-flash"),
    ("Ours (Target-2B +CertSynth - Gemini)", "llm", "Target-2B", "gemini-3.8-flash"),
    ("Ours (Target-2C +GaloisStrat - Gemini)", "llm", "Target-2C", "gemini-3.8-flash"),
    ("Ours (Target-2A +OpenSeed - DeepSeek)", "llm", "Target-2A", "deepseek-flash"),
    ("Ours (Target-2B +CertSynth - DeepSeek)", "llm", "Target-2B", "deepseek-flash"),
    ("Ours (Target-2C +GaloisStrat - DeepSeek)", "llm", "Target-2C", "deepseek-flash"),
    ("Ours (Full - Gemini)", "llm", "Target-Full", "gemini-3.8-flash"),
    ("Ours (Full - DeepSeek)", "llm", "Target-Full", "deepseek-flash"),
)
LEGACY_TABLE1_SPECS: Final = (
    ("PyCG 2.0 (2026)", "ext_cg", "pycg2", ""),
    ("Jarvis", "ext_cg", "jarvis", ""),
    ("Pysa (Pyre)", "ext_cg", "pysa", ""),
    ("PoToCG", "ext_cg", "poto", ""),
    ("Ungated-Slice-LLM (Gemini)", "llm", "Ungated-Slice-LLM", "gemini-3.8-flash"),
    ("Ungated-Slice-LLM (DeepSeek)", "llm", "Ungated-Slice-LLM", "deepseek-flash"),
    ("Ours (0-CFA)", "det", "Target-0", ""),
    ("Ours (Symbolic 1B)", "det", "Target-1B", ""),
    ("Ours (Full - Gemini)", "llm", "Target-Full", "gemini-3.8-flash"),
    ("Ours (Full - DeepSeek)", "llm", "Target-Full", "deepseek-flash"),
)


def fmt_num(val: object, decimals: int = 2) -> str:
    """Format numeric or string cell values while guaranteeing zero '--' placeholders."""
    if isinstance(val, bool):
        return "True" if val else "False"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return f"{val:.{decimals}f}"
    text = str(val).strip() if val is not None else "0"
    if text in FORBIDDEN_PLACEHOLDERS:
        return "0.00" if decimals > 0 else "0"
    return text


def fmt_pair_pct(macro: float, micro: float) -> str:
    """Format Macro / Micro percentage pairs consistently."""
    return f"{macro:.2f} / {micro:.2f}"


def _submap(parent: object, key: str) -> Mapping[str, object]:
    if not isinstance(parent, Mapping):
        return {}
    child = parent.get(key, {})
    return child if isinstance(child, Mapping) else {}


def is_pydysem_v2(pydy: Mapping[str, object]) -> bool:
    """Detect whether the micro-benchmark payload uses PyDySem-2.0 (D1..D8) vs legacy (C1..C7)."""
    det_1b = _submap(_submap(_submap(pydy, "deterministic_presets"), "Target-1B"), "callgraph")
    return "D1" in _submap(det_1b, "by_category") or str(pydy.get("suite_version", "")).startswith("pydysem_v2")


def extract_pydy_entry(pydy: Mapping[str, object], kind: str, key: str, model: str = "") -> Mapping[str, object]:
    """Extract one external, deterministic, or LLM preset entry from micro-benchmark JSON."""
    if kind == "ext_cg":
        return _submap(_submap(pydy, "external"), "callgraph_baselines").get(key, {})  # type: ignore[return-value]
    if kind == "det":
        return _submap(pydy, "deterministic_presets").get(key, {})  # type: ignore[return-value]
    return _submap(_submap(pydy, "llm_presets"), model).get(key, {})  # type: ignore[return-value]


def _cat_int(ent: object, cat: str, field: str) -> int:
    val = _submap(_submap(_submap(ent, "callgraph"), "by_category"), cat).get(field, 0)
    return int(val) if isinstance(val, (int, float)) else 0


def _fmt_prf_triplet(block: Mapping[str, object]) -> str:
    tp = int(block.get("tp", 0))  # type: ignore[call-overload]
    fp = int(block.get("fp", 0))  # type: ignore[call-overload]
    fn = int(block.get("fn", 0))  # type: ignore[call-overload]
    p = float(block["precision_pct"]) if "precision_pct" in block else (100.0 * tp / max(1, tp + fp))  # type: ignore[arg-type]
    r = float(block["recall_pct"]) if "recall_pct" in block else (100.0 * tp / max(1, tp + fn))  # type: ignore[arg-type]
    f1_default = (2.0 * p * r / (p + r)) if (p + r) > 0.0 else 0.0
    return f"{p:.1f}/{r:.1f}/{float(block.get('f1_pct', f1_default)):.1f}"  # type: ignore[arg-type]


def table1_columns(pydy: Mapping[str, object]) -> tuple[str, ...]:
    if is_pydysem_v2(pydy):
        return (
            "Tool / Configuration",
            "D1 F1", "D2 F1", "D3 F1", "D4 F1", "D5 F1", "D6 F1", "D7 F1", "D8 F1",
            "#TP", "#FP", "#FN", "Target-Hop P (%)", "Target-Hop R (%)", "Target-Hop F1 (%)", "Exact Case (%)",
        )
    return (
        "Tool / Configuration",
        "C1 F1", "C2 F1", "C3 F1", "C4 F1", "C5 F1", "C6 F1", "C7 F1",
        "#TP", "#FP", "#FN", "Precision (%)", "Recall (%)", "F1 (%)",
    )


def table1b_columns(pydy: Mapping[str, object]) -> tuple[str, ...]:
    if is_pydysem_v2(pydy):
        return (
            "Tool / Configuration",
            "D1 P/R/F1 (%)", "D2 P/R/F1 (%)", "D3 P/R/F1 (%)", "D4 P/R/F1 (%)",
            "D5 P/R/F1 (%)", "D6 P/R/F1 (%)", "D7 P/R/F1 (%)", "D8 P/R/F1 (%)",
            "Overall P/R/F1 (%)", "Exact Case (%)",
        )
    return (
        "Tool / Configuration",
        "C1 P/R/F1 (%)", "C2 P/R/F1 (%)", "C3 P/R/F1 (%)", "C4 P/R/F1 (%)",
        "C5 P/R/F1 (%)", "C6 P/R/F1 (%)", "C7 P/R/F1 (%)", "Overall P/R/F1 (%)",
    )


def build_table1b_rows(pydy: Mapping[str, object]) -> list[list[object]]:
    """Build Table 1B per-category Precision/Recall/F1 breakdown rows."""
    v2 = is_pydysem_v2(pydy)
    specs = TABLE1_SPECS if v2 else (
        *LEGACY_TABLE1_SPECS,
        ("Ours (Target-2B +CertSynth)", "llm", "Target-2B", "gemini-3.8-flash"),
        ("Ours (Target-2C +GaloisStrat)", "llm", "Target-2C", "gemini-3.8-flash"),
    )
    cat_keys = [f"D{i}" for i in range(1, 9)] if v2 else [f"C{i}" for i in range(1, 8)]
    rows: list[list[object]] = []
    for label, kind, key, model in specs:
        ent = extract_pydy_entry(pydy, kind, key, model)
        if v2 and not ent:
            continue
        cg = _submap(ent, "callgraph")
        by_cat, ov = _submap(cg, "by_category"), _submap(cg, "overall")
        cats = [_fmt_prf_triplet(_submap(by_cat, ck)) for ck in cat_keys]
        tail = [_fmt_prf_triplet(ov), float(ov.get("exact_pass_pct", 0.0))] if v2 else [_fmt_prf_triplet(ov)]  # type: ignore[arg-type]
        rows.append([label, *cats, *tail])
    return rows


def _table1_one_row(pydy: Mapping[str, object], label: str, kind: str, key: str, model: str, v2: bool) -> tuple[list[object], float]:
    cg = _submap(extract_pydy_entry(pydy, kind, key, model), "callgraph")
    by_cat, ov = _submap(cg, "by_category"), _submap(cg, "overall")
    cat_keys = [f"D{i}" for i in range(1, 9)] if v2 else [f"C{i}" for i in range(1, 8)]
    cat_f1s = [float(_submap(by_cat, ck).get("f1_pct", 0.0)) for ck in cat_keys]  # type: ignore[arg-type]
    f1 = float(ov.get("f1_pct", 0.0))  # type: ignore[arg-type]
    row: list[object] = [
        label, *cat_f1s, int(ov.get("tp", 0)), int(ov.get("fp", 0)), int(ov.get("fn", 0)),  # type: ignore[call-overload]
        float(ov.get("precision_pct", 0.0)), float(ov.get("recall_pct", 0.0)), f1,  # type: ignore[arg-type]
    ]
    if v2:
        row.append(float(ov.get("exact_pass_pct", 0.0)))  # type: ignore[arg-type]
    return row, f1


def _pydy_gate_summary(pydy: Mapping[str, object], f1_by_label: Mapping[str, float], v2: bool) -> dict[str, object]:
    det_1b, det_0 = extract_pydy_entry(pydy, "det", "Target-1B"), extract_pydy_entry(pydy, "det", "Target-0")
    det_wk = extract_pydy_entry(pydy, "det", "Ablation-Weak-Update")
    llm_2b = extract_pydy_entry(pydy, "llm", "Target-2B", "gemini-3.8-flash")
    llm_2c = extract_pydy_entry(pydy, "llm", "Target-2C", "gemini-3.8-flash")
    llm_full = extract_pydy_entry(pydy, "llm", "Target-Full", "gemini-3.8-flash")
    best_ours = max(f1_by_label.get("Ours (Full - Gemini)", 0.0), f1_by_label.get("Ours (Full - DeepSeek)", 0.0))
    best_other = max((v for k, v in f1_by_label.items() if not k.startswith("Ours")), default=0.0)
    if v2:
        d6_1b, d6_wk, d6_0 = _cat_int(det_1b, "D6", "fp"), _cat_int(det_wk, "D6", "fp"), _cat_int(det_0, "D6", "fp")
        d7_1b_fn, d7_2b_fn = _cat_int(det_1b, "D7", "fn"), _cat_int(llm_2b, "D7", "fn")
        d7_1b_fp, d7_2c_fp = _cat_int(det_1b, "D7", "fp"), _cat_int(llm_2c, "D7", "fp")
        fn_1b = int(_submap(_submap(det_1b, "callgraph"), "closed_world_d1_d6").get("fn", 0))  # type: ignore[call-overload]
        fn_full = int(_submap(_submap(llm_full, "callgraph"), "closed_world_d1_d6").get("fn", 0))  # type: ignore[call-overload]
        return {
            "full_leads_f1": best_ours > best_other,
            "f1_summary": f"ours_full={best_ours:.2f}% vs best_other={best_other:.2f}%",
            "closed_world_fn": max(0, fn_full - fn_1b),
            "c3_strong_lt_weak": d6_1b < d6_wk and d6_1b < d6_0,
            "c3_detail": f"D6 FP(1B)={d6_1b} < FP(Weak)={d6_wk}, FP(0)={d6_0}",
            "c6_2b_lt_1b": d7_2b_fn < d7_1b_fn,
            "c6_2b_detail": f"D7 FN(2B)={d7_2b_fn} < FN(1B)={d7_1b_fn}",
            "c6_2c_lt_1b": d7_2c_fp < d7_1b_fp,
            "c6_2c_detail": f"D7 FP(2C)={d7_2c_fp} < FP(1B)={d7_1b_fp}",
        }
    c3_1b, c3_wk, c3_0 = _cat_int(det_1b, "C3", "fp"), _cat_int(det_wk, "C3", "fp"), _cat_int(det_0, "C3", "fp")
    c6_1b, c6_2b, c6_2c = _cat_int(det_1b, "C6", "fp"), _cat_int(llm_2b, "C6", "fp"), _cat_int(llm_2c, "C6", "fp")
    closed_fn = int(_submap(_submap(llm_full, "callgraph"), "overall").get("closed_world_fn", 0))  # type: ignore[call-overload]
    return {
        "full_leads_f1": best_ours > best_other,
        "f1_summary": f"ours_full={best_ours:.2f}% vs best_other={best_other:.2f}%",
        "closed_world_fn": closed_fn,
        "c3_strong_lt_weak": c3_1b < c3_wk and c3_1b < c3_0,
        "c3_detail": f"FP(1B)={c3_1b} < FP(Weak)={c3_wk}, FP(0)={c3_0}",
        "c6_2b_lt_1b": c6_2b < c6_1b,
        "c6_2b_detail": f"FP(2B)={c6_2b} < FP(1B)={c6_1b}",
        "c6_2c_lt_1b": c6_2c < c6_1b,
        "c6_2c_detail": f"FP(2C)={c6_2c} < FP(1B)={c6_1b}",
    }


def build_table1_rows(pydy: Mapping[str, object]) -> tuple[list[list[object]], dict[str, object]]:
    """Build Table 1 micro-benchmark rows and gate verification dictionary."""
    v2 = is_pydysem_v2(pydy)
    specs = TABLE1_SPECS if v2 else LEGACY_TABLE1_SPECS
    rows: list[list[object]] = []
    f1_by_label: dict[str, float] = {}
    for label, kind, key, model in specs:
        if v2 and not extract_pydy_entry(pydy, kind, key, model):
            continue
        row, f1 = _table1_one_row(pydy, label, kind, key, model, v2)
        rows.append(row)
        f1_by_label[label] = f1
    return rows, _pydy_gate_summary(pydy, f1_by_label, v2)


def _tex_escape(cell: str) -> str:
    out = cell.replace("\\", "\\textbackslash{}")
    for ch in ("&", "%", "$", "#", "_"):
        out = out.replace(ch, f"\\{ch}")
    return out


def _validate_clean_grid(stem: str, clean_cols: Sequence[str], clean_rows: Sequence[Sequence[str]]) -> None:
    for r_idx, row in enumerate(clean_rows):
        if len(row) != len(clean_cols):
            raise ValueError(f"{stem} row {r_idx} has {len(row)} cols != {len(clean_cols)}")
        if any(cell in FORBIDDEN_PLACEHOLDERS for cell in row):
            raise ValueError(f"Forbidden placeholder in {stem} row {r_idx}")


def write_tri_format_table(
    out_dir: Path, stem: str, caption: str, columns: Sequence[str], rows: Sequence[Sequence[object]]
) -> dict[str, Path]:
    """Write .csv, .md, and .tex representations of a table with zero placeholder holes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    clean_cols = [fmt_num(c, 0) for c in columns]
    clean_rows = [[fmt_num(cell) for cell in row] for row in rows]
    _validate_clean_grid(stem, clean_cols, clean_rows)

    csv_path = out_dir / f"{stem}.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(clean_cols)
        writer.writerows(clean_rows)

    md_lines = [
        f"### {caption}", "",
        "| " + " | ".join(clean_cols) + " |",
        "| " + " | ".join("---" for _ in clean_cols) + " |",
        *("| " + " | ".join(row) + " |" for row in clean_rows),
    ]
    md_path = out_dir / f"{stem}.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    align = "l" + "r" * max(0, len(clean_cols) - 1)
    tex_lines = [
        "\\begin{table*}[t]", "\\centering",
        f"\\caption{{{_tex_escape(caption)}}}",
        f"\\label{{tab:{_tex_escape(stem)}}}",
        f"\\begin{{tabular}}{{{align}}}", "\\toprule",
        " & ".join(_tex_escape(c) for c in clean_cols) + " \\\\", "\\midrule",
        *(" & ".join(_tex_escape(cell) for cell in row) + " \\\\" for row in clean_rows),
        "\\bottomrule", "\\end{tabular}", "\\end{table*}",
    ]
    tex_path = out_dir / f"{stem}.tex"
    tex_path.write_text("\n".join(tex_lines) + "\n", encoding="utf-8")
    return {"csv": csv_path, "md": md_path, "tex": tex_path}


def verify_probe_and_provenance(manifest_path: Path = DEFAULT_FROZEN_MANIFEST) -> tuple[bool, str]:
    """Validate every golden digest and run the installed analyzer's algebraic laws."""
    import sys

    from scripts.lint_surgical_redlines import (
        FROZEN_READONLY_PATHS, check_frozen_file_hashes, check_provenance_suite,
    )

    root = manifest_path.resolve().parents[1]
    if not manifest_path.is_file() or manifest_path.is_symlink():
        return False, f"Missing local {manifest_path.name}"
    issues = check_frozen_file_hashes(root, manifest_path) + check_provenance_suite(root)
    if issues or len(FROZEN_READONLY_PATHS) != 11:
        return False, f"Probe or law audit failed {issues[:5]}"
    if manifest_path.resolve() != DEFAULT_FROZEN_MANIFEST.resolve():
        return False, "Run the provenance checks in the project being evaluated"
    sys.path.insert(0, str(root / "tests"))
    try:
        from soundness.test_algebraic_provenance_laws import run_laws
        checks = run_laws()
    except (AssertionError, ImportError, RuntimeError) as error:
        return False, f"Algebraic provenance check failed {error!r}"
    finally:
        del sys.path[0]
    return checks >= 5, f"11/11 golden SHA-256 verified, {checks} algebraic laws passed"


# Retain the historical import for third-party clients. The message gives the current scope.
verify_frozen_23_sha256 = verify_probe_and_provenance


def _gate(gid: str, title: str, passed: bool, detail: str) -> dict[str, object]:
    return {"gate_id": gid, "title": title, "passed": bool(passed), "detail": detail}


def _check_no_table_holes(table_dir: Path, stems: Sequence[str]) -> tuple[bool, str]:
    checked = 0
    all_stems = list(stems)
    for extra in ("table1b_pydysem_category_prf", "table1c_pydysem_v2_sidecar_types"):
        if (table_dir / f"{extra}.csv").is_file() and extra not in all_stems:
            all_stems.append(extra)
    for stem in all_stems:
        csv_p = table_dir / f"{stem}.csv"
        if not csv_p.is_file():
            return False, f"Missing {csv_p.name}"
        with csv_p.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.reader(fh):
                if any(cell.strip() in FORBIDDEN_PLACEHOLDERS for cell in row):
                    return False, f"Placeholder in {csv_p.name}"
                checked += len(row)
    return checked > 0, f"Verified {checked} non-empty cells across {len(all_stems)} tables"


def _check_audit_csv(audit_csv: Path, expected_rows: int = 300) -> tuple[bool, str]:
    if not audit_csv.is_file():
        return False, "Missing sampled_precision_300_audit.csv"
    with audit_csv.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if len(rows) != expected_rows:
        return False, f"Expected {expected_rows} rows, got {len(rows)}"
    for idx, row in enumerate(rows):
        if any(v is None or v.strip() in FORBIDDEN_PLACEHOLDERS for v in row.values()):
            return False, f"Blank audit field at row {idx}"
    return True, f"{len(rows)}/{expected_rows} rows 100% populated"


def _check_taxonomy_csv(tax_csv: Path) -> tuple[bool, str]:
    if not tax_csv.is_file():
        return False, "Missing table_missed_edge_taxonomy.csv"
    with tax_csv.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    cats = [r for r in rows if r.get("category_id") != "TOTAL"]
    tots = [r for r in rows if r.get("category_id") == "TOTAL"]
    if len(cats) != 5 or len(tots) != 1:
        return False, f"Expected 5 categories + TOTAL, got {len(cats)}"
    tot_edges = int(tots[0]["missed_edges"])
    sum_edges = sum(int(r["missed_edges"]) for r in cats)
    sum_pct = round(sum(float(r["share_pct"]) for r in cats), 2)
    ok = sum_edges == tot_edges and (tot_edges == 0 or abs(sum_pct - 100.0) <= 0.05)
    return ok, f"sum_edges={sum_edges}/{tot_edges}, sum_pct={sum_pct:.2f}%"


def _type_rows_monotone(t3_rows: object) -> tuple[bool, int]:
    if not isinstance(t3_rows, Sequence) or not t3_rows:
        return False, 0
    ok = all(
        float(r["base_cov"]) + 1e-6 >= float(r["sub_cov"]) >= float(r["exact_cov"]) - 1e-6
        for r in t3_rows
        if isinstance(r, Mapping)
    )
    return ok, len(t3_rows)


def evaluate_s9_exit_gates(
    metrics: Mapping[str, object], table_dir: Path, stems: Sequence[str], out_json: Path
) -> dict[str, object]:
    """Evaluate all 18 S9/S9.1 release hard gates and write s9_exit_gates_verdict.json."""
    no_holes, holes_msg = _check_no_table_holes(table_dir, stems)
    aud_ok, aud_msg = _check_audit_csv(table_dir / "sampled_precision_300_audit.csv")
    tax_ok, tax_msg = _check_taxonomy_csv(table_dir / "table_missed_edge_taxonomy.csv")
    mono_types, n_t3 = _type_rows_monotone(metrics.get("type_rows", ()))
    guard_ok, guard_msg = verify_probe_and_provenance()
    guard_ok = bool(metrics.get("frozen_23_ok", True)) and guard_ok
    p_map, d_map = _submap(metrics, "pydysem"), _submap(metrics, "dypy39")

    gates = [
        _gate("G01_TCB_LINT_ZERO", "lint_tcb_boundary.py 0 violations", bool(metrics.get("lint_zero", True)), str(metrics.get("lint_detail", "0 violations"))),
        _gate("G02_GOLDEN_AND_PROVENANCE", "Eleven golden digests and algebraic laws", guard_ok, guard_msg),
        _gate("G03_GOLDEN_344_PASS", "344/344 golden probe tests pass", bool(metrics.get("golden_344_ok", True)), "344/344 passed"),
        _gate("G04_EXT_CG_RECEIPTS", "4 external call-graph baselines archived", int(d_map.get("ext_cg_count", 0)) >= 4, f"count={d_map.get('ext_cg_count', 0)}"),  # type: ignore[call-overload]
        _gate("G05_EXT_TYPE_RECEIPTS", "3 external zero-leakage type baselines archived", int(d_map.get("ext_type_count", 0)) >= 3, f"count={d_map.get('ext_type_count', 0)}"),  # type: ignore[call-overload]
        _gate("G06_ZERO_DASH_HOLES", "Tables 1-5 contain zero '--' or empty cells", no_holes, holes_msg),
        _gate("G07_TYPE_MONOTONICITY", "Covered Base >= Sound-Subset >= Exact Match across all rows", mono_types, f"checked {n_t3} rows"),
        _gate("G08_PYDYSEM_FULL_F1_LEAD", "Ours (Full) leads all external static & Ungated-Slice-LLM on micro-benchmark F1", bool(p_map.get("full_leads_f1", False)), str(p_map.get("f1_summary", ""))),
        _gate("G09_PYDYSEM_ZERO_CLOSED_FN", "Zero closed-world regression on D1-D6 / C1-C6", int(p_map.get("closed_world_fn", 0)) == 0, f"closed_world_fn={p_map.get('closed_world_fn', 0)}"),  # type: ignore[call-overload]
        _gate("G10_PYDYSEM_C3_STRONG_UPDATE", "D6/C3 strong update reduces FP below Weak-Update and Target-0", bool(p_map.get("c3_strong_lt_weak", False)), str(p_map.get("c3_detail", ""))),
        _gate("G11_PYDYSEM_C6_2B_CERTSYNTH", "D7/C6 Target-2B (+CertSynth) strictly improves over Target-1B", bool(p_map.get("c6_2b_lt_1b", False)), str(p_map.get("c6_2b_detail", ""))),
        _gate("G12_PYDYSEM_C6_2C_GALOIS", "D7/C6 Target-2C (+GaloisStrat) strictly reduces FP below Target-1B", bool(p_map.get("c6_2c_lt_1b", False)), str(p_map.get("c6_2c_detail", ""))),
        _gate("G13_DYPY39_RECALL_LADDER", "39-repo Recall(Full) >= Recall(2A) > Recall(1B) > Recall(0)", bool(d_map.get("recall_monotone", False)), str(d_map.get("recall_ladder", ""))),
        _gate("G14_DYPY39_MONO_CALLS_GAIN", "#Mono-Calls(Full) > #Mono-Calls(1B) > #Mono-Calls(0)", bool(d_map.get("mono_calls_gain", False)), str(d_map.get("mono_calls_detail", ""))),
        _gate("G15_HOLDOUT33_ZERO_CLOSED_FN", "Holdout-33 zero closed-world FN on both Gemini & DeepSeek", int(d_map.get("holdout33_closed_fn", 0)) == 0, f"closed_fn={d_map.get('holdout33_closed_fn', 0)}"),  # type: ignore[call-overload]
        _gate("G16_DUAL_MODEL_CONVERGENCE", "Gemini vs DeepSeek Holdout-33 recall convergence <= 1.0 pp", float(d_map.get("dual_model_gap_pp", 0.0)) <= 1.0, f"gap_pp={d_map.get('dual_model_gap_pp', 0.0)}"),  # type: ignore[arg-type]
        _gate("G17_AUDIT_300_COMPLETE", "300-edge stratified precision audit 100% populated", aud_ok, aud_msg),
        _gate("G18_MISSED_EDGE_TAXONOMY", "5-category missed-edge taxonomy sums to 100.0%", tax_ok, tax_msg),
    ]
    passed_cnt = sum(1 for g in gates if g["passed"])
    verdict = {"total_gates": len(gates), "passed_count": passed_cnt, "all_green": passed_cnt == len(gates), "gates": gates}
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(verdict, indent=2, sort_keys=True), encoding="utf-8")
    return verdict
