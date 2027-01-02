"""Recompute the public S6D23 calculations with the Python standard library.

Run from the root with Python 3.12. Verification reads only the registration
and redacted tables. It does not rerun the projects or access any provider.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.s3 import check_s6d23
from scripts.s3.s6d23_review import common as c, derive, exposure, matrix

DIRECTORY = c.BASE / "scale3_s6d23"
SENSITIVITY = "f203054aff8de074133d057fd20415a1b4074cc779a287bdfd5919c3d64d83f3"
LEXICAL = "0e5a02cf5d63df98da597a92ad8ea71c7c4f5be55488847c8b41959404530f27"
COMPONENTS = (*matrix.ALL, "allocation", "allocation_pairs")


def registration():
    c.checked()
    lock, plans = check_s6d23.lock()
    check_s6d23.budgets(lock, plans)
    check_s6d23.pilots()
    expected = {"sensitivity": SENSITIVITY, "lexical": LEXICAL, "allocation": exposure.PLAN}
    for name, pin in expected.items():
        path = c.BASE / ("scale3_s6d23_" + name + "_plan.json")
        assert c.sha(path) == pin
    return expected


def source(path):
    assert path.is_dir() and not path.is_symlink()
    for f in COMPONENTS:
        tab = path / (f + ".csv")
        assert tab.is_file() and not tab.is_symlink()
    bundle = matrix.fetch(path)
    tables = matrix.check(bundle)
    stress = exposure.check(path, tables)
    return bundle, tables, stress


def results(path, *, produce=False):
    plans = registration()
    bundle, tables, stress = source(path)
    outputs = derive.outputs(tables, stress)
    files = {name + ".csv" for name in (*COMPONENTS, *outputs)}
    for key, rows in outputs.items():
        target = path / (key + ".csv")
        generated = c.csv_data(rows)
        if produce:
            c.write_once(target, generated)
        assert not target.is_symlink() and target.read_bytes() == generated, key
    assert files == {p.name for p in path.glob("*.csv")}
    sums = {
        file: dict(rows=len(c.read_csv(path / file)), sha256=c.sha(path / file))
        for file in sorted(files)
    }
    manifest = dict(
        study=c.STUDY,
        engine=c.ENGINE,
        seal=c.SEAL,
        plans=plans,
        builds=[dict(mode=m, projects=len(c.UIDS), arms=len(c.ARMS)) for m in c.MODES],
        scores=len(tables["fingerprints"]),
        lineage_snapshots=sum(bool(s["frame"]) for s in tables["fingerprints"].values()),
        contrasts=len(tables["matches"]),
        cell_tables=COMPONENTS,
        derived_tables=tuple(outputs),
        files=sums,
    )
    stamp = path / "manifest.json"
    data = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    if produce:
        c.write_once(stamp, data)
    assert not stamp.is_symlink() and stamp.read_bytes() == data
    print(
        "Verified",
        manifest["scores"],
        "cells,",
        manifest["lineage_snapshots"],
        "snapshots,",
        manifest["contrasts"],
        "paired comparisons,",
        len(files),
        "public tables",
        flush=True,
    )
    for row in outputs["gates"]:
        print(
            row["mode"], "criteria", row["passed"], "/", row["total"], "net Joint", row["joint_net"]
        )
    print("Manifest SHA-256", c.sha(stamp))
    return bundle, tables, stress, outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=DIRECTORY)
    parser.add_argument(
        "--derive",
        action="store_true",
        help="Populate missing aggregate tables after a complete private collection",
    )
    args = parser.parse_args()
    results(args.directory, produce=args.derive)


if __name__ == "__main__":
    main()
