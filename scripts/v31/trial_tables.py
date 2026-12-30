"""Common accounting for guard and admission-order experiments."""

from __future__ import annotations

import json

from scripts.v31.indirect import VIEWS
from scripts.v31.intervention import validate
from scripts.v31.matched import GUARD_MS, LIMIT
from scripts.v31.native import write
from scripts.v31.native_report import PUB, fingerprint, pooled, ratio
from scripts.v31.order_report import verify_file


def store(stem, data):
    path = PUB / f"{stem}.json"
    if path.exists() and fingerprint(json.loads(path.read_text())) != fingerprint(data):
        raise ValueError("Changed receipts for " + stem)
    write(path, data)


def difference(row):
    return dict(
        gain=row["hits"] - row["old_hits"],
        unmatched_delta=(row["exports"] - row["hits"]) - (row["old_exports"] - row["old_hits"]),
        old_share_pct=ratio(row["old_hits"], row["old_exports"], 100),
        share_pct=ratio(row["hits"], row["exports"], 100),
        exact_delta=row["exact_hits"] - row["old_exact_hits"],
        supported_delta=row["supported"] - row["old_supported"],
        unsupported_delta=row["unsupported"] - row["old_unsupported"],
    )


def sides(contrast):
    fields = (
        "hits",
        "exports",
        "exact_hits",
        "closed_typed",
        "typed",
        "open_records",
        "sites",
        "exact_supported",
        "supported",
        "unsupported",
    )
    return {
        prefix + k: contrast[side][k]
        for side, prefix in (("before", "old_"), ("after", ""))
        for k in fields
    }


def transitions(project, name, pair):
    validate(pair)
    for view in VIEWS:
        item = pair[view]
        yield dict(
            project=project,
            comparison=name,
            view=view,
            **sides(item),
            **item["direct"],
            exact_gained=item["exact"]["new_hits"],
            exact_lost=item["exact"]["lost_hits"],
            **item["indirect"],
        )


def queue(q, mode):
    if mode == "global":
        assert q is None
        return
    assert mode == "local" and q["cpu_limit_ms"] == GUARD_MS
    assert q["visited"] + q["deferred"] == q["scheduled"] <= LIMIT


def side(arm, i, mode):
    when = ("before", "after")[i]
    cnt = arm["accepted"][i]
    assert cnt == arm["source"][when] + arm["fallback"][when]
    assert 0 <= arm["applied"][i] <= cnt <= LIMIT
    for key in ("fallback", "source"):
        assert 0 <= arm[key]["unchanged"] <= arm[key][when]
    q = arm["budget"][i]
    queue(q, mode)
    check = arm["checks"][i]
    assert check["checked"] and all(type(n) is int and n >= 0 for n in check.values())
    for value in arm["emissions"][i].values():
        assert len(bytes.fromhex(value)) == 32
    assert set(arm["emissions"][i]) == {"types", "edges", "receiver", "accepted", "raw"}
    return dict(
        accepted=cnt,
        applied=arm["applied"][i],
        source=arm["source"][when],
        fallback=arm["fallback"][when],
        scheduled=(q or {}).get("scheduled", 0),
        visited=(q or {}).get("visited", 0),
        deferred=(q or {}).get("deferred", 0),
        elapsed_s=arm["timing"][i],
        **check,
    )


def safe_counts(project, name, data, mode):
    assert len(bytes.fromhex(data["proof"])) == 32
    assert all(
        len(data[k]) == 2
        for k in ("emissions", "checks", "accepted", "applied", "timing", "budget")
    )
    left, right = (side(data, i, mode) for i in (0, 1))
    changes = {}
    for view, record in data["shifts"].items():
        prefix = "prod_" if view == "Production" else "all_"
        for label, z in record.items():
            changes.update({prefix + label + "_" + k: v for k, v in z.items()})
        delta = data["changes"][view]
        d = delta["after"]["closed_typed"] - delta["before"]["closed_typed"]
        assert d == record["closed"]["gained"] - record["closed"]["lost"]
    assert set(data["shifts"]) == set(VIEWS)
    return dict(
        project=project,
        arm=name,
        **{"old_" + k: v for k, v in left.items()},
        **right,
        kept_fallback=data["fallback"]["unchanged"],
        kept_source=data["source"]["unchanged"],
        **changes,
    )


def tables(stem, changes, checks, record):
    summary = pooled(changes, ("comparison", "view"), difference)
    evidence = pooled(checks, ("arm",), lambda r: {})
    verify_file(PUB / f"{stem}.csv", summary, record)
    verify_file(PUB / f"{stem}_checks.csv", evidence, record)
    for r in summary:
        if r["project"] == "Dev-6":
            print(
                stem,
                r["comparison"],
                r["view"],
                r["old_hits"],
                r["hits"],
                "gross",
                r["new_hits"],
                -r["lost_hits"],
                "exact",
                r["exact_delta"],
            )
    for r in evidence:
        if r["project"] == "Dev-6":
            print(
                stem,
                r["arm"],
                "flags",
                r["false_silences"],
                r["exit_flags"],
                r["closed_errors"],
                "negatives",
                r["negatives"],
                "closed rows lost",
                r["all_closed_lost"],
            )
