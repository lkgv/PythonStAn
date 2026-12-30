"""Score the frozen model replies against the independent structural cases."""

from __future__ import annotations

import json
from hashlib import sha256

from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import fingerprint
from scripts.v31.provider import MODEL, PRIVATE, canonical
from scripts.v31.registry_lock import prepare
from scripts.v31.registry_source import consume

from pythonstan.clients_and_eval.registry_lookup_v31 import decode
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.registry_proposals_v31 import parse


def collapse(cases):
    """Retrospective proposer ablation. Always check its output as a new proposal."""
    if not 2 <= len(cases) <= 16:
        return cases
    parsed = []
    for case in cases:
        row = decode(case)
        if row is None or not row[0]:
            return cases
        parsed.append(row)
    if (
        len({path for path, _ in parsed}) != len(parsed)
        or len({fields for _, fields in parsed}) != 1
    ):
        return cases
    return [dict(when=[], fields=[list(x) for x in parsed[0][1]])]


def receipts(plan, root):
    repeated, jobs = prepare(root)
    assert repeated == plan
    previous = json.loads((PRIVATE / "registry.json").read_text())
    assert previous == jobs
    replies = json.loads((PRIVATE / "registry.responses.json").read_text())
    lookup = {}
    for job, r in zip(jobs, replies, strict=True):
        h = sha256((MODEL + canonical(job)).encode()).hexdigest()
        assert h == r["request_sha256"] and r["from_real_api"] == 1 and h not in lookup
        lookup[h] = r
    return lookup


def field_match(cases, control):
    expected = {tuple(sorted(map(tuple, c["fields"]))) for c in control["cases"]}
    forms = [decode(raw) for raw in cases]
    valid = [x for x in forms if x is not None]
    return dict(
        well_formed=len(valid),
        fields_match=sum(fields in expected for _, fields in valid),
        field_hashes=[fingerprint(fields) for _, fields in valid],
        paths=[
            list(path)
            for path, _ in valid
            if all(
                len(x) <= 40 and x[:-1].replace(".", "").isdigit() and x[-1:] in ("+", "-")
                for x in path
            )
        ],
    )


def evaluate(lens, request, reference, response):
    name = request["scope"]
    cases = parse(response)
    merged = collapse(cases)
    primary = consume(lens, name, cases)
    repeat = consume(lens, name, merged) if cases != merged else primary
    info = field_match(cases, reference)
    return dict(
        status=response["status"],
        request=request["request"],
        choices=len(cases),
        merged=merged != cases,
        primary=primary,
        recheck=repeat,
        **info,
    )


def gather(root, plan, proof):
    index = receipts(plan, root)
    data = {}
    for uid in DEV:
        k = str(uid)
        lens = Lens(root / k)
        group = plan["projects"][k]
        assert group["source"] == lens.digest
        results = {}
        for task in group["items"]:
            name = task["scope"]
            response = index.pop(task["request"])
            results[name] = evaluate(lens, task, proof[k][name], response)
        data[k] = results
        print(NAMES[uid], "checked", len(results), "responses", flush=True)
    assert not index
    return data
