"""Describe isolated observer environments without including any third-party code."""
from __future__ import annotations

from hashlib import sha256
from importlib.metadata import distributions
import json
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.s3_sources import PANEL

FILE = PUB / "scale3_observers.json"


def receipt(base, uid):
    path = base / "deps" / str(uid)
    installed = []
    for d in distributions(path=[str(path)]):
        meta = d.read_text("METADATA") or d.read_text("PKG-INFO")
        assert d.name and d.version and meta
        installed.append((d.name, d.version, sha256(meta.encode()).hexdigest()))
    sources = {}
    for p in sorted(path.rglob("*.py")):
        if p.is_file() and not p.is_symlink():
            sources[str(p.relative_to(path))] = sha256(p.read_bytes()).hexdigest()
    prefix = "g" if uid == 40 else "d"
    tools = base / f"observer-{prefix}/scripts/v31"
    included = [tools/p for p in ("runtime_types.py", "s3_isolated.sh", "s3_probe.py")]
    included.append(tools.parents[1]/"pythonstan/clients_and_eval/runtime_identity.py")
    names = {p.name: sha256(p.read_bytes()).hexdigest() for p in included}
    return dict(uid=uid, packages=sorted(installed), python_files=len(sources),
                digest=digest(sources), observer=names,
                local_metadata=["Lektor"] if uid == 39 else [],
                suite={6:"supervisor/tests", 39:"tests", 40:"t/unit"}[uid])


def check(rows):
    assert [r["uid"] for r in rows] == list(PANEL)
    for r in rows:
        pairs = r["packages"]
        assert pairs and len({n.lower() for n, _, _ in pairs}) == len(pairs)
        assert all(len(k) == 64 for _, _, k in pairs)
        assert any(n.lower() == "pytest" for n, _, _ in pairs)
        assert r["python_files"] > 0 and len(r["digest"]) == 64
        assert "s3_probe.py" in r["observer"]
        print(r["uid"], len(pairs), r["python_files"], digest(r["observer"]), flush=True)


def main():
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use optional STAGING to build, otherwise validate")
    if len(sys.argv) == 2:
        data = [receipt(Path(sys.argv[1]), uid) for uid in PANEL]
        check(data)
        write(FILE, data)
    check(json.loads(FILE.read_bytes()))


if __name__ == "__main__":
    main()
