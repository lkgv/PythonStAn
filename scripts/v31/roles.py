"""Public masked production input only. Blind role decisions can only select transfer policies."""

import json
import sys
from collections import Counter

from scripts.v31.native import ART, DEV, ROOT, is_test, write
from scripts.v31.provider import PRIVATE

from pythonstan.untrusted_llm.schedule_v3 import decode_roles, role_jobs, tickets


def build():
    jobs = []
    index = []
    for uid in DEV:
        root = ROOT / f"runs/v31/masked/{uid}"
        plan = [r for r in tickets(root) if not is_test(r.scope)]
        seen = set()
        for i, (block, ms) in enumerate(role_jobs(plan, limit=60)):
            for r in block:
                if r.scope in seen:
                    raise ValueError("Ambiguous scope " + r.scope)
                seen.add(r.scope)
            jobs.append(
                dict(label=f"roles.{uid}.{i}", messages=ms, thinking=False, max_tokens=1300)
            )
            index.append((uid, block))
    return jobs, index


def main():
    jobs, index = build()
    path = PRIVATE / "roles.json"
    if sys.argv[1] == "prepare":
        for j in jobs:
            assert len(json.dumps(j, ensure_ascii=False).encode()) < 48000
        write(path, jobs)
        print(len(jobs), sum(len(b) for _, b in index))
    else:
        if jobs != json.loads(path.read_text()):
            raise ValueError("Changed tickets")
        answers = json.loads((PRIVATE / "roles.responses.json").read_text())
        out = {str(u): {} for u in DEV}
        count = Counter()
        audit = []
        for r, (uid, group) in zip(answers, index, strict=True):
            picks = decode_roles(r["content"], group) if r["status"] == "ok" else {}
            for item in group:
                v = picks.get(item.scope)
                if v is not None:
                    out[str(uid)][item.scope] = v
                    count["admitted"] += 1
                    count["same"] += int(v == item.role)
                    count[v] += 1
                count["tickets"] += 1
                audit.append(
                    dict(
                        uid=uid,
                        scope=item.scope,
                        static=item.role,
                        model=v,
                        request=r["request_sha256"],
                    )
                )
        write(ART / "stage2/role_decisions.json", out)
        write(ART / "stage2/role_audit.json", dict(counts=count, rows=audit))
        print(count)


if __name__ == "__main__":
    main()
