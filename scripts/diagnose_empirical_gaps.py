#!/usr/bin/env python3
"""Compare locked-cohort receipts and produce an evidence-backed gap report."""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import tarfile
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from types import MappingProxyType
from typing import TypeAlias, cast

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.clients_and_eval.failure_taxonomy import (
    CallPair,
    CallSite,
    FailureBucketId,
    GapSignal,
    classify_project_gaps,
)
from pythonstan.clients_and_eval.type_inference_client import canonical_runtime_type_name

Row: TypeAlias = dict[str, object]
Coordinate: TypeAlias = tuple[str, str, str]
_PILOT_COUNTS = MappingProxyType({4: 380, 48: 132})
_STATUS = frozenset({"OK", "TIMEOUT", "OOM", "INCOMPATIBLE"})
_METRICS = (
    "wall_time_sec",
    "stage1_sec",
    "stage2_smt_sec",
    "stage3_llm_sec",
    "peak_rss_mb",
    "max_points_to_cardinality",
    "worklist_steps",
)


def _object(value: object) -> Row:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError("Expected a JSON object")
    return cast("Row", value)


def _array(value: object) -> list[object]:
    if not isinstance(value, (list, tuple)):
        raise ValueError("Expected an array")
    return list(value)


def _string(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("Expected a nonempty string")
    return value


def _integer(value: object) -> int:
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    if type(value) is not int or value < 0:
        raise ValueError(f"Expected a nonnegative integer, got {value!r}")
    return value


def _json(path: Path) -> Row:
    return _object(json.loads(path.read_bytes()))


def _csv(path: Path) -> list[Row]:
    with path.open(encoding="utf-8", newline="") as stream:
        return [dict(row) for row in csv.DictReader(stream)]


def _by_id(rows: list[Row], key: str = "project_id") -> dict[int, Row]:
    result: dict[int, Row] = {}
    for row in rows:
        pid = _integer(row[key])
        if pid in result:
            raise ValueError(f"Repeated project ID {pid}")
        result[pid] = row
    return result


def _projects(data: Row) -> dict[int, Row]:
    return _by_id([_object(row) for row in _array(data["projects"])])


def _pairs(values: object) -> frozenset[CallPair]:
    result = set()
    for record in _array(values):
        caller, callee = _array(record)
        result.add(canonical_call_pair(_string(caller), _string(callee)))
    return frozenset(result)


def _signals(record: Row) -> dict[CallPair, frozenset[GapSignal]]:
    signals: dict[CallPair, set[GapSignal]] = defaultdict(set)
    for item in _array(record.get("edge_evidence", [])):
        row = _object(item)
        pair = canonical_call_pair(_string(row["caller"]), _string(row["callee"]))
        signals[pair].update(GapSignal(_string(flag)) for flag in _array(row["signals"]))
    return {pair: frozenset(proven) for pair, proven in signals.items()}


def _sites(record: Row) -> list[CallSite]:
    result = []
    coordinates: dict[int, tuple[str, int]] = {}
    for item in _array(record.get("call_sites", [])):
        row = _object(item)
        caller, _ = canonical_call_pair(_string(row["caller"]), "")
        line, statement = _integer(row["line"]), _integer(row["statement_id"])
        coordinate = caller, line
        if not line or coordinates.setdefault(statement, coordinate) != coordinate:
            raise ValueError(f"Invalid or conflicting coordinates for statement {statement}")
        result.append(
            CallSite(caller, line, statement, tuple(map(_string, _array(row["callees"]))))
        )
    return result


def _cohort(manifest: Path, pycg_csv: Path) -> tuple[dict[int, Row], dict[int, Row]]:
    lock = _json(manifest)
    projects = _projects(lock)
    scored = _by_id(_csv(pycg_csv), "deployment_id")
    if (_integer(lock["project_count"]), len(projects)) != (
        44,
        44,
    ) or projects.keys() != scored.keys():
        raise ValueError("Expected the locked 44-project PASS cohort")
    for pid, row in scored.items():
        if row["project_name"] != projects[pid]["project_name"] or row["status"] not in _STATUS:
            raise ValueError(f"Project or PyCG status mismatch for {pid}")
    totals = [_integer(row["observed_project_local_edges"]) for row in scored.values()]
    shared = [row for row in scored.values() if row["status"] == "OK"]
    shared_edges = sum(_integer(row["observed_project_local_edges"]) for row in shared)
    if (sum(totals), len(shared), shared_edges) != (12583, 26, 4998):
        raise ValueError("PyCG receipt denominators differ from the locked 12,583 and 4,998")
    return projects, scored


def _pycg_hits(path: Path, receipts: dict[int, Row]) -> dict[int, frozenset[CallPair]]:
    result = {}
    with tarfile.open(path, mode="r:*") as archive:
        for pid, row in sorted(receipts.items()):
            if row["status"] != "OK":
                continue
            member = archive.getmember(f"pycg_cohort/project{pid}/matched_observed_pairs.json")
            if not member.isfile():
                raise ValueError(f"Missing PyCG data file for project {pid}")
            data = archive.extractfile(member)
            if data is None:
                raise ValueError(f"Unreadable PyCG data for project {pid}")
            with data:
                pairs = _pairs(json.load(data))
            if len(pairs) != _integer(row["observed_matches"]):
                raise ValueError(f"PyCG observed hit count mismatch for project {pid}")
            result[pid] = pairs
    return result


def _pythonstan(path: Path, preset: str | None) -> tuple[str, dict[int, Row]]:
    if path.suffix == ".csv":
        name = preset or "Target-Full"
        return name, _by_id(
            [row for row in _csv(path) if row.get("preset") == name], "deployment_id"
        )
    record = _json(path)
    name = _string(record["preset"])
    if preset is not None and preset != name:
        raise ValueError("Detail file preset does not match --preset")
    return name, _projects(record)


def _source_locations(record: Row, missed: set[CallPair]) -> list[Row]:
    proven = set()
    for raw in _array(record.get("observed_sites", [])):
        caller, callee, file, line = _array(raw)
        pair = canonical_call_pair(_string(caller), _string(callee))
        if pair in missed:
            source_line = _integer(line)
            if source_line == 0:
                raise ValueError("Observed source line must be positive")
            proven.add((*pair, _string(file), source_line))
    return [
        {"caller": caller, "callee": callee, "file": file, "line": line}
        for caller, callee, file, line in sorted(proven)
    ]


def _project_report(pid: int, pythonstan: Row, pycg: Row, hits: frozenset[CallPair] | None) -> Row:
    expected = _integer(pycg["observed_project_local_edges"])
    status = pythonstan.get("status")
    if status is not None and _string(status) not in _STATUS:
        raise ValueError(f"Unknown PythonStAn run status for {pid}")
    if "project_name" in pythonstan and pythonstan["project_name"] != pycg["project_name"]:
        raise ValueError(f"PythonStAn result names the wrong project for {pid}")
    row: Row = {
        "project_id": pid,
        "project_name": pycg["project_name"],
        "observed_pair_denominator": expected,
        "pycg_status": pycg["status"],
        "pythonstan_status": status,
        "pycg_observed_hits": None if hits is None else len(hits),
    }
    if status != "OK" or not {"static_edges", "observed_edges"} <= pythonstan.keys():
        return {**row, "attribution": None, "evidence_status": "missing_edge_detail"}
    observed, static = _pairs(pythonstan["observed_edges"]), _pairs(pythonstan["static_edges"])
    if len(observed) != expected or (hits is not None and not hits <= observed):
        raise ValueError(f"Normalized observed evidence disagrees with locked project {pid} truth")
    attribution = classify_project_gaps(
        observed,
        static,
        pycg_observed_hits=hits or (),
        edge_evidence=_signals(pythonstan),
        call_sites=_sites(pythonstan),
        residual_callers=map(_string, _array(pythonstan.get("residual_callers", []))),
    )
    return {
        **row,
        "attribution": asdict(attribution),
        "evidence_status": "available",
        "pycg_only_source_locations": _source_locations(
            pythonstan, set(attribution.pycg_only_observed)
        ),
    }


def _metric(raw: object) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, (float, int, str)):
        raise ValueError("Expected a numeric measurement")
    number = float(raw)
    if not math.isfinite(number) or number < 0:
        raise ValueError("Expected a finite nonnegative measurement")
    return number


def _resilience(receipts: dict[int, Row], details: dict[int, Row]) -> list[Row]:
    results: list[Row] = []
    for pid, receipt in sorted(receipts.items()):
        if receipt["status"] == "OK":
            continue
        row = details.get(pid, {})
        metrics = {name: _metric(row.get(name)) for name in _METRICS}
        wall = metrics["wall_time_sec"]
        shares = {
            phase: seconds / wall if seconds is not None and wall else None
            for phase, seconds in metrics.items()
            if phase.startswith("stage")
        }
        results.append(
            {
                "project_id": pid,
                "pycg_status": receipt["status"],
                "pythonstan_status": row.get("status"),
                "metrics": metrics,
                "stage_time_shares": shares,
            }
        )
    return results


def _observed_types(row: Row) -> dict[Coordinate, set[str]]:
    result: dict[Coordinate, set[str]] = defaultdict(set)
    for item in _array(row["observed_types"]):
        module, caller, location, names = _array(item)
        key = _string(module), _string(caller), _string(location)
        result[key].update(canonical_runtime_type_name(_string(name)) for name in _array(names))
    return result


def _known_types(records: object) -> dict[Coordinate, set[str]]:
    result: dict[Coordinate, set[str]] = defaultdict(set)
    for item in _array(records):
        row = _object(item)
        key: Coordinate = (
            _string(row["module"]),
            _string(row["lexical_scope"]),
            _string(row["var_location"]),
        )
        result[key].update(
            canonical_runtime_type_name(_string(name)) for name in _array(row["inferred_types"])
        )
    return result


def _coordinate_rows(
    observed: dict[Coordinate, set[str]], known: dict[Coordinate, set[str]]
) -> list[Row]:
    result: list[Row] = []
    for key, truth in sorted(observed.items()):
        proposed = known.get(key)
        values = proposed or set()
        result.append(
            {
                "module": key[0],
                "lexical_scope": key[1],
                "var_location": key[2],
                "observed_types": sorted(truth),
                "known_types": sorted(values),
                "missing_observed_types": sorted(truth - values),
                "additional_unconfirmed_types": sorted(values - truth),
                "slot_evidence": "unavailable"
                if proposed is None
                else "empty"
                if not values
                else "present",
            }
        )
    return result


def _type_pilots(
    truth: dict[int, Row], records: dict[int, Row], baselines: dict[int, Row], label: str | None
) -> list[Row]:
    if truth.keys() != _PILOT_COUNTS.keys():
        raise ValueError("Expected the locked schedule and pickledb type pilots")
    report: list[Row] = []
    for pid, row in sorted(truth.items()):
        observed = _observed_types(row)
        count = sum(map(len, observed.values()))
        if count != _PILOT_COUNTS[pid]:
            raise ValueError(f"Type pilot {pid} pair denominator differs from locked truth")
        comparisons: dict[str, list[Row]] = {}
        if pid in records and label is not None:
            comparisons[label] = _coordinate_rows(observed, _known_types(records[pid]["records"]))
        for tool, items in sorted(baselines.get(pid, {}).items()):
            if tool != "project_id":
                comparisons[tool] = _coordinate_rows(observed, _known_types(items))
        report.append(
            {
                "project_id": pid,
                "project_name": row["project_name"],
                "observed_type_pairs": count,
                "comparisons": comparisons,
            }
        )
    return report


def _markdown(report: Row) -> str:
    observed = report["projects_with_edge_detail"]
    lines = [
        "# Empirical gap ranking",
        "",
        f"Edge-level evidence is available for {observed} of 44 projects.",
        "",
        "| Bucket | Observed misses | Unobserved polymorphic candidates |",
        "| --- | ---: | ---: |",
    ]
    totals: dict[str, list[int]] = {bucket: [0, 0] for bucket in FailureBucketId}
    totals["Unclassified"] = [0, 0]
    for row in map(_object, _array(report["projects"])):
        if row["attribution"] is not None:
            _add_counts(totals, _object(row["attribution"]))
    for bucket, counts in sorted(totals.items(), key=lambda pair: (-pair[1][0], pair[0])):
        lines.append(f"| {bucket} | {counts[0]} | {counts[1]} |")
    return "\n".join(lines) + "\n"


def _add_counts(totals: dict[str, list[int]], attribution: Row) -> None:
    for row in map(_object, _array(attribution["counts"])):
        target = totals[_string(row["bucket"])]
        target[0] += _integer(row["missing"])
        target[1] += _integer(row["candidates"])
    totals["Unclassified"][0] += _integer(attribution["unclassified_missing"])
    totals["Unclassified"][1] += _integer(attribution["unclassified_candidates"])


def _build(args: argparse.Namespace) -> Row:
    projects, pycg = _cohort(args.cohort_manifest, args.pycg_receipts)
    archive = args.pycg_archive or args.pycg_receipts.with_name("raw_run_receipts.tar.gz")
    pycg_hits = _pycg_hits(archive, pycg)
    preset, pythonstan = _pythonstan(args.pythonstan_results, args.preset)
    if pythonstan.keys() - projects.keys():
        raise ValueError("PythonStAn detail includes a project outside the locked cohort")
    static = _json(args.pilot_static) if args.pilot_static else {"projects": []}
    baselines = _projects(_json(args.type_baselines)) if args.type_baselines else {}
    type_pilots = _type_pilots(
        _projects(_json(args.pilot_truth)),
        _projects(static),
        baselines,
        _string(static["preset"]) if "preset" in static else None,
    )
    details = [
        _project_report(pid, pythonstan.get(pid, {}), pycg[pid], pycg_hits.get(pid))
        for pid in sorted(projects)
    ]
    compared = [
        row for row in details if row["attribution"] is not None and row["pycg_status"] == "OK"
    ]
    return {
        "schema_version": 1,
        "preset": preset,
        "locked_denominators": {
            "projects": 44,
            "call_pairs": 12583,
            "pycg_projects": 26,
            "pycg_call_pairs": 4998,
        },
        "projects_with_edge_detail": sum(row["evidence_status"] == "available" for row in details),
        "pycg_projects_with_edge_detail": len(compared),
        "pycg_pairs_with_edge_detail": sum(
            _integer(row["observed_pair_denominator"]) for row in compared
        ),
        "projects": details,
        "pycg_failure_resilience": _resilience(pycg, pythonstan),
        "type_pilots": type_pilots,
    }


def main() -> int:
    """Write machine-readable diagnostics and, if requested, a Markdown ranking."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "cohort-manifest",
        "pythonstan-results",
        "pycg-receipts",
        "pilot-truth",
        "out-report",
    ):
        parser.add_argument(f"--{name}", type=Path, required=True)
    for name in ("pycg-archive", "pilot-static", "type-baselines", "out-markdown"):
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--preset")
    args = parser.parse_args()
    try:
        report = _build(args)
        args.out_report.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        if args.out_markdown is not None:
            args.out_markdown.write_text(_markdown(report), encoding="utf-8")
    except (OSError, KeyError, ValueError, tarfile.TarError) as error:
        print(f"Gap diagnosis failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
