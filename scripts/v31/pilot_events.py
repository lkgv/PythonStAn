"""Run a public test suite in isolation and record direct local call offsets."""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
from collections import Counter
from functools import lru_cache
from pathlib import Path

BASE = Path("/tmp/subject")
PREFIX = str(BASE) + "/"


@lru_cache(maxsize=None)
def qualified_name(path, name):
    if not path.startswith(PREFIX) or not path.endswith(".py"):
        return ""
    module = path[len(PREFIX) : -3].replace("/", ".").removesuffix(".__init__")
    return module + "." + name


def scope(code):
    return qualified_name(code.co_filename, code.co_qualname)


@lru_cache(maxsize=None)
def positions(path, code):
    return tuple(code.co_positions())


def tracker(pid, events):
    def callback(frame, event, arg):
        if event != "call" or not (target := scope(frame.f_code)):
            return
        caller = frame.f_back
        if not caller or not (source := scope(caller.f_code)) or os.getpid() != pid:
            return
        line = caller.f_lineno
        index = caller.f_lasti // 2
        table = positions(caller.f_code.co_filename, caller.f_code)
        loc = table[index] if 0 <= index < len(table) else (None,) * 4
        events[(source, line, *loc, target)] += 1

    return callback


class Capture:
    def __init__(self):
        self.outcomes = Counter()
        self.collected = 0

    def pytest_runtest_logreport(self, report):
        if report.when == "call" or report.outcome != "passed":
            self.outcomes[report.when + "_" + report.outcome] += 1

    def pytest_collection_finish(self, session):
        self.collected = len(session.items)


def main(uid):
    shutil.copytree("/source", BASE)
    os.chdir(BASE)
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    sys.path.insert(0, "/deps")
    if uid == 28:
        from babel.messages.mofile import write_mo
        from babel.messages.pofile import read_po

        for path in sorted((BASE / "src/wtforms/locale").glob("*/LC_MESSAGES/wtforms.po")):
            with path.open("rb") as src:
                catalog = read_po(src, locale=path.parts[-3], domain="wtforms")
            if not catalog.fuzzy:
                with path.with_suffix(".mo").open("wb") as dest:
                    write_mo(dest, catalog)
    import pytest

    sys.path[:0] = [str(BASE / "src"), str(BASE)]
    options = ["-q", "--tb=short", "-p", "no:cacheprovider", "--disable-warnings"]
    if uid == 17:
        os.environ["DJANGO_SETTINGS_MODULE"] = "tests.settings"
        options.extend(["-o", "addopts=", "-p", "pytest_django.plugin"])
    events = Counter()
    capture = Capture()
    observe = tracker(os.getpid(), events)
    threading.setprofile(observe)
    sys.setprofile(observe)
    try:
        ret = pytest.main([*options, "tests"], plugins=[capture])
    finally:
        sys.setprofile(None)
        threading.setprofile(None)
    evidence = dict(
        uid=uid,
        revision=sys.version.split()[0],
        exit=int(ret),
        collected=capture.collected,
        outcomes=dict(capture.outcomes),
        events=[[*record, n] for record, n in events.items()],
    )
    Path("/out/evidence.json").write_text(json.dumps(evidence))
    return int(ret)


if __name__ == "__main__":
    raise SystemExit(main(int(sys.argv[1])))
