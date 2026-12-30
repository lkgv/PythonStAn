"""Measure the difference between public pins and two optional archived regression inputs.

No manifest emulation, fixture migration or alternate provider. Count observed
source and request matches explicitly, even when a complete replay is impossible.
"""

from __future__ import annotations

import json
import re
import sys
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "benchmark/fixtures/dypybench_recorded_llm_v2.json"
REGISTRY = ROOT / "benchmark/dypybench/pass_cohort.json"


def cases():
    all_rows = json.loads(CORPUS.read_text())["source_cases"]
    return [r for r in all_rows if r["task_kind"] in ("PureLLM", "OpenSeed")]


def pins():
    registry = {row["project_id"]: row for row in json.loads(REGISTRY.read_text())["projects"]}
    allowed = {}
    for row in cases():
        project = row["project"]
        source = registry[project]
        assert source["commit"] == row["upstream_commit"]
        assert re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+\.git", source["origin"])
        assert re.fullmatch("[0-9a-f]{40}", source["commit"])
        assert type(project) is int
        allowed[project] = (source["origin"], source["commit"])
    return allowed


def identify(row, root, request):
    from pythonstan.untrusted_llm.budget_and_cache import compute_prompt_cache_key

    pid = row["project"]
    path = root / "projects" / f"project{pid}" / row["path"]
    assert path.resolve().is_relative_to(root.resolve()) and not path.is_symlink()
    present = sha256(path.read_bytes()).hexdigest()
    key = compute_prompt_cache_key("recorded-v2", request)
    return dict(
        kind=row["task_kind"],
        project=pid,
        path=row["path"],
        expected_source=row["source_sha256"],
        source=present,
        expected_key=row["request_sha256"],
        key=key,
        source_equal=present == row["source_sha256"],
        request_equal=key == row["request_sha256"],
    )


class Observer:
    def __init__(self, client):
        self.client = client
        self.request = {}

    def complete(self, request):
        assert request.task_kind == "PureLLM"
        body = json.loads(request.user_prompt)
        self.request[body["module"], body["first_line"]] = request
        return self.client.complete(request)


def pure(root, suite, client):
    files = {}
    for row in cases():
        if row["task_kind"] == "PureLLM":
            files.setdefault((row["project"], row["path"]), []).append(row)
    for (pid, path), rows in sorted(files.items()):
        project = root / "projects" / f"project{pid}"
        filename = str(project / path)
        module = suite.module_qualname_from_path(str(project), filename)
        file = suite.load_python_ast(filename, module)
        audit = Observer(client)
        cache = suite.SQLiteResponseCache(":memory:")
        try:
            runner = suite.PureLLMBaselineRunner(
                audit, suite.PriorityTokenBudgetLedger(500_000), cache, "recorded-v2"
            )
            types, edges = runner.infer_project_directly([file])
        finally:
            cache.close()
        for row in rows:
            assert row["module"] == module
            req = audit.request[module, row["first_line"]]
            chunk = json.loads(req.user_prompt)["source"]
            assert row["last_line"] == row["first_line"] + len(chunk.splitlines()) - 1
            assert (
                chunk.splitlines()
                == file.source_code.splitlines()[row["first_line"] - 1 : row["last_line"]]
            )
            yield dict(
                identify(row, root, req),
                first=row["first_line"],
                last=row["last_line"],
                types_in_file=len(types),
                edges_in_file=len(edges),
            )


def open_seed(root, suite):
    rows = [r for r in cases() if r["task_kind"] == "OpenSeed"]
    (uid,) = {r["project"] for r in rows}
    path = root / "projects" / f"project{uid}"
    out = suite.DemandDrivenOrchestrator().run_project(str(path), enable_local_refine=False)
    clues = suite._seed_clues(path, suite._loaded(path, suite.discover_project_py_files(str(path))))
    for row in rows:
        slot, _, name = suite._archived_seed_site(out, path, row)
        assert name == row["site_key"] and out.pt_solver.get_slot_val(slot).omega_open
        req = suite.build_openseed_prompt(name, clues)
        yield dict(identify(row, root, req), site=name, open=True)


def audit_row(row, origin):
    assert row["kind"] == origin["task_kind"]
    assert row["project"] == origin["project"] and row["path"] == origin["path"]
    assert row["expected_source"] == origin["source_sha256"]
    for field in ("key", "source"):
        assert re.fullmatch("[a-f0-9]{64}", row[field])
    assert row["source_equal"] == (row["source"] == row["expected_source"])
    assert row["request_equal"] == (row["key"] == row["expected_key"])
    if row["kind"] == "PureLLM":
        assert (row["first"], row["last"]) == (origin["first_line"], origin["last_line"])
    else:
        assert row["open"] and row["site"] == origin["site_key"]


def report(data):
    assert len(data) == len(cases())
    assert {r["expected_key"] for r in data} == {r["request_sha256"] for r in cases()}
    fixture = {r["request_sha256"]: r for r in cases()}
    assert len(fixture) == len(data)
    for row in data:
        audit_row(row, fixture[row["expected_key"]])
    for kind in ("OpenSeed", "PureLLM"):
        rows = [r for r in data if r["kind"] == kind]
        print(
            kind,
            len(rows),
            "cases",
            sum(r["source_equal"] for r in rows),
            "source matches",
            sum(r["request_equal"] for r in rows),
            "request matches",
            flush=True,
        )


def run(root, save=False):
    from tests.unit.untrusted_llm import test_live_and_recorded_llm_adapter as suite

    assert Path(suite.__file__).resolve().is_relative_to(ROOT / "tests")
    backend = suite.create_llm_client_from_config(
        suite.LLMProviderConfig("recorded-v2", fixture_path=CORPUS)
    )
    data = list(pure(root, suite, backend))
    data.extend(open_seed(root, suite))
    report(data)
    target = ROOT / "artifacts/v31/public/upstream_probe.json"
    if save:
        target.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    assert data == json.loads(target.read_text())


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    if len(sys.argv) == 1:
        report(json.loads((ROOT / "artifacts/v31/public/upstream_probe.json").read_text()))
    elif sys.argv[1] == "pins":
        for uid, (url, sha) in sorted(pins().items()):
            print(uid, url, sha)
    elif sys.argv[1] in ("check", "record"):
        assert len(pins()) == 8
        run(Path(sys.argv[2]), sys.argv[1] == "record")
    else:
        raise SystemExit("Use bash scripts/v31/check_archived_sources.sh")
