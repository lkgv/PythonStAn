"""The separate Dev-6 Scan extension and finite offline efficacy study.

The extension consumes Study B baseline receipts. Study C uses new baselines.
No call to a provider is present in either execution path.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

from scripts.s3 import launch, study_launch, study_measure
from scripts.v31 import s3_collect, s3_design, s3_solve, type_audit
from scripts.v31.fp_domain import digest
from scripts.v31.native import DEV, ROOT
from scripts.v31.s3_sources import PANEL

TAGS = ("s6bx", "s6c")
ARMS = ("B", "NoV", "-V", "L", "Scan", "P0")
IDS = (*PANEL, *DEV)
MODES = ("full", "library")


def read(path):
    return json.loads(path.read_bytes())


def selected(tag):
    assert tag in TAGS
    arms = ("Scan",) if tag == "s6bx" else ARMS
    projects = DEV if tag == "s6bx" else IDS
    cells = [(u, m, a, 200) for u in projects for m in MODES for a in arms]
    assert len(set(cells)) == len(cells) == (12 if tag == "s6bx" else 108)
    return {":".join(map(str, item)): item for item in cells}


def adapters(tag):
    assert tag in TAGS
    files = ("study_measure.py", "sprint_matrix.py", "sprint_workers.py")
    if tag == "s6c":
        files += ("sprint_telemetry.py",)
    return dict(study_launch.adapters(), **{
        k: sha256((ROOT / "scripts/s3" / k).read_bytes()).hexdigest() for k in files})


@contextmanager
def expanded(tag):
    """Only admit the additional manifest entries to the original run and validation.

    s3_solve.PANEL is read by filename and the Scan accounting assertion.
    The actual builders and the alignment adapter use their own unchanged PANEL.
    """
    plan = selected(tag)
    with (patch.object(s3_solve, "PANEL", IDS), patch.object(s3_design, "manifest", lambda: plan),
          patch.object(s3_collect, "manifest", lambda: plan)):
        yield


def scrub():
    for key in list(os.environ):
        if any(name in key.upper() for name in ("DEEPSEEK", "DEPESEEK", "GEMINI", "OPENAI", "LLM_API")):
            del os.environ[key]
    os.environ["PYXIS_MAX_API_BUDGET_USD"] = "0"


def validate(base, tag, uid):
    signed = read(base / tag / "calibration.json")
    assert signed["study"] == tag and signed["api_calls"] == signed["budget"] == 0
    assert signed["adapters"] == adapters(tag)
    assert signed["sources"] == digest(s3_design.hashes())
    assert signed["inputs"][str(uid)] == study_launch.files(base, uid)
    assert digest(signed["treatments"]) == digest(selected(tag))
    assert digest(signed) == (base / tag / "signature").read_text().strip()
    return signed


def baseline(base, tag, uid, mode):
    dest = s3_solve.filename(base, tag, mode, uid, "B", 200)
    if tag == "s6bx":
        prior = s3_solve.filename(base, "s6b", mode, uid, "B", 200)
        assert uid in DEV and prior.read_bytes() == dest.read_bytes()
        s3_solve.validate(read(prior))
    assert dest.is_file()


def start(base, tag, name):
    scrub()
    uid, mode, arm, cap = selected(tag)[name]
    validate(base, tag, uid)
    target = s3_solve.filename(base, tag, mode, uid, arm, cap)
    if target.exists():
        raise FileExistsError(target)
    if arm != "B":
        baseline(base, tag, uid, mode)
    monitor = nullcontext()
    if tag == "s6c":
        from scripts.s3.sprint_telemetry import capture
        monitor = capture(base, name, target)
    with expanded(tag), patch.object(type_audit, "MeasuredLookup", study_measure.StudyLookup), monitor:
        if arm == "L":
            with study_launch.observe(base, tag, name, target):
                launch.launch(base, tag, name)
        else:
            launch.launch(base, tag, name)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4 or sys.version_info[:2] != (3, 12):
        raise ValueError("Use STAGING STUDY CELL, Python 3.12 with assertions")
    start(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
