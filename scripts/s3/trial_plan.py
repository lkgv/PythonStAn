"""Commit to the same 9 × 2 cells for both live proposal sources and deterministic D controls."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys

from scripts.s3 import trial_matrix as trial, live_ledger, feedback_ledger, study_launch
from scripts.s3.sprint_plan import DESIGN
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import checksum
from scripts.v31.s3_solve import filename

read = trial.read


def path(tag):
    assert tag in trial.TAGS
    return PUB/f"scale3_{tag}_trial.json"


def origin(tag):
    if tag in trial.OFFLINE:
        return PUB/"scale3_s6d_design.json"
    return DESIGN


def source(tag):
    kind = trial.SOURCES[tag]
    if kind == "cached":
        return PUB/"scale3_decision_log.json", None
    if kind == "omit":
        return PUB/"scale3_request_lock.json", None
    if kind == "first":
        return live_ledger.CHOICES, live_ledger.PRIVATE
    if kind == "rank":
        return feedback_ledger.CHOICES, feedback_ledger.STATIC
    assert kind == "feedback"
    return feedback_ledger.CHOICES, feedback_ledger.PRIVATE


def patch_for(tag, base, uid, data):
    rows = read(base/"plans"/f"requests-{uid}.json")["rows"]
    expected = {r["request"] for r in rows if r.get("task",{}).get("kind") == "PropertyInvocation"}
    if tag == "s6d":
        return {}
    if tag == "s6dn":
        return {key:dict(members=[], reason="abstain") for key in expected}
    votes = data["groups"][str(uid)]
    assert set(votes) == expected
    return {key:dict(reason=v["reason"], members=v["members"]) for key, v in votes.items()}


def adapters(tag):
    if tag in trial.OFFLINE:
        from scripts.s3 import demand_overlay
        return demand_overlay.adapters()
    return trial.adapters()


def common(tag):
    control = read(DESIGN)
    engine = read(origin(tag))
    assert control["study"] == "s6c" and engine["study"] == ("s6d" if tag in trial.OFFLINE else "s6c")
    return dict(study=tag, protocol=trial.SOURCES[tag], control=digest(control),
                source_design=checksum(origin(tag)), inputs=control["inputs"], sources=engine["sources"],
                decision_input=checksum(source(tag)[0]), adapters=adapters(tag),
                treatments=trial.selected(tag), api_calls=0, budget=0, ordinary_k=200,
                prior_answers=control["answers"], prior_requests=control["request_lock"])


def verify(tag):
    info = read(path(tag))
    for k, v in common(tag).items():
        assert digest(info[k]) == digest(v)
    assert set(info["votes"]) == set(info["inputs"])
    assert all(len(h) == 64 for h in info["votes"].values())
    assert sum(info["counts"].values()) == (0 if tag == "s6d" else 1070)
    assert len(info["treatments"]) == {"s6d":36, "s6dn":9, "s6dr":9}.get(tag,18)
    print(tag, len(info["treatments"]), info["counts"], digest(info))
    return info


def freeze(tag, base, tree):
    prior = read(base/"s6c/calibration.json")
    assert prior == read(DESIGN)
    pack, file = source(tag)
    data = read(file) if file else None
    if file:
        seal = "static" if tag == "s6dr" else "sealed"
        assert digest(data) == read(pack)[seal]
    spec = common(tag)
    dest = base/tag
    assert not list(dest.glob("*/*/L_200.json"))
    assert all(checksum(tree/"scripts/s3"/k) == v for k, v in spec["adapters"].items())
    sources = read(base/"s6c/source.json" if tag not in trial.OFFLINE else base/"s6dbuild/source.json")
    assert digest(sources) == spec["sources"]
    assert all(checksum(tree/k) == v for k, v in sources.items())
    use(dest/"source.json", sources)
    use(dest/"matrix.json", spec["treatments"])
    amounts, hashes = Counter(), {}
    for uid in trial.main.IDS:
        assert study_launch.files(base, uid) == spec["inputs"][str(uid)]
        patch = patch_for(tag, base, uid, data)
        use(dest/"offers"/f"{uid}.json", patch)
        hashes[str(uid)] = digest(patch)
        amounts.update(r["reason"] for r in patch.values())
        rows, old = trial.s3_decisions.tasks(base, uid, True)
        if tag != "s6d":
            updated = trial.overlay(rows, old, patch)
            for r in rows:
                if r.get("task",{}).get("kind") != "PropertyInvocation":
                    assert updated[r["request"]] == old[r["request"]]
    spec.update(votes=hashes, counts=dict(amounts))
    use(dest/"calibration.json", spec)
    use(path(tag), spec)
    sig = dest/"signature"
    if not sig.exists():
        sig.write_text(digest(spec)+"\n")
    assert digest(spec) == sig.read_text().strip() == digest(verify(tag))


def controls(base, tag):
    info = verify(tag)
    assert info == read(base/tag/"calibration.json")
    done = []
    for uid, mode in sorted({(u,m) for u,m,_,_ in trial.selected(tag).values()}):
        path = filename(base, "s6c", mode, uid, "B", 200)
        logs = list((base/"s6c_execution").glob(f"{uid}_{mode}_B_200.*.json"))
        if not path.is_file() or not logs:
            continue
        ok, = (read(p) for p in logs if read(p)["status"] == 0)
        assert ok["sha256"] == checksum(path)
        dest = filename(base, tag, mode, uid, "B", 200)
        if not dest.exists():
            dest.parent.mkdir(exist_ok=True, parents=True)
            with dest.open("xb") as f:
                f.write(path.read_bytes())
        assert path.read_bytes() == dest.read_bytes()
        done.append(f"{uid}:{mode}")
    print(tag, len(done), "linked C baselines", *done)


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Run with assertions")
    args = sys.argv[1:]
    if len(args) == 4 and args[0] == "--freeze":
        freeze(args[1], Path(args[2]), Path(args[3]))
    elif len(args) == 3 and args[0] == "--controls":
        controls(Path(args[2]), args[1])
    else:
        assert args and set(args) <= set(trial.TAGS)
        for key in args:
            verify(key)
