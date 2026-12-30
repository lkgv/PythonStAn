"""Count distinct conditional key paths and check every premise by leave-one-out."""

from __future__ import annotations

import json
import sys
from collections import Counter, deque
from dataclasses import replace
from pathlib import Path

from scripts.v31.native import DEV, NAMES, write
from scripts.v31.native_report import PUB
from scripts.v31.order_report import verify_file
from scripts.v31.path_sources import ARMS, RECEIPT, claims, decode, generate

from pythonstan.clients_and_eval.dict_paths_v31 import Answer

TABLE = PUB / "path_totals.csv"
SAMPLES = PUB / "path_premises.json"


def extensions(shape, prefix, conditions, guards):
    if len(prefix) >= 2:
        return
    for site in shape.sites:
        match = guards.get(site)
        if match and all(item.site != site for item in conditions):
            yield match.direct[0], (*prefix, site.key), (*conditions, match)


def examples(query, guards):
    shapes = {shape.body: shape for shape in query.shapes}
    for root in sorted(shapes):
        pending = deque([(root, (), ())])
        while pending:
            body, prefix, conditions = pending.popleft()
            shape = shapes[body]
            for key in shape.keys:
                yield root, (*prefix, key), conditions, True
            # No allowed string key is empty in the retained ClaimIR fragment.
            assert "" not in shape.keys
            yield root, (*prefix, ""), conditions, False
            pending.extend(extensions(shape, prefix, conditions, guards))


def challenge(query, root, path, required, present):
    claim = query.under(root, path, required)
    assert claim.required == required
    assert claim.answer is (Answer.PRESENT if present else Answer.MISSING)
    assert claim.depth == len(path) == len(required) + 1
    for i, g in enumerate(required):
        for sub in ((), (replace(g, open=True),)):
            updated = (*required[:i], *sub, *required[i + 1 :])
            assert query.under(root, path, updated).answer is Answer.OPEN


def observed(query, guards):
    values = []
    distinct = set()
    for root, path, req, present in examples(query, guards):
        challenge(query, root, path, req, present)
        unguarded = query.under(root, path).answer
        if req:
            assert unguarded is Answer.OPEN
        assert (root, path) not in distinct
        distinct.add((root, path))
        values.append(
            dict(
                root=root.scope,
                path=list(path),
                direct=[h.direct[0].scope for h in req],
                present=present,
                without_dispatch=unguarded.value,
            )
        )
    return values


def count(query, guards, values):
    by_depth = Counter(len(t["path"]) for t in values if t["present"])
    nested = by_depth[2] + by_depth[3]
    roots = {t["root"] for t in values if t["direct"]}
    return dict(
        bodies=len(query.shapes),
        proposed_sites=len(guards),
        nested_bodies=len(roots),
        depth_1=by_depth[1],
        depth_2=by_depth[2],
        depth_3=by_depth[3],
        nested_present=nested,
        present=sum(by_depth.values()),
        nested_without_dispatch=sum(
            1 for t in values if t["direct"] and t["without_dispatch"] != Answer.OPEN.value
        ),
        absent_controls=sum(not v["present"] for v in values),
        override_checks=sum(len(v["direct"]) for v in values),
        truncated_checks=sum(len(v["direct"]) for v in values),
    )


def compare(rows):
    for u in DEV:
        arms = [rows[f"{u}.{arm}"] for arm in ARMS]
        assert not arms[0]

        def key(x):
            return (x["root"], tuple(x["path"]), tuple(x["direct"]), x["present"])

        s, m, r = [{key(y) for y in values} for values in arms[1:]]
        assert m <= r <= s


def tables(graph):
    proposals = claims()
    result = {}
    table = []
    for arm in ARMS:
        total = Counter()
        for uid in DEV:
            key = f"{uid}.{arm}"
            q, g = decode(graph[key], *proposals[uid, arm])
            values = observed(q, g)
            row = count(q, g, values)
            total.update(row)
            table.append(dict(project=NAMES[uid], arm=arm, **row))
            result[key] = values
        table.append(dict(project="Dev-6", arm=arm, **total))
        print(
            arm,
            total["bodies"],
            "dictionary bodies",
            total["depth_1"],
            "direct keys",
            total["nested_present"],
            "nested guarded",
            total["override_checks"],
            "overrides tested",
            flush=True,
        )
    assert result.keys() == graph.keys()
    compare(result)
    return table, result


def replay(args):
    record = len(args) == 2 and args[0] == "record"
    if record:
        graph = generate(Path(args[1]))
        write(RECEIPT, graph)
    else:
        if args not in ([], ["--sources"]):
            raise ValueError("Optional --sources or record masked_root")
        graph = json.loads(RECEIPT.read_text())
        if args:
            assert generate() == graph
    rows, values = tables(graph)
    verify_file(TABLE, rows, record)
    if record:
        write(SAMPLES, values)
    assert json.loads(SAMPLES.read_text()) == values


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    replay(sys.argv[1:])
