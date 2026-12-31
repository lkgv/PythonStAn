"""Independent pytest-phase observation for a disconnected Linux namespace.

Collect type names, call locations, test outcomes and test ID digests only.
Never import a benchmark from the evaluator or expose its frames to a solver.
"""

from __future__ import annotations

import hashlib
import json
import opcode
import os
import sys
import threading
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path("/tmp/subject")


def label(cls):
    name = type.__getattribute__(cls, "__qualname__")
    module = type.__getattribute__(cls, "__module__")
    if cls is type(None):
        return "NoneType"
    return f"{module}.{name}"


def modules():
    result = {}
    for path in ROOT.rglob("*.py"):
        name = ".".join(path.relative_to(ROOT).with_suffix("").parts)
        result[str(path)] = name.removesuffix(".__init__")
    return result


class Capture:
    def __init__(self):
        self.names = modules()
        self.thread = threading.get_ident()
        self.pid = os.getpid()
        self.outcomes = Counter()
        self.extras = []
        self.collected = 0
        self.enabled = False
        self.current = set()
        self.edges = set()
        self.types = defaultdict(set)
        self.pairs = defaultdict(set)
        self.hierarchy = set()
        self.known = {}

    def typename(self, obj):
        c = type(obj)
        # Avoid calling target-defined __eq__, __hash__ or __repr__.
        key = label(c)
        if key not in self.known:
            self.hierarchy.add(tuple(label(t) for t in type.__getattribute__(c, "__mro__")))
            self.known[key] = True
        return key

    def record(self, frame, action, arg):
        code = frame.f_code
        module = self.names.get(code.co_filename)
        if not module or not (code.co_flags & 2):
            return
        if self.thread != threading.get_ident() or self.pid != os.getpid():
            return
        site = module, code.co_qualname, code.co_firstlineno
        for name, value in tuple(frame.f_locals.items()):
            if name.isidentifier():
                self.current.add((*site, name, self.typename(value), action))
        if action == "return":
            self.current.add((*site, "<return>", self.typename(arg), action))
        if action == "start":
            self.link(frame, site)

    def link(self, frame, site):
        code = frame.f_code
        caller = frame.f_back
        if caller is None or code.co_name.startswith("<"):
            return
        src = self.names.get(caller.f_code.co_filename)
        if src:
            self.edges.add(
                (src + "." + caller.f_code.co_qualname, caller.f_lineno, site[0] + "." + site[1])
            )

    def profile(self, frame, event, arg):
        if not self.enabled or event not in ("call", "return"):
            return
        if frame.f_code.co_filename not in self.names:
            return
        code = frame.f_code
        op = opcode.opname[code.co_code[frame.f_lasti]]
        if event == "call":
            if code.co_flags & 0x220 and frame.f_lasti > 4:
                return
            action = "start"
        else:
            action = "return" if op in ("RETURN_VALUE", "RETURN_CONST") else "suspend"
        self.record(frame, action, arg)

    def monitor(self, action):
        def callback(code, offset, *extra):
            if self.enabled and code.co_filename in self.names:
                self.record(sys._getframe(1), action, extra[0] if extra else None)

        return callback

    def install(self, kind):
        if kind == "profile":
            assert sys.getprofile() is None
            sys.setprofile(self.profile)
            return
        m = sys.monitoring
        tool = m.PROFILER_ID
        m.use_tool_id(tool, "offline type validation")
        mask = 0
        for code, name in [
            (m.events.PY_START, "start"),
            (m.events.PY_RETURN, "return"),
            (m.events.PY_YIELD, "suspend"),
            (m.events.PY_UNWIND, "suspend"),
        ]:
            m.register_callback(tool, code, self.monitor(name))
            mask |= code
        m.set_events(tool, mask)

    def remove(self, kind):
        if kind == "profile":
            sys.setprofile(None)
            return
        m = sys.monitoring
        tool = m.PROFILER_ID
        m.set_events(tool, 0)
        for code in (m.events.PY_START, m.events.PY_RETURN, m.events.PY_YIELD, m.events.PY_UNWIND):
            m.register_callback(tool, code, None)
        m.free_tool_id(tool)

    def pytest_collection_finish(self, session):
        self.collected = len(session.items)

    def pytest_runtest_logreport(self, report):
        self.outcomes[(report.when + "." + report.outcome)] += 1
        if not report.passed:
            self.extras.append(
                (report.when, report.outcome, hashlib.sha256(report.nodeid.encode()).hexdigest())
            )
        if report.when == "call":
            self.types[report.outcome].update(self.current)
            self.pairs[report.outcome].update(self.edges)

    def result(self, uid, kind, status, pytest_version):
        return dict(
            uid=uid,
            kind=kind,
            revision=sys.version.split()[0],
            pytest=pytest_version,
            collected=self.collected,
            status=int(status),
            outcomes=dict(self.outcomes),
            extras=sorted(self.extras),
            types={k: sorted(v) for k, v in self.types.items()},
            edges={k: sorted(v) for k, v in self.pairs.items()},
            hierarchy=sorted(self.hierarchy),
        )


def plugin(pytest, collector):
    class Switch:
        @pytest.hookimpl(hookwrapper=True, tryfirst=True)
        def pytest_runtest_call(self, item):
            collector.current.clear()
            collector.edges.clear()
            collector.enabled = True
            try:
                yield
            finally:
                collector.enabled = False

    return Switch()


def prepare(uid):
    os.chdir(ROOT)
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    sys.path.insert(0, "/deps")
    if uid == 28:
        from babel.messages.mofile import write_mo
        from babel.messages.pofile import read_po

        for path in sorted((ROOT / "src/wtforms/locale").glob("*/LC_MESSAGES/wtforms.po")):
            with path.open("rb") as src:
                catalog = read_po(src, locale=path.parts[-3], domain="wtforms")
            if not catalog.fuzzy:
                with path.with_suffix(".mo").open("wb") as dest:
                    write_mo(dest, catalog)


def run(uid, kind):
    assert kind in ("profile", "monitor") and uid in (15, 17, 23, 28, 41, 46)
    assert not any("KEY" in k or "TOKEN" in k for k in os.environ)
    prepare(uid)
    import pytest

    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
    options = ["-q", "--tb=short", "-p", "no:cacheprovider", "--disable-warnings"]
    if uid in (23, 41, 46, 17):
        options += ["-o", "addopts="]
    if uid == 17:
        os.environ["DJANGO_SETTINGS_MODULE"] = "tests.settings"
    if uid in (17, 46):
        options += ["-p", "pytest_django.plugin"]
    if uid == 23:
        options += ["-p", "pytest_mock.plugin"]
    observer = Capture()
    observer.install(kind)
    try:
        status = pytest.main([*options, "tests"], plugins=[observer, plugin(pytest, observer)])
    finally:
        observer.remove(kind)
    data = observer.result(uid, kind, status, pytest.__version__)
    with Path("/out/observations.json").open("x") as f:
        json.dump(data, f, sort_keys=True, separators=(",", ":"))
        f.write("\n")
    print(
        "capture",
        uid,
        kind,
        status,
        observer.collected,
        len(observer.types["passed"]),
        len(observer.pairs["passed"]),
        flush=True,
    )
    return 0 if status in (0, 1) and observer.types["passed"] else 1


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or len(sys.argv) != 3:
        raise SystemExit("Use isolated fixture runner on CPython 3.12")
    raise SystemExit(run(int(sys.argv[1]), sys.argv[2]))
