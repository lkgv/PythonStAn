"""Stage only digest-checked source and selected data files for runtime validation.

Optional replay uses public git archives. Local capture can also take the
previously staged source directories and an asset archive.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tarfile
import zipfile
from pathlib import Path

from scripts.v31.get_sources import projects

ANCHORS = (23, 41, 46)


def content(root, key, digest, blob):
    rel = Path(key)
    if rel.is_absolute() or ".." in rel.parts or ".git" in rel.parts:
        raise ValueError("Unsafe archive entry")
    if digest is not None and hashlib.sha256(blob).hexdigest() != digest:
        raise ValueError("Wrong content " + key)
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as f:
        f.write(blob)


def blobs(record, fixtures, root):
    anchor = record["uid"] in ANCHORS
    expected = dict(record["files"])
    if record["uid"] == 46:
        expected.update({k.removeprefix("46/"): v for k, v in fixtures.items()})
    with tarfile.open(root / (str(record["uid"]) + ".tar")) as source:
        target = root / str(record["uid"])
        target.mkdir()
        for item in source:
            if not item.isfile():
                continue
            if anchor and item.name not in expected:
                continue
            with source.extractfile(item) as stream:
                content(target, item.name, expected.get(item.name), stream.read())
    require(target, expected)


def require(root, expected):
    python = {p.relative_to(root).as_posix() for p in root.rglob("*.py")}
    if python != {k for k in expected if k.endswith(".py")}:
        raise ValueError("Wrong Python source set")
    for k, digest in expected.items():
        path = root / k
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Wrong pinned file " + k)


def local(record, fixtures, root, workspace, pilots):
    uid = record["uid"]
    target = root / str(uid)
    expected = dict(record["files"])
    if uid not in ANCHORS:
        src = pilots / str(uid)
        require(src, expected)
        if any(p.is_symlink() for p in src.rglob("*")):
            raise ValueError("Unexpected link")
        shutil.copytree(src, target)
    else:
        target.mkdir()
        for k, digest in expected.items():
            content(target, k, digest, (workspace / "inputs/projects" / str(uid) / k).read_bytes())
        if uid == 46:
            with zipfile.ZipFile(
                workspace / "_llm_tuning_workspace/inputs/trace_assets.zip"
            ) as reader:
                assert set(reader.namelist()) == set(fixtures)
                for rel, digest in fixtures.items():
                    assert rel.startswith("46/") and not rel.endswith(".py")
                    k = rel.removeprefix("46/")
                    content(target, k, digest, reader.read(rel))
                    expected[k] = digest
    require(target, expected)


def run(path, manifest, private=()):
    fixtures = json.loads(manifest.read_text())
    for record in projects(include_anchors=True):
        if private:
            local(record, fixtures, path, *private)
        else:
            blobs(record, fixtures, path)
        print(record["uid"], "verified")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (3, 5):
        raise SystemExit("Pass staging root, digest manifest, optional workspace and pilot roots")
    stage, assets, *local_paths = map(Path, sys.argv[1:])
    run(stage, assets, local_paths)
