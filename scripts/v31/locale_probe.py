"""Fixed, post-hoc dispatch witnesses with no access to candidate lists or test traces."""

from __future__ import annotations

import inspect
import json
import os
import sys
from collections import Counter
from pathlib import Path

OFFSETS = (
    1,
    30,
    60,
    600,
    3600,
    14400,
    86400,
    259200,
    604800,
    1209600,
    2678400,
    8208000,
    31968000,
    70848000,
)
ORIGIN = "arrow.arrow.Arrow.humanize"
ACTIONS = ("describe", "describe_multi")


def grid():
    return tuple((v, "auto") for v in OFFSETS) + (
        (1, "second"),
        (172800, "day"),
        (180000, ("day", "hour")),
    )


def owner(cls, method):
    for candidate in cls.__mro__:
        if method in vars(candidate):
            return ".".join((candidate.__module__, candidate.__qualname__, method))
    raise ValueError("Unsupported method")


class Log:
    def __init__(self, dispatch):
        self.seen = Counter()
        self.capture = dispatch()
        self.original = self.capture.link
        self.capture.link = self.link

    def link(self, frame, site):
        if site.rpartition(".")[2] not in ACTIONS:
            return
        self.original(frame, site)
        for event in self.capture.edges:
            if event[0] == ORIGIN:
                self.seen[event[2:]] += 1
        self.capture.edges.clear()

    def call(self, point, ref, alias, granularity):
        self.seen.clear()
        kwargs = {} if alias is None else {"locale": alias}
        gran = list(granularity) if isinstance(granularity, tuple) else granularity
        self.capture.enabled = True
        try:
            result = point.humanize(ref, granularity=gran, **kwargs)
        except Exception as err:
            status = type(err).__qualname__
        else:
            status = "returned" if isinstance(result, str) else "non-string"
        finally:
            self.capture.enabled = False
        return status, sorted([*key, n] for key, n in self.seen.items())


def evaluate(log, dates, ref, alias):
    answers = []
    for k, direction, when, gran in dates:
        status, events = log.call(when, ref, alias, gran)
        answers.append([k, direction, status, events])
    return answers


def collect(arrow, dispatch, kind):
    ref = arrow.Arrow(2024, 1, 1, 12)
    dates = [
        (k, sign, ref.shift(seconds=sign * seconds), gran)
        for k, (seconds, gran) in enumerate(grid())
        for sign in (-1, 1)
    ]
    aliases = list(sorted(arrow.locales._locale_map))
    default = inspect.signature(ref.humanize).parameters["locale"].default
    assert default in aliases and len(aliases) == len(set(aliases))
    log = Log(dispatch)
    reports = []
    log.capture.install(kind)
    try:
        for key in [None, *aliases]:
            cls = type(arrow.locales.get_locale(key or default))
            origin = ".".join((cls.__module__, cls.__qualname__))
            methods = {action: owner(cls, action) for action in ACTIONS}
            reports.append(
                dict(alias=key, cls=origin, methods=methods, answers=evaluate(log, dates, ref, key))
            )
    finally:
        log.capture.remove(kind)
    return dict(backend=kind, default=default, version=sys.version.split()[0], rows=reports)


def main(kind):
    assert kind in ("profile", "monitor") and not any(
        "KEY" in k or "TOKEN" in k for k in os.environ
    )
    sys.path[:0] = ["/support", "/tmp/subject", "/deps"]
    import arrow
    from scripts.v31.runtime_positions import Dispatch

    assert Path(arrow.__file__).resolve() == Path("/tmp/subject/arrow/__init__.py")
    report = collect(arrow, Dispatch, kind)
    with Path("/out/observations.json").open("x") as f:
        json.dump(report, f, sort_keys=True, separators=(",", ":"))
        f.write("\n")
    print(
        "dispatch",
        kind,
        len(report["rows"]),
        "inputs",
        sum(len(r["answers"]) for r in report["rows"]),
    )


if __name__ == "__main__":
    if (
        not __debug__
        or sys.version_info[:2] != (3, 12)
        or len(sys.argv) != 3
        or sys.argv[1] != "23"
    ):
        raise SystemExit("Use the isolated Arrow runner on CPython 3.12")
    main(sys.argv[2])
