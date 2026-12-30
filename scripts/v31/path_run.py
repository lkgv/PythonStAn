"""Capture all upstream test outcomes and optionally observe each asdict invocation.

This runs in the isolated test sandbox only. It does not import the analyzer.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, "/observer")

from path_events import FILE, observe  # noqa: E402


def selective(callback):
    m = sys.monitoring
    token = m.PROFILER_ID

    def start(code, offset):
        if code.co_filename == FILE and code.co_name == "asdict":
            callback(sys._getframe(1), "call", None)
            return None
        return m.DISABLE

    def finish(code, offset, value):
        if code.co_filename == FILE and code.co_name == "asdict":
            callback(sys._getframe(1), "return", value)
            return None
        return m.DISABLE

    def exceptional(code, offset, exc):
        if code.co_filename == FILE and code.co_name == "asdict":
            callback(sys._getframe(1), "return", None)

    m.use_tool_id(token, "Furl return observer")
    handlers = (
        (m.events.PY_START, start),
        (m.events.PY_RETURN, finish),
        (m.events.PY_UNWIND, exceptional),
    )
    for event, handler in handlers:
        m.register_callback(token, event, handler)
    m.set_events(token, sum(event for event, _ in handlers))

    def stop():
        m.set_events(token, 0)
        for event, _ in handlers:
            m.register_callback(token, event, None)
        m.free_tool_id(token)

    return stop


def flatten(suite):
    if isinstance(suite, unittest.TestSuite):
        for item in suite:
            yield from flatten(item)
    else:
        yield suite.id()


def run(mode):
    assert mode in ("baseline", "observe")
    sys.path[:0] = ["/source", "/deps"]
    suite = unittest.defaultTestLoader.discover("/source/tests")
    ids = list(flatten(suite))
    roots = []
    active = {}
    stop = selective(observe(roots, active)) if mode == "observe" else None
    try:
        result = unittest.TextTestRunner(verbosity=1).run(suite)
    finally:
        if stop:
            stop()
    assert not active and bool(roots) == bool(stop)
    assert (
        len(set(ids)) == result.testsRun
        and not result.expectedFailures
        and not result.unexpectedSuccesses
    )
    summary = dict(
        tests=result.testsRun,
        errors=len(result.errors),
        failures=len(result.failures),
        skips=len(result.skipped),
    )
    details = dict(
        python=".".join(map(str, sys.version_info[:3])),
        mode=mode,
        tests=sorted(ids),
        errors=sorted(t.id() for t, _ in result.errors),
        failures=sorted(t.id() for t, _ in result.failures),
        skips=sorted(t.id() for t, _ in result.skipped),
    )
    Path("/out/raw.json").write_text(
        json.dumps(dict(summary=summary, returns=roots), sort_keys=True) + "\n"
    )
    Path("/out/outcomes.json").write_text(json.dumps(details, sort_keys=True) + "\n")
    print(details["python"], mode, summary, len(roots), "outer invocations", flush=True)
    if not result.wasSuccessful():
        raise SystemExit(17)


if __name__ == "__main__":
    run(sys.argv[1])
