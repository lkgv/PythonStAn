"""Confront projected keys with normal returns. Never import this in the solver.

Only body names, key names, spans and counts are retained. Pyxis receives no
object values from the test process. Observed dispatch cannot settle an open edge.
"""

from __future__ import annotations

import ast
import json
import sys
from collections import Counter
from pathlib import Path

from scripts.v31.input_audit import files, pins, require, require_tree
from scripts.v31.native import ROOT, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.path_report import SAMPLES
from scripts.v31.path_sources import RECEIPT, claims, decode

EVIDENCE = PUB / "path_validation.json"
TABLE = PUB / "path_witnesses.csv"


def coordinates(module):
    """Identify the return literal at the exact method body of an indexed source."""
    parsed = ast.parse(module.read_bytes())
    sites = {}
    for cls in parsed.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for fn in cls.body:
            if not isinstance(fn, ast.FunctionDef) or fn.name != "asdict":
                continue
            name = f"furl.furl.{cls.name}.{fn.name}"
            assert not fn.decorator_list and name not in sites
            item = fn.body[-1]
            assert isinstance(item, ast.Return) and isinstance(item.value, ast.Dict)
            sites[name] = dict(line=fn.lineno, calls=literal_calls(item.value))
    return sites


def literal_calls(expr):
    return {
        k.value: [v.lineno, v.col_offset, v.end_lineno, v.end_col_offset]
        for k, v in zip(expr.keys, expr.values, strict=True)
        if isinstance(v, ast.Call)
    }


def trace(node, sites):
    assert node["normal"] and node["mapping"]
    place = sites[node["scope"]]
    assert node["line"] == place["line"]
    edges = {}
    for item in node["calls"]:
        assert len(item["keys"]) == 1
        key = item["keys"][0]
        assert key not in edges and key in node["keys"]
        assert item["span"] == place["calls"][key]
        edges[key] = trace(item["result"], sites)
    return dict(body=node["scope"], keys=node["keys"], children=edges)


def group(data, sites):
    counts = Counter()
    examples = {}
    for root in data["returns"]:
        record = trace(root, sites)
        digest = fingerprint(record)
        counts[digest] += 1
        examples[digest] = record
    return [dict(repeated=counts[h], root=examples[h]) for h in sorted(counts)]


def get_source(base, raw, masked):
    require(41, pins()[41], files(raw))
    require_tree(41, masked)
    common = []
    receipt = {"runtime": ".".join(str(n) for n in sys.version_info[:3])}
    for label, folder in (("source", raw), ("masked", masked)):
        data = json.loads((base / label / "raw.json").read_text())
        positions = coordinates(folder / "furl/furl.py")
        records = group(data, positions)
        receipt[label] = dict(
            summary=data["summary"],
            positions=positions,
            root_count=len(data["returns"]),
            normalized_sha256=fingerprint(records),
        )
        common.append(records)
    assert common[0] and common[0] == common[1]
    return dict(receipt, records=common[0])


def validate_sites(data, query):
    for shape in query.shapes:
        coords = data["masked"]["positions"][shape.body.scope]
        assert shape.body.definition_line == coords["line"]
        assert {s.key: list(s.span) for s in shape.sites} == coords["calls"]
    digest = fingerprint(data["records"])
    for label in ("source", "masked"):
        stamp = data[label]
        assert stamp["normalized_sha256"] == digest
        assert sum(r["repeated"] for r in data["records"]) == stamp["root_count"]
        assert set(stamp["positions"]) == {v.body.scope for v in query.shapes}
        assert all(type(n) is int and n >= 0 for n in stamp["summary"].values())
    assert data["source"]["summary"] == data["masked"]["summary"]


def body_nodes(node):
    yield node
    for member in node["children"].values():
        yield from body_nodes(member)


def classify_projection(node, candidate):
    assert candidate["root"] == node["body"]
    keys = candidate["path"]
    assert len(candidate["direct"]) == len(keys) - 1
    for key, scope in zip(keys[:-1], candidate["direct"], strict=True):
        if key not in node["children"]:
            return "uncovered"
        node = node["children"][key]
        if node["body"] != scope:
            return "alternative"
    return "match" if (keys[-1] in node["keys"]) is candidate["present"] else "conflict"


def empty():
    return dict(
        returns=0,
        child_links=0,
        shape_mismatch=0,
        positive=0,
        nested=0,
        absent=0,
        uncovered=0,
        alternative=0,
        conflict=0,
    )


def score(nodes, query, values):
    table = {s.body.scope: s.keys for s in query.shapes}
    counts = {scope: empty() for scope in sorted(table)}
    covered = set()
    for row in nodes:
        repeat = row["repeated"]
        assert type(repeat) is int and repeat > 0
        for node in body_nodes(row["root"]):
            scope = node["body"]
            target = counts[scope]
            target["returns"] += repeat
            target["child_links"] += repeat * len(node["children"])
            target["shape_mismatch"] += repeat * (table[scope] != tuple(node["keys"]))
            for value in values:
                if value["root"] == scope:
                    record(target, covered, node, value, repeat)
    return counts, covered


def record(target, covered, node, value, repeat):
    outcome = classify_projection(node, value)
    if outcome != "match":
        target[outcome] += repeat
        return
    key = "positive" if value["present"] else "absent"
    target[key] += repeat
    target["nested"] += repeat * bool(value["present"] and value["direct"])
    covered.add((value["root"], tuple(value["path"]), value["present"]))


def summarize(receipt):
    graph = json.loads(RECEIPT.read_text())
    candidates = json.loads(SAMPLES.read_text())
    assert graph["41.structural"] == graph["41.deepseek"] == graph["41.repair"]
    assert candidates["41.structural"] == candidates["41.deepseek"] == candidates["41.repair"]
    q, _ = decode(graph["41.structural"], *claims()[41, "structural"])
    validate_sites(receipt, q)
    counts, covered = score(receipt["records"], q, candidates["41.structural"])
    total = {k: sum(s[k] for s in counts.values()) for k in empty()}
    counts["Furl"] = total
    print("Furl", total, "test outcomes", receipt["source"]["summary"])
    return report_rows(counts, covered)


def report_rows(counts, covered):
    return [
        dict(
            body=t,
            **s,
            distinct_positive=sum(
                1 for root, _, ok in covered if ok and (root == t or t == "Furl")
            ),
            distinct_nested=sum(
                1
                for root, path, ok in covered
                if ok and len(path) > 1 and (root == t or t == "Furl")
            ),
        )
        for t, s in counts.items()
    ]


def run(args):
    if len(args) == 4 and args[0] == "record":
        data = get_source(*map(Path, args[1:]))
        write(EVIDENCE, data)
    else:
        data = json.loads(EVIDENCE.read_text())
        if args:
            assert len(args) == 2 and args[0] == "--events"
            assert (
                get_source(Path(args[1]), ROOT / "inputs/projects/41", ROOT / "runs/v31/masked/41")
                == data
            )
    rows = summarize(data)
    verify_file(TABLE, rows, len(args) == 4)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    run(sys.argv[1:])
