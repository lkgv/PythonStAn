"""Small, deterministic utilities shared by S6D23 diagnostics and public replays."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

UIDS = (6, 39, 40, 15, 17, 23, 28, 41, 46)
MODES = ("full", "library")
ARMS = (
    "B",
    "P0",
    "NoV",
    "-V",
    "Allocate",
    "L",
    "ProofScan",
    "OpenScan",
    "Scan",
    "StaticScan",
    "C0",
    "CL",
)
KEYS = tuple((mode, uid, arm) for mode in MODES for uid in UIDS for arm in ARMS)
COVERED = ("B", "P0", "-V", "Allocate", "L")
VIEWS = {("full", "Production"), ("full", "All"), ("library", "Production")}
METRICS = (
    "exported",
    "exact",
    "joint",
    "raw",
    "client_only",
    "linked",
    "raw_only",
    "divergent",
    "dual",
)
COMPARISONS = (
    *(("L", control) for control in ARMS if control != "L"),
    ("P0", "C0"),
    ("-V", "NoV"),
    ("P0", "B"),
    ("-V", "B"),
    ("CL", "C0"),
    ("Allocate", "Scan"),
    ("Allocate", "StaticScan"),
    ("Scan", "StaticScan"),
)
SEAL = "505b1770b2472f31f9f7e33455c23eaa6c184ddebcbf635dfb9415579824365f"
ENGINE = "2dfe509e0c7933e8c1ccb1bc8a8eb06c5cd7549841645b175ce84b12112096e5"
BASE = Path(__file__).resolve().parents[3] / "artifacts/v31/public"
STUDY = "s6d23a"


def checked():
    if not __debug__:
        raise RuntimeError("Review verification requires assertions")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest(obj, *, ordered=False):
    """Hash using the signed value encoding, or the original plan's insertion order."""
    data = json.dumps(obj, sort_keys=not ordered, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def load(path, fingerprint=None):
    data = path.read_bytes()
    if fingerprint is not None:
        assert hashlib.sha256(data).hexdigest() == fingerprint, path
    return json.loads(data)


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        rows = list(reader)
    assert reader.fieldnames and len(reader.fieldnames) == len(set(reader.fieldnames))
    assert all(None not in row and None not in row.values() for row in rows)
    return rows


def csv_data(rows):
    rows = list(rows)
    assert rows
    header = tuple(rows[0])
    out = io.StringIO()
    writer = csv.DictWriter(out, header, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        assert row.keys() == rows[0].keys()
        assert all(isinstance(v, str | float | int) for v in row.values())
        # CSV's default bool encoding is not an integer when read back.
        writer.writerow({k: int(v) if isinstance(v, bool) else v for k, v in row.items()})
    return out.getvalue().encode("utf-8")


def write_once(path, data):
    if path.exists():
        assert path.read_bytes() == data, path
    else:
        path.parent.mkdir(exist_ok=True, parents=True)
        with path.open("xb") as f:
            f.write(data)


def commit(path, rows):
    write_once(path, csv_data(rows))
    print(path.name, len(rows), sha(path))


def review_key(row):
    key = row["mode"], int(row["uid"]), row["arm"]
    assert key in KEYS
    return key


def index(rows, keys):
    out = {}
    for row in rows:
        key = tuple(row[f] for f in keys)
        assert key not in out, key
        out[key] = row
    return out
