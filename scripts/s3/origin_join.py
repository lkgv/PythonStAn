"""After the solver process exits, match an independent lattice read to S2R.

Keep all reproductions, including any signature differences. Comparing labels
within a project cannot substitute for comparing the underlying records.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import sys

from scripts.s3.origin_capture import ARMS, TAG
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.s3_solve import filename, validate
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import read


def signatures(raw):
    measured = {key: digest(raw[key]) for key in ("raw", "types", "edges", "attempts", "admissions")}
    measured.update({key+"_plan": raw[key+"_sha256"] for key in ("queries", "roles", "selection")})
    return measured


def failures(proof):
    view = "All" if proof["mode"] == "full" else "Production"
    flags = proof["views"][view]["flags"]
    by_site = {tuple(f["site"]): f for f in flags}
    assert len(flags) == len(by_site)
    for f in proof["views"]["Production"]["flags"]:
        assert f == by_site[tuple(f["site"])] and f["production"]
    return by_site


def incoming(body, name, values):
    item = body.get(name)
    if not item:
        return dict(present=False)
    stored, projected, _, writers = item
    indices = [[i, line, kind] for i, line, kind, _, _ in writers]
    return dict(present=True, stored=values[stored], projected=values[projected], producers=indices)


def path(body, name, values):
    stored, projected, kinds, writers = body[name]
    st = []
    for i, line, kind, inputs, query in writers:
        st.append(dict(stmt=i, line=line, kind=kind, query=None if query is None else values[query],
                       operands=[incoming(body, src, values) for src in inputs]))
    return dict(stored=values[stored], projected=values[projected], bindings=kinds, writers=st)


def select(materials, keys):
    result = {site: [] for site in keys}
    for mod, qual, sid, incomplete, body in materials["scopes"]:
        for slot in body:
            key = mod, qual, slot
            if key in result:
                item = path(body, slot, materials["values"])
                item.update(id=sid, incomplete=incomplete and slot == "<return>")
                result[key].append(item)
    return result


def evidence(base, proof):
    uid, mode, arm = (proof[k] for k in ("uid", "mode", "label"))
    file = filename(base, TAG, mode, uid, arm, 200)
    raw = read(file)
    validate(raw)
    assert raw["source_sha256"] == proof["inputs"]
    assert (raw["uid"], raw["mode"], raw["label"], raw["k"]) == (uid, mode, arm, 200)
    info = read(filename(base, TAG+"_values", mode, uid, arm, 200))
    assert sha256(file.read_bytes()).hexdigest() == info["raw_file"]
    materials = info.pop("materials")
    assert digest(materials) == info["signature"]
    cases = failures(proof)
    records = select(materials, cases)
    projections = [(tuple(r[:3]), r[3:]) for r in raw["types"] if tuple(r[:3]) in cases]
    signed = [dict(site=key, traces=records[key], records=[r for k, r in projections if k == key])
              for key in sorted(cases)]
    costs = {k: raw[k] for k in ("solver_cpu_ns", "cpu_ns", "process_ns", "elapsed_s", "total_s")}
    return dict(**info, comparison=proof["receipt"], source=raw["source_sha256"], signature_set=signatures(raw),
                artifact=digest(raw), costs=costs, cases=signed, scopes=len(materials["scopes"]),
                distinct_values=len(materials["values"]))


def prepare(base, uid, mode, arm):
    assert uid in PANEL and arm in ARMS
    proof = read(filename(base, "s2r_proof", mode, uid, arm, 200))
    rec = evidence(base, proof)
    changed = [k for k, h in rec["signature_set"].items() if h != proof["signatures"][k]]
    use(filename(base, TAG+"_sample", mode, uid, arm, 200), rec)
    print(rec["label"], "signature differences", changed, "cases", len(rec["cases"]),
          "path counts", sorted({len(x["traces"]) for x in rec["cases"]}), flush=True)


if __name__ == "__main__":
    if not __debug__ or not sys.argv[2:]:
        raise ValueError("Use STAGING plus one or more UID:MODE:ARM keys")
    for item in sys.argv[2:]:
        project, build, name = item.split(":")
        prepare(Path(sys.argv[1]), int(project), build, name)
