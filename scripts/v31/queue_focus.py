"""Attribute raw additions to an observed query without claiming counterfactual necessity."""

from __future__ import annotations

from scripts.v31.queue_effect import TREATMENTS

SITE = 743


def classify(record):
    queries = {q["key"]: q for q in record["pool"]}
    focal = []
    background = set()
    for i, row in enumerate(record["work"], 1):
        assert len(row["additions"]) == row["adds"] == sum(row["tags"].values())
        assert len(row["removals"]) == row["removes"]
        assert len(row["targets"]) == sum(row["modes"].values())
        assert set(row["tags"]) <= {"Exact", "HeuristicSeed"}
        if queries[row["query"]]["stmt"] == SITE:
            focal.append((i, row))
        else:
            background.update(row["additions"])
    assert len(focal) <= 1
    return (focal[0] if focal else (0, None)), background


def traced(data, arm, background):
    (pos, row), other = classify(data["counterfactual"][arm])
    keys = set(row["plus"]) if row else set()
    hits = {r["id"] for r in data["cases"] if r["direction"] == "lost"}
    tags = row["tags"] if row else {}
    export = {r["id"] for r in data["cases"] if r["stages"][arm]["present"]}
    return dict(
        arm=arm,
        stmt=SITE,
        visit=pos,
        raw_rows=row["adds"] if row else 0,
        exact_rows=tags.get("Exact", 0),
        seeded_rows=tags.get("HeuristicSeed", 0),
        unique_raw_pairs=len(keys),
        raw_h_only_pairs=len(keys & hits),
        final_h_only_pairs_from_visit=len(keys & hits & export),
        other_added_rows=len(other),
        other_rows_in_ao2=len(other & background),
        other_rows_outside_ao2=len(other - background),
        other_rows_ao2_only=len(background - other),
    )


def focus(data):
    _, background = classify(data["counterfactual"]["AO2"])
    return [traced(data, name, background) for name in TREATMENTS]
