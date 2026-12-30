"""Compare Type4Py and Target-0 with the isolated DyPyBench runtime type pilot."""

import argparse
import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from pythonstan.clients_and_eval.type_inference_client import canonical_runtime_type_name

ARTIFACTS = Path(__file__).resolve().parent
TRIVIAL_TYPES = frozenset(("Any", "typing.Any", "builtins.object", "Top"))
Location = tuple[str, str, str]
TypesByLocation = dict[Location, set[str]]


def prediction_index(rows: Iterable[dict[str, object]]) -> TypesByLocation:
    index: TypesByLocation = defaultdict(set)
    for row in rows:
        key = (str(row["module"]), str(row["lexical_scope"]), str(row["var_location"]))
        labels = row["inferred_types"]
        if not isinstance(labels, list):
            raise ValueError(f"Missing prediction list for {key}")
        index[key].update(canonical_runtime_type_name(str(label)) for label in labels)
    return index


def covered(index: TypesByLocation) -> set[Location]:
    return {key for key, types in index.items() if types - TRIVIAL_TYPES}


def count_pairs(truth: TypesByLocation, locations: Iterable[Location]) -> int:
    return sum(len(truth[key]) for key in locations)


def count_matches(
    truth: TypesByLocation, predicted: TypesByLocation, locations: Iterable[Location]
) -> int:
    return sum(len(truth[key] & predicted.get(key, set())) for key in locations)


def compare(truth: TypesByLocation, predictions: dict[str, TypesByLocation]) -> dict[str, object]:
    summary: dict[str, object] = {
        "observed_locations": len(truth),
        "observed_type_pairs": count_pairs(truth, truth),
    }
    common = set(truth)
    for tool, inferred in predictions.items():
        locations = covered(inferred) & truth.keys()
        common &= locations
        summary[tool] = {
            "covered_locations": len(locations),
            "covered_type_pairs": count_pairs(truth, locations),
            "matches": count_matches(truth, inferred, truth),
            "matches_at_covered_locations": count_matches(truth, inferred, locations),
        }
    summary["common_covered"] = {
        "locations": len(common),
        "type_pairs": count_pairs(truth, common),
        "matches": {
            tool: count_matches(truth, inferred, common) for tool, inferred in predictions.items()
        },
    }
    return summary


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("truth", type=Path, help="Combined isolated runtime type truth JSON")
    cli.add_argument("target0", type=Path, help="Combined Target-0 type record JSON")
    args = cli.parse_args()
    truth_bytes = args.truth.read_bytes()
    target0_bytes = args.target0.read_bytes()
    type4py_bytes = (ARTIFACTS / "predictions.jsonl").read_bytes()
    external = defaultdict(list)
    for line in type4py_bytes.splitlines():
        row = json.loads(line)
        external[row["deployment_id"]].append(row)
    static = {
        project["project_id"]: project["records"]
        for project in json.loads(target0_bytes)["projects"]
    }
    rows = []
    for project in json.loads(truth_bytes)["projects"]:
        project_id = project["project_id"]
        seen: TypesByLocation = {}
        for module, scope, location, labels in project["observed_types"]:
            key = (module, scope, location)
            if key in seen:
                raise ValueError(f"Repeated runtime location for p{project_id}: {key}")
            seen[key] = {canonical_runtime_type_name(label) for label in labels}
        predictions = {
            "type4py": prediction_index(external[project_id]),
            "target0": prediction_index(static[project_id]),
        }
        if not seen or not all(predictions.values()):
            raise ValueError(f"Missing runtime observations or predictions for p{project_id}")
        rows.append(
            {
                "project_id": project_id,
                "project_name": project["project_name"],
                "tests_executed": project["tests_executed_by_tracer"],
                **compare(seen, predictions),
            }
        )
    result = {
        "truth_sha256": hashlib.sha256(truth_bytes).hexdigest(),
        "target0_sha256": hashlib.sha256(target0_bytes).hexdigest(),
        "type4py_sha256": hashlib.sha256(type4py_bytes).hexdigest(),
        "projects": rows,
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
