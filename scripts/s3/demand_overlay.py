"""Use an immutable policy lookup in the D worker.

The signed C file is an input to this transformation. Its exact bytes stay
available for the two previous live-treatment calibrations. Verify the AST
and the local observation adapter before creating a new D signature.
"""

from __future__ import annotations

import ast
import sys
from hashlib import sha256
from pathlib import Path

from scripts.s3 import trial_matrix
from scripts.v31.native import ROOT


def immutable():
    name = ROOT / "scripts/s3/trial_matrix.py"
    old = name.read_text()
    tree = ast.parse(old)
    (assignment,) = (
        n
        for n in tree.body
        if isinstance(n, ast.Assign)
        and any(isinstance(k, ast.Name) and k.id == "SOURCES" for k in n.targets)
    )
    assert isinstance(assignment.value, ast.Dict)
    expr = ast.get_source_segment(old, assignment.value)
    assert old.count(expr) == 1 and ast.literal_eval(expr) == trial_matrix.SOURCES
    module = "from types import MappingProxyType\n"
    code = old.replace(
        "from unittest.mock import patch", module + "from unittest.mock import patch"
    )
    code = code.replace(expr, "MappingProxyType(" + expr + ")")
    assert code.replace(module, "").replace("MappingProxyType(" + expr + ")", expr) == old
    return code


def render():
    code = immutable()
    steps = (
        (
            '"trial_matrix.py", "trial_workers.py"',
            '"trial_matrix.py", "trial_workers.py", "demand_observer.py"',
        ),
        (
            "    counter = {}",
            "    from scripts.s3.demand_observer import Detail\n"
            "    detail = Detail()\n    counter = {}",
        ),
        ("dict(data, branches=counter)", "dict(data, branches=counter, detail=detail.report())"),
        (
            "sprint_telemetry.capture(base, name, target)):",
            "detail.capture(), sprint_telemetry.capture(base, name, target)):",
        ),
    )
    for old, new in steps:
        assert code.count(old) == 1
        code = code.replace(old, new)
    check = code
    for old, new in reversed(steps):
        check = check.replace(new, old)
    assert check == immutable()
    compile(code, "trial_matrix.py", "exec")
    return code.encode()


def adapters():
    out = trial_matrix.adapters()
    out["trial_matrix.py"] = sha256(render()).hexdigest()
    out["demand_observer.py"] = sha256(observer()).hexdigest()
    return out


def observer():
    return (ROOT / "scripts/s3/demand_observer.py").read_bytes()


def install(engine):
    dest = engine / "scripts/s3/trial_matrix.py"
    assert engine.resolve() == (ROOT / "runs/fixpoint/s6d-src").resolve()
    assert not dest.is_symlink()
    assert dest.read_bytes() in (
        (ROOT / "scripts/s3/trial_matrix.py").read_bytes(),
        immutable().encode(),
        render(),
    )
    extra = dest.with_name("demand_observer.py")
    assert not extra.is_symlink()
    assert not extra.exists() or extra.read_bytes() == observer()
    extra.write_bytes(observer())
    dest.write_bytes(render())
    print("Immutable D protocols", adapters()["trial_matrix.py"])


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise ValueError("Specify the offline D staging tree")
    install(Path(sys.argv[1]))
