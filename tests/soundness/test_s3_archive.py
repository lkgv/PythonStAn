"""Check historical source identity and offline reconstruction without imports."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest
from scripts.s3 import agile_snapshot as snap, locations, s2r_archive as archive, study_plan
from scripts.v31.fp_domain import digest
from scripts.v31.s3_freeze import ENGINE, MANIFEST, checksum, product, read


def test_registered_package_and_gate_locations():
    records, package = archive.load()
    assert records == read(MANIFEST)
    signatures = {k: snap.sha(v) for k, v in package.items()}
    assert signatures == product(records)
    assert len(package) == 256 and digest(signatures) == ENGINE
    assert locations.order_hooks()[1] == "order@107"
    assert locations.gate_index()["order@107"] == [locations.ORDER]


def test_archive_file_integrity(tmp_path):
    path = tmp_path / "copy.xz"
    packed = archive.ARCHIVE.read_bytes()
    with pytest.raises(ValueError, match="regular"):
        archive._objects(path)
    path.write_bytes(packed[:-1])
    with pytest.raises(ValueError, match="size"):
        archive._objects(path)
    path.write_bytes(bytes([packed[0] ^ 1]) + packed[1:])
    with pytest.raises(ValueError, match="archive changed"):
        archive._objects(path)
    path.unlink()
    path.symlink_to(archive.ARCHIVE)
    with pytest.raises(ValueError, match="regular"):
        archive._objects(path)


def test_manifest_inventory_and_content_integrity():
    records = read(MANIFEST)
    objects = archive._objects(archive.ARCHIVE)
    key = records[locations.ORDER]
    for path in ("../outside.py", locations.ORDER, "scripts/extra.py"):
        with pytest.raises(ValueError, match="manifest"):
            archive._package({**records, path: "0" * 64}, objects)
    with pytest.raises(ValueError, match="inventory"):
        archive._package(records, {**objects, "unregistered": ""})
    with pytest.raises(ValueError, match="content"):
        archive._package(records, {**objects, key: objects[key] + "\n"})
    del objects[key]
    with pytest.raises(ValueError, match="inventory"):
        archive._package(records, objects)


def test_patch_is_the_published_s6c_delta():
    records, package = archive.load()
    spec = read(snap.PLAN)
    table, patch, revised = study_plan.render(spec["edits"], records, package)
    assert patch == (snap.PUB / "scale3_s6c.patch").read_bytes()
    assert sha256(patch).hexdigest() == spec["patch"]
    assert digest(table) == spec["sources"]
    assert len(package | revised) == 267
    assert all(path.startswith("pythonstan/") for path in revised)


def test_pilot_files_materialize_without_loading_code(tmp_path):
    target = tmp_path / "replay"
    stamp = snap.check(("--tree", str(target)))
    files = {
        p.relative_to(target).as_posix(): checksum(p) for p in (target / "pythonstan").rglob("*.py")
    }
    assert len(files) == 274 and digest(files) == stamp
    assert stamp == "889c331b781cbb2d2f0796f3359a408ab3aea591041388e2912654ea8588de8f"
    for name in snap.LAUNCH:
        assert checksum(target / name) == read(snap.FILE)["files"][name]["after"]


def test_live_generation_still_requires_the_actual_before_image():
    path = Path(__file__)
    name = path.relative_to(study_plan.ROOT).as_posix()
    old = path.read_text()
    new = old + "\n"
    _, patch = study_plan.generate({name: snap.entry(old, new)}, {})
    assert name.encode() in patch
    with pytest.raises(AssertionError):
        study_plan.generate({name: snap.entry("", new)}, {})
