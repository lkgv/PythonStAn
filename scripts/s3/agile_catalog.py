"""Verify and expose the unscored production catalog for controlled paired decisions.

The independent generator includes no runtime data. Its original production sources
and the checked catalog remain local. The supplementary public snapshot contains
the generator, commitments and sizes only.
"""

from __future__ import annotations

import ast
import csv
import gzip
import json
import sys
from pathlib import Path

from scripts.s3 import agile_budget as m
from scripts.v31.fp_prepare import use
from scripts.v31.s3_tables import emit, read

p = m.p
NINE = m.bank.UIDS
REC = {
    "sealed": "3e3d06979bc4b586ab6ee523ab1db5d798d3c1a18c7d76c0a28ee5527836c32d",
    "bridge_sealed": "eac01bca762561fb9a27af6c144d5ad7c2203e4e752f9083fa5805823e42de5a",
    "precheck_sealed": "7e0df5faac942ca95ac34f3197f2fa979743ffd894b31d5c8d86887678dde185",
    "catalog_sealed": "cfecab50444cc3559a13b6c792648d3d6df1588bd46700e9856817e45e55252c",
}
FILE = m.PUB / "scale3_agile_catalog.json"
SOURCE = (
    "panel.py",
    "menu.py",
    "policies.py",
    "produce.py",
    "plan.md",
    "source_tests.py",
    "bridge.py",
    "adapter_plan.md",
    "native_precheck.py",
    "precheck_plan.md",
    "catalog_plan.md",
    "emit_catalog.py",
    "catalog_projection.py",
    "catalog_test.py",
    "catalog_verify.py",
    "audit.py",
    "precheck_test.py",
    "synthetic/example.py",
)
PANEL = "source-menu-v1"


def encoded(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def key(*parts):
    return p.sha(encoded(parts))[:32]


def guarded(root, k, sha=None):
    path = root / k
    if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
        raise ValueError("Unexpected catalog path")
    b = path.read_bytes()
    if sha is not None and p.sha(b) != sha:
        raise ValueError("Digest mismatch")
    return b


def receipts(root):
    return {
        folder: json.loads(guarded(root, folder + "/receipt.json", sha))
        for folder, sha in REC.items()
    }


def verify(bundle):
    assert set(bundle["code"]) == set(SOURCE)
    docs = bundle["receipts"]
    assert set(docs) == set(REC)
    for k in REC:
        assert (
            p.sha(bundle["raw"][k].encode()) == REC[k] and json.loads(bundle["raw"][k]) == docs[k]
        )
    for k, b in bundle["code"].items():
        if k.endswith(".py"):
            ast.parse(b, k)
    sig = {k: p.sha(b.encode()) for k, b in bundle["code"].items()}
    assert all(sig[k] == v for k, v in docs["sealed"]["scripts"].items())
    for folder, tool, protocol in [
        ("catalog_sealed", "emit_catalog.py", "catalog_plan.md"),
        ("precheck_sealed", "native_precheck.py", "precheck_plan.md"),
    ]:
        doc = docs[folder]
        assert sig[tool] == doc["script"] and sig[protocol] == doc["plan"]
    assert docs["catalog_sealed"]["check"] == REC["precheck_sealed"]
    assert docs["catalog_sealed"]["source"] == REC["sealed"]
    assert docs["catalog_sealed"]["schema"] == PANEL
    assert set(map(int, docs["sealed"]["projects"])) == set(NINE)
    body = bundle["capacity"]
    assert p.sha(body.encode()) == docs["catalog_sealed"]["files"]["capacity.csv"]
    table = list(csv.DictReader(body.splitlines()))
    assert [int(r["uid"]) for r in table[:-1]] == list(NINE)
    final = table[-1]
    assert final["uid"] == "all"
    for k in final:
        if k == "uid":
            continue
        agg = max if k == "max_width" else sum
        assert agg(int(x[k]) for x in table[:-1]) == int(final[k])
    assert [int(final[k]) for k in ("choices", "sites", "multi", "multi_displays")] == [
        43652,
        12536,
        5880,
        11926,
    ]
    return table


def create(root):
    docs = receipts(root)
    cat = docs["catalog_sealed"]
    code = {k: guarded(root, k).decode() for k in SOURCE}
    counts = guarded(root / "catalog_sealed", "capacity.csv", cat["files"]["capacity.csv"]).decode()
    raw = {k: guarded(root, k + "/receipt.json", REC[k]).decode() for k in REC}
    data = dict(code=code, receipts=docs, raw=raw, capacity=counts)
    verify(data)
    use(FILE, data)


def select(root, uid, meta):
    if type(uid) is not int or uid not in NINE:
        raise ValueError("Unexpected project")
    info = meta["sealed"]["projects"][str(uid)]
    original = gzip.decompress(guarded(root, f"sealed/p{uid}.json.gz", info["compressed"]))
    assert p.sha(original) == info["hash"]
    source = json.loads(original)
    native = meta["precheck_sealed"]["projects"][str(uid)]
    check = json.loads(guarded(root, f"precheck_sealed/p{uid}.json", native))
    rows = []
    for name in ("sites", "displays"):
        f = f"{name}.{uid}.json.gz"
        sha = meta["catalog_sealed"]["files"][f]
        rows.append(json.loads(gzip.decompress(guarded(root / "catalog_sealed", f, sha))))
    sites, groups = rows
    assert sites["schema"] == PANEL
    assert source["uid"] == check["uid"] == sites["uid"] == groups["uid"] == uid
    assert source["manifest"] == check["manifest"]
    revision = sites["revision"]
    assert revision == groups["revision"] == source["manifest"]["production_hash"]
    return source, sites, groups, set(check["eligible"])


def inspect(root, uid, meta):
    source, sites, displays, allow = select(root, uid, meta)
    index = {}
    touched = set()
    for site in sites["sites"]:
        h, span = site["scope"], site["span"]
        assert site["site"] == key(
            "site-v1", uid, sites["revision"], h, span, site["operation"], site["action"]
        )
        assert site["site"] not in index
        index[site["site"]] = site
        for entry in site["choices"]:
            j = entry["option"]
            assert j in allow and j not in touched
            touched.add(j)
            i, t, _flags, defs, cheap, context, basis = source["options"][j]
            assert t == entry["target"] and entry["endpoint"] == key("residual", uid, h, t)
            assert source["sites"][i][:2] == [h, span]
            assert entry["choice"] == key("choice-v1", site["site"], t)
            assert defs == [[entry["declaration"], entry["binding"]]]
            entry.update(cheap=cheap, context=context, basis=basis)
    blocks = {}
    seen = set()
    for b in displays["paired"]:
        k = b["group"]
        assert k == key("paired-v1", b["site"], b["a"]) and k not in blocks
        assert b["a"] == b["b"][::-1] and 1 <= len(b["a"]) <= 32
        site = index[b["site"]]
        d = {c["choice"]: c for c in site["choices"]}
        assert len(d) == len(site["choices"])
        options = [d[s] for s in b["a"]]
        assert not seen.intersection(b["a"])
        seen.update(b["a"])
        blocks[k] = dict(uid=uid, group=k, site=site["site"], options=options)
    assert len(seen) == len(touched)
    return index, blocks


def main(args):
    if len(args) == 2 and args[0] == "--capture":
        create(Path(args[1]))
    data = read(FILE)
    table = verify(data)
    if len(args) == 2 and args[0] == "--tree":
        root = Path(args[1])
        assert not root.exists()
        root.mkdir(parents=True)
        for k in SOURCE:
            path = root / k
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("x") as stream:
                stream.write(data["code"][k])
    elif len(args) == 2 and args[0] == "--capture":
        for uid, r in zip(NINE, table[:-1], strict=True):
            sites, blocks = inspect(Path(args[1]), uid, data["receipts"])
            assert len(sites) == int(r["sites"]) and len(blocks) == int(r["pairs_of_displays"])
            print(uid, len(sites), len(blocks), flush=True)
    elif args != ["--check"]:
        raise ValueError("Use --check or --tree NEW_DIRECTORY")
    emit("agile_catalog_capacity", table, args[0] == "--capture")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    main(sys.argv[1:])
