"""Compare label-specific request IDs with provider-visible inference inputs.

Count exact input repeats in the first 1,500 recovered requests. Keep repeats
in every primary result and in expenses. Cache-read tokens and repeated logical
conditions are different concepts. A prospective reuse policy is not simulated.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256

from scripts.v31.cost_audit import parse
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.provider import LEDGER, MODEL, PRIVATE, canonical
from scripts.v31.replay_micro import read
from scripts.v31.trial_tables import store

COUNT = 1500
PREFIX = "7423a87093802a8ebffe516d5a23145658c3cc7335cf6e107bbfd010f8167bf2"
STEM = "repeated_inputs"


def inference(job):
    enabled = job.get("thinking", True)
    return dict(
        model=MODEL,
        max_output_tokens=job["max_tokens"],
        temperature=0.0,
        messages=job["messages"],
        json_mode=True,
        extra_body={
            "thinking": {"type": "enabled" if enabled else "disabled"},
            **({"reasoning_effort": "high"} if enabled else {}),
        },
    )


def gather(rows):
    path = PRIVATE / "responses.sqlite3"
    before = sha256(path.read_bytes()).digest()
    con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        selected = con.execute(
            "SELECT req,prompt,envelope FROM attempts ORDER BY id LIMIT ?", (COUNT,)
        )
        results = []
        for (digest, prompt, envelope), reference in zip(selected, rows, strict=True):
            job = json.loads(prompt)
            reply = json.loads(envelope)
            assert digest == reference["request_sha256"] == reply["request_sha256"]
            assert digest == sha256((MODEL + canonical(job)).encode()).hexdigest()
            assert (
                job["label"] == reference["experiment"] and reply["status"] == reference["status"]
            )
            results.append([fingerprint(inference(job)), fingerprint(reply["content"])])
    finally:
        con.close()
    assert before == sha256(path.read_bytes()).digest()
    return dict(ledger=PREFIX, rows=results)


def groups(data, rows):
    assert data["ledger"] == PREFIX
    grouped = defaultdict(list)
    for i, ((context, content), r) in enumerate(zip(data["rows"], rows, strict=True), 1):
        assert (
            int(r["attempt"]) == i
            and len(bytes.fromhex(context)) == len(bytes.fromhex(content)) == 32
        )
        grouped[context].append((r, content))
    return grouped


def choices():
    result = {}
    for ticket in read("selector_receipts"):
        for decision in ticket["decisions"].values():
            req = decision["request"]
            assert req not in result
            result[req] = decision["target"]
    return result


def lens_targets(rows, targets):
    return [targets[r["request_sha256"]] for r in rows if r["request_sha256"] in targets]


def summarize(key, entries, targets):
    selected = [item for item, _ in entries]
    families = sorted({r["experiment"].split(".")[0] for r in selected})
    indices = [r["attempt"] for r in selected]
    replies = {val for _, val in entries}
    decisions = lens_targets(selected, targets)
    comparable = len(decisions) == len(selected)
    cost = sum((Decimal(r["estimated_usd"]) for r in selected[1:]), Decimal(0))
    return dict(
        family="+".join(families),
        input_digest=key,
        attempts=" ".join(indices),
        requests=len(selected),
        later=len(selected) - 1,
        distinct_outputs=len(replies),
        statuses=len({r["status"] for r in selected}),
        distinct_conditions=len({r["experiment"] for r in selected}),
        checked_targets=len(decisions),
        different_targets=int(len(set(decisions)) > 1) if comparable else None,
        later_cached_tokens=sum(int(r["cache_hit_tokens"]) for r in selected[1:]),
        later_input=sum(int(r["input_tokens"]) for r in selected[1:]),
        later_estimated_usd=format(cost, ".9f"),
    )


def summary(family, count, group):
    later = sum(r["later"] for r in group)
    return dict(
        family=family,
        requests=count,
        distinct_inputs=count - later,
        repeated_groups=len(group),
        later_requests=later,
        varying_content=sum(r["distinct_outputs"] > 1 for r in group),
        varying_status=sum(r["statuses"] > 1 for r in group),
        target_groups=sum(r["different_targets"] is not None for r in group),
        varying_targets=sum(r["different_targets"] == 1 for r in group),
        later_cached_tokens=sum(r["later_cached_tokens"] for r in group),
        later_input=sum(r["later_input"] for r in group),
        later_estimated_usd=format(
            sum((Decimal(r["later_estimated_usd"]) for r in group), Decimal(0)), ".9f"
        ),
    )


def tables(data, rows):
    targets = choices()
    grouped = groups(data, rows)
    examples = [summarize(k, items, targets) for k, items in grouped.items() if len(items) > 1]
    arms = [r["experiment"].split(".")[0] for r in rows]
    assert {e["family"] for e in examples} <= set(arms)
    report = [
        summary(f, arms.count(f), [r for r in examples if r["family"] == f])
        for f in sorted(set(arms))
    ]
    report.append(summary("total", len(rows), examples))
    assert report[-1]["distinct_inputs"] == len(grouped)
    return examples, report


def run(private=False):
    prefix = b"".join(LEDGER.read_bytes().splitlines(keepends=True)[: COUNT + 2])
    assert sha256(prefix).hexdigest() == PREFIX
    rows = parse()[:COUNT]
    assert len(rows) == COUNT
    data = gather(rows) if private else read(STEM)
    examples, summary_rows = tables(data, rows)
    if private:
        store(STEM, data)
    verify_file(PUB / (STEM + ".csv"), summary_rows, private)
    verify_file(PUB / (STEM + "_groups.csv"), examples, private)
    print(summary_rows[-1])


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--private"]) or not __debug__:
        raise SystemExit("Use assertions and optional --private")
    run(bool(sys.argv[1:]))
