"""Exercise full PyCG receipts and the digest-only checkout, including drift."""

from __future__ import annotations

import io
import json
import tarfile
from hashlib import sha256
from pathlib import Path

import pytest
from scripts.diagnose_empirical_gaps import _cohort, _pairs, _project_report, receipt_counts
from scripts.pycg_evidence import (
    BASE,
    COMPACT,
    RECEIPTS,
    IndexedHits,
    digest,
    encode,
    lookup,
    read_archive,
    verify,
)


def expected():
    _, rows = _cohort(BASE.parents[1] / "pass_cohort.json", RECEIPTS)
    return receipt_counts(rows)


def test_shipped_index_matches_locked_receipts_and_the_public_example():
    raw = COMPACT.read_bytes()
    result = verify(raw, RECEIPTS.read_bytes(), expected())
    reference = _pairs(json.loads((BASE / "pycg_p48/matched_observed_pairs.json").read_bytes()))
    assert result[48].resolve(reference) == reference
    assert len(result) == 26 and sum(map(len, result.values())) == 1881
    assert b"pickledb" not in raw
    assert all(len(bytes.fromhex(q)) == 32 for r in result.values() for q in r.fingerprints)


@pytest.mark.parametrize("what", ["content", "receipts", "count", "missing", "extra"])
def test_pinned_index_fails_closed(what):
    counts = expected()
    data, source = COMPACT.read_bytes(), RECEIPTS.read_bytes()
    if what == "content":
        data += b" "
    if what == "receipts":
        source += b" "
    if what == "count":
        counts[48] += 1
    if what == "missing":
        del counts[48]
    if what == "extra":
        counts[404] = 0
    with pytest.raises(ValueError):
        verify(data, source, counts)


def test_membership_is_project_specific_and_ordered():
    a, b = ("f", "g"), ("g", "f")
    index = IndexedHits(12, frozenset([digest(12, a)]))
    assert index.resolve(frozenset((a, b))) == frozenset([a])
    with pytest.raises(ValueError):
        index.resolve(frozenset([b]))
    with pytest.raises(ValueError):
        IndexedHits(13, index.fingerprints).resolve(frozenset([a]))


def test_same_report_with_or_without_pair_names():
    hits = frozenset([("f", "g")])
    index = IndexedHits(33, frozenset(digest(33, p) for p in hits))
    pycg = dict(status="OK", project_name="q", observed_project_local_edges=2)
    row = dict(status="OK", static_edges=[], observed_edges=[["f", "g"], ["g", "h"]])
    for detail in (row, {}):
        assert _project_report(33, detail, pycg, index) == _project_report(33, detail, pycg, hits)
    with pytest.raises(ValueError):
        _project_report(33, dict(row, observed_edges=[["x", "g"], ["g", "h"]]), pycg, index)


def fixture(root: Path) -> Path:
    f = root / "raw_run_receipts.tar.gz"
    body = json.dumps([["pkg:f", "pkg:g"], ["pkg.f", "pkg.g"]]).encode()
    with tarfile.open(f, "w:gz") as t:
        member = tarfile.TarInfo("pycg_cohort/project2/matched_observed_pairs.json")
        member.size = len(body)
        t.addfile(member, io.BytesIO(body))
    return f


def test_replay_prefers_original_when_present(tmp_path):
    path = fixture(tmp_path)
    actual = lookup(path, RECEIPTS, {2: 1}, _pairs)
    assert actual == {2: frozenset([("pkg.f", "pkg.g")])}
    with pytest.raises(ValueError):
        lookup(path, RECEIPTS, {2: 2}, _pairs)
    with pytest.raises(KeyError):
        lookup(path, RECEIPTS, {3: 1}, _pairs)


def test_compact_representation_contains_only_match_ids(tmp_path):
    ref = read_archive(fixture(tmp_path), {2: 1}, _pairs)
    data = encode(ref, b"locked")
    assert b"pkg." not in data
    assert json.loads(data) == {
        "schema": 1,
        "cohort_sha256": sha256(b"locked").hexdigest(),
        "projects": {"2": [digest(2, ("pkg.f", "pkg.g"))]},
    }


def test_missing_custom_archive_cannot_silently_use_checkout(tmp_path):
    with pytest.raises(FileNotFoundError):
        lookup(tmp_path / "raw_run_receipts.tar.gz", RECEIPTS, expected(), _pairs)


def test_corrupt_archive_is_not_replaced_by_a_fallback(tmp_path):
    path = tmp_path / "raw_run_receipts.tar.gz"
    path.write_bytes(b"corrupt")
    with pytest.raises(tarfile.TarError):
        lookup(path, RECEIPTS, expected(), _pairs)


def test_project_evidence_cannot_be_moved_between_rows():
    sample = dict(status="OK", project_name="q", observed_project_local_edges=1)
    row = dict(status="OK", static_edges=[], observed_edges=[["f", "g"]])
    with pytest.raises(ValueError, match="project index mismatch"):
        _project_report(2, row, sample, IndexedHits(3, frozenset([digest(3, ("f", "g"))])))
