"""Independent audit of solver publications against the two CPython observers.

Read the masked source only to reconstruct the class graph and normal exits.
Observation files are never passed to the analyzer's solver process.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from pythonstan.clients_and_eval import state_inclusion_auditor as sia
from scripts.v31.check_identity_all import evidence
from scripts.v31.identity_audit import erase
from scripts.v31.native import ROOT, DEV, NAMES, is_test, write
from scripts.v31.native_report import PUB, fingerprint, load
from scripts.v31.runtime_inclusion import exit_sites, frontend, records_for
from scripts.v31.runtime_witness import by_site, captures_for, labels, merge, summary

WORK = ROOT / "runs/fixpoint"
PRIMARY = ("passed", "both")


def structure(uid):
    path = WORK / "shape" / f"{uid}.json"
    if path.exists():
        return json.loads(path.read_text())
    project = frontend(uid)
    mro = {q: sorted(v) for q, v in sia.build_project_mro_map(project).items()}
    exits = [[*k, sia._cfg_reaches_normal_exit(project.sym_index.get_cfg(sid))]
             for k, sid in sorted(exit_sites(project).items())]
    result = dict(uid=uid, mro=mro, exits=exits)
    write(path, result)
    return result


def inventory(raw, projection="types"):
    records = records_for(dict(types=raw[projection]))
    pred = sia._index_records(records)
    full = sia._full_predictions(records)
    return {k: (tuple(sorted(full.get(k, v))) if v else (), o) for k, (v, o) in pred.items()}


def classification(prediction):
    if prediction is None or not prediction[0]:
        return "absent"
    return "open" if prediction[1] else "closed"


def tables(folder, uid, *, identity=True):
    captures = captures_for(folder, uid)
    ordinary = list(map(erase, captures)) if identity else captures
    for phase in ("passed", "all"):
        proof = evidence(captures, phase) if identity else {}
        union = merge(*(labels(r, phase) for r in ordinary))
        for mode in ("both", "either"):
            yield phase, mode, by_site(union[mode]), proof


def misses(key, types, candidates, mro, proof):
    raw, missed, reasons, old = [], [], set(), []
    for concrete in sia._clean_types(types):
        events = proof.get((key, concrete), frozenset())
        if not sia.witnessed_inclusion(concrete, candidates, mro):
            raw.append(concrete)
            if not (concrete.endswith("Meta") and "builtins.type" in sia._clean_types(candidates)):
                old.append(concrete)
        if not sia.witnessed_inclusion(concrete, candidates, mro, events):
            missed.append(concrete)
        if events:
            reasons.update(x.resolution or ("file" if x.file_label else "missing") for x in events)
    return raw, missed, reasons, old


def audit(shape, observations, proof, pred):
    mro = shape["mro"]
    exits = {(m, q, k): reached for m, q, k, reached in shape["exits"]}
    rows = []
    for key, types in observations.items():
        candidates, opened = pred.get(key, ((), True))
        raw, missed, reasons, old = misses(key, types, candidates, mro, proof)
        checked = key in exits and bool(types)
        rows.append(dict(
            site=key, production=not is_test(key[0]), seen=sorted(types),
            state=classification(pred.get(key)), predicted=candidates, missed=missed,
            raw=raw, original=old, proof=sorted(reasons), checked=checked,
            dead=checked and (not exits[key] or (not candidates and not opened)),
        ))
    return rows


def counts(rows, production):
    sites = [r for r in rows if not production or r["production"]]
    known = [r for r in sites if r["state"] != "absent" and sia._clean_types(r["seen"])]
    return aggregate(known, sites)


def aggregate(known, sites):
    closed = [r for r in known if r["state"] == "closed"]
    return dict(
        sites=len(sites), covered=len(known), closed=len(closed),
        hits=sum(not r["missed"] for r in known),
        closed_violations=sum(bool(r["missed"]) for r in closed),
        raw_flags=sum(bool(r["raw"]) for r in closed),
        old_flags=sum(bool(r["original"]) for r in closed),
        open_misses=sum(r["state"] == "open" and bool(r["missed"]) for r in known),
        exits=sum(r["checked"] for r in sites), dead=sum(r["dead"] for r in sites),
    )


def summary_for(uid, products, traces, *, identity=True):
    frame = structure(uid)
    indices = {k: inventory(*pair) for k, pair in products.items()}
    capture = captures_for(traces, uid)
    readings = list(map(erase, capture)) if identity else capture
    old = next(r for r in json.loads((PUB / "runtime_witness.json").read_text()) if r["uid"] == uid)
    results, cases = score_variants(traces, uid, frame, identity, indices)
    bridge = crosswalk(traces, uid, identity, indices)
    return dict(
        uid=uid, summary=results, failed=cases, withdrawn=bridge, structure=fingerprint(frame),
        predictions={k: fingerprint(v[q]) for k, (v, q) in products.items()},
        captures=[dict(**summary(r), old_digest=b["digest"], trace=fingerprint(n))
                  for n, r, b in zip(capture, readings, old["captures"], strict=True)],
    )


def score_variants(traces, uid, frame, identity, indices):
    results, cases = [], {}
    for phase, mode, truth, proofs in tables(traces, uid, identity=identity):
        for label, idx in indices.items():
            rows = audit(frame, truth, proofs, idx)
            for view in ("Production", "All"):
                results.append(dict(
                    uid=uid, project=NAMES[uid], label=label, phase=phase, observers=mode,
                    view=view, **counts(rows, view == "Production")
                ))
            cases[phase + "." + mode + "." + label] = [
                r for r in rows
                if r["dead"] or r["state"] == "closed" and (r["raw"] or r["missed"])
            ]
    return results, cases


def crosswalk(traces, uid, identity, indices):
    original = indices["Earlier.O2"]
    guarded = indices["Guarded.O2"]
    _, _, truth, _ = next(tables(traces, uid, identity=identity))
    bridge = []
    for key in sorted(truth):
        if classification(original.get(key)) == "closed" and classification(guarded.get(key)) != "closed":
            bridge.append(dict(
                site=key, production=not is_test(key[0]), seen=sorted(truth[key]),
                states={k: [classification(idx.get(key)), idx.get(key, [()])[0]]
                        for k, idx in indices.items()},
            ))
    return bridge


def products_at(path, uid):
    result = {"Earlier." + a: (load("native", a, uid), "types") for a in ("B", "O2", "H", "S2")}
    for a in ("O2", "S2"):
        result["Guarded." + a] = (load("method_coarse_0", a, uid), "types")
    for p in sorted(path.glob(f"*/{uid}.json")):
        raw = json.loads(p.read_text())
        assert (raw["uid"], raw["arm"]) == (uid, p.parent.name)
        result["Native." + raw["arm"]] = raw, "types"
        if "legacy" in raw:
            result["Counterfactual." + raw["arm"]] = raw, "legacy"
    return result


def main(argv):
    if not __debug__:
        raise RuntimeError("Requires assertions")
    if argv[0] == "shape":
        for uid in map(int, argv[1:] or DEV):
            shape = structure(uid)
            print(uid, len(shape["exits"]), len(shape["mro"]), flush=True)
        return
    source, folder, mode, *projects = argv
    assert mode in ("identity", "raw")
    for uid in map(int, projects or DEV):
        rows = products_at(Path(source), uid)
        scores = summary_for(uid, rows, Path(folder), identity=mode == "identity")
        write(Path(source) / f"analysis-{mode}-{uid}.json", scores)
        for r in scores["summary"]:
            if (r["phase"], r["observers"]) == PRIMARY and r["label"].endswith("O2"):
                print(uid, r["view"], r["label"], "closed", r["closed"],
                      "raw", r["raw_flags"], "verified", r["closed_violations"],
                      "dead", r["dead"], flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
