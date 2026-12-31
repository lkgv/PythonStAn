"""Import byte-verified ordinary Git blobs from the authorized development pins."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

PANEL = (6, 39, 40)
ROOT = Path(__file__).resolve().parents[2]


def pins():
    panel = json.loads((ROOT / "benchmark/dypybench/pass_cohort.json").read_bytes())["projects"]
    return {p["project_id"]: p for p in panel if p["project_id"] in PANEL}


def put(dest, data):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        assert not dest.is_symlink() and dest.read_bytes() == data
    else:
        with dest.open("xb") as stream:
            stream.write(data)


def entries(base, uid):
    for row in (base / f"{uid}.objects").read_bytes().split(b"\0"):
        if not row:
            continue
        header, name = row.decode().split("\t", 1)
        mode, kind, oid = header.split()
        assert mode in {"100644", "100755"} and kind == "blob"
        assert not Path(name).is_absolute() and ".." not in Path(name).parts
        yield name, mode, oid


def pull(base, uid, records):
    ids = [oid for _, _, oid in records]
    data = (base / f"{uid}.batch").read_bytes()
    pos = 0
    for oid in ids:
        end = data.index(b"\n", pos)
        actual, kind, size = data[pos:end].decode().split()
        assert actual == oid and kind == "blob"
        n = int(size)
        blob = data[end+1:end+1+n]
        assert hashlib.sha1(f"blob {n}\0".encode()+blob).hexdigest() == oid
        yield blob
        pos = end + 2 + n
    assert pos == len(data)


def stage(base, uid, row):
    pin, tree = (base / f"{uid}.revisions").read_text().split()
    assert pin == row["commit"] and len(tree) == 40
    records = list(entries(base, uid))
    files = {}
    py = 0
    for (name, mode, oid), blob in zip(records, pull(base, uid, records), strict=True):
        dest = base / "source" / str(uid) / name
        put(dest, blob)
        dest.chmod(0o700 if mode == "100755" else 0o600)
        files[name] = hashlib.sha256(blob).hexdigest()
        if name.endswith(".py"):
            put(ROOT / "inputs/projects" / str(uid) / name, blob)
            py += len(blob.splitlines())
    return dict(uid=uid, pin=pin, tree=tree, url=row["origin"], files=files, py_lines=py)


def main(base):
    rows = pins()
    assert tuple(sorted(rows)) == PANEL
    for uid in PANEL:
        data = stage(base, uid, rows[uid])
        put(base / f"{uid}.verified.json", (json.dumps(data, sort_keys=True)+"\n").encode())
        print(uid, data["pin"], data["tree"], len(data["files"]), data["py_lines"])


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("Provide a local staging folder with verified Git pins.")
    main(Path(sys.argv[1]))
