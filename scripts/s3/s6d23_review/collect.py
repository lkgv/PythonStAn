"""Generate disclosure tables from complete scored records and pair comparisons.

Local replay requires private sealed objects and signed source files. Public
arithmetic verification uses only the derived counts and fingerprints.
"""

from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from pathlib import Path

from scripts.s3.s6d23_review import common as c, evidence, exposure, lexical, sensitivity, work

PAIR_COUNTS = (
    *(k + suffix for k in c.METRICS for suffix in ("", "_hits")),
    "labels",
)
SITE_COUNTS = (
    "calls",
    "known",
    "exact_sites",
    "closed_sites",
    "singleton",
    "single_total",
    "targets",
    "exact_targets",
    "open_single",
)
REACH_COUNTS = (
    "origins",
    "direct",
    "matched1",
    "wrong1",
    "predictions5",
    "truth5",
    "matches5",
    "supported5",
    "exact5",
    "shortcut5",
    "wrong5",
)
COUNTS = (*PAIR_COUNTS, *SITE_COUNTS, *REACH_COUNTS)
SAFETY = (
    "sites",
    "covered",
    "closed",
    "closed_violations",
    "residual",
    "hits",
    "open_misses",
    "exits",
    "dead",
    "escaped_closed",
    "escaped_open",
    "escaped_absent",
    "negatives",
    "false_silences",
    "checked",
    "omitted",
    "inclusive_retained",
    "inclusive_checked",
    "inclusive_false_silence_count",
    "convention_retained",
    "convention_checked",
    "convention_false_silence_count",
)


def safety(item, view):
    v = item["views"][view]["values"]
    st = item["strata"][view]
    row = {k: v[k] for k in SAFETY}
    row.update({k: x for k, x in st.items() if k != "flags"})
    for key in ("residual", "external"):
        row["local_mro_" + key] = (item["library_mro"] or {}).get(key, "")
    assert row["closed"] == row["trace_closed"]
    assert all(row[k] == v[k] for k in ("external", "raw_flags"))
    assert row["real_closed"] + row["patch_only"] == row["closed"]
    assert row["identity_errors"] == row["closed_violations"]
    assert row["trace_errors"] + row["external"] == row["identity_errors"]
    assert row["real_errors"] + row["patch_resolved"] == row["trace_errors"] == row["residual"]
    return row


def graph_counts(values):
    # Site and reach counters are sparse only when their input population is empty.
    result = {k: values[k] for k in PAIR_COUNTS}
    for keys, present in (
        (SITE_COUNTS, values.get("calls", 0)),
        (REACH_COUNTS, values["labels"]),
    ):
        for k in keys:
            result[k] = values[k] if present else values.get(k, 0)
            assert present or result[k] == 0
    assert result["exported_hits"] == result["matched1"]
    assert result["exported_hits"] <= min(result["labels"], result["exported"])
    return result


def lexical_input(raw):
    # The statement projection stores canonical scopes. The original event contains
    # the signed scope spelling. Normalize just the lexical comparison copy.
    rows = [(site, evidence.canonical(host), *rest) for site, host, *rest in raw["witness_events"]]
    return dict(raw, witness_events=rows)


def cell(data, raw, score, index, *, all_files=None, exposures=None):
    meta = dict(uid=raw["uid"], mode=raw["mode"], arm=raw["label"])
    assert all(score[key] == value for key, value in meta.items())
    assert set(score["views"]) == {v for m, v in c.VIEWS if m == raw["mode"]}
    same = evidence.confirm(raw, score, all_files=all_files)
    bag, proof = evidence.receipt_pairs(raw, score, same)
    if exposures is not None:
        rows, masks, details = exposure.analyze(raw, score, same)
        data["allocation"].extend(rows)
        exposures[score["arm"]] = (masks, details)
    for view, result in score["views"].items():
        name = "counts" if view == "Production" else "full_all"
        numbers = graph_counts(result["values"])
        data[name].append(dict(meta, **numbers))
        data["safety"].append(dict(meta, view=view, **safety(score, view)))
        data["mono"].append(dict(meta, view=view, **evidence.visible(raw, score, view)))
    data["work"].append(dict(meta, **work.costs(raw, score)))
    data["authority"].append(dict(meta, **bag))
    screen, issues = lexical.screen(lexical_input(raw), index)
    assert screen["receipt"] == bag["all_records"]
    data["lexical"].append(dict(meta, **screen))
    return proof, issues


def contrast(data, items, proofs, comparisons):
    from scripts.s3.coupled_report import pairs

    full = pairs.panel(items)
    assert json.loads(json.dumps(full)) == comparisons
    assert len(full) == len(c.COMPARISONS)
    for comparison, pair in zip(full, c.COMPARISONS, strict=True):
        arm, control = pair
        assert pair == (comparison["arm"], comparison["control"])
        score = items[arm]
        meta = dict(mode=score["mode"], uid=score["uid"], arm=arm, control=control)
        data["matches"].append(dict(meta, **{k: int(v) for k, v in comparison["equal"].items()}))
        for outcome in evidence.paired(score, items[control], comparison, proofs):
            data["pairs"].append(dict(meta, **outcome))


def required_columns(base):
    stamp = c.load(base / "snapshots" / c.STUDY / "seal.json", c.SEAL)
    assert stamp["engine"] == c.ENGINE and not stamp["holdout"] and not stamp["calls"]
    assert sorted(stamp["cells"]) == sorted([u, m, a] for m, u, a in c.KEYS)
    for folder in ("coupled-results", "coupled-scores", "coupled-frames", "coupled-comparison"):
        root = base / folder / c.STUDY
        expected = set()
        for m, u, a in c.KEYS:
            if folder == "coupled-comparison":
                expected.add(root / m / f"{u}.all.json")
            elif folder == "coupled-frames":
                if a in c.COVERED:
                    expected.add(root / m / f"{u}.{a}.json.gz")
            else:
                expected.add(root / m / f"{u}.{a}.json")
        assert expected == set(root.glob("*/*.json*")), folder
    return stamp


def signatures(raw, score):
    for field in ("selection", "queries", "expanded_queries"):
        assert c.digest(raw[field]) == raw[field + "_sha256"]
    for field in ("selection", "queries", "roles"):
        assert score["signatures"][field] == raw[field + "_sha256"]
    for field in ("types", "raw", "edges", "frames", "attempts", "admissions", "domain"):
        assert score["signatures"][field] == c.digest(raw[field])
    if raw["label"] == "B":
        assert raw["schedule"] is None and raw["baseline"] is None
        assert c.digest(raw["projection"]["universe"]) == raw["roster_sha256"]
    else:
        assert raw["schedule"] and raw["baseline"] == score["baseline"]
    assert c.digest(score["observed"]) == score["inventory"]


def checked_row(base, stamp, m, u, a):
    name = f"{u}.{a}.json"
    file = base / "coupled-scores" / c.STUDY / m / name
    score = c.load(file)
    raw = c.load(base / "coupled-results" / c.STUDY / m / name, score["record"])
    assert raw["seal"] == score["seal"] == c.SEAL and raw["engine"] == score["engine"] == c.ENGINE
    assert raw["plan_hash"] == stamp["plan_locks"][str(u)][m]
    assert raw["source_sha256"] == score["source"] == stamp["sources"][str(u)][m]
    assert (m, u, a) == (raw["mode"], raw["uid"], raw["label"])
    assert raw["settled"] and not raw["exhausted"]
    signatures(raw, score)
    frame = raw.get("frame_sha256", "")
    if a in c.COVERED:
        assert frame == c.sha(base / "coupled-frames" / c.STUDY / m / (name + ".gz"))
    else:
        assert "frame_sha256" not in raw
    signature = dict(
        mode=m,
        uid=u,
        arm=a,
        record=score["record"],
        frame=frame,
        score=c.sha(file),
        plan=raw["plan_hash"],
        inventory=score["inventory"],
        source=score["source"],
        baseline=score["baseline"],
        full_reference=score["full_reference"],
        roster=raw["roster_sha256"],
        selection=raw["selection_sha256"],
        roles=raw["roles_sha256"],
        queries=raw["queries_sha256"],
        expansion=raw["expanded_queries_sha256"],
        invariance=c.digest(raw["invariance"]) if a in ("L", "OpenScan") else "",
        revision=score["engine"],
    )
    return raw, score, signature


def group(data, base, stamp, m, u):
    private = base / "review" / c.STUDY / "lexical" / m
    index = lexical.inputs(u, m, stamp["sources"][str(u)][m])
    scores, proofs, exposures = {}, {}, {}
    primary = None
    roster = None
    compare = base / "coupled-comparison" / c.STUDY / m / f"{u}.all.json"
    for a in c.ARMS:
        raw, score, signature = checked_row(base, stamp, m, u, a)
        if a == "B":
            roster = raw["projection"]["universe"]["ordered"]
        else:
            assert raw["schedule"]["ordered"] == roster
        all_files = {}
        proof, issues = cell(data, raw, score, index, all_files=all_files, exposures=exposures)
        detail = private.parent.parent / "allocation" / m / f"{u}.{a}.json"
        c.write_once(detail, json.dumps(exposures[a][1], sort_keys=True).encode())
        signature.update({"all_" + k: c.digest(sorted(v)) for k, v in all_files.items()})
        signature["all_retained"] = ""
        if a == "L":
            primary = all_files
        elif a == "OpenScan":
            assert primary is not None
            signature["all_retained"] = evidence.open_retention(primary, all_files)
            primary = None
        c.write_once(private / f"{u}.{a}.json", json.dumps(issues, sort_keys=True).encode())
        data["fingerprints"].append(dict(signature, comparison=c.sha(compare)))
        scores[a] = score
        proofs[a] = proof
        del raw, all_files
    results = c.load(compare)
    assert (results["seal"], results["uid"], results["mode"]) == (c.SEAL, u, m)
    contrast(data, scores, proofs, results["pairs"])
    gold = set(map(tuple, scores["L"]["observed"]))
    masks = {a: v[0] for a, v in exposures.items() if a in ("L", "-V")}
    data["allocation_pairs"].extend(exposure.paired(m, u, masks, gold))
    print("verified", m, u, flush=True)


def main():
    c.checked()
    os.umask(0o077)
    base = Path(os.environ["U"])
    exposure.plan()
    lock = required_columns(base)
    data = defaultdict(list)
    for mode in c.MODES:
        for uid in c.UIDS:
            group(data, base, lock, mode, uid)
    summary, detail = sensitivity.compute(data["counts"])
    data["sensitivity"] = sensitivity.exact_table(summary)
    data["leave_one_out"] = sensitivity.exact_table(detail)
    dest = base / "review" / c.STUDY / "release"
    for key, values in data.items():
        c.commit(dest / f"{key}.csv", values)


if __name__ == "__main__":
    assert len(sys.argv) == 1
    main()
