"""Opt-in execution of the pinned, masked DiskCache core in fresh temporary directories.

Run this file with isolated CPython, a minimal environment and an empty output directory.
The source must match the published masked-input digest. The offline replay only reads
the resulting structured observations.
"""

from __future__ import annotations

import hashlib
import json
import platform
import sys
import tempfile
from itertools import product
from pathlib import Path

SOURCE = "399178d6a5665c1147b4a1a549bf367c077c47589b494d6de28cfa01b8ba629f"
TARGETS = ("get", "pop", "pull", "peek", "peekitem")


def load(folder, core):
    data = core.read_bytes()
    if hashlib.sha256(data).hexdigest() != SOURCE:
        raise ValueError("Wrong source revision or unmasked input")
    target = folder / "measured_disk_core.py"
    with target.open("xb") as f:
        f.write(data)
    sys.path.insert(0, str(folder))
    try:
        import measured_disk_core
    finally:
        sys.path.remove(str(folder))
    assert Path(measured_disk_core.__file__) == target
    return measured_disk_core.Cache


def populate(cache, name, hit):
    if hit:
        if name in ("pull", "peek"):
            cache.push(23, expire=3600, tag="known")
        else:
            cache.set("item", 23, expire=3600, tag="known")


def invoke(cache, name, hit, expire, tag, trace, **options):
    target = getattr(cache, name)
    args = ("item",) if name in ("get", "pop") else ()
    populate(cache, name, hit)
    captured = []
    code = target.__func__.__code__

    def profile(frame, action, arg):
        if action == "return" and frame.f_code is code:
            captured.append((frame.f_lineno, arg))

    lines = []

    def record(frame, action, arg):
        if frame.f_code is not code:
            return None
        if action == "line":
            lines.append(frame.f_lineno)
        return record

    assert sys.getprofile() is None and sys.gettrace() is None
    if trace:
        sys.settrace(record)
    sys.setprofile(profile)
    try:
        result = target(*args, expire_time=expire, tag=tag, **options)
    except KeyError:
        assert not hit and name == "peekitem"
        return dict(exception="KeyError", normal=False)
    finally:
        sys.setprofile(None)
        if trace:
            sys.settrace(None)
    [(line, value)] = captured
    assert value is result
    fields = result if type(result) is tuple else ()
    return dict(
        **({"lines": lines} if trace else {}),
        normal=True,
        line=line,
        width=len(fields) if type(result) is tuple else None,
        kind=type(result).__name__,
        none=[item is None for item in fields],
        types=[type(item).__name__ for item in fields],
    )


def cases(factory, folder, trace):
    for name, hit, expire, tag in product(TARGETS, (False, True), (False, True), (False, True)):
        with tempfile.TemporaryDirectory(dir=folder) as db, factory(db) as cache:
            event = invoke(cache, name, hit, expire, tag, trace)
            yield dict(name=name, hit=hit, expire_time=expire, tag=tag, **event)


DEFAULTS = (None, 7, (1,), (1, 2), (1, 2, 3))


def challenges(factory, folder):
    for name, idx, expire, tag in product(
        TARGETS[:-1], range(len(DEFAULTS)), (False, True), (False, True)
    ):
        with tempfile.TemporaryDirectory(dir=folder) as db, factory(db) as cache:
            event = invoke(cache, name, False, expire, tag, True, default=DEFAULTS[idx])
            yield dict(name=name, variant=idx, expire_time=expire, tag=tag, **event)


def run(path, output, mode):
    assert sys.implementation.name == "cpython" and sys.flags.isolated and sys.flags.no_site
    version = platform.python_version()
    output.mkdir(exist_ok=True, parents=True)
    destination = output / f"disk-{version}.json"
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory() as folder:
        factory = load(Path(folder), path)
        rows = (
            list(challenges(factory, folder))
            if mode == "challenge"
            else list(cases(factory, folder, mode == "trace"))
        )
    assert len(rows) == (80 if mode == "challenge" else 40)
    with destination.open("x") as f:
        json.dump(
            dict(version=version, source=SOURCE, rows=rows),
            f,
            sort_keys=True,
            separators=(",", ":"),
        )
        f.write("\n")
    print(version, len(rows), "invocations", sum(x["normal"] for x in rows), "normal returns")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4 or sys.argv[1] not in ("record", "trace", "challenge"):
        raise SystemExit(
            "Use record, trace or challenge with pinned masked core.py and new output directory"
        )
    run(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[1])
