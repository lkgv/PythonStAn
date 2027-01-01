"""Bind the final, offline verification sprint before the first project solve."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import re
import sys

from scripts.s3 import scan_extension, sprint_descriptors, sprint_matrix as matrix
from scripts.s3 import sprint_qa, study_launch, study_plan, study_qa
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import checksum, frozen, MANIFEST
from scripts.v31.s3_tables import read

DESIGN = PUB / "scale3_s6c_design.json"
PROTOCOL = PUB / "SCALE3_STUDY_C_PROTOCOL.md"
PATCH = PUB / "scale3_s6c.patch"
QA = PUB / "scale3_s6c_qa.json"
FAMILIES = "pythonstan/tcb_core/gates/property_families_v31.py"
NAMES = dict(PropertyInvocation=1070, AttrTypeEnvelope=144, ClassEnvelope=123,
             InterMethodDictMap=89, OnNormalReturn=21, AttrPrefixDispatch=5)


def replies(records):
    assert [entry["uid"] for entry in records] == list(matrix.IDS)
    pool = [op for entry in records for op in entry["operations"]]
    assert len(pool) == len({r["request"] for r in pool}) == 5967
    assert all(r["final_status"] == "ok" and len(r["answer"]) == 64 for r in pool)
    counts = Counter(r["task"] for r in pool)
    assert counts == dict(NAMES, roles=578, seeds=3937)
    return dict(counts)


def common(prior):
    answers = PUB / "scale3_decision_log.json"
    assert checksum(answers) == prior["answers"]
    assert checksum(PUB / "scale3_request_lock.json") == prior["request_lock"]
    assert prior["base"] == digest(read(MANIFEST))
    return dict(study="s6c", api_calls=0, budget=0, treatments=matrix.selected("s6c"),
                protocol=checksum(PROTOCOL), prior=digest(prior), inputs=prior["inputs"],
                counts=replies(read(answers)), adapters=matrix.adapters("s6c"),
                base=prior["base"], answers=checksum(answers),
                request_lock=prior["request_lock"], extension=checksum(scan_extension.FILE),
                summaries=sprint_descriptors.validate(read(sprint_descriptors.FILE)),
                strata=checksum(PUB / "scale3_coordinate_strata.json"))


def validate_logs(record, logs):
    for key, stamp, tail in (("regression", "test_log", "tests"), ("lint", "lint_log", "boundary")):
        assert study_qa.signature(logs[key]) == record[stamp]
        assert logs[key].splitlines()[-1] == record[tail]
    assert logs["regression"].count("SKIPPED [1]") == 2
    assert not any(word in logs["regression"] for word in ("FAILED", "ERROR"))
    assert re.fullmatch(sprint_qa.PATTERN, record["tests"]) and "PASS" in record["boundary"]
    for text in (logs["regression"], logs["lint"]):
        assert not re.search(r"/(?:tmp|workspace)/|sk-[A-Za-z0-9_-]{24,}|Bearer |api_key", text, re.I)


def validate_tree(prior, signed, sources):
    assert prior["edits"].keys() <= signed["edits"].keys()
    for file, rec in prior["edits"].items():
        if file.startswith(("pythonstan/clients_and_eval/", "tests/")):
            assert signed["edits"][file] == rec
    for file in signed["edits"].keys() - prior["edits"].keys():
        assert file.startswith(("pythonstan/tcb_core/gates/", "tests/soundness/test_s6c_"))
    descriptors = read(sprint_descriptors.FILE)
    assert descriptors["signed"] == sources[sprint_descriptors.SUMMARY]
    assert descriptors["abc"] == sources[FAMILIES]
    assert signed["sources"] == digest(sources)


def seal(base, src, test, lint):
    prior = study_plan.check("s6b")
    assert prior == read(base / "s6b/calibration.json")
    assert all(prior["inputs"][str(u)] == study_launch.files(base, u) for u in matrix.IDS)
    sources = read(base / "s6cbuild/source.json")
    anchor = read(MANIFEST)
    changes = study_plan.modifications(src, sources, anchor)
    updated, patch = study_plan.generate(changes, anchor)
    assert updated == sources and all(checksum(src / k) == v for k, v in sources.items())
    assert all(checksum(src / "scripts/s3" / k) == v for k, v in matrix.adapters("s6c").items())
    logs = dict(regression=test.read_text(), lint=lint.read_text(),
                first=sprint_qa.attempt(src, base, digest(sources)))
    results = sprint_qa.summarize(test, lint)
    assert int(results["tests"].split()[0]) > int(prior["regression"]["tests"].split()[0])
    validate_logs(results, logs)
    if not PATCH.exists():
        PATCH.write_bytes(patch)
    assert PATCH.read_bytes() == patch
    spec = dict(**common(prior), patch=checksum(PATCH), sources=digest(sources), edits=changes,
                regression=results, qa=digest(logs))
    validate_tree(prior, spec, sources)
    sprint_qa.verify(logs["first"], spec, prior)
    study_qa.apply_to_base(spec, PATCH)
    scan_extension.seal(base, spec, sources)
    use(QA, logs)
    use(DESIGN, spec)


def check():
    spec, prior = read(DESIGN), study_plan.check("s6b")
    assert all(digest(spec[k]) == digest(v) for k, v in common(prior).items())
    sources, patch = study_plan.generate(spec["edits"], read(MANIFEST))
    assert PATCH.read_bytes() == patch and checksum(PATCH) == spec["patch"]
    validate_tree(prior, spec, sources)
    study_qa.apply_to_base(spec, PATCH)
    logs = read(QA)
    assert digest(logs) == spec["qa"]
    sprint_qa.verify(logs["first"], spec, prior)
    validate_logs(spec["regression"], logs)
    print("s6c", len(spec["treatments"]), "solves,", len(sources), "sources", spec["sources"])
    print("Zero additional API calls, calibration", digest(spec))
    return spec


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Use Python with assertions")
    args = sys.argv[1:]
    frozen()
    scan_extension.release()
    if args:
        if len(args) != 5 or args[0] != "--seal":
            raise ValueError("Use --seal STAGING ENGINE PYTEST_LOG LINT_LOG or no arguments")
        seal(*map(Path, args[1:]))
    check()
