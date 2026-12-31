"""Validate two separate historical reference sources without opening another project."""
from __future__ import annotations

from hashlib import sha256
import json
from zipfile import ZipFile

from scripts.v31.fp_domain import digest
from scripts.v31.native import ROOT, canonical
from scripts.v31.s3_sources import PANEL

REFERENCE = "552ae957b6228bf626aff02335549006c59f6577"


def archived(uid):
    assert uid in PANEL
    raw = json.loads((ROOT / "benchmark/dypybench/trace_denominators.json").read_bytes())
    entry, = [r for r in raw if r["project_id"] == uid]
    assert entry["runtime_type_observation_count"] == 0
    return dict(name=entry["project_name"], pairs=entry["in_project_distinct_edge_count"],
                exact=entry["exact_caller_in_project_distinct_edge_count"],
                raw=entry["raw_distinct_edge_count"], digest=digest(entry))


def object_ids(path):
    for record in path.read_bytes().split(b"\0"):
        if record.endswith(b".py"):
            head, rel = record.decode().split("\t", 1)
            yield rel, head.split()[-1]


def snapshot(base, uid):
    ref = archived(uid)
    directory = base / "bench" / ref["name"]
    prefix = "benchmark_out/" + ref["name"] + "/Snapshot-A/"
    project = dict(object_ids(base / f"{uid}.objects"))
    witness = {}
    for name, oid in object_ids(directory / "prod.objects"):
        assert name.startswith(prefix)
        rel = name.removeprefix(prefix)
        assert project[rel] == oid
        witness[rel] = oid
    assert witness
    target = "02_dynamic_cg_and_reach_gt.json"
    with ZipFile(directory / "truth.zip") as archive:
        assert archive.namelist().count(target) == 1
        raw = archive.read(target)
    key = sha256(raw).hexdigest()
    pointer = (directory / target).read_text().splitlines()
    assert pointer == ["version https://git-lfs.github.com/spec/v1",
                       "oid sha256:" + key, "size " + str(len(raw))]
    data = json.loads(raw)
    pairs = set()
    outside = set()
    for row in data["E_dyn_fn"]:
        a, b = row["caller_sym_id"], row["callee_sym_id"]
        files = [k.split(":", 1)[0] for k in (a, b)]
        outside.update(k for k in files if k not in witness)
        if all(k in witness for k in files):
            pairs.add(tuple(canonical(k.split(":", 2)[-1]) for k in (a, b)))
    result = dict(reference=REFERENCE, snapshot_files=len(witness), snapshot_sha256=digest(witness),
                  raw_function=len(data["E_dyn_fn"]), pairs=len(pairs),
                  raw_sites=len(data["E_dyn_site"]), outside_files=len(outside),
                  ledger_sha256=key, pairs_sha256=digest(sorted(pairs)))
    return dict(dynapyt=ref, snapshot=result), pairs
