"""CPython 3.12, two independent executions, exact spans and per-test event membership."""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
import sys
import time

sys.path.insert(0, "/support")
import runtime_types as base
from runtime_identity import observe

TARGETS = MappingProxyType({6: "supervisor/tests", 39: "tests", 40: "t/unit"})


@lru_cache(maxsize=8192)
def positions(code):
    return tuple(code.co_positions())


def at(frame):
    locs = positions(frame.f_code)
    index = frame.f_lasti // 2
    loc = locs[index] if 0 <= index < len(locs) else ()
    return loc if loc and None not in loc else (-1, -1, -1, -1)


def token(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Observer(base.Capture):
    def __init__(self):
        super().__init__()
        self.calls = {}
        self.subtests = Counter()
        self.excluded = set()
        self.identities = set()
        self.invalid_names = 0
        self.kind = None
        self.lost = set()
        self.restored = 0
        self.boundaries = Counter()

    def active(self):
        if self.kind == "profile":
            return sys.getprofile() == self.profile
        return sys.monitoring.get_events(3) == sum(self.events)

    def boundary(self, nodeid, when):
        # A signal delivered inside a profile callback can clear the hook.
        # Re-arm only an empty slot, never take over another tool's callback.
        self.boundaries[when] += 1
        if self.active():
            return
        self.lost.add(token(nodeid))
        if self.kind == "profile" and sys.getprofile() is None:
            sys.setprofile(self.profile)
            self.restored += 1
        if when != "setup" or not self.active():
            self.excluded.add(token(nodeid))

    def pytest_runtest_setup(self, item):
        self.boundary(item.nodeid, "setup")

    def pytest_runtest_call(self, item):
        self.boundary(item.nodeid, "enter")

    def install(self, kind):
        self.kind = kind
        if kind == "profile":
            super().install(kind)
            return
        m = sys.monitoring
        m.use_tool_id(3, "offline evaluation")
        self.events = {m.events.PY_START: "start", m.events.PY_RETURN: "return",
                       m.events.PY_YIELD: "suspend", m.events.PY_UNWIND: "suspend"}
        for key, value in self.events.items():
            m.register_callback(3, key, self.monitor(value))
        m.set_events(3, sum(self.events))

    def remove(self, kind):
        if kind == "profile":
            super().remove(kind)
            return
        m = sys.monitoring
        m.set_events(3, 0)
        for key in self.events:
            m.register_callback(3, key, None)
        m.free_tool_id(3)

    _frame = None

    def record(self, frame, action, arg):
        prior, self._frame = self._frame, frame
        try:
            super().record(frame, action, arg)
        finally:
            self._frame = prior

    def typename(self, obj):
        label = self._typename(obj)
        identity = observe(obj, self.names, frame=self._frame)
        return label, identity.is_class, identity.class_name, identity.resolution, identity.file_label

    def _typename(self, obj):
        c = type(obj)
        try:
            name = base.label(c)
            chain = tuple(base.label(t) for t in type.__getattribute__(c, "__mro__"))
            self.identities.add((name, base.label(type(c)), chain))
            self.hierarchy.add(chain)
            return name
        except (TypeError, AttributeError):
            self.invalid_names += 1
            return "<unresolved>"

    def link(self, frame, site):
        caller = frame.f_back
        if caller is None or frame.f_code.co_name.startswith("<"):
            return
        src = self.names.get(caller.f_code.co_filename)
        if src:
            self.edges.add((src + "." + caller.f_code.co_qualname, caller.f_lineno or -1,
                            *at(caller), site[0] + "." + site[1]))

    def pytest_runtest_logreport(self, report):
        # A subtest is a partial report for its parent, often with the
        # same nodeid. Only a complete passing call may contribute events.
        if type(report).__name__ == "SubTestReport":
            self.subtests[report.outcome] += 1
            if not report.passed:
                self.excluded.add(token(report.nodeid))
            return
        if report.when == "call":
            self.boundary(report.nodeid, "exit")
        super().pytest_runtest_logreport(report)
        if report.when == "call" and report.passed:
            key = token(report.nodeid)
            if key in self.excluded:
                return
            assert key not in self.calls
            self.calls[key] = tuple(self.current), tuple(self.edges)

    def result(self, *args):
        d = super().result(*args)
        ti = {x: i for i, x in enumerate(d["types"].get("passed", ()))}
        ei = {x: i for i, x in enumerate(d["edges"].get("passed", ()))}
        links = {k: (sorted(ti[x] for x in t), sorted(ei[x] for x in e))
                 for k, (t, e) in self.calls.items()}
        health = dict(checks=dict(self.boundaries), interrupted=sorted(self.lost),
                      restored=self.restored, type_cases=sum(bool(t) for t, _ in links.values()),
                      edge_cases=sum(bool(e) for _, e in links.values()))
        return dict(d, health=health, links=links, identities=sorted(self.identities), invalid_names=self.invalid_names,
                    subtests=dict(self.subtests), excluded=sorted(self.excluded))


def argv(uid):
    args = ["-q", "-r", "fE", "--show-capture=no", "--tb=short", "-p", "no:cacheprovider", "--disable-warnings",
            "-o", "addopts=", "--continue-on-collection-errors"]
    if uid in (39, 40):
        args += ["-p", "pytest_click", "-p", "pytest_mock.plugin"]
    if uid == 40:
        args += ["-p", "celery.contrib.pytest", "-p", "pytest_subtests", "-p", "pytest_order.plugin",
                 "-p", "pytest_timeout", "--timeout=600"]
    return [*args, TARGETS[uid]]


def run(uid, kind):
    assert not any("KEY" in k or "TOKEN" in k for k in os.environ)
    assert kind in ("monitor", "profile") and uid in TARGETS
    base.prepare(uid)
    sys.path.insert(0, str(base.ROOT))
    import pytest
    read = Observer()
    start = time.process_time()
    read.install(kind)
    try:
        status = pytest.main(argv(uid), plugins=[read, base.plugin(pytest, read)])
    finally:
        read.remove(kind)
    data = read.result(uid, kind, status, pytest.__version__)
    data.update(cpu=time.process_time()-start, argv=argv(uid))
    with Path("/out/observations.json").open("x") as f:
        json.dump(data, f, sort_keys=True, separators=(",", ":"))
        f.write("\n")
    print(uid, kind, status, read.collected, len(read.calls), len(read.types["passed"]),
          len(read.pairs["passed"]), flush=True)
    return 0 if status in (0, 1) and read.calls else 1


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise SystemExit("CPython 3.12 with assertions required")
    raise SystemExit(run(int(sys.argv[1]), sys.argv[2]))
