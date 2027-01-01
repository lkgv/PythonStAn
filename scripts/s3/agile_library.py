"""Replay the library pilot separately from the original full-mode experiment."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

from scripts.s3 import agile_native as a
from scripts.v31.s3_tables import read

FILE = a.snapshot.PUB / "scale3_agile_native_pilot_library.json"
DRIVER = a.snapshot.PUB / "scale3_agile_library_driver.json"


def restore():
    script = read(DRIVER)
    assert script["overlay"] == a.checksum(a.snapshot.FILE)
    assert a.snapshot.sha(script["launcher"]) == script["sha256"]
    assert script["sha256"] == read(FILE)["launcher"]
    ast.parse(script["launcher"])
    return script


def build(stage, folder, launcher):
    source = a.snapshot.check()
    pilot = read(a.named("pilot"))
    rows = [a.collect(stage, folder, uid, source, "library") for uid in a.SUBSETS["pilot"]]
    result = dict(pilot, panels=rows, mode="library", launcher=a.checksum(launcher))
    a.verify(result)
    a.use(FILE, result)
    a.use(
        DRIVER,
        dict(overlay=pilot["overlay"], launcher=launcher.read_text(), sha256=result["launcher"]),
    )


def verify():
    restore()
    data = a.verify(read(FILE))
    assert data["mode"] == "library" and data["subset"] == "pilot"
    return data


def main(args):
    if len(args) == 4 and args[0] == "--build":
        build(*map(Path, args[1:]))
    elif args:
        raise ValueError("Use [--build STAGING TYPES LAUNCHER]")
    a.tables(verify(), bool(args), library=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    main(sys.argv[1:])
