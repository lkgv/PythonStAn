"""Independent direct expression tracing inside the same disconnected pytest environment."""

from __future__ import annotations

import json
import os
import sys
import threading
from functools import lru_cache
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, "/support")
    import runtime_types as rt
else:
    from scripts.v31 import runtime_types as rt


@lru_cache(maxsize=4096)
def spans(path, qualname, code):
    return tuple(code.co_positions())


def at(frame):
    code = frame.f_code
    index = frame.f_lasti // 2
    seq = spans(code.co_filename, code.co_qualname, code)
    loc = seq[index] if 0 <= index < len(seq) else ()
    return loc if loc and None not in loc else (-1, -1, -1, -1)


class Dispatch(rt.Capture):
    def link(self, frame, site):
        caller = frame.f_back
        if caller is None or not (module := self.names.get(caller.f_code.co_filename)):
            return
        if self.thread != threading.get_ident() or self.pid != os.getpid():
            return
        name = module + "." + caller.f_code.co_qualname
        self.edges.add((name, caller.f_lineno or -1, *at(caller), site))

    def enter(self, code, frame):
        if not self.enabled or not (module := self.names.get(code.co_filename)):
            return
        if not (code.co_flags & 2) or code.co_name.startswith("<"):
            return
        self.link(frame, module + "." + code.co_qualname)

    def profile(self, frame, event, arg):
        if not self.enabled or event != "call":
            return
        code = frame.f_code
        if code.co_flags & 0x220 and frame.f_lasti > 4:
            return
        self.enter(code, frame)

    def started(self, code, offset):
        if self.enabled and code.co_filename in self.names:
            self.enter(code, sys._getframe(1))

    def install(self, kind):
        if kind == "profile":
            assert sys.getprofile() is None
            sys.setprofile(self.profile)
            return
        m = sys.monitoring
        m.use_tool_id(m.PROFILER_ID, "expression audit")
        m.register_callback(m.PROFILER_ID, m.events.PY_START, self.started)
        m.set_events(m.PROFILER_ID, m.events.PY_START)

    def remove(self, kind):
        if kind == "profile":
            sys.setprofile(None)
            return
        m = sys.monitoring
        m.set_events(m.PROFILER_ID, 0)
        m.register_callback(m.PROFILER_ID, m.events.PY_START, None)
        m.free_tool_id(m.PROFILER_ID)

    def result(self, uid, kind, status, pytest_version):
        data = super().result(uid, kind, status, pytest_version)
        del data["types"], data["hierarchy"]
        return data


def run(uid, kind):
    assert uid in (15, 17, 23, 28, 41, 46) and kind in ("profile", "monitor")
    assert not any("KEY" in k or "TOKEN" in k for k in os.environ)
    rt.prepare(uid)
    import pytest

    sys.path[:0] = [str(rt.ROOT / "src"), str(rt.ROOT)]
    opts = ["-q", "--tb=short", "-p", "no:cacheprovider", "--disable-warnings"]
    if uid in (17, 23, 41, 46):
        opts += ["-o", "addopts="]
    if uid == 17:
        os.environ["DJANGO_SETTINGS_MODULE"] = "tests.settings"
    if uid in (17, 46):
        opts += ["-p", "pytest_django.plugin"]
    if uid == 23:
        opts += ["-p", "pytest_mock.plugin"]
    observer = Dispatch()
    observer.install(kind)
    try:
        status = pytest.main([*opts, "tests"], plugins=[observer, rt.plugin(pytest, observer)])
    finally:
        observer.remove(kind)
    data = observer.result(uid, kind, status, pytest.__version__)
    with Path("/out/observations.json").open("x") as f:
        json.dump(data, f, sort_keys=True, separators=(",", ":"))
        f.write("\n")
    print(
        "positions",
        uid,
        kind,
        int(status),
        observer.collected,
        len(observer.pairs["passed"]),
        flush=True,
    )
    return 0 if status in (0, 1) and observer.pairs["passed"] else 1


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or len(sys.argv) != 3:
        raise SystemExit("Use the isolated capture runner")
    raise SystemExit(run(int(sys.argv[1]), sys.argv[2]))
