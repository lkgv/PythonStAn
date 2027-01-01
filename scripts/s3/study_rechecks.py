"""Match the complete log of each independent recomputation to the released group."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import sys

from scripts.s3 import rechecks, study_pairs, study_results
from scripts.s3.study_launch import STUDIES
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import MODES, UIDS, read


def transcript(tag, group):
    study_pairs.check(tag, group)
    uid, mode = group["uid"], group["mode"]
    text = []
    for r in sorted(group["arms"], key=lambda v: f'{v["label"]}_{v["k"]}.json'):
        assert (uid, mode) == (r["uid"], r["mode"])
        values = r["views"]["Production"]["values"]
        parts = [uid, mode, r["label"], r["k"], *(values[k] for k in rechecks.FIELDS)]
        text.append(" ".join(map(str, parts)))
    text.append(f"{tag} {uid} {mode} verified {len(text)} {digest(group)}")
    return "\n".join(text) + "\n"


def join(log, texts):
    lines = log.splitlines(keepends=True)
    out, start = [], 0
    for pos, line in enumerate(lines):
        words = line.split()
        if len(words) != 6 or words[3] != "verified":
            continue
        uid, mode = int(words[1]), words[2]
        key = f"{uid}:{mode}"
        assert key in texts and key not in out
        assert "".join(lines[start:pos+1]) == texts[key]
        start = pos + 1
        out.append(key)
    assert start == len(lines) and out
    return out


def signature(order, texts):
    text = "".join(texts[k] for k in order)
    return dict(order=order, sha256=sha256(text.encode()).hexdigest(), rows=text.count("\n") - len(order))


def observations(logs, texts):
    seen = set()
    for log in logs:
        seq = join(log.decode(), texts)
        assert not seen.intersection(seq)
        seen.update(seq)
        rec = signature(seq, texts)
        assert rec["sha256"] == sha256(log).hexdigest()
        yield rec
    assert seen == texts.keys()


def release(tag, logs):
    path = PUB / f"scale3_{tag}_rescore.json"
    groups = {f"{u}:{m}": read(study_results.path(tag, u, m)) for u in UIDS for m in MODES}
    texts = {key: transcript(tag, g) for key, g in groups.items()}
    if logs:
        records = list(observations((p.read_bytes() for p in logs), texts))
        use(path, sorted(records, key=lambda r: r["order"]))
    stored = read(path)
    want = [signature(row["order"], texts) for row in stored]
    assert stored == sorted(want, key=lambda r: r["order"])
    assert sorted(k for r in stored for k in r["order"]) == sorted(texts)
    count = sum(item["rows"] for item in stored)
    assert count == (66 if tag == "s6a" else 286)
    print(tag, len(stored), "logs covering all", count, "production scores and", len(groups), "group digests")


if __name__ == "__main__":
    a = sys.argv[1:]
    if not __debug__ or not a or a[0] not in STUDIES or (len(a) > 1 and (a[1] != "--build" or len(a) < 3)):
        raise ValueError("Use STUDY [--build LOG ...]")
    release(a[0], list(map(Path, a[2:])))
