"""Bind every additional Dev-6 Scan to the already signed Study B design."""
from __future__ import annotations

from pathlib import Path
from shutil import copyfile
import sys

from scripts.s3 import sprint_matrix as matrix, study_plan
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import DEV
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import checksum, frozen
from scripts.v31.s3_solve import filename

FILE = PUB / "scale3_s6bx_design.json"
PROTOCOL = PUB / "SCALE3_SCAN_EXTENSION.md"


def seal(base, spec, sources):
    tag = spec["study"]
    assert not list((base / tag).glob("*/*/*.json"))
    assert digest(sources) == spec["sources"]
    use(base / tag / "source.json", sources)
    use(base / tag / "matrix.json", spec["treatments"])
    use(base / tag / "calibration.json", spec)
    path = base / tag / "signature"
    if not path.exists():
        path.write_text(digest(spec) + "\n")
    assert path.read_text() == digest(spec) + "\n"


def release(base=None):
    frozen()
    prior = study_plan.check("s6b")
    spec = dict(study="s6bx", api_calls=0, budget=0, protocol=checksum(PROTOCOL),
                inputs={str(uid): prior["inputs"][str(uid)] for uid in DEV},
                prior=digest(prior), sources=prior["sources"], adapters=matrix.adapters("s6bx"),
                treatments=matrix.selected("s6bx"))
    assert not set(prior["treatments"]).intersection(spec["treatments"])
    if base:
        assert matrix.read(base / "s6b/calibration.json") == prior
        seal(base, spec, matrix.read(base / "s6b/source.json"))
        use(FILE, spec)
    assert digest(matrix.read(FILE)) == digest(spec)
    print("Twelve additional Scan cells on Study B", digest(spec))


def copy_baselines(base):
    release()
    log = {}
    for uid in DEV:
        for mode in matrix.MODES:
            src = filename(base, "s6b", mode, uid, "B", 200)
            dst = filename(base, "s6bx", mode, uid, "B", 200)
            dst.parent.mkdir(exist_ok=True, parents=True)
            if not dst.exists():
                copyfile(src, dst)
            assert src.read_bytes() == dst.read_bytes()
            log[f"{uid}:{mode}"] = checksum(src)
    use(base / "s6bx/baselines.json", log)


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Enable assertions")
    args = sys.argv[1:]
    if not args:
        release()
    elif len(args) == 2 and args[0] == "--seal":
        release(Path(args[1]))
    elif len(args) == 2 and args[0] == "--copy":
        copy_baselines(Path(args[1]))
    else:
        raise ValueError("Use [--seal STAGING | --copy STAGING]")
