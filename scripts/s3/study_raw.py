"""Replay the type layer and preserve every pre-identity, ancestry and residual flag.

These coordinates are evaluation outputs. Nothing in this module is loaded by
a solve or a selector. The order and the complete unfiltered row digest must
match the original proof before a small portable exception table is emitted.
"""
from __future__ import annotations

from pathlib import Path
import sys

from scripts.s3 import study_pairs
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_results import compact
from scripts.v31.s3_solve import filename
from scripts.v31.s3_tables import DEV, MODES, UIDS, read
from scripts.v31.s3_type_scores import reference, type_rows

TAGS = ("s2r", "s6a", "s6b", "s6c")
LADDER = ("B", "NoV", "-V", "L", "P0", "Scan")
MOCK = frozenset(("unittest.mock.Mock", "unittest.mock.MagicMock"))


def arms(tag, uid, mode):
    assert tag in TAGS and uid in UIDS and mode in MODES
    if tag in ("s2r", "s6a"):
        return [a for a, _ in study_pairs.expected("s6a", uid, mode)]
    return LADDER


def read_arm(base, tag, uid, mode, label, proofs=False):
    assert label in arms(tag, uid, mode)
    src = "s6bx" if tag == "s6b" and uid in DEV and label == "Scan" else tag
    return read(filename(base, src + "_proof" * proofs, mode, uid, label, 200))


def verify_sample(items, view):
    # Raw includes spelling and identity mismatches which the runtime evidence
    # can discharge. A raw mismatch is not automatically a violation.
    failing = [x for x in items if x["raw"] or x["missed"] or x["dead"]]
    assert len({tuple(x["site"]) for x in items}) == len(items)
    assert all(x["ordinal"] in view["closed"] for x in items)
    values = view["values"]
    assert len(view["closed"]) == values["closed"]
    assert sum(bool(x["raw"]) for x in failing) == values["raw_flags"]
    assert sum(bool(x["missed"]) for x in failing) == values["closed_violations"]
    original = {tuple(x["site"]): x for x in view["flags"] if x["state"] == "closed"}
    ancestry = {tuple(x["site"]): x["proof"] for x in view["resolved"]}
    assert len(ancestry) == values["external"]
    found = set()
    for x in items:
        key = tuple(x["site"])
        if key in ancestry:
            assert set(x["missed"]) == set(ancestry[key])
            for concrete, rule in ancestry[key].items():
                assert rule["chain"][0] == concrete and rule["parent"] in rule["chain"][1:]
        elif x["missed"] or x["dead"]:
            assert compact({k: v for k, v in x.items() if k != "ordinal"}) == compact(original[key])
            found.add(key)
    assert found == original.keys() and len(found) >= values["residual"]
    return ancestry


def sample(raw, proof, shape, obs):
    assert digest(raw) == proof["receipt"]
    rows = type_rows(raw, shape, obs)
    sites = sorted(tuple(r["site"]) for r in rows)
    numbers = {k: i for i, k in enumerate(sites)}
    assert len(numbers) == len(sites) and digest(sites) == proof["coordinate_order"]
    flagged = []
    for row in rows:
        if row["state"] != "closed":
            continue
        if row["raw"] or row["missed"] or row["dead"] or MOCK.intersection(row["seen"]):
            flagged.append(dict(row, ordinal=numbers[tuple(row["site"])]))
    for view, data in proof["views"].items():
        keep = [r for r in rows if view == "All" or r["production"]]
        assert digest(keep) == data["audit"]
        verify_sample([r for r in flagged if view == "All" or r["production"]], data)
    return dict(receipt=proof["receipt"], rows=sorted(flagged, key=lambda x: x["ordinal"]))


def path(tag):
    assert tag in TAGS
    return PUB / f"scale3_{tag}_flag_evidence.json"


def prepare(base, tag, uid, mode, folder):
    full = read_arm(base, tag, uid, "full", "B")["projection"]["shape"]
    shape = full if mode == "full" else read_arm(base, tag, uid, mode, "B")["projection"]["shape"]
    obs = reference(base, uid, mode, full["mro"], folder)
    for arm in arms(tag, uid, mode):
        item = base / (tag + "_flags") / mode / str(uid) / (arm + ".json")
        if item.is_file():
            continue
        cert = filename(base, tag + "_proof", mode, uid, arm, 200)
        if tag == "s6b" and uid in DEV and arm == "Scan":
            cert = filename(base, "s6bx_proof", mode, uid, arm, 200)
        if not cert.is_file():
            continue
        raw = read_arm(base, tag, uid, mode, arm)
        evidence = sample(raw, read(cert), shape, obs)
        use(item, evidence)
        print(tag, uid, mode, arm, len(evidence["rows"]), flush=True)


def combine(base, tag):
    out = {}
    for uid in UIDS:
        for mode in MODES:
            for label in arms(tag, uid, mode):
                key = f"{uid}:{mode}:{label}"
                row = read(base / (tag + "_flags") / mode / str(uid) / (label + ".json"))
                proof = read_arm(base, tag, uid, mode, label, True)
                assert row["receipt"] == proof["receipt"]
                out[key] = row
    assert len(out) == (66 if tag in ("s2r", "s6a") else 108)
    use(path(tag), out)
    print(path(tag).name, len(out), digest(out))


if __name__ == "__main__":
    op, work, study, *args = sys.argv[1:]
    if not __debug__ or op not in ("--prepare", "--combine") or study not in TAGS:
        raise ValueError("Use --prepare STAGING STUDY TYPE_FOLDER [UID...] or --combine STAGING STUDY")
    if op == "--combine":
        assert not args
        combine(Path(work), study)
    else:
        order = list(map(int, args[1:])) or UIDS
        assert set(order) <= set(UIDS) and len(order) == len(set(order))
        for project in order:
            for build in MODES:
                prepare(Path(work), study, project, build, Path(args[0]))
