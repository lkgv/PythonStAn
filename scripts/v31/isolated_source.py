"""Rebuild the source selector on a fresh tree excluding test modules, before scoring."""

from __future__ import annotations

import json
import os
import sys
from hashlib import sha256
from pathlib import Path, PurePosixPath

from scripts.v31.native import DEV, canonical, is_test, solve, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.provider import MODEL, canonical as encode
from scripts.v31.replay_receiver import DECISIONS

from pythonstan.frontend.semantic_index_v31 import Lens, production
from pythonstan.untrusted_llm.investigate_v31 import Investigator

MANIFEST = PUB / "masked_inputs.json"


def include(name):
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or p.suffix != ".py" or str(p) != name:
        raise ValueError("Invalid source path")
    key = ".".join(p.with_suffix("").parts).removesuffix(".__init__").removeprefix("src.")
    assert production(key) == (not is_test(key))
    return production(key)


def hashroot(root):
    return {
        str(p.relative_to(root)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*.py"))
        if p.is_file() and not p.is_symlink()
    }


def copy_kept(root, destination, inputs):
    if not root.is_dir() or destination.exists() or destination.is_symlink():
        raise ValueError("Use a fresh output path")
    assert hashroot(root) == inputs
    kept = {p: h for p, h in inputs.items() if include(p)}
    assert kept
    for name, digest in kept.items():
        path = root / name
        assert not path.is_symlink() and path.resolve().is_relative_to(root.resolve())
        data = path.read_bytes()
        assert sha256(data).hexdigest() == digest
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            out.write(data)
    assert hashroot(destination) == kept
    return kept


def verify(root, uid):
    info = json.loads(MANIFEST.read_text())[str(uid)]["files"]
    held = {n: h for n, h in info.items() if include(n)}
    assert hashroot(root) == held
    lens = Lens(root, legacy_locations=True)
    assert lens.digest == json.loads(DECISIONS.read_text())[str(uid)]["source"]
    return lens, dict(
        removed=len(info) - len(held), kept=len(held), files=fingerprint(held), source=lens.digest
    )


def request(uid, chooser, ticket):
    label = f"lens.{uid}.{ticket.ident}.canonical.1"
    job = dict(
        label=label,
        messages=chooser.prompt(ticket, "canonical", True),
        thinking=False,
        max_tokens=160,
    )
    return sha256((MODEL + encode(job)).encode()).hexdigest()


def ticket(uid, chooser, t, closed):
    target = t.site
    return dict(
        key=t.ident,
        scope=target.host.name,
        line=target.node.lineno,
        column=target.node.col_offset,
        protected=target.location in closed,
        candidates=t.choices,
        allowed=chooser.allowed(t),
        static=t.choices[0],
        request=request(uid, chooser, t),
    )


def schedule(uid, lens, edges):
    chooser = Investigator(lens, edges)
    offers = chooser.collect()
    for row in offers:
        chooser.investigate(row)
    ranked = sorted(
        offers, key=lambda t: (-int(len(t.choices) > 1), -min(50, t.weights[0]), t.ident)
    )[:80]
    closed = {(canonical(u), n) for u, _, n, k in edges if k == "Exact"}
    items = [ticket(uid, chooser, t, closed) for t in ranked]
    assert len({t["key"] for t in items}) == len(items)
    return dict(pool=len(offers), offers=items)


def derive(base, dest, uid):
    if uid not in DEV:
        raise ValueError("Unknown project")
    output = dest / str(uid)
    root = output / "source"
    inputs = json.loads(MANIFEST.read_text())[str(uid)]["files"]
    copy_kept(base / str(uid), root, inputs)
    lens, info = verify(root, uid)
    raw, _, _, _ = solve(root, "Target-1B")
    assert raw["settled"] and not raw["exhausted"]
    graph = {k: fingerprint(raw[k]) for k in ("edges", "types", "raw")}
    proposal = schedule(uid, lens, raw["edges"])
    lock = dict(uid=uid, inventory=info, graph=graph, **proposal)
    write(output / "target.json", raw)
    write(output / "lock.json", lock)
    print(
        uid,
        info["kept"],
        info["removed"],
        proposal["pool"],
        len(proposal["offers"]),
        fingerprint(lock),
        flush=True,
    )


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) < 4:
        raise SystemExit("Use hash seed 0, masked trees, new destination and project IDs")
    for project in map(int, sys.argv[3:]):
        derive(Path(sys.argv[1]), Path(sys.argv[2]), project)
