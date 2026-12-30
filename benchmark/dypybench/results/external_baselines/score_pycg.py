"""Match saved PyCG adjacency to verified archived project-local truth."""

import csv
import hashlib
import json
import sys
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from statistics import mean

from benchmark.dypybench.staged_truth import StagedProjectTruth, _StaticNames, iter_staged_truth

from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.clients_and_eval.dypybench_runner import adapt_external_baseline_output

COHORT = Path("/mnt/data_big/DyPyBench-main/pythonstan_v2_inputs")
normalizer_file = sys.modules[iter_staged_truth.__module__].__file__
assert normalizer_file is not None
MATCH_SCRIPT = Path(normalizer_file)


def alignment(project: StagedProjectTruth, entry_points: set[str]) -> Callable[[str], str | None]:
    """Retain exact known endpoint names and unique nested-scope spellings."""
    inventory = _StaticNames(project.source_root)
    accepted = {
        scope.name
        for file, scopes in inventory.scopes_by_path.items()
        if file in entry_points
        for scope in scopes
    }
    by_key: defaultdict[str, set[str]] = defaultdict(set)
    for name in accepted:
        by_key[name.replace(".<locals>.", ".")].add(name)

    def convert(name: str) -> str | None:
        if name in accepted:
            return name
        candidates = by_key[name.replace(".<locals>.", ".")]
        return next(iter(candidates)) if len(candidates) == 1 else None

    return convert


def main() -> None:
    run_root = Path(sys.argv[1]).resolve()
    ps_path = Path(sys.argv[2])
    runs = {int(r["deployment_id"]): r for r in csv.DictReader((run_root / "execution.csv").open())}
    presets = ("Target-0", "Target-Full")
    comparator = {
        (int(row["deployment_id"]), row["preset"]): row
        for row in csv.DictReader(ps_path.open())
        if row["preset"] in presets
    }
    results: list[dict[str, str | int | float | bool]] = []
    for project in iter_staged_truth(COHORT, frozenset(runs)):
        pid = project.project_id
        row = runs[pid]
        observed = {canonical_call_pair(*edge) for edge in project.truth.observed_edges}
        ps = comparator[pid, "Target-0"]
        full = comparator[pid, "Target-Full"]
        same_count = all(
            int(entry["observed_in_project_edges"]) == len(observed) for entry in (ps, full)
        )
        report: dict[str, str | int | float | bool] = {
            **row,
            "observed_project_local_edges": len(observed),
            "raw_native_edges": "",
            "aligned_project_local_edges": "",
            "observed_matches": "",
            "observed_recall": "",
            "pythonstan_target_0_status": ps["status"],
            "pythonstan_target_0_recall": ps["cg_recall"] if same_count else "",
            "pythonstan_target_full_status": full["status"],
            "pythonstan_target_full_recall": full["cg_recall"] if same_count else "",
            "pythonstan_truth_count_matches": same_count,
        }
        if row["status"] == "INCOMPATIBLE":
            stderr = (run_root / f"project{pid}" / "stderr.txt").read_text()
            if stderr.rstrip().endswith("MemoryError"):
                report["status"] = "OOM"
        if row["status"] == "OK":
            project_out = run_root / f"project{pid}"
            files = set(json.loads((project_out / "entry_points.json").read_text()))
            convert = alignment(project, files)
            _, edges = adapt_external_baseline_output("pycg", str(project_out / "adjacency.json"))
            native = {
                canonical_call_pair(edge.caller_scope, edge.callee_qualname) for edge in edges
            }
            bound = {
                (caller, callee)
                for source, target in native
                if (caller := convert(source)) is not None
                and (callee := convert(target)) is not None
            }
            hits = bound & observed
            (project_out / "aligned_project_local_pairs.json").write_text(
                json.dumps(sorted(bound), indent=2) + "\n"
            )
            (project_out / "matched_observed_pairs.json").write_text(
                json.dumps(sorted(hits), indent=2) + "\n"
            )
            report.update(
                raw_native_edges=len(native),
                aligned_project_local_edges=len(bound),
                observed_matches=len(hits),
                observed_recall=len(hits) / len(observed) if observed else "",
            )
        results.append(report)
    with (run_root / "scores.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(results[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(results)
    scored = [r for r in results if r["observed_recall"] != ""]
    common = [
        r
        for r in scored
        if r["pythonstan_target_0_recall"] != "" and r["pythonstan_target_0_status"] == "OK"
    ]
    comparable_full = [
        r
        for r in scored
        if r["pythonstan_target_full_recall"] != "" and r["pythonstan_target_full_status"] == "OK"
    ]
    denominator = sum(int(r["observed_project_local_edges"]) for r in common)
    summary = {
        "staged_manifest_sha256": hashlib.sha256(
            (COHORT / "manifest.json").read_bytes()
        ).hexdigest(),
        "trace_normalizer_sha256": hashlib.sha256(MATCH_SCRIPT.read_bytes()).hexdigest(),
        "pythonstan_target_0_csv_path": str(ps_path),
        "pythonstan_target_0_csv_sha256": hashlib.sha256(ps_path.read_bytes()).hexdigest(),
        "cohort_ids": sorted(runs),
        "successful_ids": [int(r["deployment_id"]) for r in results if r["status"] == "OK"],
        "common_scored_ids": [int(r["deployment_id"]) for r in common],
        "observable_project_edge_denominator": sum(
            int(r["observed_project_local_edges"]) for r in results
        ),
        "successful_pycg_observed_matches": sum(int(r["observed_matches"]) for r in scored),
        "successful_pycg_observed_project_edges": sum(
            int(r["observed_project_local_edges"]) for r in scored
        ),
        "pycg_common_macro_observed_recall": mean(float(r["observed_recall"]) for r in common)
        if common
        else None,
        "pythonstan_target_0_common_macro_observed_recall": mean(
            float(r["pythonstan_target_0_recall"]) for r in common
        )
        if common
        else None,
        "pycg_common_micro_observed_recall": sum(int(r["observed_matches"]) for r in common)
        / denominator
        if denominator
        else None,
        "pythonstan_target_0_common_micro_observed_recall": sum(
            round(int(r["observed_project_local_edges"]) * float(r["pythonstan_target_0_recall"]))
            for r in common
        )
        / denominator
        if denominator
        else None,
        "common_target_full_scored_ids": [int(r["deployment_id"]) for r in comparable_full],
        "pycg_target_full_common_macro_observed_recall": mean(
            float(r["observed_recall"]) for r in comparable_full
        )
        if comparable_full
        else None,
        "pythonstan_target_full_common_macro_observed_recall": mean(
            float(r["pythonstan_target_full_recall"]) for r in comparable_full
        )
        if comparable_full
        else None,
        "scope": (
            "Same staged project sources and archived project-local truth. "
            "Both known endpoints required; exact scope or unique spelling without <locals>. "
            "Source-isolation misses remain in the denominator. Unmatched static predictions "
            "are not false positives. Native PyCG counts include external and tool-specific "
            "names and have no full truth."
        ),
    }
    (run_root / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
