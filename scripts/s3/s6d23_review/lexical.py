"""Screen signed proof routes for potential private-name exposure, without solving.

The screen deliberately includes identifiers in branches outside the visited
prefix. All flags and unmatched scopes require inspection. We never edit an
event, obtain names from observations or change the registered score.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from pathlib import Path

from scripts.s3.s6d23_review.common import MODES, UIDS, sha

KINDS = ("receipt", "exact", "weak")
FLAGS = ("formal", "name", "attribute", "keyword", "definition", "missing", "ambiguous")


def private(name):
    return bool(name and name.startswith("__") and not name.endswith("__") and "." not in name)


def canonical(name):
    return name.removeprefix("src.").replace(".__init__.", ".").replace(".<locals>.", ".")


def flags(node):
    result = set()
    for child in ast.walk(node):
        for kind, typ, attr in (
            ("formal", ast.arg, "arg"),
            ("name", ast.Name, "id"),
            ("attribute", ast.Attribute, "attr"),
            ("keyword", ast.keyword, "arg"),
            ("definition", ast.FunctionDef | ast.AsyncFunctionDef, "name"),
        ):
            if isinstance(child, typ) and private(getattr(child, attr)):
                result.add(kind)
    return sorted(result)


class Symbols(ast.NodeVisitor):
    def __init__(self):
        self.owners = defaultdict(list)
        self.scope = []
        self.count = Counter()
        self.files = []

    def scan(self, root, paths):
        for rel in sorted(paths):
            path = root / rel
            assert sha(path) == paths[rel]
            name = ".".join(Path(rel).with_suffix("").parts).removesuffix(".__init__")
            self.scope = [name]
            self.rel = rel
            try:
                tree = ast.parse(path.read_bytes(), filename=rel)
            except (ValueError, SyntaxError, UnicodeError):
                self.files.append(rel)
                continue
            self.visit(tree)
        self.count["files"] = len(paths)
        self.count["unparsed"] = len(self.files)

    def visit_ClassDef(self, node):
        self.scope.append(node.name)
        key = canonical(".".join(self.scope))
        self.owners[key].append((self.rel, node.lineno, flags(node)))
        self.count["classes"] += 1
        self.generic_visit(node)
        self.scope.pop()

    def visit_FunctionDef(self, node):
        self.scope.append(node.name)
        key = canonical(".".join(self.scope))
        risk = flags(node)
        self.owners[key].append((self.rel, node.lineno, risk))
        self.count["functions"] += 1
        self.count["private_functions"] += int(bool(risk))
        self.count["private_formals"] += int("formal" in risk)
        self.generic_visit(node)
        self.scope.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def risk(self, name):
        candidates = self.owners.get(canonical(name), ())
        if not candidates:
            return {"missing"}
        finding = set().union(*(row[-1] for row in candidates))
        if len(candidates) > 1:
            finding.add("ambiguous")
        return finding


def inputs(uid, mode, signature):
    from scripts.v31.fp_directory import MASK, WORK
    from scripts.v31.fp_domain import digest
    from scripts.v31.input_audit import files
    from scripts.v31.native import DEV

    assert uid in UIDS and mode in MODES
    root = MASK / str(uid)
    if mode == "library":
        import os

        base = WORK if uid in DEV else Path(os.environ["S"])
        root = base / "library" / str(uid)
    paths = files(root)
    assert digest(paths) == signature
    index = Symbols()
    index.scan(root, paths)
    assert files(root) == paths
    return index


def relevant(record, proof, receipt, callers):
    owners = {record[1], record[2]}
    for step in proof["path"]:
        if step["operation"] in (
            "activation",
            "bind",
            "bind_initializer",
            "capture",
            "decorator_factory",
            "namespace_method",
            "raw_function",
            "bind_new",
        ):
            owners.add(step["symbol"])
    if receipt:
        # Frame identity includes the call statement of its source. The driver
        # may be outside the production mask, so keep the original Full index.
        for _child, _bit, site in receipt["frames"]:
            if site >= 0:
                owners.add(callers.get(site, ""))
    return owners


def events(raw):
    callers = {}
    for row in raw["projection"]["sites"]:
        assert callers.setdefault(row["stmt"], row["scope"]) == row["scope"]
    receipts = {(r["site"], r["host"], r["target"]): r for r in raw["support_audit"]["authority"]}
    assert len(receipts) == len(raw["support_audit"]["authority"])
    for record in raw["witness_events"]:
        site, host, _target, _line, label, event = record
        assert label in {"Exact", "HeuristicSeed"} and event["site"] == site
        key = site, event["host"], event["target"]
        receipt = receipts.pop(key, None)
        if receipt:
            assert label == "Exact" and host == callers.get(site, host)
            assert receipt["request"] == event["proof"]["request"]
        bucket = "receipt" if receipt else "exact" if label == "Exact" else "weak"
        owners = relevant(record, event["proof"], receipt, callers)
        yield key, owners, bucket, record
    assert not receipts


def screen(raw, index):
    out = {
        k: index.count[k]
        for k in ("files", "unparsed", "functions", "private_functions", "private_formals")
    }
    summary = Counter()
    issues = []
    for key, owners, bucket, record in events(raw):
        risk = {name: sorted(index.risk(name)) for name in sorted(owners)}
        categories = set().union(*risk.values())
        summary[bucket] += 1
        if categories:
            summary[bucket + "_flagged"] += 1
            for category in categories:
                summary[bucket + "_" + category] += 1
            issues.append(dict(identity=key, flags=risk, group=bucket, event=record))
    for group in KINDS:
        for suffix in ("", "_flagged", *("_" + k for k in FLAGS)):
            out[group + suffix] = summary[group + suffix]
    return out, issues
