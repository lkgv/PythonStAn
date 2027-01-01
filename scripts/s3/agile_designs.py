"""L05. Independent scheduling designs using only anonymous structural summaries.

Inputs contain no observations or model responses. A design is a bounded
integer vector with no callable or source payload.
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from scripts.s3 import agile_extension_votes as ext
from scripts.v31.native import canonical

f = ext.f
m = ext.m
p = ext.p
NAME = "designs"
SALT = "rank-design-develop-1"
DOC = "SCALE3_AGILE_RULE_PLAN.md"
DEST = m.PUB / "scale3_agile_designs.json"
FEATURES = (
    "self_or_cls_and_related_owner",
    "class_binding_or_field_assignment_support",
    "exact_identifier_similarity",
    "weak_suffix_only",
    "different_members_shared_with_receiver_capped4",
    "shared_field_uses_capped4",
    "same_module",
    "constructor_mentions_capped4",
    "only_one_option_at_operation",
    "unique_best_source_score_in_multioption_menu",
    "other_options_at_operation_capped4",
    "other_operations_offering_this_caller_target_pair_capped4",
    "explicit_method",
    "attribute_access",
    "subscript_operation",
    "first_semantic_nomination",
    "second_semantic_nomination",
    "semantic_nomination_claims_construction_evidence",
)
STATIC = 15
ROLES = {
    "R": (
        "Maximize the diversity of reachable origin hypotheses. "
        "Repeated occurrences can imply robust usage or wasted checks."
    ),
    "P": (
        "Prefer choices connected to concrete construction "
        "and field assignment, discounting mere spelling."
    ),
    "D": "Focus on dynamic dispatch through inherited members, properties and other descriptors.",
    "O": (
        "Account for implicit operations whose names carry "
        "little evidence compared with explicit method calls."
    ),
    "S": (
        "Design the strongest candidate-specific structural "
        "competitor. Discount source hints shared by every option."
    ),
    "G": (
        "Reason about which hypotheses are worth attempting "
        "as short, independently verifiable proof obligations."
    ),
    "L": (
        "Use the complementary semantic votes carefully. They "
        "may select the first generic explanation too often."
    ),
    "W": (
        "Favor incremental coverage under a scarce quota. Reconsider "
        "singleton versus contested decisions."
    ),
    "A": (
        "Be robust to confident yet spurious lexical matches, "
        "namespace collisions and false semantic votes."
    ),
    "B": (
        "Generalize to unfamiliar libraries with few local "
        "constructors, inherited APIs and external callers."
    ),
    "M": (
        "Emphasize semantic consistency across uses rather "
        "than a few frequently occurring option patterns."
    ),
    "I": (
        "Balance source, adversarial robustness and semantic "
        "reasoning without relying on one dominant cue."
    ),
}
SYSTEM = """You design a finite ranking rule for Python call-graph analysis.
You receive only aggregate, unlabeled structural counts from one source corpus. Your rule will
be used on other corpora. Rank existing individually plausible open dispatch candidates for
a scarce quota of checks. Each recovered distinct caller and target earns one unit. Previously
covered transfers are excluded. Many syntactically plausible options are irrelevant. A proposed
ranking is advisory and never proves or removes an edge. One ranking is used without any
semantic advice, the other can also use a separate model's per-operation nominations. Each
ranking sorts by descending integer dot product. Larger feature values have a stronger effect.
The three semantic indicators are omitted from the structural ranking. At most two choices
per operation, trying distinct pairs before repeats. Avoid concentrating the quota on
singletons merely because they are unambiguous. Preserve the potential of rarer protocols.
Features are binary except those named capped4, which are counts from zero to four. Histograms
give the number of candidates at values 0 to 4 for each structural feature. No semantic vote
frequencies are available. A construction claim may be wrong. Both output vectors must use
integers between -16 and 16. Use at least one nonzero structural coefficient in each.
Return only one JSON object with exactly two keys. structural is a 15-element integer array
in the declared feature order with the final three features omitted. mixed is an 18-element
integer array in the declared order. Do not provide explanations, code or other fields."""


def parse(text):
    def pairs(entries):
        if len(entries) != len(dict(entries)):
            raise ValueError
        return dict(entries)

    if type(text) is not str or len(text) > 2048:
        return None
    try:
        z = json.loads(text, object_pairs_hook=pairs)
    except (RecursionError, ValueError):
        return None
    if type(z) is not dict or set(z) != {"structural", "mixed"}:
        return None
    for name, n in (("structural", STATIC), ("mixed", len(FEATURES))):
        w = z[name]
        if type(w) is not list or len(w) != n:
            return None
        if any(type(x) is not int or abs(x) > 16 for x in w) or not any(w[:STATIC]):
            return None
    return z


def pair(row, opt):
    return f.stable(["residual", row["uid"], canonical(row["scope"]), canonical(opt["target"])])[
        :32
    ]


def inputs(rows):
    seen = Counter(pair(r, c) for r in rows for c in r["choices"])
    for r in rows:
        key = r["group"]
        order = f.ordered(r, "hash")
        best = max(c["rank"] for c in order)
        unique = sum(c["rank"] == best for c in order) == 1
        for i, c in enumerate(order):
            target = pair(r, c)
            x = c["clues"]
            assert len(x) == 8 and r["kind"] in f.QUOTA
            vector = [
                *x[:4],
                min(4, x[5]),
                min(4, x[6]),
                x[7],
                min(4, c["calls"]),
                int(len(order) == 1),
                int(len(order) > 1 and unique and c["rank"] == best),
                min(4, len(order) - 1),
                min(4, seen[target] - 1),
                *(int(r["kind"] == v) for v in ("method", "attribute", "subscript")),
            ]
            assert len(vector) == STATIC and all(type(y) is int and 0 <= y <= 4 for y in vector)
            yield dict(
                uid=r["uid"],
                group=key,
                index=i,
                pair=target,
                x=vector,
                tie=f.tie(r, c),
                rank=c["rank"],
                original=c["original"],
            )


def cards(profiles):
    hist = [[0] * 5 for _ in range(STATIC)]
    for r in profiles:
        for j, x in enumerate(r["x"]):
            hist[j][x] += 1
    return dict(
        operations=len({c["group"] for c in profiles}),
        candidates=len(profiles),
        pairs=len({c["pair"] for c in profiles}),
        histograms=hist,
    )


def job(uid, role, card):
    assert uid in m.bank.UIDS and role in ROLES
    data = dict(features=FEATURES, priority=ROLES[role], counts=card)
    tag = f.stable([SALT, uid, role, card])[:36]
    q = dict(
        label="d_" + NAME + "." + tag,
        thinking=True,
        max_tokens=m.MAX_OUT,
        messages=[
            dict(role="system", content=SYSTEM),
            dict(role="user", content=p.canonical(data)),
        ],
    )
    info = dict(
        uid=uid, role=role, profile=f.stable(card), request=m.bank.signature(q), hold=m.price(q)
    )
    return q, info


def anonymous():
    doc, _ = ext.manifest()
    by = defaultdict(list)
    for name in doc["shards"]:
        stamp = doc["shards"][name]["plan"]
        file = m.PUB / f"scale3_agile_{name}.json"
        assert p.sha(file.read_bytes()) == stamp
        plan = m.read(file)
        rows = m.read(m.HOME / (name + ".menus.json"))
        assert f.stable(rows) == plan["menus"]
        for row in rows:
            by[row["uid"]].append(row)
    assert set(by) == set(m.bank.UIDS)
    profiles = []
    for u in m.bank.UIDS:
        group = list(inputs(by[u]))
        assert len({(c["group"], c["index"]) for c in group}) == len(group) > 0
        profiles.extend(group)
    assert len(profiles) == doc["candidates"]
    return profiles


def jobs_for(profiles):
    groups = {u: cards([q for q in profiles if q["uid"] == u]) for u in m.bank.UIDS}
    pairs = [job(u, r, c) for u, c in groups.items() for r in ROLES]
    pairs.sort(key=lambda pair: f.stable([SALT, pair[1]["request"]]))
    assert len(pairs) == len({item[1]["request"] for item in pairs}) == 108
    return pairs


def plan_for(profiles):
    jobs, requests = map(list, zip(*jobs_for(profiles), strict=True))
    manifest = dict(
        series=NAME,
        salt=SALT,
        previous=m.C_BILL,
        ceiling=m.bank.LIMIT,
        model=p.MODEL,
        kit=p.DIGEST,
        limit=m.MAX_OUT,
        transport=p.sha(Path(m.__file__).read_bytes()),
        producer=p.sha(Path(__file__).read_bytes()),
        portfolio=p.sha(Path(__file__).with_name("agile_portfolio.py").read_bytes()),
        protocol_file=DOC,
        protocol=p.sha((m.PUB / DOC).read_bytes()),
        system=p.sha(SYSTEM.encode()),
        extension=p.sha(ext.x.DEST.read_bytes()),
        features=f.stable(FEATURES),
        profiles=f.stable(profiles),
        roles=sorted(ROLES),
        requests=requests,
    )
    return jobs, manifest


def seal():
    profiles = anonymous()
    jobs, manifest = plan_for(profiles)
    write = f.base.immutable

    def put(path, data):
        write(path, (p.canonical(data) + "\n").encode())

    put(m.HOME / (NAME + ".json"), jobs)
    put(m.HOME / (NAME + ".features.json"), profiles)
    put(DEST, manifest)
    digest = p.sha(DEST.read_bytes())
    write(m.HOME / (NAME + ".sha256"), (digest + "\n").encode())
    assert m.load_series(NAME, digest) == jobs
    print(
        NAME,
        len(profiles),
        len(jobs),
        digest,
        p.money(sum(r["hold"] for r in manifest["requests"])),
    )


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] != ["--seal"]:
        raise SystemExit("Use --seal")
    seal()
