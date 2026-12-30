"""Extract regular files from verified git archives without following links."""

import sys
import tarfile
from hashlib import sha256
from pathlib import Path

from scripts.v31.get_sources import install, projects


def stage(folder):
    for row in projects():
        uid = row["uid"]
        root = folder / str(uid)
        root.mkdir()
        with tarfile.open(folder / f"{uid}.tar", mode="r") as archive:
            for item in archive:
                if not item.isfile() or item.size > 5_242_880:
                    continue
                target = root / item.name
                if not target.resolve().is_relative_to(root.resolve()) or target.exists():
                    raise ValueError("Unsafe path")
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(item) as body, target.open("xb") as out:
                    out.write(body.read())
        expected = {k: v for k, v in row["files"].items() if k.endswith(".py")}
        actual = {
            p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*.py")
        }
        if expected != actual:
            raise ValueError("Pinned Python files changed")
        install(row, folder)


if __name__ == "__main__":
    stage(Path(sys.argv[1]))
