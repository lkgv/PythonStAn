"""Read only the sealed, production-only proposal lists, never observation panels."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import MappingProxyType

from pythonstan.tcb_core.gates.witness_routes_v31 import Direction
from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q

U = Path(os.environ["U"])
IDS = (6, 39, 40, 15, 17, 23, 28, 41, 46)
COMPARED = ("L", "Allocate", "Scan", "CL")
ARMS = ("B", "U", "P0", "C0", "NoV", "-V", *COMPARED, "OpenScan", "ProofScan", "StaticScan")
PANEL = (
    "B",
    "P0",
    "NoV",
    "-V",
    "Allocate",
    "L",
    "ProofScan",
    "OpenScan",
    "Scan",
    "StaticScan",
    "C0",
    "CL",
)
assert len(set(PANEL)) == len(PANEL) and set(PANEL) <= set(ARMS)
INVENTORIES = MappingProxyType(
    {
        "routes34/manifest": "2767d5030f005b2d6f6436fd4cc171dc573c2f96b96088958ef1213f37d0d30b",
        "routes33/manifest": "fdb6499cbed2fbbe3fc66a4e408f4053d41aaf8284916c27f9d5e184df50a9d4",
        "routes32/manifest": "58d9591a5eec2d134d4562c204d8070d12e7b7d278a104356267bf0503709e70",
        "sketch24/directions": "fbc1557290bd6fade600a784c02914ebd03e7b6fdb0da109acb542ff78c63d30",
        "sketch31/directions": "d968a96450aa4173708ed66bceff55e81a460cba91f92a8fd7d01383f64e81d7",
        "routes29/manifest": "b221ea20a32da56850fd86ba7dd8a3b74a3ff1896fdb4a94f189786639e46230",
        "routes25/manifest": "365282491af714ff84eb55ff5ea926cba08dabd60e94a9610a6494db44d9f891",
        "routes23/manifest": "202b475ff307ad98a9a4df78fc06db14ecc3338ef5b5efd6658b5bd785b0b682",
        "routes22/manifest": "0bd3287715341c98142df9458f7eff01e7d34030cdc676ba48143b9649726c8a",
        "routes21/manifest": "e4461458adf2cc0c1442c05c621faa979917466ddc7280165aa69a7f5213927c",
        "sketch15/directions": "9251558f55f90411ca06094c89cac7f63ecd1f729a48e503c4c2669686cb74ab",
        "routes20/manifest": "a882795030fbb3aac94aa8056ce05b2de29a994c4445980dc79068e3fd087ba2",
        "routes19/manifest": "48789583b63d4c092a9dae013dea0057fcb1678f94a76ea7da9479040f4b4ffa",
        "routes18/manifest": "e599f8470b387bb6208ddbff3e9d96c9b8239697068062950380888c034ba46e",
        "sketch14/directions": "9bbd1345f9dc5e6532c9c4ede882ab3dd331f0b23a2d49289dd80a65d496b4f3",
        "sketch13/directions": "8c51eae7d752e16a2945b2148c952b2a1262842e733485e6fe093d689341c7ca",
        "routes17/manifest": "182ce1d37bf695daf2c49ebb6621b01c05dc364f8be38c64c82b94cf9786a34a",
        "routes16/manifest": "7c5f4a021da466b056c27f6d9360c62dc59f501eafdf34687383a57db379aff8",
        "sketch12/directions": "8972db02d9eb796bf97cf45b235b3cf3fc64a359555ec71a64d930b884e8ee8a",
        "sketch11/directions": "02b105d4196859b4864e76c37c8df3961616fa3e557e461fa1b9508ad87f125f",
        "bridge11/manifest": "2576d843484f67380ca4ad428b4dffef695137efd688323e9fcc173a0475d8bf",
        "sketch10/directions": "120a4749da26dc9504d26984bfd1cef9db637ccfdbac9ac21cb9b0f7d42c71a5",
        "sketch09/directions": "8030cad91f3736b55dca4dfeea2a1388ccb448ee70acfa27b3dc9f9bb016fe62",
        "static05/static": "991a336a64993f929dff6207cc156ab3df7435a0b9d5fa853c30cd21fa89ba85",
        "sketch03/directions": "a371615a2be751f8c050965e9fa902cc1cda5615db76e4a0ce5f0de4bcbc661b",
        "mix06/mix": "12a8061199076f2a7d1c837489b9e2ca3b63622d3ef35d6d976999e8fe3dac49",
        "sketch05/directions": "54f81d8d0caa6c66060bf789e0b32d7e84890325e8725cd37c019ad63fc84f77",
        "fallback07/index": "63ca5688f013c9a8c505d7f66ce385028d9d2d9c70c202566f5a1950e11ca009",
    }
)
KEYS = MappingProxyType(
    {
        "family": K.FAMILY_EVENT,
        "method": K.METHOD_EVENT,
        "access": K.ACCESS_EVENT,
        "nested": K.NESTED_EVENT,
        "ordered": K.PROPERTY_EVENT,
    }
)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def read(p, stamp=None):
    b = p.read_bytes()
    if stamp is not None and hashlib.sha256(b).hexdigest() != stamp:
        raise ValueError(p.name)
    return json.loads(b)


def index(k):
    return read(U / (k + ".json"), INVENTORIES[k])["files"]


def signed(k, u):
    assert u in IDS
    folder = k.split("/")[0]
    path = U / f"{folder}/{u}.json"
    d = read(path, index(k)[str(u)])
    assert d["project" if folder.startswith("routes") else "uid"] == u
    return d


def selection(group, u, arm):
    assert u in IDS and arm in ("Model", "Allocate", "Scan", "Add", "AllocateAdd")
    if group == "mix06":
        keys = read(U / f"mix06/check{u}.json", index("mix06/mix")[str(u)])["files"]
    else:
        keys = index(group + "/directions")
    p = U / group / f"{u}.{arm}.json"
    d = read(p, keys[p.name])
    assert (d["uid"], d["arm"]) == (u, arm)
    return d


def span(where):
    assert len(where) == 4 and all(type(k) is int and k >= 0 for k in where)
    return ".".join(map(str, where))


def path(row):
    h, z, t, k, key, level, family, gaps, steps, reason = row[:10]
    assert not reason and any(
        op == "bind" and label == t and p == z for op, _, _, p, label in steps
    )
    return Direction(h, tuple(z), t, k, key).query()


def event(row):
    h, z, k, members = row
    return Q(h, KEYS[k], span(z), tuple(members))


def annotate(qs):
    return [(q.scope, q.kind.value, q.subject, q.members) for q in qs]


def prepared(u, arm, manifest, *, include9=True):
    assert u in IDS and arm in ARMS
    groups = {}
    if arm in ("B", "U", "NoV"):
        return groups
    # Each deterministic source-only supplement gets the same consideration in
    # all verification-enabled arms. Their distinct meter excludes Stage-1 work.
    for k in ("widgets04", "routes06"):
        d = read(U / k / f"{u}.json", manifest[k])
        assert d["project"] == u
        groups[k] = tuple(path(r) for r in d["catalog"] if r[-1] is None)
    fb = signed("fallback07/index", u)
    groups["fallback07"] = tuple(
        Q(r["h"], K.FALLBACK_EVENT, span(r["z"]), (r["owner"], r["proof"])) for r in fb["rows"]
    )
    if include9:
        groups["implicit11"] = tuple(
            path(x["raw"]) for x in signed("bridge11/manifest", u)["shared"]
        )
    if include9:
        groups["routes16"] = tuple(path(row) for row in signed("routes16/manifest", u)["catalog"])
    if include9:
        groups["routes17"] = tuple(path(row) for row in signed("routes17/manifest", u)["catalog"])
    if include9:
        groups["routes18"] = tuple(path(row) for row in signed("routes18/manifest", u)["catalog"])
    if include9:
        groups["routes19"] = tuple(path(row) for row in signed("routes19/manifest", u)["catalog"])
    if include9:
        groups["routes20"] = tuple(path(row) for row in signed("routes20/manifest", u)["catalog"])
    if include9:
        groups["routes21"] = tuple(path(row) for row in signed("routes21/manifest", u)["catalog"])
    if include9:
        groups["routes22"] = tuple(path(row) for row in signed("routes22/manifest", u)["catalog"])
    if include9:
        groups["routes23"] = tuple(path(row) for row in signed("routes23/manifest", u)["catalog"])
    if include9:
        groups["routes25"] = tuple(path(row) for row in signed("routes25/manifest", u)["catalog"])
    if include9:
        groups["routes29"] = tuple(path(row) for row in signed("routes29/manifest", u)["catalog"])
    if include9:
        groups["routes32"] = tuple(path(row) for row in signed("routes32/manifest", u)["catalog"])
    if include9:
        groups["routes33"] = tuple(path(row) for row in signed("routes33/manifest", u)["catalog"])
    if include9:
        groups["routes34"] = tuple(path(row) for row in signed("routes34/manifest", u)["catalog"])
    if arm in COMPARED:
        tag = "Model" if arm in ("CL", "L") else arm
        groups["sketch03"] = tuple(path(x) for x in selection("sketch31", u, tag)["rows"])
        for k in ("mix06", "sketch05"):
            if k == "mix06":
                option = {"Model": "Add", "Allocate": "AllocateAdd", "Scan": "Scan"}[tag]
                data = selection("sketch24", u, option)
            else:
                data = selection(k, u, tag)
            assert sum(len(x[3]) for x in data["queries"]) == len(data["rows"])
            groups[k] = tuple(event(q) for q in data["queries"])
        if include9:
            assert "sketch09/directions" in INVENTORIES and "sketch10/directions" in INVENTORIES
            groups["sketch09"] = tuple(
                path(x["raw"]) for x in selection("sketch09", u, tag)["rows"]
            )
            groups["sketch10"] = tuple(
                path(x["raw"]) for x in selection("sketch10", u, tag)["rows"]
            )
            groups["sketch11"] = tuple(
                path(x["raw"]) for x in selection("sketch11", u, tag)["rows"]
            )
            groups["sketch12"] = tuple(
                path(x["raw"]) for x in selection("sketch12", u, tag)["rows"]
            )
            groups["sketch14"] = tuple(
                path(x["raw"]) for x in selection("sketch14", u, tag)["rows"]
            )
            groups["sketch15"] = tuple(
                path(x["raw"]) for x in selection("sketch15", u, tag)["rows"]
            )
    return groups


def cost(groups):
    return {
        k: [len(qs), sum(len(q.members) if k in ("mix06", "sketch05") else 1 for q in qs)]
        for k, qs in groups.items()
    }


def sources(u):
    assert u in IDS
    return {k: sha(U / k / f"{u}.json") for k in ("widgets04", "routes06")}
