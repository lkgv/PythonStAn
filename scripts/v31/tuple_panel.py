"""Measure all matching zero, one and two-parameter queries before using profile results."""

from __future__ import annotations

import ast
import json
import sys
from collections import defaultdict
from dataclasses import asdict
from itertools import combinations, product
from pathlib import Path

from scripts.v31.isolated_source import MANIFEST, include
from scripts.v31.native import DEV, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.registry_source import old
from scripts.v31.tuple_inventory import STEM as INVENTORY, identifier, inputs

from pythonstan.clients_and_eval.tuple_origins_v31 import _relation, _spelling, _uses
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.tuple_results_v31 import Refused, _derive, derive
from pythonstan.untrusted_llm.tuple_proposals_v31 import MENU_LIMIT, params

STEM = "tuple_proofs"


def settings(names):
    yield ()
    for name in names:
        for value in (False, True):
            yield ((name, value),)
    if len(names) <= MENU_LIMIT:
        for left, right in combinations(names, 2):
            for a, b in product((False, True), repeat=2):
                yield tuple(sorted(((left, a), (right, b))))


def consumers(folder, uid):
    by_name = defaultdict(list)
    files = json.loads(MANIFEST.read_text())[str(uid)]["files"]
    for rel, checksum in sorted(files.items()):
        tree = ast.parse((folder / str(uid) / rel).read_bytes())
        labels = {
            _spelling(t.value.func)
            for t in ast.walk(tree)
            if isinstance(t, (ast.Assign, ast.Subscript)) and isinstance(t.value, ast.Call)
        }
        for label in labels - {None}:
            by_name[label].append((rel, checksum, tree))
    return by_name


def traditional(lens, body, production):
    q = body.module + "." + body.name
    if not production or q in lens.ambiguous:
        return None
    fn = lens.defs.get(q)
    if fn and fn.node.lineno == body.line:
        return old(lens, q)
    return None


def encode(row):
    def label(span):
        return ".".join(map(str, span))

    return dict(
        exit=label(row.exit),
        display=label(row.display),
        items=[[label(x.expression), x.always_none] for x in row.fields],
    )


def evaluate(body, fn, when):
    try:
        # fn is the AST just parsed from this hash-checked file by definitions().
        cert = _derive(body, fn, when)
    except Refused as reason:
        return None, str(reason)
    return _relation(cert), ""


def links(files, rel):
    for name, checksum, tree in files:
        for item in _uses(tree, checksum, rel):
            yield dict(
                path=name,
                production=include(name),
                source=checksum,
                call=list(item.call),
                op=asdict(item.operation),
            )


def experiment(entry, baseline, clients):
    body, fn, prod, text = entry
    rows = {}
    probes = []
    verified = set()
    for when in settings(params(fn)):
        rel, why = evaluate(body, fn, when)
        if rel is None:
            probes.append(dict(when=when, refusal=why))
            continue
        r = rel.premise
        key = tuple(r.rows)
        if key not in verified:
            assert derive(text, body, when) == r
            verified.add(key)
        locations = []
        for item in r.rows:
            data = encode(item)
            item_id = fingerprint(data)
            rows[item_id] = data
            locations.append(item_id)
        probes.append(
            dict(
                when=when,
                refusal="",
                width=r.width,
                rows=locations,
                excludes=rel.excludes_non_null,
                consumers=list(links(clients, rel)),
            )
        )
    assert len(probes) == len({q["when"] for q in probes})
    return dict(rows=rows, probes=probes, prior=traditional(baseline, body, prod))


def collect(folder):
    plan = json.loads((PUB / (INVENTORY + ".json")).read_text())
    required = {r["label"]: r for r in plan["inventory"]}
    result = {}
    for uid in DEV:
        entries = list(inputs(folder, uid))
        index = Lens(folder / str(uid))
        files = consumers(folder, uid)
        for item in entries:
            body, fn, prod, _text = item
            label = identifier(uid, body)
            assert label not in result and asdict(body) == required[label]["body"]
            assert prod == required[label]["production"]
            assert list(params(fn)) == required[label]["parameters"]
            result[label] = experiment(item, index, files[fn.name])
        print(uid, len(entries), "candidates", flush=True)
    assert set(result) == set(required)
    return dict(schedule=fingerprint(plan), results=result)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "record" or not __debug__:
        raise SystemExit("Use record, the masked root and a new private result path")
    target = Path(sys.argv[3])
    if target.exists():
        raise FileExistsError(target)
    write(target, collect(Path(sys.argv[2])))
