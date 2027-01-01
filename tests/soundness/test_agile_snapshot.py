"""Verify the recorded pause and execute the original positive-publication pilot in isolation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from scripts.s3 import agile_drained as drained, agile_snapshot as snap


def test_partial_ledger_matches_frozen_pause():
    data = json.loads(drained.FILE.read_bytes())
    assert drained.check(data) == 18
    with pytest.raises(AssertionError):
        drained.check(dict(data, receipts=data["receipts"][:-1]))


def test_no_out_of_scope_edits():
    d = json.loads(snap.FILE.read_bytes())
    changed = {**d["files"], "../pythonstan/x.py": {}}
    with pytest.raises(AssertionError):
        snap.validate(dict(d, files=changed), {})


def test_materialized_worklist_isolated(tmp_path):
    target = tmp_path / "replay"
    assert snap.check(("--tree", str(target))) == json.loads(snap.FILE.read_bytes())["sources"]
    assert len(list((target / "pythonstan").rglob("*.py"))) == 274
    root = Path(snap.ROOT)
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(map(str, (target, root, root / "_llm_tuning_workspace"))),
    )
    check = root / "scripts/s3/check_agile_solver.py"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short", str(check)],
        cwd=target,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    assert result.returncode == 0 and "21 passed" in result.stdout, result.stdout[-2800:]
