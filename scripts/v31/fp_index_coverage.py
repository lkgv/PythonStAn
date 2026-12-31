"""Independent production inventory, query round trips and historical menu audit."""
from __future__ import annotations

import ast
import json
import sys

from pythonstan.frontend.semantic_index_v31 import production, token_id
from scripts.v31.fp_directory import MASK, WORK, read
from scripts.v31.native import write
from scripts.v31.native_report import PUB

UID = 28
OUT = PUB / "index_coverage.json"
FIELD = "wtforms.fields.core.Field"


def inventory():
    def visit(nodes, prefix):
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                classes.add(prefix + "." + node.name)
                visit(node.body, prefix + "." + node.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names.add(prefix + "." + node.name)

    names, classes = set(), set()
    src = MASK / str(UID) / "src"
    for path in sorted((src / "wtforms").rglob("*.py")):
        mod = ".".join(path.relative_to(src).with_suffix("").parts).removesuffix(".__init__")
        visit(ast.parse(path.read_bytes()).body, mod)
    return classes, names


def pages(d, *query):
    for start in range(0, 4096, 32):
        batch = d.page([*query, start])
        yield from batch
        if len(batch) < 32:
            return
    raise ValueError("unbounded result")


def _check_queries(d, p):
    classes, names = inventory()
    assert classes == {k for k in p.classes if k.startswith("wtforms.")}
    assert names == {k for k in p.defs if k.startswith("wtforms.")}
    assert names <= d.index.defs.keys() and classes <= d.index.classes.keys()
    scoped = {q for q in names if p.defs[q].owner}
    for q in scoped:
        fn = p.defs[q]
        assert q in pages(d, "lookup_mro_prefix", fn.owner, fn.short)
    return classes, names, scoped


def _fixture_names(d, p):
    fixtures = [set(t.choices + t.extras) - p.defs.keys() for t in d.open.values()]
    extras = [set(t.extras) - p.defs.keys() for t in d.open.values()]
    assert all(not production(d.index.defs[q].module) for group in fixtures for q in group)
    return fixtures, extras


def _descendants(d, p, classes):
    descendants = {q for q in pages(d, "find_subclasses", FIELD) if q in classes}
    actual = {q for q in classes if FIELD in p.discover_bases(q)}
    original = {q for q in classes if FIELD in p.ancestry(q)}
    assert actual == descendants
    return descendants, actual, original


def coverage():
    d = read(UID)
    p = d.prod
    classes, names, scoped = _check_queries(d, p)
    descendants, actual, original = _descendants(d, p, classes)
    widgets = {q: sorted(pages(d, "lookup_mro_prefix", q, "__call__"))
               for q in sorted(classes) if q.startswith("wtforms.widgets.")}
    validators = sorted(q for q in names if p.defs[q].short.startswith("validate_"))
    fixtures, extras = _fixture_names(d, p)
    assert not p.ambiguous and len({token_id(q) for q in names}) == len(names)
    return dict(
        production=dict(modules=len(p.modules), definitions=len(p.defs), classes=len(p.classes),
                        calls=len(p.calls), digest=p.digest, ambiguous=sorted(p.ambiguous)),
        package=dict(definitions=len(names), classes=len(classes), verified_method_queries=len(scoped)),
        all_files=dict(definitions=len(d.index.defs), classes=len(d.index.classes), digest=d.index.digest),
        field_descendants=sorted(descendants), newly_reachable=sorted(actual - original),
        widgets=widgets, validate_prefix=validators,
        validation_methods=sorted(q for q in names if p.defs[q].short == "validate"),
        seed_sites=len(d.open), with_extras=sum(map(bool, extras)),
        fixture_symbols=sorted(set.union(*fixtures)), with_fixtures=sum(map(bool, fixtures)),
    )


def old_panel():
    def part(data):
        return next(r for r in data if r["uid"] == UID)

    old = part(json.loads((PUB / "position_evidence.json").read_text()))["sites"]
    saved = part(json.loads((WORK / "retrieval_witness.json").read_text()))
    directory = json.loads((PUB / "fixpoint_directory.json").read_text())[str(UID)]["directory"]
    menu = {t["key"]: t for t in directory["rows"]}
    sites = {k: r["passed"]["both"]["exact"] for k, r in old.items()}
    missing = {k for k, v in sites.items() if v["count"] and not v["menu"]}
    look = []
    for row in saved["rows"]:
        k = row["key"]
        if k in missing:
            found = {f["target"] for f in row["outside"]}
            assert len(found) == sites[k]["count"]
            t = menu[k]
            look.append(dict(key=k, witnessed=sorted(found), primary=sorted(found & set(t["choices"])),
                             extra=sorted(found & set(t["extras"]))))
    assert {r["key"] for r in look} == missing
    return dict(eligible=len(sites), observed=sum(bool(r["count"]) for r in sites.values()),
                initial=sum(bool(r["menu"]) for r in sites.values()), missing=look)


def check(data):
    old, info = data["position"], data["index"]
    assert all(v for v in info["widgets"].values())
    assert info["validate_prefix"] and len(info["field_descendants"]) == 32
    assert len(old["missing"]) == old["observed"] - old["initial"] == 18
    assert all(r["primary"] or r["extra"] for r in old["missing"])
    print(info["production"], info["package"])
    print("widgets", len(info["widgets"]), "validators", info["validate_prefix"])
    print("fixture", info["with_extras"], info["with_fixtures"], len(info["fixture_symbols"]))
    print("old", old["observed"], "outside", len(old["missing"]))


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    if sys.argv[1:] == ["--record"]:
        result = dict(index=coverage(), position=old_panel())
        check(result)
        write(OUT, result)
    else:
        result = json.loads(OUT.read_text())
        check(result)
        if sys.argv[1:] == ["--source"]:
            assert coverage() == result["index"]


if __name__ == "__main__":
    main()
