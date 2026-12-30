"""Observe a fresh PyJWT return in an isolated process, with no requests or project secrets."""

from __future__ import annotations

import ast
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path("/source")
TARGET = ROOT / "jwt/algorithms.py"


def location(expr):
    return [expr.lineno, expr.col_offset, expr.end_lineno, expr.end_col_offset]


def occurrences():
    tree = ast.parse(TARGET.read_bytes())
    (fn,) = [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "get_default_algorithms"
    ]
    result = {}
    for d in (n for n in ast.walk(fn) if isinstance(n, ast.Dict)):
        for k, v in zip(d.keys, d.values, strict=True):
            assert type(k) is ast.Constant and type(k.value) is str and k.value not in result
            assert isinstance(v, ast.Call) and isinstance(v.func, ast.Name)
            result[k.value] = dict(position=location(v), name=v.func.id)
    return result


def active_position(frame):
    start, end, col, last = list(frame.f_code.co_positions())[frame.f_lasti // 2]
    return [start, col, end, last]


def traced(factory):
    received = []

    def observer(frame, event, arg):
        if event != "call" or frame.f_back is None:
            return None
        if frame.f_back.f_code is factory.__code__ and frame.f_code.co_name == "__init__":
            obj = frame.f_locals.get("self")
            received.append((obj, active_position(frame.f_back)))
        return None

    assert sys.gettrace() is None
    sys.settrace(observer)
    try:
        result = factory()
    finally:
        sys.settrace(None)
    return result, received


def exercise(factory):
    ordinary = factory()
    registry, events = traced(factory)
    assert type(registry) is dict and registry is not ordinary
    assert list(ordinary) == list(registry) and all(type(k) is str for k in registry)
    expressions = occurrences()
    rows = {}
    for key, value in registry.items():
        assert type(ordinary[key]) is type(value) and ordinary[key] is not value
        name = type(value).__name__
        sites = [site for obj, site in events if obj is value]
        ref = expressions[key]
        assert ref["name"] == name and len(sites) <= 1
        rows[key] = dict(
            name=name,
            matched=bool(sites),
            conflict=bool(sites and sites[0] != ref["position"]),
            site=sites[0] if sites else None,
        )
    first = next(iter(registry))
    del registry[first]
    assert first not in registry and first in ordinary
    return dict(
        entries=rows,
        untouched=len(ordinary),
        removed=first,
        mutated=len(registry),
        ordinary_names=list(ordinary),
        independent=first in factory(),
    )


def tests():
    result = {}

    class Monitor:
        def pytest_runtest_logreport(self, report):
            if report.when == "call" or report.failed or report.skipped:
                result[report.nodeid] = "xfail" if hasattr(report, "wasxfail") else report.outcome

    sys.path[:0] = ["/source", "/deps"]
    import pytest

    status = pytest.main(
        ["-q", "-p", "no:cacheprovider", "--tb=short", "--disable-warnings", "tests"],
        plugins=[Monitor()],
    )
    assert result
    payload = dict(status=int(status), outcomes=result)
    Path("/out/observation.json").write_text(json.dumps(payload, sort_keys=True) + "\n")


def main():
    assert sys.version_info[:2] == (3, 12) and sys.flags.isolated
    mode = sys.argv[1]
    if mode == "tests":
        return tests()
    assert mode in ("extra", "base")
    sys.path.insert(0, str(ROOT))
    if mode == "extra":
        sys.path.append("/deps")
    from jwt import algorithms

    assert Path(algorithms.__file__).resolve() == TARGET
    assert algorithms.has_crypto is (mode == "extra")
    observation = exercise(algorithms.get_default_algorithms)
    data = dict(
        python=".".join(map(str, sys.version_info[:3])),
        mode=mode,
        digest=hashlib.sha256(TARGET.read_bytes()).hexdigest(),
        **observation,
    )
    Path("/out/observation.json").write_text(json.dumps(data, sort_keys=True) + "\n")
    print(
        mode,
        observation["untouched"],
        "keys",
        sum(x["matched"] for x in data["entries"].values()),
        "observed producers",
    )


if __name__ == "__main__":
    main()
