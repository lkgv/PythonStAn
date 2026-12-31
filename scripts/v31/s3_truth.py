"""Strict per-passing-case joins for CPython 3.12. Never imported by proposal builders."""
from __future__ import annotations

import ast
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys

from pythonstan.clients_and_eval.dynamic_truth_tracer import _lexical_scope
from pythonstan.clients_and_eval.masked_type_evaluator import _AnnotationStripper
from scripts.v31.check_identity_all import evidence
from scripts.v31.fp_domain import digest
from scripts.v31.identity_audit import erase
from scripts.v31.native import canonical, write
from scripts.v31.runtime_witness import by_site, labels
from scripts.v31.s3_archive import snapshot
from scripts.v31.s3_panel import driver, inputs, module, raw
from scripts.v31.s3_sources import PANEL

KINDS = ("monitor", "profile")


def valid_tests(c):
    failures = {k for phase, status, k in c["extras"] if status != "passed"}
    return c["links"].keys() - failures - set(c.get("excluded", ()))


def load_capture(path, uid, kind):
    data = path.read_bytes()
    c = json.loads(data)
    assert c["uid"] == uid and c["kind"] == kind and c["revision"].startswith("3.12.")
    assert c["status"] in (0, 1) and len(c["links"]) <= c["outcomes"]["call.passed"]
    assert all(len(k) == 64 for k in c["links"])
    valid = valid_tests(c)
    meta = {k: c[k] for k in ("kind", "revision", "pytest", "collected", "status", "outcomes",
                              "invalid_names", "argv", "cpu")}
    meta["health"] = c.get("health", {})
    meta["type_cases"] = sum(bool(c["links"][k][0]) for k in valid)
    meta["edge_cases"] = sum(bool(c["links"][k][1]) for k in valid)
    for field in ("types", "edges"):
        meta[field] = len(c[field]["passed"])
    meta.update(passing=len(valid), digest=sha256(data).hexdigest(), extras=digest(c["extras"]),
                subtests=c.get("subtests", {}), names=digest(sorted(valid)))
    return c, meta


def rows(c, field):
    if field == "types":
        return [(m, q, l, n, tuple(i), a) for m, q, l, n, i, a in c[field]["passed"]]
    return [tuple(x) for x in c[field]["passed"]]


def case_join(captures, field, valid):
    """Never pair a witness from one test with a matching event from another test."""
    idx = ("types", "edges").index(field)
    x, y = captures
    a, b = [rows(c, field) for c in captures]
    left, right, both = set(), set(), set()
    totals = Counter()
    for key in sorted(valid):
        aa = {a[i] for i in x["links"][key][idx]}
        bb = {b[i] for i in y["links"][key][idx]}
        left.update(aa)
        right.update(bb)
        both.update(aa & bb)
        totals.update(membership=len(aa & bb), identical=int(aa == bb))
    totals.update(monitor=len(left), profile=len(right), either=len(left | right),
                  common=len(left & right), matched=len(both),
                  crossed_only=len((left & right) - both))
    return sorted(both), sorted(left | right), dict(totals)


def coordinates(calls):
    return {(canonical(_lexical_scope(c)), canonical(_lexical_scope(d)))
            for c, line, *_, d in calls if line > 0}


def position(n):
    return n.lineno, n.end_lineno, n.col_offset, n.end_col_offset


def spans(root, masked):
    mapping = defaultdict(list)
    names = set()
    failed = []
    for src in sorted(root.rglob("*.py")):
        rel = src.relative_to(root)
        name = module(rel)
        names.add(name)
        source = ast.fix_missing_locations(_AnnotationStripper().visit(ast.parse(src.read_bytes())))
        target = ast.parse((masked / rel).read_bytes())
        if ast.dump(source) != ast.dump(target):
            failed.append(name)
            continue
        for a, b in zip(ast.walk(source), ast.walk(target), strict=True):
            if isinstance(a, ast.Call):
                mapping[name, position(a)].append(position(b))
    return mapping, names, failed


def resolve(base, uid, events):
    mapping, names, failed = spans(base / "source" / str(uid), inputs(base, uid))
    counts = Counter()
    resolved = set()
    for caller, line, s, t, x, y, dest in events:
        # Resolve a module from the actual file table, keeping only unique span matches.
        possible = []
        parts = caller.split(".")
        for i in range(1, len(parts)):
            mod = ".".join(parts[:i])
            if mod in names:
                possible.extend(mapping.get((mod, (s, t, x, y)), ()))
        if len(possible) != 1:
            counts["ambiguous" if possible else "other_span"] += 1
            continue
        counts["call_span"] += 1
        key = canonical(_lexical_scope(caller)), *possible[0], canonical(_lexical_scope(dest))
        resolved.add(key)
    counts.update(unique=len(resolved), sites=len({r[:-1] for r in resolved}),
                  unaligned_modules=len(failed))
    assert counts["ambiguous"] + counts["other_span"] + counts["call_span"] == len(events)
    return sorted(resolved), dict(counts)


def identity_table(captures, events):
    common = set.intersection(*[
        {(label, meta, tuple(chain)) for label, meta, chain in c["identities"]}
        for c in captures
    ])
    labels_ = {info[0] for *_, info, action in events}
    return sorted(r for r in common if r[0] in labels_)


def _special(chosen, field):
    return len({(m, _lexical_scope(q), v) for m, q, _, v, info, _ in chosen if info[field]})


def view(uid, events, calls, expressions, all_files):
    def included(name):
        return all_files or not driver(uid, name)

    chosen = [r for r in events if included(r[0])]
    points = labels(erase({"types": {"passed": chosen}}), "passed")
    observed = by_site(points)
    pairs = [(a, b) for a, b in calls if included(a) and included(b)]
    expr = [r for r in expressions if included(r[0]) and included(r[-1])]
    return dict(pairs=len(pairs), expressions=len(expr), callsites=len({x[:-1] for x in expr}),
                points=len(points), coordinates=len(observed),
                returns=sum(v == "<return>" for m, q, v in observed),
                class_coordinates=_special(chosen, 1),
                file_coordinates=_special(chosen, -1))


def capture(base, uid, prefix):
    assert uid in PANEL
    source = raw(base, uid)
    history, archive = snapshot(base, uid)
    captures, meta = zip(*(load_capture(base / f"{prefix}-{uid}-{k}/observations.json", uid, k)
                            for k in KINDS), strict=True)
    assert captures[0]["revision"] == captures[1]["revision"]
    assert captures[0]["pytest"] == captures[1]["pytest"]
    valid = valid_tests(captures[0]) & valid_tests(captures[1])
    assert valid
    types, other, mt = case_join(captures, "types", valid)
    calls, union, me = case_join(captures, "edges", valid)
    identity = identity_table(captures, types)
    both, either = sorted(coordinates(calls)), sorted(coordinates(union))
    expr, mapping = resolve(base, uid, calls)
    meta_views = {v: view(uid, types, both, expr, v == "All") for v in ("All", "Production")}
    content = dict(types=types, calls=calls, both=both, either=either, expression=expr, archive=sorted(archive),
                   identity=identity, panel=[], either_sites=len(by_site(labels(erase({"types": {"passed": other}}),
                                                                               "passed"))))
    summary = dict(uid=uid, pin=source["pin"], tree=source["tree"], py_lines=source["py_lines"],
                   files=sum(f.endswith(".py") for f in source["files"]),
                   source=digest(source["files"]), captures=meta, passing=len(valid), passed=digest(sorted(valid)),
                   views=meta_views, exact=mapping, labels=mt, links=me, identity=len(identity),
                   per_field={k: digest(v) for k, v in content.items()}, **history)
    return dict(summary=summary, **content)


def _chains(data, uid, mro):
    chains = defaultdict(set)
    for label, _, chain in data["identity"]:
        if len(chain) and chain[0] == label and label in mro and driver(uid, label):
            chains[label].add(tuple(chain))
    return chains


def _external(data, uid, mro):
    external = {}
    for child, variants in _chains(data, uid, mro).items():
        if len(variants) == 1:
            chain, = variants
            if len(set(chain)) == len(chain):
                external[child] = {k: chain for k in chain[1:] if k in mro[child]
                                   and k in mro and not driver(uid, k)}
    return external


def observations(data, uid, mro):
    assert data["summary"]["uid"] == uid
    assert data["summary"]["per_field"] == {
        k: digest(v) for k, v in data.items() if k != "summary"
    }
    links = {"types": {"passed": data["types"]}}
    seen = by_site(labels(erase(links), "passed"))
    external = _external(data, uid, mro)
    return dict(trace={k: set(map(tuple, data[k])) for k in ("both", "either")},
                types=seen, evidence=evidence([links]), panel=[], external=external,
                all_sites=data["either_sites"], archive=set(map(tuple, data["archive"])),
                expression=set(map(tuple, data["expression"])))


def run(base, uid, prefix):
    result = capture(base, uid, prefix)
    path = base / "truth" / f"{uid}.json"
    if path.exists():
        assert json.loads(path.read_bytes())["summary"]["per_field"] == result["summary"]["per_field"]
    else:
        write(path, result)
    report = result["summary"]
    print(uid, report["passing"], report["views"], report["links"], report["exact"], flush=True)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4 or sys.version_info[:2] != (3, 12):
        raise SystemExit("Use STAGING UID CAPTURE_PREFIX on CPython 3.12.")
    run(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3])
