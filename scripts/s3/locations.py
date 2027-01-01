"""Recover gate locations and inspect MRO hook spellings without re-solving.

Locations use the last non-require frame retained by the registered logger.
Keep all possible source matches if a short name and line are ambiguous.
The companion inventory counts syntactic writes. It never treats the absence
of an AST assignment as a proof of the absence of mutation.
"""
from __future__ import annotations

import ast
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from scripts.v31.fp_directory import MASK
from scripts.v31.fp_domain import digest
from scripts.v31.input_audit import files, require
from scripts.v31.native import ROOT, write
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import MANIFEST, checksum
from scripts.v31.s3_panel import driver, locked, module
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import MODES, collect, emit

ORDER = "pythonstan/tcb_core/gates/property_order_v31.py"
HOOK_FILE = PUB / "scale3_order_stores.json"


def gate_index():
    files_by_name = json.loads(MANIFEST.read_bytes())
    by_reason = defaultdict(list)
    for path, signature in files_by_name.items():
        if not path.startswith("pythonstan/tcb_core/gates/"):
            continue
        assert checksum(ROOT / path) == signature
        data = (ROOT / path).read_bytes()
        for node in ast.walk(ast.parse(data)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for i in range(node.lineno, node.end_lineno + 1):
                    by_reason[f"{node.name}@{i}"].append(path)
    return by_reason


def hook_name(n):
    return isinstance(n, ast.Name) and n.id == "hooks"


def assignment(fn):
    [node] = [n for n in fn.body if isinstance(n, ast.Assign) and any(map(hook_name, n.targets))]
    return ast.literal_eval(node.value)


def order_hooks():
    path = ROOT / ORDER
    assert checksum(path) == json.loads(MANIFEST.read_bytes())[ORDER]
    [fn] = [n for n in ast.parse(path.read_bytes()).body if isinstance(n, ast.FunctionDef) and n.name == "order"]
    hooks = assignment(fn)
    [gate] = [n for n in fn.body if isinstance(n, ast.Expr) and
              any(map(hook_name, ast.walk(n)))]
    assert isinstance(hooks, set) and all(isinstance(v, str) for v in hooks)
    return frozenset(hooks), f"{fn.name}@{gate.lineno}"


def scan(data, names):
    tree = ast.parse(data)
    parents = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
    for n in ast.walk(tree):
        if not isinstance(n, ast.Attribute) or n.attr not in names or isinstance(n.ctx, ast.Load):
            continue
        chain, scope = [], n
        while scope in parents:
            scope = parents[scope]
            if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                chain.append(scope.name)
        yield dict(name=n.attr, line=n.lineno, column=n.col_offset, scope=".".join(reversed(chain)),
                   context=type(n.ctx).__name__, simple_base=n.value.id if isinstance(n.value, ast.Name) else "")


def acquire(uid, names):
    root = MASK / str(uid)
    originals = locked(uid)
    require(uid, originals, files(root))
    library = {k: v for k, v in originals.items() if not driver(uid, module(k))}
    rows = [dict(source=k, sha256=originals[k], **item) for k in sorted(originals)
            for item in scan((root / k).read_bytes(), names)]
    return dict(uid=uid, hooks=sorted(names), full=digest(originals), library=digest(library), stores=rows)


def identify(directions, sources):
    counts = Counter()
    statements = defaultdict(set)
    for i, kind, reason, visits in directions:
        counts[kind, reason] += visits
        statements[kind, reason].add(i)
    for (status, reason), total in sorted(counts.items()):
        hits = sorted(set(sources.get(reason, ()))) if status == "refused" else []
        yield dict(verdict=status, reason=reason, checks=total, statements=len(statements[status, reason]),
                   matches=len(hits), sources=" ".join(hits))


def full_index(groups, sources):
    for group in groups:
        for r in group["arms"]:
            if r["k"] != 200 or r["label"] != "L":
                continue
            rows = list(identify(r["execution"]["directions"], sources))
            assert sum(n["checks"] for n in rows) == r["measures"]["property_directed_attempts"]
            for line in rows:
                yield dict(uid=r["uid"], mode=r["mode"], **line)


def present(obj, mode, key):
    stores = [s for s in obj["stores"] if mode == "full" or not driver(obj["uid"], module(s["source"]))]
    assert all(s["name"] in key and s["context"] in {"Store", "Del"} for s in stores)
    return stores


def incidence(groups, panel, key, reason):
    by_uid = {p["uid"]: p for p in panel}
    assert set(by_uid) == set(PANEL)
    for group in groups:
        uid, mode = group["uid"], group["mode"]
        if uid not in PANEL:
            continue
        obj = by_uid[uid]
        assert obj["hooks"] == sorted(key) and mode in MODES
        stores = present(obj, mode, key)
        [row] = [r for r in group["arms"] if r["label"] == "L" and r["k"] == 200]
        assert obj[mode] == row["inputs"]
        yield impact(row, stores, reason)


def impact(row, stores, reason):
    visits = row["execution"]["directions"]
    refused = [(i, count) for i, status, where, count in visits if status == "refused" and where == reason]
    return dict(uid=row["uid"], mode=row["mode"], reason=reason, visits=sum(v[3] for v in visits),
               affected_checks=sum(n for _, n in refused), affected_sites=len({i for i, _ in refused}),
               syntactic_writes=len(stores), names=" ".join(sorted({s["name"] for s in stores})),
               source=row['inputs'], details=digest(stores))


def release(groups, build):
    names, reason = order_hooks()
    index = gate_index()
    assert index[reason] == [ORDER]
    if build:
        write(HOOK_FILE, [acquire(uid, names) for uid in PANEL])
    panel = json.loads(HOOK_FILE.read_bytes())
    emit("gate_locations", full_index(groups, index), build)
    emit("order_incidence", incidence(groups, panel, names, reason), build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build or no arguments")
    release(collect(), bool(sys.argv[1:]))
