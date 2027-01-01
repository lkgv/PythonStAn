"""Account for supplementary cells and reproduce each through both score passes.

The primary B receipt is read-only. Adjudication starts only on completed
jobs and never supplies data to an analysis worker.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import (
    bridge,
    claim_evidence,
    study_raw,
    support,
    trial_binding,
    trial_matrix as matrix,
    trial_plan,
)
from scripts.v31 import fp_policy, s3_post, s3_results, s3_tables
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_extract import identities
from scripts.v31.s3_freeze import checksum
from scripts.v31.s3_solve import filename
from scripts.v31.s3_tables import read
from scripts.v31.s3_type_scores import reference


def groups(tag):
    plan = matrix.selected(tag)
    return list(dict.fromkeys((u, mode) for u, mode, _, _ in plan.values()))


def labels(tag):
    return ("L", "Scan") if tag == "s6d" else ("L",)


def dest(tag, uid, mode):
    assert (uid, mode) in groups(tag)
    return PUB / f"scale3_{tag}_{mode}_{uid}.json"


def confirm(left, right):
    assert (left["uid"], left["mode"], left["k"]) == (right["uid"], right["mode"], 200)
    assert left["label"] == "L" and right["label"] in ("L", "Scan")
    assert all(
        left["signatures"][k] == right["signatures"][k] for k in ("roles_plan", "selection_plan")
    )
    assert len(list(bridge.matched(left, right))) == len(left["views"])


def queries(base, tag, uid, arm, raw):
    tasks, votes = matrix.ballots(base, tag, uid, True)
    original = matrix.s3_decisions.tasks(base, uid, True)
    assert tasks == original[0]

    def make(records):
        ballots, offers, queries = fp_policy.proposals("L", tasks, records)
        return (
            ballots,
            offers,
            [[q.scope, q.kind.value, q.subject, list(q.members)] for q in queries],
        )

    ballot, seeds, wanted = make(votes)
    prior, old_seeds, old = make(original[1])
    assert ballot == prior and seeds == old_seeds

    def ordinary(ops):
        return [v for v in ops if v[1] != claim_evidence.KIND]

    assert ordinary(wanted) == ordinary(old)
    if tag == "s6d":
        assert old == wanted
    if arm == "Scan":
        assert raw["offered_queries_sha256"] == digest(wanted) and raw["exhaustive_property"]
        wanted = ordinary(wanted)
    assert raw["queries"] == wanted and raw["queries_sha256"] == digest(wanted)
    return dict(
        ordinary=digest(ordinary(wanted)),
        offers=digest(wanted),
        counts=dict(Counter(r[1] for r in wanted)),
        seeds=digest(seeds),
        ballot=digest(ballot),
    )


def job(base, tag, row, expected):
    name = f"{row['uid']}_{row['mode']}_{row['label']}_{row['k']}"
    logs = [read(p) for p in (base / (tag + "_execution")).glob(name + ".*.json")]
    (ok,) = [record for record in logs if record["status"] == 0]
    assert ok["sha256"] == expected
    assert ok["label"] == name.replace("_", ":")
    return [dict(r) for r in sorted(logs, key=lambda v: v["start"])]


def score(base, tag, folder, uid, mode, verify):
    assert (uid, mode) in groups(tag)
    for m in set(("full", mode)):
        matrix.baseline(base, tag, uid, m)
    names = labels(tag)
    paths = {k: filename(base, tag, mode, uid, k, 200) for k in ("B", *names)}
    assert set(paths["B"].parent.glob("*.json")) == set(paths.values())
    proofs = {k: filename(base, tag + "_proof", mode, uid, k, 200) for k in paths}
    if verify:
        first = {k: digest(read(p)) for k, p in proofs.items()}
    # Score with precisely the same registered project panel as the worker.
    # In particular, Scan is defined on the six development projects too.
    with matrix.expanded(tag):
        s3_post.panel(base, tag, folder, uid, mode, verify)
    results = {k: read(p) for k, p in proofs.items()}
    original = read(filename(base, "s6c_proof", mode, uid, "B", 200))
    assert original == results["B"]
    if not verify:
        return
    assert first == {k: digest(r) for k, r in results.items()}
    del results["B"]
    full = read(filename(base, tag, "full", uid, "B", 200))["projection"]["shape"]
    shape = full if mode == "full" else read(paths["B"])["projection"]["shape"]
    obs = reference(base, uid, mode, full["mro"], folder)
    mapping = identities(obs["trace"]["both"])
    bundles = []
    for label in names:
        row = results[label]
        raw = read(paths[label])
        proof = study_raw.sample(raw, row, shape, obs)
        dispatch = list(support.extract(row, raw, mapping, obs["expression"]))
        file = checksum(paths[label])
        query = queries(base, tag, uid, label, raw)
        search = read(base / (tag + "_search") / f"{uid}_{mode}_{label}_200.json")
        assert search["file"] == file
        logs = job(base, tag, row, file)
        extra = {}
        if tag in matrix.OFFLINE:
            extra["binding"] = trial_binding.encode(base, tag, row, raw, search)
        bundles.append(
            dict(
                row=row,
                file=file,
                flags=proof,
                dispatch=dispatch,
                query=query,
                search=search,
                execution=logs,
                independent=first[label],
                **extra,
            )
        )
    report = dict(uid=uid, mode=mode, tag=tag, original=digest(original), variants=bundles)
    validate(report, original)
    use(s3_tables.release(base, tag, uid, mode), report)
    print(tag, uid, mode, "verified", len(names), digest(report), flush=True)


def validate(info, original):
    uid, mode, tag = info["uid"], info["mode"], info["tag"]
    assert (uid, mode) in groups(tag) and info["original"] == digest(original)
    arms = [b["row"] for b in info["variants"]]
    assert [r["label"] for r in arms] == list(labels(tag))
    s3_results.verify_group(dict(uid=uid, mode=mode, arms=[original, *arms]))
    for bundle in info["variants"]:
        row, flags = bundle["row"], bundle["flags"]
        assert digest(row) == bundle["independent"]
        assert flags["receipt"] == row["receipt"]
        assert bundle["query"]["counts"] == row["execution"]["queries"]
        assert bundle["query"]["offers"] == row["signatures"]["queries_plan"]
        (done,) = [job for job in bundle["execution"] if not job["status"]]
        assert done["sha256"] == bundle["file"] == bundle["search"]["file"]
        if tag in matrix.OFFLINE:
            trial_binding.validate(tag, row, bundle["search"], bundle["binding"])
        else:
            assert "binding" not in bundle
        site = bundle["dispatch"]
        assert [support.signature(s) for s in site] == row["execution"]["proof"]["linked"]
        for view in row["views"]:
            visible = [f for f in flags["rows"] if view == "All" or f["production"]]
            study_raw.verify_sample(visible, row["views"][view])
            support.validate(row, view, support.viewable(row, view, site))


def collect(tag, base=None):
    trial_plan.verify(tag)
    for uid, mode in groups(tag):
        path = dest(tag, uid, mode)
        if base:
            use(path, read(s3_tables.release(base, tag, uid, mode)))
        info = read(path)
        assert (info["tag"], info["uid"], info["mode"]) == (tag, uid, mode)
        c = read(PUB / f"scale3_s6c_{mode}_{uid}.json")
        baseline = {r["label"]: r for r in c["arms"]}
        validate(info, baseline["B"])
        for b in info["variants"]:
            r = b["row"]
            confirm(baseline["L"], r)
            if tag == "s6d":
                assert (
                    r["signatures"]["queries_plan"]
                    == baseline[r["label"]]["signatures"]["queries_plan"]
                )
        yield info


if __name__ == "__main__":
    operation, tag, *params = sys.argv[1:]
    if not __debug__ or tag not in matrix.TAGS:
        raise ValueError("Run a signed trial with assertions")
    if operation in ("--score", "--verify"):
        staging, directory, *cases = params
        assert cases and len(set(cases)) == len(cases)
        for case in cases:
            uid, mode = case.split(":")
            score(Path(staging), tag, Path(directory), int(uid), mode, operation == "--verify")
    elif operation in ("--build", "--check"):
        assert len(params) == (operation == "--build")
        data = list(collect(tag, Path(params[0]) if params else None))
        print(tag, len(data), digest(data))
    else:
        raise ValueError(
            "Use --score or --verify TAG STAGING TYPE_DIRECTORY UID:MODE..., "
            "--build TAG STAGING or --check TAG"
        )
