"""Verify both cumulative source overlays and keep the complete QA attempt history."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re
from subprocess import run
import sys
from tempfile import TemporaryDirectory

from scripts.s3 import study_measure, study_plan
from scripts.v31.fp_prepare import use
from scripts.v31.native import ROOT
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import checksum, frozen
from scripts.v31.s3_tables import read

FILE = PUB / "scale3_study_qa.json"
LOGS = {
    "s6a": "s6a_fullqa143", "s6a_boundary": "s6a_lint150",
    "s6b": "s6b_fullqa186", "s6b_boundary": "s6b_lint163",
    "s6b_first": "s6b_fullqa163", "s6b_z3": "qa_z3c186", "s6b_verifier": "s6b_focused162",
}


def apply_to_base(design, patch):
    """Use git's patch reader independently of the Python edit reconstruction."""
    with TemporaryDirectory() as tmp:
        dest = Path(tmp)
        for name, record in design["edits"].items():
            study_plan.allowed(name)
            if record["before"]:
                original = (ROOT / name).read_bytes()
                assert sha256(original).hexdigest() == record["before"]
                (dest / name).parent.mkdir(exist_ok=True, parents=True)
                (dest / name).write_bytes(original)
        run(["git", "apply", "--check", str(patch.resolve())], cwd=tmp, check=True)
        run(["git", "apply", str(patch.resolve())], cwd=tmp, check=True)
        actual = {str(p.relative_to(dest)): checksum(p) for p in dest.rglob("*") if p.is_file()}
        assert actual == {n: record["after"] for n, record in design["edits"].items()}


def signature(text):
    return sha256(text.encode()).hexdigest()


def verify_logs(logs, designs):
    assert logs.keys() == LOGS.keys()
    for tag, design in designs.items():
        record = design["regression"]
        lint = logs[tag + "_boundary"]
        assert signature(logs[tag]) == record["test_log"] and signature(lint) == record["lint_log"]
        assert record["tests"] == logs[tag].splitlines()[-1]
        assert record["boundary"] == lint.splitlines()[-1]
        assert logs[tag].count("SKIPPED [1]") == 2
        assert not any(word in logs[tag] for word in ("FAILED", "ERROR"))
    first = logs["s6b_first"]
    assert "2 failed, 5701 passed, 2 skipped" in first
    for kind in ("boolean", "integer"):
        case = "test_production_solver_consumes_real_historical_edges[" + kind + "-timed-z3]"
        assert any(line.startswith("FAILED ") and case in line for line in first.splitlines())
    assert "5703 passed, 2 skipped" in logs["s6b"] and "5640 passed, 2 skipped" in logs["s6a"]
    assert "8 passed in" in logs["s6b_z3"] and "259 passed in" in logs["s6b_verifier"]
    for text in logs.values():
        assert not re.search(r"/(?:tmp|workspace)/|sk-[A-Za-z0-9_-]{24,}|Bearer |api_key", text, re.I)


def release(base=None):
    frozen()
    designs = {}
    for tag in ("s6a", "s6b"):
        design = study_plan.check(tag)
        study_measure.lock(tag)
        apply_to_base(design, study_plan.paths(tag)[1])
        designs[tag] = design
    if base:
        logs = {key: (base / f"{name}.log").read_text() for key, name in LOGS.items()}
        verify_logs(logs, designs)
        use(FILE, logs)
    verify_logs(read(FILE), designs)
    print("Both overlays reproduced with git apply. Seven QA logs retained, including two failed tests.")


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or (args and (len(args) != 2 or args[0] != "--build")):
        raise SystemExit("Use --build LOG_FOLDER or no arguments")
    release(Path(args[1]) if args else None)
