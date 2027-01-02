"""Read the registered S2R package as data, independently of the live checkout.

The archive contains the 256 UTF-8 Python sources from the public release
1042efbf69824998496ed393d7c3e9033ee75df4, indexed by SHA-256. Its only
path authority is the original source manifest. No archive member is imported.
"""

from __future__ import annotations

import json
import lzma
from hashlib import sha256
from pathlib import Path

from scripts.v31.fp_domain import digest
from scripts.v31.s3_freeze import ENGINE, MANIFEST, product, read

REGISTRATION = "88f19f56cc0c9b5c5b2c9a5981877eb8b66c603f57d9d19890bbd4a1c863b3c4"
ARCHIVE = Path(__file__).with_name("archive") / f"{ENGINE}.json.xz"
PACKED_SHA256 = "7e650575abbda68b3d426712a94f8bf5e0b3856c857f3e90f60198acdd17ab10"


def _objects(path: Path) -> dict[str, str]:
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular S2R source archive")
    if path.stat().st_size != 601_544:
        raise ValueError("S2R source archive size changed")
    packed = path.read_bytes()
    if sha256(packed).hexdigest() != PACKED_SHA256:
        raise ValueError("S2R source archive changed")
    return json.loads(lzma.decompress(packed, format=lzma.FORMAT_XZ))


def _package(records: dict[str, str], objects: dict[str, str]) -> dict[str, str]:
    if digest(records) != REGISTRATION:
        raise ValueError("S2R source manifest changed")
    engine = product(records)
    if objects.keys() != set(engine.values()):
        raise ValueError("S2R source inventory changed")
    for signature, source in objects.items():
        if sha256(source.encode()).hexdigest() != signature:
            raise ValueError("S2R source content changed")
    return {name: objects[signature] for name, signature in engine.items()}


def load() -> tuple[dict[str, str], dict[str, str]]:
    """Return the full registration and a fresh copy of its Python package."""
    records = read(MANIFEST)
    return records, _package(records, _objects(ARCHIVE))
