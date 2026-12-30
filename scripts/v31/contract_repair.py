"""One counterexample-feedback pass. Selection reads source and deterministic gate errors only."""

import json
import sys
from collections import defaultdict
from dataclasses import asdict

from scripts.v31.contracts import PUB, _native, candidates, compare
from scripts.v31.native import DEV, ROOT, write
from scripts.v31.profile import csv_rows
from scripts.v31.provider import PRIVATE, canonical
from scripts.v31.score_open import responses

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.houdini_v31 import joint
from pythonstan.untrusted_llm.contracts_v31 import decode_result, request


def feedback(index, proposed, receipts):
    failed = defaultdict(list)
    proof = joint(index, proposed)
    for step, c, reason in proof.dropped:
        failed[c.scope].append(dict(clause=asdict(c), round=step, issue=reason))
    for rec in receipts:
        if rec["malformed"]:
            failed[rec["scope"]].append(dict(issue="malformed or incomplete JSON"))
    return proof.survivors, failed


def job(index, scope, issues):
    original = request(index, index.defs[scope])
    hint = (
        "\nOne revision allowed. The verifier reported the following issues. "
        "Give only sound clauses, one simple fact per array, never a list of facts inside one fact. "
        "The returned value itself must be the parameter for an arg clause. "
        "A reference nested inside a tuple does not suffice. Recheck the outer container. "
    )
    original["messages"][1]["content"] += hint + canonical(issues)
    original.update(
        label="repair." + original["label"].split(".")[-1], thinking=False, max_tokens=640
    )
    return original


def gather(uid, index, scheduled, issues, second, records):
    patch = set()
    for scope, why in sorted(issues.items()):
        item = job(index, scope, why)
        scheduled.append(item)
        if second is None:
            continue
        src, answer = second.pop(item["label"])
        assert item == src
        proposals, invalid = decode_result(
            scope, answer["content"] if answer["status"] == "ok" else ""
        )
        records.append(
            dict(
                uid=uid,
                scope=scope,
                issues=why,
                label=item["label"],
                request=answer["request_sha256"],
                status=answer["status"],
                malformed=invalid,
                proposed=[asdict(c) for c in proposals],
            )
        )
        patch.update(proposals)
    return patch


def run(score):
    first = responses("contracts")
    second = responses("repair") if score else None
    scheduled, records, checks, table = [], [], [], []
    for uid in DEV:
        index = Lens(ROOT / f"runs/v31/masked/{uid}")
        receipts = []
        static, proposed = candidates(uid, index, first, receipts)
        survivors, issues = feedback(index, proposed, receipts)
        patch = gather(uid, index, scheduled, issues, second, records)
        print(uid, len(issues), "revisions", flush=True)
        if not score:
            continue
        row, held = compare(uid, index, "repair", set(survivors) | patch, _native(uid), checks)
        row.update(
            additions=len(held - set(survivors)),
            beyond_static=len(held - set(joint(index, static).survivors)),
        )
        table.append(row)
    assert not first and not second
    path = PRIVATE / "repair.json"
    if path.exists() and json.loads(path.read_text()) != scheduled:
        raise ValueError("repair request drift")
    if score:
        write(PUB / "contract_repair.json", dict(receipts=records, proofs=checks))
        csv_rows(PUB / "contract_repair.csv", table)
    else:
        print("requests", len(scheduled))
        write(path, scheduled)


if __name__ == "__main__":
    if sys.argv[1:] not in (["score"], ["prepare"]):
        raise SystemExit("prepare or score")
    run(sys.argv[1] == "score")
