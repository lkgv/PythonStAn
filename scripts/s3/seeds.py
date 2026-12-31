"""Menu quality, positional agreement and rescue rates after the frozen solves.

The input-pool orders differ. 'static' means the actual deterministic tie-broken
selection. 'rank' is the first scored option before tie breaking and 'display'
is the first entry in the model's opaque-ID order. Count refusals explicitly.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.native import DEV, write
from scripts.v31.native_report import PUB
from scripts.v31.s3_choices import summarize
from scripts.v31.s3_commitments import LOCK
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import MODES, UIDS, emit


def rate(n, d):
    return round(n * 100 / d, 6) if d else ""


def check(row):
    assert 1 <= row["size"] <= 20 and row["included"] <= min(row["size"], row["labels"])
    assert row["positions"] >= row["child"] >= 0
    assert not row["one"] or row["included"] > 0
    assert not row["rank1"] or row["included"] > 0
    assert row["static"]["n"] <= 1 and row["model"]["n"] <= 3
    assert not row["agrees"] or row["model"]["n"]
    decisions(row)


def decisions(row):
    for policy in ("static", "model"):
        result = row[policy]
        if result["first"]:
            assert result["selected"] and result["n"]
        if result["accepted"]:
            assert result["selected"] and row["positions"] == 1
        if result["recovered"]:
            assert result["selected"] and result["ordinary"]


def cohort(projects, mode, ids):
    rows = []
    for uid in ids:
        left = projects[uid, "full"]
        right = projects[uid, "library"]
        assert left.keys() == right.keys()
        for key in left:
            for field in ("kind", "size", "tie", "corrected"):
                assert left[key][field] == right[key][field]
        rows.extend(projects[uid, mode].values())
    return rows


def agreements(rows, stats):
    distinct = [r for r in rows if r["size"] > 1]
    diff = [r for r in distinct if r["model"]["n"]]
    decisive = [r for r in distinct if r["labels"]]
    return dict(all_static_agreement_pct=rate(stats["shared_head"], len(rows)),
                answered_static_agreement_pct=rate(stats["shared_head"], stats["model_answers"]),
                multi_answered=len(diff), multi_answered_static_pct=rate(stats["shared_head_multi"], len(diff)),
                all_rank_agreement_pct=rate(stats["ranked_head"], len(rows)),
                all_display_agreement_pct=rate(stats["displayed_head"], len(rows)),
                multi_rank_agreement_pct=rate(sum(r["ranked"] for r in diff), len(diff)),
                multi_display_agreement_pct=rate(sum(r["display"] for r in diff), len(diff)),
                multi_labelled=len(decisive), multi_labelled_selected=sum(r["model"]["selected"] for r in decisive))


def rescues(rows, stats):
    hard = [r for r in rows if not r["rank1"] and r["included"]]
    actual = [r for r in rows if not r["one"] and r["included"]]
    assert len(actual) == stats["second_chance"] and len(rows) == stats["questions"]
    first = sum(r["model"]["first"] for r in hard)
    matched = sum(r["model"]["selected"] for r in hard)
    return dict(static_wrong_rescue_pct=rate(stats["rescued"], len(actual)),
                static_wrong_first_pct=rate(stats["rescued_first"], len(actual)),
                rank_wrong_in_menu=len(hard), rank_wrong_first=first, rank_wrong_any=matched,
                rank_wrong_first_pct=rate(first, len(hard)), rank_wrong_any_pct=rate(matched, len(hard)))


def losses(rows):
    restricted = [r for r in rows if r["model"]["selected"]]
    admitted = [r for r in restricted if r["model"]["accepted"]]
    export = sum(r["model"]["recovered"] for r in admitted)
    return dict(matched_admit_and_export=export,
                matched_no_ir=sum(r["positions"] == 0 for r in restricted),
                matched_not_admitted=len(restricted)-len(admitted),
                admitted_no_matching_export=len(admitted)-export)


def effect(rows):
    stats = summarize(rows)
    return dict(**stats, **agreements(rows, stats), **rescues(rows, stats), **losses(rows),
                site_retrieval_pct=rate(stats["seen_in_menu"], stats["seen_sites"]),
                target_retrieval_pct=rate(stats["displayed_witnesses"], stats["witnesses"]),
                model_per_offer=round(stats["model_seeds"]/len(rows), 8),
                static_per_offer=round(stats["static_seeds"]/len(rows), 8))


def load(base=None, tag="s2r"):
    by = {}
    lock = json.loads(LOCK.read_bytes())
    for mode in MODES:
        for item in lock["projects"]:
            uid = item["uid"]
            output = PUB / f"scale3_choices_{mode}_{uid}.json"
            if base:
                raw = base / (tag + "_choices") / mode / f"{uid}.json"
                write(output, json.loads(raw.read_bytes()))
            data = json.loads(output.read_bytes())
            assert (uid, mode) == (data["uid"], data["mode"])
            rows = data["rows"]
            for r in rows:
                check(r)
            index = {r["ticket"]: r for r in rows}
            assert len(rows) == len(index) > 0
            if uid in PANEL:
                assert len(rows) == item["counts"]["seeds"]
            by[uid, mode] = index
    return by


def aggregate(projects):
    pools = [(str(uid), (uid,)) for uid in UIDS]
    pools += [("Scale3", PANEL), ("Dev6", DEV), ("Dev9", UIDS)]
    for label, ids in pools:
        for mode in MODES:
            rows = cohort(projects, mode, ids)
            result = effect(rows)
            if label in ("Scale3", "Dev6", "Dev9"):
                assert len(rows) == {"Scale3": 3937, "Dev6": 630, "Dev9": 4567}[label]
            yield dict(panel=label, mode=mode, **result, records=digest(rows))


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 4 or sys.argv[1] != "--build")):
        raise ValueError("Use --build STAGING TAG or no arguments")
    args = (Path(sys.argv[2]), sys.argv[3]) if sys.argv[1:] else ()
    emit("selection", aggregate(load(*args)), bool(args))
