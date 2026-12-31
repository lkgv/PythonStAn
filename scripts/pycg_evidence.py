"""Compare supplied normalized calls against a pinned, project-specific PyCG hit list.

The public fallback is only for this checkout's locked cohort. A custom archive
must be readable. An index alone cannot supply names for a diagnostic report.
"""

from __future__ import annotations

import json
import tarfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Final

from pythonstan.clients_and_eval.failure_taxonomy import CallPair

BASE: Final = Path(__file__).resolve().parents[1] / "benchmark/dypybench/results/external_baselines"
RAW: Final = BASE / "raw_run_receipts.tar.gz"
RECEIPTS: Final = BASE / "pycg_cohort.csv"
COMPACT: Final = BASE / "pycg_hit_index.json"
EXPECTED: Final = "09db782b6b8af2eca8ff7a7571b3365ffe5b7825bfd4751eda700fcad7287c03"


def digest(project: int, edge: CallPair) -> str:
    key = json.dumps(["pycg-v1", project, *edge], separators=(",", ":"), ensure_ascii=True)
    return sha256(key.encode("ascii")).hexdigest()


@dataclass(frozen=True, slots=True)
class IndexedHits:
    """Recover public call names only from a supplied observed graph."""

    project: int
    fingerprints: frozenset[str]

    def __len__(self) -> int:
        return len(self.fingerprints)

    def resolve(self, observed: frozenset[CallPair]) -> frozenset[CallPair]:
        found = frozenset(p for p in observed if digest(self.project, p) in self.fingerprints)
        if len(found) != len(self):
            raise ValueError(
                f"Normalized observed evidence disagrees with locked project {self.project} truth"
            )
        return found


def read_archive(
    path: Path,
    counts: Mapping[int, int],
    normalize: Callable[[object], frozenset[CallPair]],
) -> dict[int, frozenset[CallPair]]:
    result = {}
    with tarfile.open(path, mode="r:*") as archive:
        for pid, count in sorted(counts.items()):
            member = archive.getmember(f"pycg_cohort/project{pid}/matched_observed_pairs.json")
            if not member.isfile():
                raise ValueError(f"Missing PyCG data file for project {pid}")
            data = archive.extractfile(member)
            if data is None:
                raise ValueError(f"Unreadable PyCG data for project {pid}")
            with data:
                pairs = normalize(json.load(data))
            if len(pairs) != count:
                raise ValueError(f"PyCG observed hit count mismatch for project {pid}")
            result[pid] = pairs
    return result


def encode(hits: Mapping[int, frozenset[CallPair]], source: bytes) -> bytes:
    groups = {str(k): sorted(digest(k, p) for p in v) for k, v in hits.items()}
    data = dict(schema=1, cohort_sha256=sha256(source).hexdigest(), projects=groups)
    return (json.dumps(data, sort_keys=True, indent=2) + "\n").encode("ascii")


def verify(data: bytes, source: bytes, counts: Mapping[int, int]) -> dict[int, IndexedHits]:
    if sha256(data).hexdigest() != EXPECTED:
        raise ValueError("PyCG hit index differs from its pinned receipt")
    doc = json.loads(data)
    if doc["schema"] != 1 or doc["cohort_sha256"] != sha256(source).hexdigest():
        raise ValueError("PyCG hit index is for a different cohort")
    groups = doc["projects"]
    if groups.keys() != {str(k) for k in counts}:
        raise ValueError("Different PyCG project population")
    answer = {}
    for k, n in counts.items():
        hashes = groups[str(k)]
        record = IndexedHits(k, frozenset(hashes))
        if len(record) != len(hashes) or n != len(record):
            raise ValueError(f"PyCG hit count mismatch for project {k}")
        answer[k] = record
    return answer


def lookup(
    path: Path,
    receipts: Path,
    counts: Mapping[int, int],
    normalize: Callable[[object], frozenset[CallPair]],
) -> Mapping[int, frozenset[CallPair] | IndexedHits]:
    if (
        path.absolute() == RAW
        and receipts.absolute() == RECEIPTS
        and not path.exists()
        and not path.is_symlink()
    ):
        return verify(COMPACT.read_bytes(), receipts.read_bytes(), counts)
    return read_archive(path, counts, normalize)


def resolve_hits(
    pid: int,
    expected: int,
    observed: frozenset[CallPair],
    hits: frozenset[CallPair] | IndexedHits | None,
) -> frozenset[CallPair]:
    if isinstance(hits, IndexedHits) and hits.project != pid:
        raise ValueError("PyCG project index mismatch")
    if isinstance(hits, IndexedHits):
        hits = hits.resolve(observed)
    if len(observed) != expected or (hits is not None and not hits <= observed):
        raise ValueError(f"Normalized observed evidence disagrees with locked project {pid} truth")
    return hits or frozenset()
