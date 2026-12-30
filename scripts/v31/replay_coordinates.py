"""Verify both source populations and complete masked IR locations without labels in the solver."""

from __future__ import annotations

import json
import sys
from collections import Counter

from scripts.v31.input_audit import RECEIPT as FILES, verify
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB
from scripts.v31.order_report import verify_file
from scripts.v31.proposal_spans import RECEIPT
from scripts.v31.replay_receiver import DECISIONS

SUMMARY = PUB / "source_coverage.csv"
MISSED = PUB / "outside_scopes.csv"


def reason(site):
    instructions = site["statements"]
    if instructions:
        assert "outside" not in site
        return "unique" if len(instructions) == 1 else "multiple"
    extra = site["outside"]
    nested = extra["nested"]
    generators = extra["opaque_generator"]
    assert not (nested and generators)
    if nested:
        assert all(
            x["scope"].startswith(site["scope"] + ".<locals>.") and x["statements"] for x in nested
        )
        return "nested_scope"
    if generators:
        return "opaque_generator"
    return "no_instruction"


def mismatch(uid, key, entry, request, kind):
    extra = entry.get("outside", {})
    children = extra.get("nested", [])
    locs = [str(i) for child in children for i in child["statements"]]
    return dict(
        project=NAMES[uid],
        ticket=key,
        caller=entry["scope"],
        line=entry["line"],
        column=entry["column"],
        end_line=entry["end_line"],
        end_column=entry["end_column"],
        reason=kind,
        protected=int(request["protected"]),
        has_model_choice=int(request["model"] is not None),
        child_scopes="|".join(child["scope"] for child in children),
        child_statements="|".join(locs),
        generators="|".join(map(str, extra.get("opaque_generator", []))),
    )


def check_site(row, request, decision):
    assert all(decision[k] == request[k] for k in ("key", "protected", "static", "model"))
    assert all(row[k] == request[k] for k in ("scope", "line", "column"))
    assert (row["line"], row["column"]) < (row["end_line"], row["end_column"])
    assert row["statements"] == sorted(set(row["statements"]))
    assert all(type(q) is int and q >= 0 for q in row["statements"])


def coverage(inputs, spans, choices, schedule):
    assert set(spans) == set(inputs) == set(choices)
    table, problems = [], []
    for uid in DEV:
        key = str(uid)
        decisions = {item["key"]: item for item in choices[key]["offers"]}
        assert len(decisions) == len(choices[key]["offers"])
        assert decisions.keys() == spans[key].keys()
        ids = set()
        stat = Counter()
        for code, site in spans[key].items():
            request = schedule.pop((uid, code))
            check_site(site, request, decisions[code])
            assert not ids.intersection(site["statements"])
            ids.update(site["statements"])
            kind = reason(site)
            stat[kind] += 1
            if kind != "unique":
                problems.append(mismatch(uid, code, site, request, kind))
        table.append(
            dict(
                project=NAMES[uid],
                python_files=len(inputs[key]["files"]),
                calls=len(decisions),
                unique=stat["unique"],
                multiple=stat["multiple"],
                nested_scope=stat["nested_scope"],
                opaque_generator=stat["opaque_generator"],
                no_instruction=stat["no_instruction"],
            )
        )
    assert not schedule
    return table, problems


def replay(record=False):
    inputs = json.loads(FILES.read_text())
    verify(inputs)
    spans = json.loads(RECEIPT.read_text())
    choices = json.loads(DECISIONS.read_text())
    all_rows = json.loads((PUB / "selector_receipts.json").read_text())
    schedule = {(t["uid"], t["key"]): t for t in all_rows if t["scheduled"]}
    assert len(schedule) == sum(t["scheduled"] for t in all_rows)
    rows, missed = coverage(inputs, spans, choices, schedule)
    total = {k: sum(x[k] for x in rows) for k in rows[0] if k != "project"}
    assert total["calls"] == total["unique"] + len(missed)
    rows.append(dict(project="Dev-6", **total))
    verify_file(SUMMARY, rows, record)
    verify_file(MISSED, missed, record)
    print(
        total["calls"],
        "masked calls",
        total["unique"],
        "unique IR targets",
        len(missed),
        "exceptions",
    )


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["record"]):
        raise SystemExit("Enable assertions, optional record")
    replay(bool(sys.argv[1:]))
