"""Verify the corrected S2R solver directly from the published Python sources."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.native import ROOT, write
from scripts.v31.native_report import PUB

MANIFEST = PUB / "scale3_source_manifest.json"
PLAN = PUB / "scale3_matrix_plan.json"
ENGINE = "2fe318f94154604da068fafb88a483526108af6a2992cbb01dddb816388b0e77"
MATRIX = "ccfca077d376a9f12609e78a9976f20b6fc79425fe7d31e69aba67f0f46a4f19"


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


def read(name):
    return json.loads(name.read_bytes())


def product(records):
    engine = {k: v for k, v in records.items() if k.startswith("pythonstan/")}
    assert len(engine) == 256 and digest(engine) == ENGINE
    assert all(k.endswith(".py") and ".." not in Path(k).parts and not Path(k).is_absolute()
               for k in records)
    return engine


def capture(base):
    from scripts.v31.s3_design import hashes, manifest
    records = read(base / "s2r/source.json")
    matrix = read(base / "s2r/matrix.json")
    assert digest(manifest()) == digest(matrix) == MATRIX
    assert records == hashes()
    product(records)
    assert all(checksum(ROOT / k) == v for k, v in records.items())
    write(MANIFEST, records)
    write(PLAN, matrix)


def frozen():
    records = read(MANIFEST)
    engine = product(records)
    assert digest(read(PLAN)) == MATRIX and len(read(PLAN)) == 286
    sources = {str(p.relative_to(ROOT)) for p in (ROOT / "pythonstan").rglob("*.py")}
    assert sources == engine.keys()
    assert all(checksum(ROOT / k) == v for k, v in records.items())
    print("S2R engine", len(engine), ENGINE, "registered sources", len(records), digest(records))
    return {k: (ROOT / k).read_bytes() for k in engine}


def extract(verified, dest):
    dest.mkdir(exist_ok=False)
    for name, contents in verified.items():
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(contents)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__:
        raise ValueError("Assertions must be enabled")
    if len(args) == 2 and args[0] == "--capture":
        capture(Path(args[1]))
    elif len(args) == 2 and args[0] == "--extract":
        extract(frozen(), Path(args[1]))
        raise SystemExit()
    elif args:
        raise ValueError("Use --extract NEW_DIRECTORY, --capture STAGING, or no arguments")
    frozen()
