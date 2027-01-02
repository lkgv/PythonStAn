"""Precommit policy identities, then run one isolated native cell per process."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from scripts.s3.coupled9 import preflight
from scripts.s3.coupled9.frame_archive import commit, encoding, publish
from scripts.s3.coupled9.inventory import IDS, INVENTORIES, PANEL, U, read, sha
from scripts.s3.coupled9.observe import calculate
from scripts.s3.coupled9.policy import build
from scripts.v31 import native
from scripts.v31.fp_domain import digest
from scripts.v31.input_audit import files

import pythonstan.tcb_core

BASE = Path(os.environ["ENGINE"]).resolve()
ROOT = Path(os.environ["ROOT"]).resolve()
LOCK = BASE / "seal.json"
HOME = U / "coupled-results" / BASE.name
PLANS = U / "coupled-plans" / BASE.name
FRAMES = U / "coupled-frames" / BASE.name
MODES = ("full", "library")


def _environment():
    if not __debug__ or sys.version_info[:2] != (3, 12) or os.environ["PYTHONHASHSEED"] != "0":
        raise RuntimeError("requires assertions, Python 3.12 and hash seed 0")
    if any(
        os.environ.get(k)
        for k in (
            "DEEPSEEK_API_KEY",
            "DEPESEEK_API_KEY",
            "GEMINI_API_KEY",
            "PYTHONSTAN_LLM_API_KEY",
        )
    ):
        raise RuntimeError("offline replay requires a credential-free job")
    os.umask(0o077)
    assert BASE.parent == (U / "snapshots").resolve()
    assert native.ROOT.resolve() == ROOT
    assert Path(pythonstan.tcb_core.__file__).resolve().is_relative_to(BASE)
    assert Path(__file__).resolve().is_relative_to(BASE)
    assert not any(
        s in sys.modules
        for s in (
            "scripts.s3.launch",
            "scripts.s3.study_measure",
            "x951",
        )
    )


def engine():
    return digest(
        {
            str(p.relative_to(BASE)): sha(p)
            for name in ("pythonstan", "stubs", "scripts/s3/coupled9")
            for p in (BASE / name).rglob("*")
            if p.is_file() and "__pycache__" not in p.parts
        }
    )


def adapters():
    manifest = read(BASE / "scripts/s3/coupled9/adapters.json")
    assert all(
        key.startswith(("scripts/v31/", "scripts/v3/"))
        and (ROOT / key).resolve().is_relative_to(ROOT)
        and sha(ROOT / key) == value
        for key, value in manifest.items()
    )
    for name, module in tuple(sys.modules.items()):
        if name.startswith(("scripts.v31.", "scripts.v3.")) and getattr(module, "__file__", None):
            assert str(Path(module.__file__).resolve().relative_to(ROOT)) in manifest
    return digest(manifest)


def _plan_file(uid, mode):
    assert uid in IDS and mode in MODES
    return PLANS / mode / f"{uid}.json"


def plan(uid, mode, labels=PANEL):
    path = _plan_file(uid, mode)
    assert not LOCK.exists() and not path.exists()
    hashes = engine(), adapters()
    doc = preflight.inspect(uid, mode, labels)
    assert hashes == (engine(), adapters())
    doc.update(uid=uid, mode=mode, engine=hashes[0], adapters=hashes[1])
    print("verified", uid, mode, len(labels), commit(path, encoding(doc)), flush=True)


def _register(obj, uid, mode, labels):
    record = _plan_file(uid, mode)
    stamp = sha(record)
    doc = read(record, stamp)
    assert (doc["uid"], doc["mode"]) == (uid, mode)
    assert doc["engine"] == obj["engine"] and doc["adapters"] == obj["adapters"]
    assert tuple(doc["plans"]) == tuple(labels)
    key = str(uid)
    assert obj["links"].setdefault(key, doc["links"]) == doc["links"]
    obj["sources"].setdefault(key, {})[mode] = doc["source"]
    obj["plan_locks"].setdefault(key, {})[mode] = stamp
    obj["cells"].extend([uid, mode, a] for a in labels)


def seal(pilot=None):
    if LOCK.exists() or HOME.exists() or FRAMES.exists():
        raise FileExistsError(BASE.name)
    obj = dict(
        engine=engine(),
        adapters=adapters(),
        cells=[],
        sources={},
        links={},
        plan_locks={},
        locks=dict(INVENTORIES),
        registration=sha(BASE / "scripts/s3/coupled9/PROTOCOL.md"),
        delivery=True,
        scheduler="isolated native solves, shared B roster K=200",
        purpose="development pilot" if pilot else "All-9 pre-blind convergence",
        modalities=["property and receiver proof", "isolated weak expansion", "coupled", "static"],
        calls=0,
        holdout=0,
    )
    if pilot:
        uid, mode, labels = pilot
        assert "B" in labels and len(set(labels)) == len(labels)
        plan(uid, mode, labels)
        _register(obj, uid, mode, labels)
    else:
        for uid in IDS:
            for mode in MODES:
                _register(obj, uid, mode, PANEL)
        assert len(obj["cells"]) == len({tuple(c) for c in obj["cells"]}) == 216
    stamp = commit(LOCK, encoding(obj))
    print("sealed", len(obj["cells"]), obj["engine"], stamp, flush=True)


def _baseline(uid, mode, label, record, stamp):
    if label == "B":
        return None, None
    path = HOME / mode / f"{uid}.B.json"
    prior = sha(path)
    b = read(path, prior)
    assert [b["uid"], b["mode"], b["label"]] == [uid, mode, "B"]
    assert b["seal"] == stamp and b["settled"] and not b["exhausted"]
    assert b["source_sha256"] == record["source"] and b["engine"] == record["engine"]
    roster = dict(
        source_sha256=b["source_sha256"], projection=dict(universe=b["projection"]["universe"])
    )
    assert digest(roster["projection"]["universe"]) == b["roster_sha256"]
    return roster, prior


def cell(uid, mode, label):
    start = time.process_time_ns()
    assert label in PANEL and uid in IDS and mode in MODES
    stamp = sha(LOCK)
    lock = read(LOCK, stamp)
    key = [uid, mode, label]
    assert key in lock["cells"] and lock["engine"] == engine()
    assert lock["locks"] == INVENTORIES and lock["adapters"] == adapters()
    assert lock["registration"] == sha(BASE / "scripts/s3/coupled9/PROTOCOL.md")
    dest = HOME / mode / f"{uid}.{label}.json"
    if dest.exists():
        raise FileExistsError(dest)
    plan_hash = lock["plan_locks"][str(uid)][mode]
    record = read(_plan_file(uid, mode), plan_hash)
    root, cfg, seed, advisor, meta = build(uid, mode, label, lock["links"][str(uid)])
    assert record["plans"][label] == preflight.signature(meta)
    assert digest(files(root)) == record["source"] == lock["sources"][str(uid)][mode]
    roster, prior = _baseline(uid, mode, label, record, stamp)
    print(
        "begin",
        key,
        meta.get("legacy_quota"),
        meta["witness_offers"],
        lock["engine"][:12],
        flush=True,
    )
    raw, details = calculate(uid, root, cfg, seed, advisor, meta, roster)
    assert record["source"] == raw["source_sha256"] == digest(files(root))
    assert lock["engine"] == engine() and sha(LOCK) == stamp and lock["adapters"] == adapters()
    raw.update(engine=lock["engine"], seal=stamp, baseline=prior, plan_hash=plan_hash)
    if details is not None:
        raw["frame_sha256"] = publish(FRAMES / mode / f"{uid}.{label}.json.gz", details, raw)
    raw["process_ns"] = time.process_time_ns() - start
    result = commit(dest, encoding(raw))
    print(
        "complete",
        key,
        round(raw["process_ns"] / 1.0e9, 3),
        len(raw["edges"]),
        len(raw["raw"]),
        result,
        flush=True,
    )


def main(args):
    _environment()
    if args == ["seal"]:
        seal()
    elif args[0] == "pilot":
        seal((int(args[1]), args[2], tuple(args[3:])))
    elif args[0] == "plan":
        for value in args[1:]:
            uid, mode = value.split(",")
            plan(int(uid), mode)
    else:
        uid, mode, label = args
        cell(int(uid), mode, label)


if __name__ == "__main__":
    main(sys.argv[1:])
