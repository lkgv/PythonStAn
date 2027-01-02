"""Independently regroup the released statement and host classifications.

A pair can have multiple events. Use the deepest single event per criterion.
Combining flags from different occurrences would invent support.
"""

from collections import Counter, defaultdict
from operator import itemgetter

from scripts.s3.s6d23_review.history_frontier import STRINGS, check

SITE_KEYS = (
    "rooted_instance_prod",
    "rooted_instance",
    "instance_receipt",
    "class_call_receipt",
    "instance_token",
    "joint_witness",
    "site_joint",
    "line_joint",
    "pair_joint",
    "exact_witness",
    "raw_exact_site",
)
HOST_KEYS = ("root_prod", "root", "bound", "entered", "eligible")
LINKS = (
    ("instance_token", "no_matching_instance"),
    ("allocation_id", "no_matching_allocation_id"),
    ("base_allocation", "missing_native_class_edge"),
    ("anchor_token", "missing_positive_anchor"),
    ("producer_token", "missing_positive_producer"),
    ("class_application", "missing_positive_class_call"),
    ("allocation_binding", "missing_allocation_binding"),
    ("allocation_eligible", "ineligible_allocator"),
    ("instance_receipt", "no_single_instance_receipt"),
    ("root", "missing_root_to_host"),
    ("allocation_root", "missing_root_to_allocator"),
    ("rooted_instance", "no_contiguous_witness_activation"),
    ("rooted_instance_prod", "rooted_instance_mask_only"),
)


def host(row):
    for key, value in (
        ("root_prod", "production_path"),
        ("root", "additional_mask_path"),
        ("external", "external"),
        ("mixed", "mixed"),
    ):
        if row[key]:
            return value
    for key, value in (
        ("eligible", "unsupported_frame"),
        ("entered", "no_current_entry"),
        ("bound", "no_bound_entry"),
    ):
        if not row[key]:
            return value
    return "no_root_path"


def statement(row):
    if not row["pair_joint"]:
        if row["pair_exact"]:
            return "client_exact_without_joint"
        if row["pair_raw"]:
            return "raw_exact_without_joint"
        return "export_without_exact" if row["pair_exported"] else "absent_from_export"
    for key, value in (
        ("line_joint", "joint_on_other_line"),
        ("site_joint", "no_raw_exact_at_statement"),
        ("joint_witness", "no_same_id_exact_witness"),
    ):
        if not row[key]:
            return value
    if not row["instance_form"]:
        return "class_call_only" if row["class_call_receipt"] else "other_or_unconfirmed_form"
    for key, value in LINKS:
        if not row[key]:
            return value
    return "rooted_instance_production"


def labels(events):
    # max retains the first occurrence at a tie. Reconstruct original order explicitly.
    ordered = sorted(events, key=itemgetter("ordinal"))
    return {
        "status": statement(max(ordered, key=itemgetter(*SITE_KEYS))),
        "host_status": host(max(ordered, key=itemgetter(*HOST_KEYS))),
    }


def grouped(tables):
    result = defaultdict(list)
    for record in tables["events"]:
        event = {k: v if k in STRINGS else int(v) for k, v in record.items()}
        check(statement(event) == event["status"])
        check(host(event) == event["host_status"])
        result[event["uid"], event["pair_index"]].append(event)
    for entry in tables["pairs"]:
        group = result[int(entry["uid"]), int(entry["pair_index"])]
        check(entry["mode"] == group[0]["mode"])
        check(all(entry[key] == v for key, v in labels(group).items()))
    return result


def verify(tables):
    actual = {}
    for row in tables["status"]:
        key = tuple(row[k] for k in ("level", "uid", "mode", "classification", "status"))
        check(key not in actual)
        actual[key] = int(row["n"])
    expected = Counter()

    def add(level, uid, mode, entry):
        for kind in ("status", "host_status"):
            expected[level, str(uid), mode, kind, entry[kind]] += 1
            expected[level, "all", "selected", kind, entry[kind]] += 1

    for (uid, _), group in grouped(tables).items():
        for prefix in ("", "directed_"):
            active = [row for row in group if not prefix or row["historical_directed"]]
            check(active)
            for row in active:
                add(prefix + "events", uid, row["mode"], row)
            add(prefix + "pairs", uid, active[0]["mode"], labels(active))
    check(dict(expected) == actual)
