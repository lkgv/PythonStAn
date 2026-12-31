"""Paired library entry audit. Include all authorized nine-arm and matched-policy receipts."""
from __future__ import annotations

import csv
import io
import json
import sys
from types import MappingProxyType

from scripts.v31.fp_dev_receipts import PUBLIC
from scripts.v31.fp_matrix import MAIN
from scripts.v31.fp_transfer_panels import ARMS, compare, validate
from scripts.v31.native import NAMES, write

FIRST = MappingProxyType({15: MAIN, 17: ARMS, 28: ARMS, 41: ARMS})
NAMESPACES = MappingProxyType({x: ("external_"+x, "external_"+x) for x in ("reference", "native")})
COMP = (("reference", "native"),)


def exposure(x, arm):
    assert x["nameable"] == x["escaped"] == x["declared_external"]
    assert not x["posthoc_type_withdrawals"]
    assert not x["posthoc_reach_inclusive"]
    if arm in ("C0", "CL"):
        assert not x["open_parameter"] and not x["separate_input"]
    else:
        assert x["parameters"] == x["open_parameter"]
        assert x["split"] == x["separate_input"]


def table(uid, arms, unit):
    validate(unit, uid, "library", NAMESPACES, COMP, arms)
    for a in arms:
        for group in NAMESPACES:
            info = unit["receipts"][group][a]
            ext = info["exposure"]
            if group == "native":
                exposure(ext, a)
            else:
                assert not ext["declared_external"]
            row = unit["scores"][group]
            result = row["arms"][a]
            graph = row["direct"]["Production"][a]
            reach = result["reach"]["combined"]
            v = reach[reach["current"]]
            proof = graph["support"]
            yield dict(uid=uid, project=NAMES[uid], arm=a, trial=group, **ext, **graph["graph"],
                       joint_hits=proof["joint"]["hits"], linked=proof["linked"]["hits"],
                       types_closed=result["types"]["types"]["summary"]["Production"]["closed"],
                       violations=result["types"]["types"]["summary"]["Production"]["closed_violations"],
                       dead=result["types"]["types"]["summary"]["Production"]["dead"],
                       exits=result["types"]["types"]["summary"]["Production"]["exits"],
                       checked=v["checked"], omitted=v["omitted"], decoys=v["decoys"],
                       retained_decoys=v["retained_decoys"], negatives=v["negatives"],
                       silence=v["false_silences"], raw_silences=reach["before"]["false_silences"],
                       raw_negatives=reach["before"]["negatives"], verdict=reach["current"])


def emit(name, design, build=False):
    path = PUBLIC / (name + ".json")
    if build:
        rows = {str(i): compare(i, "library", NAMESPACES, COMP, a) for i, a in design.items()}
        write(path, rows)
    rows = json.loads(path.read_bytes())
    assert set(rows) == set(map(str, design))
    entries = [r for i, arms in design.items() for r in table(i, arms, rows[str(i)])]
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(entries[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(entries)
    data = out.getvalue().encode()
    if build:
        path.with_suffix(".csv").write_bytes(data)
    assert data == path.with_suffix(".csv").read_bytes()
    print(name, len(entries), "paired library arm observations")
    return rows


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise RuntimeError("Use --build to record or no flag to verify.")
    emit("external_preflight", FIRST, bool(sys.argv[1:]))
