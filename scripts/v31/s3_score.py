"""Join frozen measurements and independent reference views. Never loaded by a run."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.fp_joint_config import METERS, CLOCKS
from scripts.v31.fp_prepare import use
from scripts.v31.s3_graph import stats
from scripts.v31.s3_solve import filename, validate
from scripts.v31.s3_type_scores import negatives, reference, summarize_types, type_rows


def receipt(row):
    projection = row["projection"]
    dispatch = row["dispatch"]
    out = dict(cpu=row["cpu_ns"]/1e9, elapsed=row["solver_s"], total=row["process_ns"]/1e9,
               solver=row.get("solver_cpu_ns", 0)/1e9, mixed=row["frames"]["mixed_frames"],
               active=row["frames"]["active_speculative"], shortcut=row["frames"]["shortcut_sites"],
               admissions=row["domain"]["inserted"], attempts=row["domain"]["attempts"],
               selected=len(row.get("selection", [])), contracts=len(row.get("queries", [])),
               proof_writes=sum(dispatch["owned"].values()), linked_sites=len({v[1] for v in dispatch["supported"]}),
               linked_exports=sum(bool(v[-1]) for v in dispatch["supported"]),
               ir=projection["statements"], scopes=projection["scopes"], packages=len(projection["package"]),
               watchdog=0, truncated=0, outside=0, eligible=0, deadline=0, local_ms=0, scheduled=0,
               visited=0, interpreted=0, oversize=0)
    out.update({k: row[k] for k in METERS + CLOCKS})
    phase = row["phases"][-1]["audit"] if row["phases"] else {}
    out["property_unique_candidates"] = len(phase.get("distinct", ()))
    out["property_unique_admitted"] = len(phase.get("accepted", ()))
    assert out["property_unique_admitted"] <= out["property_candidates_admitted"]
    assert out["property_unique_candidates"] <= out["property_candidates_attempted"]
    for k in ("owned", "counters"):
        out[k] = dispatch[k]
    if plan := row["schedule"]:
        costs = plan.get("costs", ())
        out.update(visited=len(plan["visits"]), scheduled=len(plan["plan"]),
                   eligible=plan["eligible"], oversize=plan["oversize"], outside=plan["outside"],
                   deadline=plan["deadline"], interpreted=len(plan["interpreted"]),
                   local_ms=row["local_budget"]["cpu_used_ms"],
                   truncated=sum(t[1] for t in costs), watchdog=sum(t[3] for t in costs),
                   local_cpu_ns=sum(t[0] for t in costs), order=digest(plan["plan"]),
                   observed_order=digest(plan["visits"]))
    return out


def views(row, obs, shape):
    types = type_rows(row, shape, obs)
    mode = row["mode"]
    out = {}
    for view in (("Production", "All") if mode == "full" else ("Production",)):
        graphs = stats(row, row["uid"], view, obs)
        audit, detail = summarize_types(types, shape, obs, mode, view)
        negative = negatives(row, obs, view)
        reach = negative["native"]["combined"]
        safety = dict(negatives=reach["negatives"], false_silences=reach["false_silences"],
                      checked=reach["checked"], omitted=reach["omitted"])
        for mode_name in ("inclusive", "convention"):
            findings = negative[mode_name + "_policy"]
            for metric in ("retained", "nested", "private", "checked", "false_silence_count"):
                safety[mode_name + "_" + metric] = findings[metric]
        out[view] = dict(values=dict(**graphs, **audit, **safety), type_audit=detail, negative=negative)
    return out


def one(base, tag, row, obs, shape):
    validate(row)
    uid, mode, label, k = (row[key] for key in ("uid", "mode", "label", "k"))
    hashes = {key: digest(row[key]) for key in ("raw", "types", "edges", "attempts", "admissions")}
    for key in ("selection", "queries", "roles"):
        hashes[key + "_plan"] = row[key + "_sha256"]
    result = dict(uid=uid, mode=mode, label=label, k=k, dataset=obs["spans_in"],
                  inputs=row["source_sha256"], signatures=hashes,
                  measures=receipt(row), views=views(row, obs, shape))
    use(filename(base, tag + "_scores", mode, uid, label, k), result)
    g = result["views"]["Production"]["values"]
    print(uid, mode, label, k, *(g[t] for t in (
        "labels", "exported_hits", "exported", "exact_hits", "joint_hits", "singleton",
        "closed", "residual", "dead", "false_silences")), flush=True)
    return result


def score(base, tag, uid, mode, folder, names):
    controls = filename(base, tag, mode, uid, "B", 200)
    b = json.loads(controls.read_bytes())
    shape = b["projection"]["shape"]
    full = filename(base, tag, "full", uid, "B", 200)
    mro = json.loads(full.read_bytes())["projection"]["shape"]["mro"] if full.exists() else {}
    from scripts.v31.s3_sources import PANEL
    assert uid not in PANEL or full.exists()
    obs = reference(base, uid, mode, mro, folder)
    for path in sorted(controls.parent.glob("*.json")):
        if names and path.stem not in names:
            continue
        row = json.loads(path.read_bytes())
        assert b["source_sha256"] == row["source_sha256"]
        if row["schedule"]:
            assert row["schedule"]["ordered"] == b["projection"]["universe"]["ordered"]
        assert path == filename(base, tag, mode, uid, row["label"], row["k"])
        one(base, tag, row, obs, shape)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 6:
        raise SystemExit("Use STAGING TAG UID MODE TYPE_FOLDER [STEM ...]")
    score(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4], Path(sys.argv[5]), sys.argv[6:])
