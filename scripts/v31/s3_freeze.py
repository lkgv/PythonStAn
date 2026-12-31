"""Verify the registered engine off line and optionally write it to a new directory."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.native import ROOT, write
from scripts.v31.native_report import PUB

MANIFEST = PUB / "scale3_source_manifest.json"
REVERSE = PUB / "scale3_engine_before_qa.json"
SOURCE = "405a836f244073375ea915c753f434e6a9feb2fbe7ced4438662eeecc0603bc1"
MATRIX = "e02027d0204c607337cdeee1a69aae75265236caaf6ae23771170827bb282890"


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


def product(files):
    assert len(files) == 586 and digest(files) == SOURCE
    entries = {k: v for k, v in files.items() if k.startswith("pythonstan/")}
    assert len(entries) == 251
    assert all(k.endswith(".py") and ".." not in Path(k).parts for k in entries)
    return entries


def read(name):
    return json.loads(name.read_bytes())


def capture(base, snapshot):
    records = read(base / "s1" / "source.json")
    engine = product(records)
    assert all(checksum(snapshot / k) == v for k, v in records.items())
    changes = {}
    for name, expected in engine.items():
        if checksum(ROOT / name) != expected:
            changes[name] = (snapshot / name).read_bytes().decode()
    write(MANIFEST, records)
    write(REVERSE, changes)


def frozen():
    original = product(read(MANIFEST))
    changes = read(REVERSE)
    assert set(changes) <= original.keys()
    assert digest(read(PUB / "scale3_matrix_plan.json")) == MATRIX
    restored = {}
    for name, signature in original.items():
        data = changes[name].encode() if name in changes else (ROOT / name).read_bytes()
        assert sha256(data).hexdigest() == signature, name
        restored[name] = data
    print("S1 solver", len(original), "restored", len(changes), "SHA256", digest(original))
    return restored


def extract(verified, dest):
    # There is no in-place checkout mode. Write only the registered Python package.
    dest.mkdir(exist_ok=False)
    for key, contents in verified.items():
        path = dest / key
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(contents)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__:
        raise ValueError("Assertions must be enabled")
    if len(args) == 3 and args[0] == "--capture":
        capture(Path(args[1]), Path(args[2]))
    elif len(args) == 2 and args[0] == "--extract":
        extract(frozen(), Path(args[1]))
        raise SystemExit()
    elif args:
        raise ValueError("Use --extract NEW_DIRECTORY, --capture STAGING SNAPSHOT, or no arguments")
    frozen()
