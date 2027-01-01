"""Recompute a complete follow-up group under the original score definition."""
from __future__ import annotations

from pathlib import Path
import sys

from scripts.s3 import study_launch
from scripts.v31 import s3_contrasts, s3_post, s3_profiles, s3_results, s3_tables
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.s3_solve import filename
from scripts.v31.s3_sources import PANEL


def expected(tag, uid, mode):
    assert uid in s3_tables.UIDS and mode in s3_tables.MODES
    return [(a, k) for u, m, a, k in study_launch.selected(tag).values() if (u, m) == (uid, mode)]


def check(tag, group):
    uid, mode = group["uid"], group["mode"]
    wanted = expected(tag, uid, mode)
    assert [(r["label"], r["k"]) for r in group["arms"]] == wanted
    assert len({r["receipt"] for r in group["arms"]}) == len(wanted)
    if tag == "s6b":
        s3_tables.check(group)
        return
    assert tag == "s6a" and "critical" not in group and "priority" not in group
    s3_results.verify_group(group)
    views = {"All", "Production"} if mode == "full" else {"Production"}
    assert all(set(r["views"]) == views for r in group["arms"])
    present = {a for a, k in wanted}
    pairs = [(l, r) for l, r in s3_contrasts.COMPARISONS if {l, r} <= present]
    assert pairs == [(x["left"], x["right"]) for x in group["contrasts"]]


def paired(base, tag, uid, mode, folder):
    wanted = expected(tag, uid, mode)
    proof = [filename(base, tag + "_proof", mode, uid, a, k) for a, k in wanted]
    assert set(proof[0].parent.glob("*.json")) == set(proof)
    prior = [digest(s3_tables.read(p)) for p in proof]
    # --verify mode recalculates both graph and type layers. fp_prepare.use
    # refuses to overwrite any existing score that disagrees.
    s3_post.panel(base, tag, folder, uid, mode, verify=True)
    if uid in PANEL and tag == "s6b":
        spec = s3_profiles.profile(base, uid, tag, mode)
        s3_profiles.audit(spec)
        use(base / tag / mode / f"critical_{uid}.json", spec)
    group = s3_contrasts.collect(base, tag, uid, mode, partial=tag == "s6a")
    check(tag, group)
    assert [digest(r) for r in group["arms"]] == prior
    use(s3_tables.release(base, tag, uid, mode), group)
    print(tag, uid, mode, "verified", len(wanted), digest(group), flush=True)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 5 or sys.argv[2] not in study_launch.STUDIES:
        raise ValueError("Use STAGING STUDY TYPE_FOLDER UID:MODE ...")
    for task in sys.argv[4:]:
        number, build = task.split(":")
        paired(Path(sys.argv[1]), sys.argv[2], int(number), build, Path(sys.argv[3]))
