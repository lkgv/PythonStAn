"""Run only in the disconnected upstream test sandbox. No Pyxis input is visible."""

from __future__ import annotations

import dis
import json
import sys
import unittest
from pathlib import Path

FILE = "/source/furl/furl.py"


def location(parent):
    start, end, col, final = tuple(parent.f_code.co_positions())[parent.f_lasti // 2]
    return start, col, end, final


def data(frame, value, children):
    normal = dis.opname[frame.f_code.co_code[frame.f_lasti]].startswith("RETURN_")
    mapping = normal and type(value) is dict and all(type(k) is str for k in value)
    result = dict(
        scope="furl.furl." + frame.f_code.co_qualname,
        line=frame.f_code.co_firstlineno,
        normal=normal,
        mapping=mapping,
        keys=sorted(value) if mapping else [],
        calls=[],
    )
    for loc, child, item in children:
        fields = sorted(k for k in value if value[k] is item) if mapping else []
        result["calls"].append(dict(span=loc, keys=fields, result=child))
    return result


def observe(roots, active):
    def event(frame, kind, value):
        if kind not in ("call", "return"):
            return
        code = frame.f_code
        if code.co_name != "asdict" or code.co_filename != FILE:
            return
        parent = frame.f_back
        if kind == "call":
            active[frame] = (location(parent) if parent in active else None, [])
        else:
            loc, children = active.pop(frame)
            result = data(frame, value, children)
            if loc is None:
                roots.append(result)
            else:
                active[parent][1].append((loc, result, value))

    return event


def run():
    sys.path[:0] = ["/source", "/deps"]
    suite = unittest.defaultTestLoader.discover("/source/tests")
    roots = []
    active = {}
    sys.setprofile(observe(roots, active))
    try:
        result = unittest.TextTestRunner(verbosity=1).run(suite)
    finally:
        sys.setprofile(None)
    assert not active and roots
    summary = dict(
        tests=result.testsRun,
        errors=len(result.errors),
        failures=len(result.failures),
        skips=len(result.skipped),
    )
    Path("/out/raw.json").write_text(
        json.dumps(dict(summary=summary, returns=roots), sort_keys=True) + "\n"
    )
    print(summary, len(roots), "outer invocations")
    if not result.wasSuccessful():
        raise SystemExit(1)


if __name__ == "__main__":
    run()
