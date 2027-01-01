"""Audit the unavailable historical archive tests without reading those archives."""
from __future__ import annotations

import re

from scripts.v31.native import ROOT
from scripts.v31.fp_domain import digest
from scripts.v31.s3_freeze import checksum

EXTERNAL = (
    "tests/unit/clients_and_eval/test_failure_taxonomy_and_exit_gates.py::test_diagnostics_cli_preserves_locked_archives_and_reports_unavailable_detail",
    "tests/unit/clients_and_eval/test_failure_taxonomy_and_exit_gates.py::test_detail_cli_localizes_only_proved_observed_pycg_misses",
    "tests/unit/scripts/test_pycg_index.py::test_shipped_index_matches_locked_receipts_and_the_public_example",
    "tests/unit/scripts/test_pycg_index.py::test_pinned_index_fails_closed[content]",
    "tests/unit/scripts/test_pycg_index.py::test_pinned_index_fails_closed[receipts]",
    "tests/unit/scripts/test_pycg_index.py::test_pinned_index_fails_closed[count]",
    "tests/unit/scripts/test_pycg_index.py::test_pinned_index_fails_closed[missing]",
    "tests/unit/scripts/test_pycg_index.py::test_pinned_index_fails_closed[extra]",
    "tests/unit/scripts/test_pycg_index.py::test_corrupt_archive_is_not_replaced_by_a_fallback",
)
DEPENDENCIES = sorted({p.split("::")[0] for p in EXTERNAL} | {
    "benchmark/dypybench/results/score_manual_review.py", "scripts/verify_sprint_and_release.py",
    "scripts/pycg_evidence.py", "scripts/diagnose_empirical_gaps.py",
    "pythonstan/clients_and_eval/type_inference_client.py",
    "pythonstan/clients_and_eval/call_graph_client.py",
    "pythonstan/clients_and_eval/failure_taxonomy.py",
})
PATTERN = r"(\d+) passed, 2 skipped, 9 deselected in [\d.]+s.*"


def summarize(test, boundary):
    result = test.read_text().splitlines()[-1]
    n = re.fullmatch(PATTERN, result)
    assert n and int(n[1]) == 5900, result
    lint = boundary.read_text().strip().splitlines()[-1]
    assert "PASS" in lint, lint
    return dict(tests=result, test_log=checksum(test), boundary=lint, lint_log=checksum(boundary))


def unchanged(src):
    files = {}
    prior = src.with_name("s6b-src")
    for file in DEPENDENCIES:
        files[file] = checksum(src / file)
        assert files[file] == checksum(prior / file)
    return files


def attempt(src, base, sources):
    """Keep the complete first-run diagnosis without transmitting host paths."""
    log = base / "cfull322.log"
    text = log.read_text()
    nodes = (base / "nodes329.log").read_text().strip().splitlines()
    assert nodes[-1].startswith("5911 tests collected in ")
    assert set(EXTERNAL) <= set(nodes) and len(set(nodes[:-2])) == 5911
    summary = text.splitlines()[-1]
    assert summary.startswith("9 failed, 5885 passed, 2 skipped, 15 errors in ")
    assert text.count("ModuleNotFoundError: No module named 'benchmark.dypybench.results'") == 15
    assert text.count("No such file or directory:") == len(EXTERNAL)
    rejected = text.split(" FAILURES ")[1]
    for case in EXTERNAL:
        name = case.split("::")[-1]
        assert re.search(r"^_+ " + re.escape(name) + r" _+$", rejected, re.M), case
    fixtures = re.findall(r"No such file or directory: '.*/benchmark/dypybench/([^']+)'", text)
    assert len(fixtures) == len(EXTERNAL)
    errors = re.findall(r"^_+ ERROR at setup of (test_.*?) _+$", text, flags=re.M)
    assert len(errors) == len(set(errors)) == 15
    return dict(tests=summary, sha256=checksum(log), code=unchanged(src), sources=sources,
                unavailable=list(EXTERNAL), missing=fixtures,
                setup=errors, collected=5911, collected_ids=digest(nodes[:-2]))


def verify(data, design, prior):
    assert data["tests"].startswith("9 failed, 5885 passed, 2 skipped, 15 errors in ")
    assert data["unavailable"] == list(EXTERNAL)
    assert data["collected"] == 5911 == 5900 + len(EXTERNAL) + 2
    assert len(data["setup"]) == 15 and len(data["missing"]) == 9
    assert data["sources"] == design["sources"]
    assert set(data["code"]) == set(DEPENDENCIES)
    assert all(len(data[k]) == 64 for k in ("sha256", "collected_ids"))
    for path, value in data["code"].items():
        for spec in (prior, design):
            expected = spec["edits"][path]["after"] if path in spec["edits"] else checksum(ROOT / path)
            assert expected == value, path
