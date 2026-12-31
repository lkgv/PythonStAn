"""Causal pairing checks and physical-site differences for an already solved project."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.fp_matrix import MAIN
from scripts.v31.fp_pairs import fidelity
from scripts.v31.fp_prepare import use
from scripts.v31.s3_design import matrix
from scripts.v31.s3_graph import changes
from scripts.v31.s3_profiles import audit, compare
from scripts.v31.s3_schedule import CAPS
from scripts.v31.s3_solve import SCHEDULERS, filename
from scripts.v31.s3_sources import PANEL

COMPARISONS = (
    ("B", "U"), ("U", "P0"), ("P0", "L"), ("P0", "C0"), ("L", "CL"), ("C0", "CL"),
    ("-O", "L"), ("-A", "L"), ("NoV", "-V"), ("-V", "L"), ("NoV", "L"), ("Shared", "L"),
    ("Uniform", "-A"), ("Uniform", "L"), ("L", "Scan"),
)


def check_proposals(records):
    original = {k: data for k, data in records.items() if k in MAIN}
    fidelity(original)
    if "NoV" in records and "-V" in records:
        off, on = records["NoV"], records["-V"]
        assert not off["stage_one"] and on["stage_one"]
        assert not off["queries"] and not on["queries"]
        for field in ("selection_sha256", "roles_sha256"):
            assert off[field] == on[field]
    if "L" in records:
        _aligned_queries(records)


def _aligned_queries(records):
    for label in records.keys() & {"Shared", "Uniform", "-A", "Scan", "-V", "NoV"}:
        r, model = records[label], records["L"]
        assert r["selection_sha256"] == model["selection_sha256"]
        if label not in ("-A", "Uniform"):
            assert r["roles_sha256"] == model["roles_sha256"]
        if label == "Scan":
            assert r["offered_queries_sha256"] == model["queries_sha256"]
            assert r["queries"] == [q for q in model["queries"] if q[1] != "PropertyInvocation"]
        elif label not in ("-V", "NoV"):
            assert r["queries_sha256"] == model["queries_sha256"]


def difference(left, right, old, new):
    pair = {}
    for view in left["views"]:
        a, b = left["views"][view], right["views"][view]
        assert a["sites"]["layout"] == b["sites"]["layout"]
        observed = changes(old, new, old["uid"], view)
        assert len(a["sites"]["mono"]) + observed["counts"]["mono_gain"] == (
            len(b["sites"]["mono"]) + observed["counts"]["mono_loss"])
        pair[view] = dict(observed["counts"], changed=len(observed["sites"]),
                          changed_digest=digest(observed["sites"]))
    return pair


def track_a(spec, data, arms):
    schedule = {}
    audit(spec)
    for label in SCHEDULERS:
        group = {}
        prior = []
        for cap in CAPS:
            if (label, cap) not in arms:
                continue
            row = data[label, cap]
            assert row["signatures"]["selection_plan"] == data["L", 200]["signatures"]["selection_plan"]
            assert row["signatures"]["queries_plan"] == data["L", 200]["signatures"]["queries_plan"]
            planned = row["execution"]["schedule"]["plan"]
            assert planned[:len(prior)] == prior
            prior = planned
            group[str(cap)] = compare(spec, row)
        schedule[label] = group
    return schedule


def read(path):
    return json.loads(path.read_bytes())


def gather(base, tag, uid, mode, partial):
    wanted = [(a, k) for u, m, a, k in matrix() if u == uid and m == mode]
    assert len(wanted) >= 10
    paths = {(a, k): filename(base, tag + "_proof", mode, uid, a, k) for a, k in wanted}
    data = {key: read(path) for key, path in paths.items() if path.is_file()}
    assert data and (partial or data.keys() == paths.keys())
    return data


def verify_data(data, cache):
    records = {a: cache(a, k) for a, k in data if k == 200}
    check_proposals(records)
    assert len({r["coordinate_order"] for r in data.values()}) == 1
    assert len({r["label_order"] for r in data.values()}) == 1
    for key, r in data.items():
        item = records[key[0]] if key[1] == 200 else cache(*key)
        assert digest(item) == r["receipt"] and item["source_sha256"] == r["inputs"]
    return records


def collect(base, tag, uid, mode, partial=False):
    def actual(arm, k):
        return read(filename(base, tag, mode, uid, arm, k))

    data = gather(base, tag, uid, mode, partial)
    cache = lru_cache(maxsize=4)(actual)
    result = paired(data, verify_data(data, cache))
    profile = base / tag / mode / f"critical_{uid}.json"
    if uid in PANEL and not partial:
        spec = read(profile)
        result.update(critical=spec, priority=track_a(spec, data, set(data)))
    return dict(uid=uid, mode=mode, arms=list(data.values()), **result)


def paired(data, records):
    comparisons = []
    for left, right in COMPARISONS:
        if left not in records or right not in records:
            continue
        one, two = records[left], records[right]
        checks = ("source_sha256", "selection_sha256", "queries_sha256", "roles_sha256",
                  "attempts", "admissions")
        equal = {key: one.get(key) == two.get(key) for key in checks}
        comparison = difference(data[left, 200], data[right, 200], one, two)
        comparisons.append(dict(left=left, right=right, equal=equal, changes=comparison))
    return dict(contrasts=comparisons)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (5, 6):
        raise SystemExit("Use STAGING TAG UID MODE [--partial]")
    home, tag = Path(sys.argv[1]), sys.argv[2]
    uid, mode = int(sys.argv[3]), sys.argv[4]
    trial = sys.argv[5:] == ["--partial"]
    assert trial or not sys.argv[5:]
    report = collect(home, tag, uid, mode, trial)
    if not trial:
        use(home / (tag + "_pairs") / mode / f"{uid}.json", report)
    print(uid, mode, len(report["arms"]), len(report["contrasts"]), digest(report), flush=True)
