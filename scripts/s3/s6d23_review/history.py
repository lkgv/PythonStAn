"""Link two historical audits to the exact engine, native records and paired tables."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.s3.s6d23_review import (
    common as c,
    history_frames,
    history_frontier,
    history_tags,
    review,
)

DIRECTORY = c.BASE / "scale3_s6d23_history"


def run_identity(item):
    assert item["tag"] == c.STUDY and item["seal"] == c.SEAL and item["engine"] == c.ENGINE


def inputs(raw, checked):
    assert set(raw) == set(checked)
    assert all(str(v) == checked[k] for k, v in raw.items())


def carries(frontier, registry, tables):
    commitments = {int(r["uid"]): r for r in frontier["commitments"]}
    assert registry["uids"] == sorted(commitments) == sorted(c.UIDS)
    assert len(registry["cells"]) == len(commitments)
    assert [r["uid"] for r in registry["cells"]] == sorted(c.UIDS)
    for cell in registry["cells"]:
        uid = cell["uid"]
        mode = cell["mode"]
        assert mode == history_frontier.EXPECTED[uid][0]
        inputs(cell, commitments[uid])
        fingerprint = tables["fingerprints"][mode, uid, "L"]
        for field, reference in (
            ("results", "record"),
            ("scores", "score"),
            ("frames", "frame"),
            ("source", "source"),
            ("plan", "plan"),
            ("queries", "queries"),
            ("baseline", "baseline"),
        ):
            assert cell[field] == fingerprint[reference], (uid, field)


def prior(root, signature, tables):
    folder = root / "ingress"
    manifest = c.load(folder / "manifest.json", signature)
    assert {p.name for p in folder.iterdir()} == {"manifest.json", *manifest["tables"]}
    registry = c.load(root / "registry.json", manifest["registry_sha256"])
    run_identity(registry)
    assert registry["complete"] and registry["arm"] == "L"
    frontier = history_frontier.load(folder, signature)
    assert history_frontier.count_rows(frontier) == (599, 763, 762, True)
    history_tags.verify(frontier)
    carries(frontier, registry, tables)
    return frontier


def recordings(frames, tables):
    index = set()
    for row in frames["signatures"]:
        key = c.review_key(row)
        assert key not in index
        index.add(key)
        ref = tables["fingerprints"][key]
        for f in ("record", "score", "frame", "inventory", "source"):
            assert row[f] == ref[f], (key, f)
        assert row["schema"] in ("coincident", "visible")
        assert int(row["checked_mono"]) == tables["counts"][key]["singleton"]
    assert index == set(c.KEYS)


def counts(frames, tables):
    for row in frames["counts"]:
        key = c.review_key(row)
        counts = tables["counts"][key]
        sites = tables["mono"][*key, "Production"]
        for k in ("calls", "exported_hits", "exact_hits", "raw_hits", "joint_hits"):
            assert int(row[k]) == counts[k], (key, k)
        assert int(row["observed"]) == counts["labels"]
        assert int(row["closed"]) == counts["closed_sites"]
        assert int(row["recorded_mono"]) == counts["singleton"]
        for k in ("journal_mono", "visible_mono", "direct_mono", "duplicate_sites", "nested_sites"):
            assert int(row[k]) == sites[k], (key, k)
        assert (
            int(row["duplicate_restored"]) == sites["mono_restored"] and not sites["mono_removed"]
        )


def pair_replay(frames, tables):
    contrasts = set()
    for r in frames["contrasts"]:
        key = (*c.review_key(r), r["reference"])
        assert key not in contrasts
        contrasts.add(key)
        for k in ("exported", "exact", "raw", "joint"):
            original = tables["pairs"][*key, k]
            assert int(r[k + "_gained"]) == original["gain"]
            assert int(r[k + "_lost"]) == original["loss"]
    assert contrasts == {(m, u, "L", a) for m, u, a in c.KEYS if a != "L"}


def boundary(root, signature, tables):
    folder = root / "support"
    meta, frames = history_frames.check(folder, signature)
    run_identity(meta)
    assert not meta["pilot"]
    recordings(frames, tables)
    counts(frames, tables)
    pair_replay(frames, tables)
    return frames


def validate(root, tables, digest, *, produce=False):
    c.checked()
    assert root.is_dir() and not root.is_symlink()
    assert all(not p.is_symlink() for p in root.iterdir())
    pins = dict(
        seal=c.SEAL,
        engine=c.ENGINE,
        study=c.STUDY,
        matrix_manifest=digest,
        ingress_manifest=c.sha(root / "ingress/manifest.json"),
        support_manifest=c.sha(root / "support/SHA256SUMS"),
    )
    frontier = prior(root, pins["ingress_manifest"], tables)
    frames = boundary(root, pins["support_manifest"], tables)
    record = (json.dumps(pins, sort_keys=True, indent=2) + "\n").encode()
    if produce:
        c.write_once(root / "pins.json", record)
    assert (root / "pins.json").read_bytes() == record
    assert {p.name for p in root.iterdir()} == {"registry.json", "ingress", "support", "pins.json"}
    print("599 historical pairs, 216 cells, 198 L contrasts, 216 old-site rows")
    print("History pins SHA-256", c.sha(root / "pins.json"))
    return frontier, frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=review.DIRECTORY)
    parser.add_argument("--history", type=Path, default=DIRECTORY)
    parser.add_argument("--derive", action="store_true")
    args = parser.parse_args()
    _, tables, _, _ = review.results(args.directory)
    validate(args.history, tables, c.sha(args.directory / "manifest.json"), produce=args.derive)


if __name__ == "__main__":
    main()
