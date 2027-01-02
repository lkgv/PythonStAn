"""Score a complete project and build mode, with no feedback into the solver.

All observations are downstream of the registered proposals and native solves.
Public reporting receives aggregate counts and receipts. This working directory
also contains source identities and private outcomes, and stays local.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

from scripts.s3.coupled9.frame_archive import CAPTURE, commit, encoding
from scripts.s3.coupled9.inventory import IDS, PANEL, U, read, sha
from scripts.s3.coupled9.trialdriver.signatures import compare
from scripts.s3.coupled_report import meter, pairs
from scripts.s3.study_strata import catalog, status
from scripts.v31.fp_domain import digest
from scripts.v31.native_report import PUB
from scripts.v31.s3_graph import filtered, panels
from scripts.v31.s3_score import receipt, views
from scripts.v31.s3_type_scores import reference, summarize_types, type_rows

PROVENANCE = "ab0a0e6c6968c63855d5f1aac6a24f323e9dac0b7a1312b10f17dda7bd70bf5d"


def measures(r):
    totals = r["property_visits"]
    audit = dict(
        distinct=sorted({site for site, _, _, _ in totals}),
        accepted=sorted({site for site, _, family, _ in totals if family != "refused"}),
    )
    m = receipt(dict(r, phases=[dict(audit=audit)]))
    for k in ("property_unique_candidates", "property_unique_admitted"):
        assert r[k] == m[k]
    m.update(meter.legacy(r))
    m.update(
        choices=r["witness_offers"],
        expanded=r["expanded_offers"],
        expanded_costs=r["expanded"],
        expanded_added=len(r.get("expanded_only", ())),
        support_audit=r["support_audit"],
        invariance=r.get("invariance"),
        process_cpu=r["process_ns"] * 1.0e-9,
        legacy=r.get("legacy_quota"),
        costs=r["auxiliary"],
        credits=r["credited"],
        proofs=r["certified"],
        allchecks=r["check_counts"],
        test_counts=r["counters"],
        local_budget=r["local_budget"],
        roster=r["roster_sha256"],
        settled=r["settled"],
        exhausted=r["exhausted"],
    )
    return m


def safety(uid, name, data, rows, book):
    """Use the audited replacement ledger. Keep unresolved and mixed sites visible."""
    values = data["values"]
    detail = data["type_audit"]
    sample = [r for r in rows if name == "All" or r["production"]]
    assert digest(sample) == detail["digest"]
    closed = [r for r in sample if r["state"] == "closed"]
    sites = {tuple(r["site"]) for r in closed}
    assert sites == {tuple(s) for s in detail["closed"]}
    assert len(sites) == len(closed) == values["closed"]
    resolved = {tuple(e["site"]): e["proof"] for e in detail["resolved"]}
    assert len(resolved) == values["external"] and resolved.keys() <= sites
    flags = []
    counts = Counter()
    for r in closed:
        key = tuple(r["site"])
        if key in resolved:
            assert set(r["missed"]) == resolved[key].keys()
            for child, proof in resolved[key].items():
                chain = proof["chain"]
                assert child == chain[0] and proof["parent"] in chain[1:]
        claim = status(uid, r, resolved, book)
        counts["raw"] += int(bool(r["raw"]))
        counts["trace"] += claim["trace_error"]
        counts["nonmock"] += claim["real_error"]
        counts["patch_only"] += 1 - claim["real_support"]
        counts["patch_sites"] += int(claim["injected"] != "[]")
        if r["raw"] or r["missed"] or r["dead"] or claim["injected"] != "[]":
            flags.append(
                dict(
                    site=key,
                    raw=r["raw"],
                    missed=r["missed"],
                    seen=r["seen"],
                    predicted=r["predicted"],
                    dead=r["dead"],
                    proof=r["proof"],
                    **claim,
                )
            )
    assert counts["raw"] == values["raw_flags"]
    assert counts["trace"] == values["residual"] == values["closed_violations"] - len(resolved)
    assert 0 <= counts["nonmock"] <= counts["trace"] <= len(closed)
    return dict(
        trace_closed=len(closed),
        trace_errors=counts["trace"],
        real_closed=len(closed) - counts["patch_only"],
        real_errors=counts["nonmock"],
        raw_flags=counts["raw"],
        identity_errors=values["closed_violations"],
        external=len(resolved),
        patch_only=counts["patch_only"],
        patch_sites=counts["patch_sites"],
        patch_resolved=counts["trace"] - counts["nonmock"],
        flags=flags,
    )


def verified(path, stamp, lock, uid, mode, arm):
    data = path.read_bytes()

    record = hashlib.sha256(data).hexdigest()
    r = json.loads(data)
    key = str(uid)
    assert (r["uid"], r["mode"], r["label"]) == (uid, mode, arm)
    assert [uid, mode, arm] in lock["cells"]
    assert r["engine"] == lock["engine"] and r["seal"] == stamp
    assert r["source_sha256"] == lock["sources"][key][mode]
    assert r["plan_hash"] == lock["plan_locks"][key][mode]
    assert r["settled"] and not r["exhausted"]
    assert r["support_audit"]["projection_basis"] == "visible"
    if arm == "B":
        assert digest(r["projection"]["universe"]) == r["roster_sha256"]
    for k in ("selection", "queries", "expanded_queries"):
        assert digest(r[k]) == r[k + "_sha256"]
    return r, record


def same_basis(a, b):
    assert a["roster_sha256"] == b["roster_sha256"]
    if a["label"] != "B":
        assert a["schedule"]["ordered"] == b["projection"]["universe"]["ordered"]
    assert a["source_sha256"] == b["source_sha256"]
    assert a["engine"] == b["engine"]


def summarize(r, obs, shape, gold, book, sensitivity):
    u = r["uid"]
    data = views(r, obs, shape)
    cases = type_rows(r, shape, obs)
    strata = {name: safety(u, name, view, cases, book) for name, view in data.items()}
    p = panels(r, u, "Production")
    counts = data["Production"]["values"]
    assert len(gold) == counts["labels"]
    for k in ("exported", "raw", "joint", "exact"):
        assert len(p[k]) == counts[k] and len(p[k] & gold) == counts[k + "_hits"]
    # Sensitivity only. Never substitute the Library-MRO reference for the historical one.
    alternate = None
    if sensitivity is not None:
        alt_rows = type_rows(r, shape, sensitivity)
        other, _ = summarize_types(alt_rows, shape, sensitivity, "library", "Production")
        alternate = {
            k: other[k]
            for k in ("closed", "closed_violations", "external", "residual", "raw_flags")
        }
        assert all(alternate[k] == counts[k] for k in ("closed", "closed_violations", "raw_flags"))
    signatures = {
        k: digest(r[k])
        for k in ("types", "raw", "edges", "frames", "attempts", "admissions", "domain")
    }
    for k in ("selection", "queries", "roles"):
        signatures[k] = r[k + "_sha256"]
    return dict(
        views=data,
        metrics=measures(r),
        sets={k: sorted(v) for k, v in p.items()},
        observed=sorted(gold),
        signatures=signatures,
        strata=strata,
        library_mro=alternate,
    )


def _basis(folder, lock, stamp, u, mode):
    base, fp = verified(folder / mode / f"{u}.B.json", stamp, lock, u, mode, "B")
    assert base["baseline"] is None
    shape = base["projection"]["shape"]
    if mode == "library":
        full, origin = verified(folder / "full" / f"{u}.B.json", stamp, lock, u, "full", "B")
        mro = full["projection"]["shape"]["mro"]
    else:
        mro, origin = shape["mro"], fp
    dev = Path(os.environ.get("PYXIS_DEV_TYPES", str(U.parent / "anchor-types/fp-lexical")))
    study = Path(os.environ["S"])
    obs = reference(study, u, mode, mro, dev)
    alt = reference(study, u, mode, shape["mro"], dev) if mode == "library" else None
    return base, fp, origin, shape, obs, alt


def check_frame(tag, mode, u, r):
    if r["label"] in CAPTURE:
        name = f"{u}.{r['label']}.json.gz"
        assert sha(U / "coupled-frames" / tag / mode / name) == r["frame_sha256"]
    else:
        assert "frame_sha256" not in r


def score(tag, stamp, mode, u):
    assert tag.isalnum() and mode in ("library", "full") and u in IDS
    home = U / "coupled-scores" / tag / mode
    folder = U / "coupled-results" / tag
    lock = read(U / f"snapshots/{tag}/seal.json", stamp)
    expected = {(uid, m, a) for uid in IDS for m in ("full", "library") for a in PANEL}
    assert len(lock["cells"]) == len(expected) == 216
    assert {tuple(cell) for cell in lock["cells"]} == expected
    assert not lock["calls"] and not lock["holdout"]
    assert all((folder / m / f"{p}.{a}.json").is_file() for p, m, a in expected)
    book = catalog(read(PUB / "scale3_type_provenance.json", PROVENANCE))
    base, fp, origin, shape, obs, alt = _basis(folder, lock, stamp, u, mode)
    gold = filtered(u, "Production", obs["trace"]["both"])
    scores = {}
    for a in PANEL:
        name = f"{u}.{a}.json"
        r, h = verified(folder / mode / name, stamp, lock, u, mode, a)
        same_basis(r, base)
        assert r["baseline"] == (None if a == "B" else fp)
        check_frame(tag, mode, u, r)
        if a in ("C0", "CL"):
            ref = "P0" if a == "C0" else "L"
            control, _ = verified(folder / mode / f"{u}.{ref}.json", stamp, lock, u, mode, ref)
            compare(control, r)
            del control
        item = summarize(r, obs, shape, gold, book, alt)
        item.update(
            uid=u,
            mode=mode,
            arm=a,
            seal=stamp,
            source=r["source_sha256"],
            engine=lock["engine"],
            record=h,
            baseline=fp,
            full_reference=origin,
            inventory=digest(sorted(gold)),
        )
        item["work"] = meter.economics(item)
        dest = home / name
        if dest.exists():
            assert dest.read_bytes() == encoding(item)
        else:
            commit(dest, encoding(item))
        scores[a] = item
        v = item["views"]["Production"]["values"]
        print(
            "scored",
            u,
            mode,
            a,
            v["exported_hits"],
            v["joint_hits"],
            v["residual"],
            v["false_silences"],
            flush=True,
        )

    paired = pairs.panel(scores)
    target = U / "coupled-comparison" / tag / mode / f"{u}.all.json"
    contents = encoding(dict(uid=u, mode=mode, seal=stamp, pairs=paired))
    if target.exists():
        assert target.read_bytes() == contents
    else:
        commit(target, contents)
    print("checked", u, mode, len(paired), flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    os.umask(0o077)
    tag, stamp, *pairs = sys.argv[1:]
    for value in pairs:
        uid, mode = value.split(",")
        score(tag, stamp, mode, int(uid))
