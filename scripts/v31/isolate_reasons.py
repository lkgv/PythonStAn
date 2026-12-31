"""Separate file deletion at fixed source offers from changes in available offers."""

from __future__ import annotations

from scripts.v31.indirect import VIEWS
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, pooled
from scripts.v31.order_report import verify_file

TRIALS = ("original_S2", "original_O2", "H", "S2", "O2", "full", "fixed_S2", "fixed_O2")
KEYS = (
    "hits",
    "exports",
    "unwitnessed",
    "exact_hits",
    "closed_typed",
    "open_records",
    "supported",
    "unsupported",
)


def contradict(project, reports):
    """An execution from the full input is a challenge from a possible outside caller."""
    assert set(reports) == set(TRIALS)
    facts = {}
    groups = {}
    for name in TRIALS:
        marks = reports[name]["negatives"]
        names = set()
        for event in marks:
            key = event["symbol"]
            assert key not in names and facts.setdefault(key, event) == event
            names.add(key)
        groups[name] = names
    for q, e in sorted(facts.items()):
        yield dict(project=project, **e, **{arm: int(q in names) for arm, names in groups.items()})


def amount(side, k):
    if k == "unwitnessed":
        return side["exports"] - side["hits"]
    return side[k]


def decompose(project, arm, view, effects):
    a, b = "original_" + arm, "fixed_" + arm
    tree = effects[a + "." + b]["changes"][view]
    panel = effects[b + "." + arm]["changes"][view]
    direct = effects[a + "." + arm]["changes"][view]
    assert tree["after"] == panel["before"]
    assert direct["before"] == tree["before"] and direct["after"] == panel["after"]
    for metric in KEYS:
        x, y, z = (amount(d, metric) for d in (tree["before"], tree["after"], panel["after"]))
        yield dict(
            project=project,
            arm=arm,
            view=view,
            metric=metric,
            full_tree=x,
            stripped_fixed=y,
            stripped_common=z,
            tree_delta=y - x,
            offer_delta=z - y,
            total_delta=z - x,
        )


def check(r):
    assert r["tree_delta"] + r["offer_delta"] == r["total_delta"]
    assert r["stripped_common"] - r["full_tree"] == r["total_delta"]
    return {}


def channels(data, record):
    violations = []
    detail = []
    for uid in DEV:
        x = data[str(uid)]
        violations.extend(contradict(NAMES[uid], x["reports"]))
        for arm in ("S2", "O2"):
            for view in VIEWS:
                detail.extend(decompose(NAMES[uid], arm, view, x["effects"]))
    rows = pooled(detail, ("arm", "view", "metric"), check)
    verify_file(PUB / "isolated_tree_channels.csv", rows, record)
    verify_file(PUB / "isolated_tree_challenges.csv", violations, record)
    print("Distinct challenged negatives across all treatments", len(violations))
