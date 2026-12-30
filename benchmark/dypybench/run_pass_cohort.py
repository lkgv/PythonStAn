"""Evaluate the archived PASS cohort using verified, project-local call graphs."""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, fields
from pathlib import Path

from staged_truth import iter_staged_truth

from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.clients_and_eval.dypybench_runner import DyPyBenchBatchRunner, ProjectEvalMetrics
from pythonstan.untrusted_llm.budget_and_cache import DeterministicMockLLMClient

COHORT_FIELDS = (
    "deployment_id",
    "observed_in_project_edges",
    "runtime_type_observations",
    *(field.name for field in fields(ProjectEvalMetrics)),
)


def main() -> int:
    """Write one row for each requested project and ablation preset."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--project-id", type=int, action="append")
    parser.add_argument("--max-refinement-queries", type=int, default=500)
    parser.add_argument("--preset", action="append", choices=tuple(p.value for p in AblationPreset))
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "tests/fixtures/mock_llm_responses.json",
    )
    args = parser.parse_args()

    runner = DyPyBenchBatchRunner(max_refinement_queries=args.max_refinement_queries)
    client = DeterministicMockLLMClient.from_fixture_file(args.fixtures)
    presets = tuple(map(AblationPreset, args.preset)) if args.preset else tuple(AblationPreset)
    selected = None if args.project_id is None else frozenset(args.project_id)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COHORT_FIELDS)
        writer.writeheader()
        for project in iter_staged_truth(args.dataset_root, selected):
            for preset in presets:
                row = runner.run_single_project(
                    str(project.source_root), build_preset_config(preset), client, project.truth
                )
                metrics = asdict(row)
                metrics["project_name"] = project.truth.project_name
                observations = project.denominators.runtime_type_observation_count
                if not observations:
                    metrics["type_recall"] = None
                    metrics["type_coverage"] = None
                writer.writerow(
                    {
                        "deployment_id": project.project_id,
                        "observed_in_project_edges": len(project.truth.observed_edges),
                        "runtime_type_observations": observations,
                        **metrics,
                    }
                )
                stream.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
