"""Pinned file sets. Query construction reads only masked trees and native B outputs."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from pythonstan.frontend.semantic_index_v31 import production
from scripts.v31.fp_directory import MASK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_library import library
from scripts.v31.input_audit import files, require, require_tree
from scripts.v31.native import ART, DEV
from scripts.v31.s3_sources import PANEL, pins


def driver(uid, name):
    assert uid in DEV + PANEL
    return not production(name) or (uid == 40 and name.split(".")[0] == "t")


def module(rel):
    return ".".join(Path(rel).with_suffix("").parts).removesuffix(".__init__")


def locked(uid):
    assert uid in PANEL
    return json.loads((ART / f"stage0/source/{uid}.json").read_bytes())


def raw(base, uid):
    assert uid in PANEL
    record = json.loads((base / f"{uid}.verified.json").read_bytes())
    spec = pins()[uid]
    assert record["pin"] == spec["commit"] and record["url"] == spec["origin"]
    python = {key: v for key, v in record["files"].items() if key.endswith(".py")}
    require(uid, python, files(base / "source" / str(uid)))
    assert python.keys() == locked(uid).keys()
    return record


def inputs(base, uid, mode="full"):
    assert uid in DEV + PANEL and mode in {"full", "library"}
    src = MASK / str(uid)
    if uid in DEV:
        require_tree(uid, src)
        return src if mode == "full" else library(uid, src)
    full = locked(uid)
    require(uid, full, files(src))
    if mode == "full":
        return src
    dest = base / "library" / str(uid)
    selection = {f: v for f, v in full.items() if not driver(uid, module(f))}
    if not dest.is_dir():
        dest.parent.mkdir(exist_ok=True, parents=True)
        with TemporaryDirectory(dir=dest.parent) as tmp:
            tmp = Path(tmp)
            for rel in selection:
                (tmp / rel).parent.mkdir(exist_ok=True, parents=True)
                (tmp / rel).write_bytes((src / rel).read_bytes())
            require(uid, selection, files(tmp))
            try:
                tmp.rename(dest)
            except OSError:
                if not dest.is_dir():
                    raise
    require(uid, selection, files(dest))
    return dest


def base_edges(base, uid):
    assert uid in PANEL
    data = json.loads((base / f"base/{uid}.json").read_bytes())
    assert data["arm"] == "B" and not data["accepted"] and data["uid"] == uid
    assert data["settled"] and not data["exhausted"] and data["source_sha256"] == digest(locked(uid))
    return data["edges"]
