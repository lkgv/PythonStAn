"""Score the bounded offline sprint with the same type and graph adapters.

The additional Scan baseline is byte-identical to Study B. Its controls keep
their original proofs. Study C includes six arms in both builds of each project.
"""
from __future__ import annotations

from pathlib import Path
import sys

from scripts.s3 import sprint_matrix as matrix, study_raw
from scripts.v31 import s3_contrasts, s3_post, s3_results, s3_tables
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_solve import filename
from scripts.v31.s3_tables import DEV, MODES, UIDS, read


def projects(tag):
    assert tag in matrix.TAGS
    return DEV if tag == "s6bx" else UIDS


def check(tag, data):
    uid, mode = data["uid"], data["mode"]
    assert uid in projects(tag) and mode in MODES
    assert [(r["label"], r["k"]) for r in data["arms"]] == [(a, 200) for a in study_raw.LADDER]
    assert len({r["receipt"] for r in data["arms"]}) == len(study_raw.LADDER)
    s3_results.verify_group(data)
    names = [(a, b) for a, b in s3_contrasts.COMPARISONS if {a, b} <= set(study_raw.LADDER)]
    assert [(r["left"], r["right"]) for r in data["contrasts"]] == names
    expected = {"Production", "All"} if mode == "full" else {"Production"}
    assert all(set(item["views"]) == expected for item in data["arms"])
    return data


def path(tag, uid, mode):
    assert uid in projects(tag) and mode in MODES
    return PUB / f"scale3_{tag}_{mode}_{uid}.json"


def join(base, tag, uid, mode):
    def src(arm):
        return "s6b" if tag == "s6bx" and arm != "Scan" else tag

    def actual(arm, k):
        return read(filename(base, src(arm), mode, uid, arm, k))

    data = {(a, 200): read(filename(base, src(a) + "_proof", mode, uid, a, 200))
            for a in study_raw.LADDER}
    if tag == "s6bx":
        assert read(filename(base, "s6bx_proof", mode, uid, "B", 200)) == data["B", 200]
    records = s3_contrasts.verify_data(data, actual)
    comparison = s3_contrasts.paired(data, records)
    group = dict(uid=uid, mode=mode, arms=list(data.values()), **comparison)
    return check(tag, group)


def evidence(base, tag, folder, uid, mode, verify):
    assert uid in projects(tag) and mode in MODES
    for build in ("full", mode):
        matrix.baseline(base, tag, uid, build)
    with matrix.expanded(tag):
        if not verify:
            s3_post.panel(base, tag, folder, uid, mode)
            return
        labels = ("B", "Scan") if tag == "s6bx" else study_raw.LADDER
        proofs = [filename(base, tag + "_proof", mode, uid, a, 200) for a in labels]
        assert set(proofs[0].parent.glob("*.json")) == set(proofs)
        prior = [digest(read(p)) for p in proofs]
        s3_post.panel(base, tag, folder, uid, mode, verify=True)
        assert prior == [digest(read(p)) for p in proofs]
        result = join(base, tag, uid, mode)
        use(s3_tables.release(base, tag, uid, mode), result)
        print(tag, uid, mode, "verified", len(labels), digest(result), flush=True)


def collect(tag, base=None):
    for uid in projects(tag):
        for mode in MODES:
            file = path(tag, uid, mode)
            if base:
                use(file, read(s3_tables.release(base, tag, uid, mode)))
            group = check(tag, read(file))
            assert uid == group["uid"] and mode == group["mode"]
            if tag == "s6bx":
                control = read(PUB / f"scale3_s6b_{mode}_{uid}.json")
                wanted = [arm for arm in control["arms"] if arm["k"] == 200]
                for rec in group["arms"]:
                    assert rec["label"] == "Scan" or rec in wanted
            yield group


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Run with assertions")
    op, study, *args = sys.argv[1:]
    assert study in matrix.TAGS
    if op in ("--verify", "--score"):
        root, folder, *tasks = args
        assert tasks and len(set(tasks)) == len(tasks)
        for task in tasks:
            uid, mode = task.split(":")
            evidence(Path(root), study, Path(folder), int(uid), mode, op == "--verify")
    elif op in ("--build", "--check"):
        assert len(args) == (op == "--build")
        data = list(collect(study, Path(args[0]) if args else None))
        print(study, len(data), "pairs", digest(data))
    else:
        raise ValueError("Use --score or --verify TAG STAGING TYPES UID:MODE... or --check TAG or --build TAG STAGING")
