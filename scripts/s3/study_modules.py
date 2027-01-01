"""Localize lost type coverage without releasing the private per-test witnesses."""
from __future__ import annotations

from collections import Counter
from itertools import groupby
from pathlib import Path
import sys

from scripts.s3 import study_types
from scripts.v31.fp_dev_inclusion import observations
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.identity_audit import erase
from scripts.v31.native_report import PUB
from scripts.v31.runtime_witness import labels
from scripts.v31.s3_panel import driver
from scripts.v31.s3_tables import emit, MODES, PANEL, UIDS, read

FILE = PUB / "scale3_coordinate_strata.json"


def strata(uid, base, folder):
    if uid in PANEL:
        truth = read(base / "truth" / f"{uid}.json")
        assert truth["summary"]["uid"] == uid
        assert truth["summary"]["per_field"]["types"] == digest(truth["types"])
        data = erase({"types": {"passed": truth["types"]}})
        coords = sorted({(m, q, k) for m, q, k, _ in labels(data, "passed")})
    else:
        coords = sorted(observations(folder, uid)["types"])
    # Keep only the public module and coarse slot category, in signed ordinal order.
    groups = []
    for module, keys in groupby(coords, key=lambda t: t[0]):
        categories = "".join("R" if k == "<return>" else "S" if k in ("self", "cls") else "V"
                             for _, _, k in keys)
        groups.append([module, categories])
    return dict(uid=uid, order=digest(coords), groups=groups)


def validate(data, uid, sets):
    assert data["uid"] == uid and data["order"] == sets["order"]
    modules = [m for m, _ in data["groups"]]
    assert modules == sorted(set(modules))
    production = []
    offset = 0
    for module, slots in data["groups"]:
        assert slots and set(slots) <= set("RSV")
        if not driver(uid, module):
            production.extend(range(offset, offset + len(slots)))
        offset += len(slots)
    assert production == sets["production"]
    assert all(len(arm["states"]) == offset for arm in sets["outputs"].values())
    return offset


def impact(before, after, misses, slots, subset):
    lost = {i for i in subset if before[i] > 0 and after[i] <= 0}
    kept = sum(before[i] > 0 and after[i] > 0 for i in subset)
    n = Counter(slots[i] for i in lost)
    gained = sum(before[i] <= 0 and after[i] > 0 for i in subset)
    absent = sum(after[i] == 0 for i in lost)
    return dict(observed=len(subset), prior=kept+len(lost), kept=kept, current=kept+gained,
                lost=len(lost), opened=len(lost)-absent, removed=absent, gained=gained,
                lost_returns=n["R"], lost_receiver_names=n["S"], lost_others=n["V"],
                reopened_missing=len(misses & lost))


def breakdown(uid, mode, groups, prior, current):
    assert prior["order"] == current["order"] == groups["order"]
    a, b = (s["outputs"]["L"] for s in (prior, current))
    assert a["receipt"] != b["receipt"]
    misses = set(b["positive_misses"])
    slots = "".join(q for _, q in groups["groups"])
    assert len(slots) == len(a["states"]) == len(b["states"])
    start = 0
    for module, codes in groups["groups"]:
        keys = range(start, start + len(codes))
        start += len(codes)
        test = driver(uid, module)
        if mode == "library" and test:
            continue
        record = impact(a["states"], b["states"], misses, slots, keys)
        yield dict(uid=uid, mode=mode, section="Tests" if test else "Production", module=module, **record)


def verify(data):
    assert [row["uid"] for row in data] == list(UIDS)
    for item in data:
        u = item["uid"]
        sizes = [validate(item, u, read(study_types.path("s2r", u, mode))) for mode in MODES]
        assert sizes[0] == sizes[1] > 0
    print("Project and slot strata", len(data), digest(data))


def release(tag):
    data = read(FILE)
    verify(data)
    if not tag:
        return
    study, build = tag
    assert study in ("s6a", "s6b")
    rows = []
    for item in data:
        uid = item["uid"]
        for mode in MODES:
            prior, current = [read(study_types.path(t, uid, mode)) for t in ("s2r", study)]
            validate(item, uid, current)
            rows.extend(breakdown(uid, mode, item, prior, current))
    emit(study + "_module_coverage", rows, build)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__:
        raise SystemExit("Enable assertions")
    if len(args) == 3 and args[0] == "--strata":
        data = [strata(uid, Path(args[1]), Path(args[2])) for uid in UIDS]
        verify(data)
        use(FILE, data)
        release(None)
    elif len(args) in (1, 2) and args[1:] in ([], ["--build"]):
        release((args[0], len(args) == 2))
    else:
        raise SystemExit("Use --strata STAGING TYPE_DIRECTORY or STUDY [--build]")
