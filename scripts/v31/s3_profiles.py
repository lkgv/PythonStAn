"""Measure scheduling against two shared definitions of a critical scope."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys

from scripts.v31 import fp_policy
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.s3_decisions import tasks
from scripts.v31.s3_directory import get
from scripts.v31.s3_schedule import CAPS, counts, role, select
from scripts.v31.s3_solve import SCHEDULERS, filename
from scripts.v31.s3_sources import PANEL

CRITICAL = ("router", "builder")


def profile(base, uid, tag, mode):
    assert uid in PANEL
    d = get(base, uid)
    rows, votes = tasks(base, uid, True)
    b = json.loads(filename(base, tag, mode, uid, "B", 200).read_bytes())
    universe = b["projection"]["universe"]
    descriptors = universe["items"]
    data = {}
    for arm in SCHEDULERS:
        if arm == "Uniform":
            roles, labels = {}, []
        else:
            ballots = fp_policy.proposals(arm, rows, votes)[0]
            policy, _, labels = fp_policy.roles(d, ballots)
            roles = policy.roles
        at = [role(roles, entry[2]) for entry in descriptors]
        critical = [k for k, r in enumerate(at) if r in CRITICAL]
        data[arm] = dict(digest=digest(labels), mix=counts(descriptors, range(len(descriptors)), roles),
                         critical=critical, roles=at, selection=select(universe, max(CAPS), roles))
    scopes = [entry[0] for entry in descriptors]
    return dict(uid=uid, source=b["source_sha256"], ordered=universe["ordered"],
                scopes=scopes, profiles=data)


def audit(spec):
    for name, p in spec["profiles"].items():
        assert name in SCHEDULERS and len(p["roles"]) == len(spec["scopes"])
        assert Counter(p["roles"]) == p["mix"]
        assert p["critical"] == [k for k, label in enumerate(p["roles"]) if label in CRITICAL]
        assert len(set(p["selection"])) == len(p["selection"]) == min(max(CAPS), len(p["roles"]))
    assert set(spec["profiles"]) == set(SCHEDULERS)


def compare(spec, row):
    assert row["uid"] == spec["uid"] and row["inputs"] == spec["source"]
    attrs = row["execution"]["schedule"]
    view = spec["profiles"][row["label"]]
    assert attrs["ordered"] == spec["ordered"]
    assert row["signatures"]["roles_plan"] == view["digest"]
    assert attrs["plan"] == view["selection"][:row["k"]]
    visited = set(attrs["visits"])
    assert Counter(view["roles"][i] for i in visited) == attrs["visited_roles"]
    return active(spec, visited, set(attrs["interpreted"]))


def active(spec, visited, interpreted):
    scopes = spec["scopes"]
    assert interpreted <= visited
    results = {}
    for name, label in (("-A", "static"), ("L", "model")):
        selected = set(spec["profiles"][name]["critical"])
        pending = selected - visited
        unopened = {scopes[i] for i in pending} - {scopes[i] for i in selected & visited}
        results.update({label + "_available": len(selected),
                        label + "_deferred": len(pending),
                        label + "_seen": len(selected & visited),
                        label + "_interpreted": len(selected & interpreted),
                        label + "_scopes": len({scopes[i] for i in selected}),
                        label + "_unvisited_scopes": len(unopened)})
    return results


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 4:
        raise SystemExit("Use STAGING TAG PANEL_UID...")
    home, name = Path(sys.argv[1]), sys.argv[2]
    for key in sys.argv[3:]:
        for mode in ("full", "library"):
            if not filename(home, name, mode, int(key), "B", 200).exists():
                continue
            info = profile(home, int(key), name, mode)
            audit(info)
            use(home / name / mode / f"critical_{key}.json", info)
            print(key, mode, {k: len(v["critical"]) for k, v in info["profiles"].items()}, flush=True)
