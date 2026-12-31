"""Join frozen site IDs to original CPython bytecode spans without evaluating expressions."""
from __future__ import annotations

import json
from collections import defaultdict
from hashlib import sha256

from pythonstan.frontend.semantic_index_v31 import Lens, token_id
from pythonstan.untrusted_llm.native_links_v31 import full_span
from scripts.v31.fp_directory import LOCK, MASK
from scripts.v31.fp_library import library
from scripts.v31.input_audit import require_tree
from scripts.v31.native import ROOT, canonical, pairs
from scripts.v31.native_report import PUB
from scripts.v31.position_evidence import describe, index, read, support
from scripts.v31.proposal_spans import statements
from scripts.v31.runtime_witness import BACKENDS
from scripts.v31.site_alignment import resolve_spans


def profile_inputs(uid, folder):
    records = json.loads((PUB / "position_evidence.json").read_text())
    expected = next(r for r in records if r["uid"] == uid)
    by_scope = []
    for k, prior in zip(BACKENDS, expected["captures"], strict=True):
        cap = read(folder / f"{uid}-{k}" / "observations.json", uid, k)
        assert describe(cap)["digest"] == prior["digest"]
        by_scope.append(index(cap, "passed"))
    return by_scope


def endpoints(indexes, scope, location):
    left, right = (support(table.get(scope, ()), location) for table in indexes)
    joint = [sorted(a & b) for a, b in zip(left, right, strict=True)]
    return dict(scope_matches=len(joint[0]), line_matches=len(joint[1]),
                other_expressions=len(joint[3]), targets=joint[2],
                either=sorted(left[2] | right[2]))


def mappings(uid, root, mode):
    mask = MASK / str(uid)
    require_tree(uid, mask)
    lens = Lens(mask)
    saved = json.loads(LOCK.read_text())[str(uid)]["directory"]
    assert lens.digest == saved["production"]
    mapping, stats = resolve_spans(root / str(uid), mask, lens=lens)
    assert stats["unmapped_modules"] == 0
    where = {sha256(c.site.encode()).hexdigest()[:14]: c for c in lens.calls.values()}
    assert len(where) == len(lens.calls)
    ir, _ = statements(mask if mode == "full" else library(uid, mask))
    return saved, mapping, where, ir


def alignment(uid, folder, mode="full", sources=ROOT / "inputs" / "projects"):
    by_scope = profile_inputs(uid, folder)
    saved, mapping, where, ir = mappings(uid, sources, mode)
    result = {}
    for item in saved["rows"]:
        key = item["key"]
        call = where[key]
        scope = call.host.name
        at = full_span(scope, call.node)
        original, unique = mapping[call.site]
        result[call.site] = dict(
            key=key, kind=call.kind, name=call.requested, span=at, original=list(original), unique_line=unique,
            choices=item["choices"], extras=item["extras"], first=item["choices"][0],
            static=item["static"]["selected"], display=min(item["choices"], key=token_id),
            instructions=sorted(ir.get(at, [])), **endpoints(by_scope, scope, original),
        )
    assert len(result) == len(saved["rows"])
    return result


def native_index(row):
    attempts = defaultdict(set)
    for kind, number, _, atoms in row["admissions"]:
        if kind == "CallTargetAnchor":
            attempts[number].update(canonical(x[1]) for x in atoms)
    selections = {s: (targets, reason) for s, targets, reason in row["selection"]}
    placed = defaultdict(set)
    for x in row["receiver"]["items"]:
        placed[x["stmt"]].add((x["callee"], tuple(x["raw"])))
    return dict(
        selections=selections, placed=placed, accepted=attempts, published=pairs(row["edges"]),
        client={(canonical(u), canonical(v), l) for u, v, l, _ in row["edges"]},
        rejected={tuple(at): reason for at, reason in row["rejected"]},
    )


def lookup(row, key, item):
    scope, line, *_ = item["span"]
    targets, reason = row["selections"][key]
    found = [sid for sid in item["instructions"] if row["placed"][sid]]
    assert len(found) <= 1
    stmt = found[0] if found else None
    put = {q for q, _ in row["placed"][stmt]}
    raw = {q for q, tags in row["placed"][stmt] if tags}
    if put:
        assert put == set(targets), (key, sorted(put), targets)
    return dict(
        targets=targets, reason=reason, rejected=row["rejected"].get(tuple(item["span"])),
        placed=sorted(put), admitted=sorted(put & row["accepted"][stmt]), native=sorted(raw),
        exported=sorted(q for q in raw if (scope, q, line) in row["client"]),
        related=sorted(q for q in targets if (scope, q) in row["published"]),
    )


def placement(panel, row):
    idx = native_index(row)
    assert set(idx["selections"]) == panel.keys()
    sites = {item["key"]: lookup(idx, k, item) for k, item in panel.items()}
    assert sum(len(r["placed"]) for r in sites.values()) == row["stats"].get("accepted source atoms", 0)
    return sites
