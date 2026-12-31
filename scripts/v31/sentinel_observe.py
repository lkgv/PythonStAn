"""Isolated positive and negative controls for a conditional DiskCache contract.

Loads only two exact masked modules into a new temporary package. Run with
CPython -ISB in a clean environment, without access to provider credentials.
"""

from __future__ import annotations

import hashlib
import json
import platform
import sys
import tempfile
from itertools import product
from pathlib import Path

CORE = "399178d6a5665c1147b4a1a549bf367c077c47589b494d6de28cfa01b8ba629f"
CLIENT = "69dfb4aec7b1fe774f4b962ce0622bf6e6ab86002ae662515fc5386554dbde2a"
METHODS = ("peek", "peekleft", "pop", "popleft")


def load(root, folder):
    package = folder / "measured_wrappers"
    package.mkdir()
    (package / "__init__.py").touch(exist_ok=False)
    for name, digest in (("core.py", CORE), ("persistent.py", CLIENT)):
        body = (root / name).read_bytes()
        if hashlib.sha256(body).hexdigest() != digest:
            raise ValueError("Expected the pinned, masked source")
        with (package / name).open("xb") as f:
            f.write(body)
    sys.path.insert(0, str(folder))
    try:
        from measured_wrappers import core, persistent
    finally:
        sys.path.remove(str(folder))
    assert Path(core.__file__) == package / "core.py"
    assert Path(persistent.__file__) == package / "persistent.py"
    return core, persistent


def watch(
    client,
    producer_code,
    caller_code,
    fetch,
    measured,
    items,
    expire,
    tag,
    old_sentinel,
    replace_sentinel,
):
    def profile(frame, event, arg):
        code = frame.f_code
        if code is producer_code and event == "call":
            assert frame.f_back.f_code is caller_code
            assert "default" not in items
            measured["call"] = frame.f_back.f_lineno
            args = frame.f_locals
            assert args["expire_time"] is expire and args["tag"] is tag
            items["default"] = args["default"]
            assert type(items["default"]) is tuple and len(items["default"]) == 2
            assert items["default"][1] is old_sentinel
        if code is fetch and frame.f_back.f_code is producer_code and event == "return":
            assert "value" not in items
            items["value"] = arg
            measured["fetch"] = frame.f_back.f_lineno
        if code is producer_code and event == "return":
            assert type(arg) is tuple
            measured["width"] = len(arg)
            measured["unchanged"] = arg is items["default"]
            if replace_sentinel:
                client.ENOVAL = object()

    return profile


def observe(modules, folder, method, hit, expire, tag, replace_sentinel):
    core, client = modules
    producer = "peek" if method.startswith("peek") else "pull"
    routine = getattr(core.Cache, producer)
    producer_code = routine.__code__
    caller_code = getattr(client.Deque, method).__code__
    fetch = core.Disk.fetch.__code__
    old_flags = routine.__defaults__
    old_sentinel = client.ENOVAL
    assert old_flags[-3:] == (False, False, False)
    measured = {}
    items = {}
    profile = watch(
        client,
        producer_code,
        caller_code,
        fetch,
        measured,
        items,
        expire,
        tag,
        old_sentinel,
        replace_sentinel,
    )
    assert sys.getprofile() is None and sys.gettrace() is None
    with tempfile.TemporaryDirectory(dir=folder) as db:
        q = client.Deque(directory=db)
        try:
            if hit:
                q.append({"record": 17})
            if expire or tag:
                routine.__defaults__ = (*old_flags[:-3], expire, tag, False)
            sys.setprofile(profile)
            try:
                result = getattr(q, method)()
            except (IndexError, ValueError) as e:
                measured.update(error=type(e).__name__, normal=False)
            else:
                measured.update(
                    kind=type(result).__name__,
                    normal=True,
                    from_fetch=result is items.get("value", object()),
                    old_sentinel=result is old_sentinel,
                )
            finally:
                sys.setprofile(None)
        finally:
            routine.__defaults__ = old_flags
            client.ENOVAL = old_sentinel
            q._cache.close()
    return dict(
        method=method,
        producer=producer,
        hit=hit,
        expire_time=expire,
        tag=tag,
        changed_sentinel=replace_sentinel,
        **measured,
    )


def collect(root, target):
    assert sys.flags.isolated and sys.flags.no_site and sys.implementation.name == "cpython"
    version = platform.python_version()
    target.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as d:
        modules = load(root, Path(d))
        rows = [
            observe(modules, d, name, *flags)
            for name in METHODS
            for flags in product((False, True), repeat=4)
        ]
    report = dict(version=version, source=[CORE, CLIENT], rows=rows)
    with (target / f"deque-{version}.json").open("x") as f:
        json.dump(report, f, sort_keys=True, separators=(",", ":"))
        f.write("\n")
    print(version, len(rows), "calls", sum(r["normal"] for r in rows), "normal")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3:
        raise SystemExit("Pass diskcache source root and fresh recording directory")
    collect(*map(Path, sys.argv[1:]))
