"""One frozen, untrusted static tie-breaker. It produces no proof or negative fact."""

from __future__ import annotations

import ast
import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

from scripts.v31.native import DEV, write
from scripts.v31.native_report import fingerprint

from pythonstan.frontend.semantic_index_v31 import Lens


def defined(node, name):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name == name
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        targets = (node.target,)
    else:
        return False
    return any(isinstance(t, ast.Name) and t.id == name for t in targets)


def declaration(lens, cls, method, local):
    full = cls + "." + method
    if full in lens.ambiguous or len(local) != 1:
        return None
    return full if full in lens.defs and lens.defs[full].node is local[0] else None


def origin(lens, cls, method):
    seen = set()
    while cls in lens.classes and cls not in seen and cls not in lens.ambiguous:
        seen.add(cls)
        node = lens.classes[cls]
        local = [n for n in node.body if defined(n, method)]
        if local:
            return declaration(lens, cls, method, local)
        if len(node.bases) != 1 or not isinstance(node.bases[0], (ast.Name, ast.Attribute)):
            return None
        cls = lens.parents[cls][0]
    return None


def count(lens, method):
    votes = Counter(origin(lens, cls, method) for cls in lens.classes)
    votes.pop(None, None)
    return votes


def choose(names, weights, votes):
    if not names or len(set(names)) != len(names) or len(weights) != len(names):
        raise ValueError("Invalid menu")
    assert all(type(n) is int for n in weights)
    assert weights == sorted(weights, reverse=True)
    ties = weights.count(weights[0])
    support = [votes.get(name, 0) for name in names]
    assert all(type(v) is int and v >= 0 for v in support)
    index = max(range(ties), key=support.__getitem__)
    return dict(top=ties, support=support, rank=index + 1, selected=names[index])


def votes_for(lens, offers):
    methods = {
        lens.defs[name].short
        for r in offers
        for name in r["names"]
        if name in lens.defs and lens.defs[name].owner
    }
    votes = Counter()
    for method in sorted(methods):
        votes.update(count(lens, method))
    return votes


def proposals(root, record):
    lens = Lens(root, legacy_locations=True)
    assert lens.digest == record["source"]
    offers = record["offers"]
    index = {sha256(c.site.encode()).hexdigest()[:14]: c for c in lens.calls.values()}
    assert len(index) == len(lens.calls)
    votes = votes_for(lens, offers)
    answers = []
    decisions = []
    for r in offers:
        assert set(r) == {"key", "names", "weights", "protected"}
        result = choose(r["names"], r["weights"], votes)
        decision = dict(key=r["key"], **result)
        answers.append(decision)
        decisions.append((index[r["key"]], result["selected"], r["protected"]))
    assert len(set(a["key"] for a in answers)) == len(answers)
    return lens, decisions, answers


def receipt(record, answers):
    return dict(
        uid=record["uid"],
        inputs=fingerprint(record),
        answers=answers,
        changes=sum(row["rank"] > 1 for row in answers),
    )


def record_all(folder, records):
    result = []
    for uid, record in zip(DEV, records, strict=True):
        assert set(record) == {"uid", "offers", "source"} and uid == record["uid"]
        _, _, answers = proposals(folder / str(uid), record)
        item = receipt(record, answers)
        print(uid, "changes", item["changes"], flush=True)
        result.append(item)
    return result


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4:
        raise SystemExit("Pass the masked parent, input JSON and proposal file")
    folder, src, dest = map(Path, sys.argv[1:])
    data = record_all(folder, json.loads(src.read_text()))
    if dest.exists():
        assert data == json.loads(dest.read_text())
    write(dest, data)
