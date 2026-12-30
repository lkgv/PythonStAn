"""Rebuild source menus and compare the native provider inputs after early dispatch."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.native import ART, DEV, ROOT, write
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_receiver import DECISIONS
from scripts.v31.score_open import responses
from scripts.v31.selective_dispatch import POLICIES, digest, prepare

from pythonstan.untrusted_llm.native_links_v31 import LinkedSeed

BINDINGS = ("plain", "seen", "coarse")


def snapshot(adapter):
    assert adapter.choices is None and not adapter.legacy_aliases
    return dict(
        lookup=fingerprint(sorted(adapter.lookup.items())),
        methods=fingerprint(sorted(adapter.method_sites)),
        offers=len(adapter.lookup),
        requests=len(adapter.method_sites),
        binding=adapter.binding,
        fallback=adapter.fallback,
        limit=adapter.limit,
    )


def read_project(uid):
    graph = json.loads((ART / f"stage0/Target-1B/macro/{uid}.json").read_text())["edges"]
    prepared = prepare(uid, ROOT / f"runs/v31/masked/{uid}", graph)
    originals = json.loads(DECISIONS.read_text())[str(uid)]
    assert prepared.chooser.lens.digest == originals["source"]
    table = originals["offers"]
    for (ticket, barrier, _), row in zip(prepared.routing("original"), table, strict=True):
        assert (ticket.ident, ticket.choices[0], barrier) == (
            row["key"],
            row["static"],
            row["protected"],
        )
    return prepared, table


def replay(prepared, policy, cache):
    jobs = prepared.requests(policy)
    answers = []
    for request in jobs:
        sent, reply = cache[request["label"]]
        assert digest(sent) == digest(request) == reply["request_sha256"]
        answers.append(reply)
    decisions = prepared.decode(answers, policy)
    index = {t.site.site: t.ident for t in prepared.tickets}
    chosen = [(index[s.site], q, flag) for s, q, flag in decisions]
    summary = dict(
        messages=sorted(digest(j) for j in jobs),
        responses=fingerprint(chosen),
        converted=len(chosen),
        active=fingerprint([(k, q) for k, q, b in chosen if not b]),
        shielded=sum(b for k, q, b in chosen),
        bindings={},
    )
    for binding in BINDINGS:
        seed = LinkedSeed(prepared.chooser.lens, decisions, binding=binding)
        summary["bindings"][binding] = snapshot(seed)
    return summary


def project(uid, cache):
    plan, rows = read_project(uid)
    table = {p: replay(plan, p, cache) for p in POLICIES}
    original = table["original"]
    assert table["shield"]["bindings"] == original["bindings"]
    assert table["shield"]["active"] == original["active"]
    assert original["responses"] == fingerprint(
        [(r["key"], r["model"], r["protected"]) for r in rows if r["model"]]
    )
    print(
        uid,
        len(rows),
        len(table["shield"]["messages"]),
        len(table["singleton"]["messages"]),
        original["bindings"]["coarse"]["offers"],
        flush=True,
    )
    return table


def run(directory):
    cache = responses("lens")
    for uid in DEV:
        result = project(uid, cache)
        write(directory / f"{uid}.json", result)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("Enable checks and specify output directory")
    run(Path(sys.argv[1]))
