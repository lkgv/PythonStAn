"""Integer and cross-product consistency checks for the released S6D23 count tables."""

from __future__ import annotations

import math
import re
from itertools import product

from scripts.s3.check_s6d23 import INDEPENDENT, SHARED
from scripts.s3.s6d23_review import common as c, sensitivity

CELL = ("mode", "uid", "arm")
WITH_VIEW = (*CELL, "view")
PAIR = (*CELL, "control")
HASHES = ("fingerprints",)
IDS = frozenset((*CELL, "control", "metric", "view"))
TYPES = ("safety", "mono")
PRIMARY = ("counts", "work", "authority", "lexical")
PANEL = ("pairs", "matches")
CROSS = ("sensitivity", "leave_one_out")
ALL = (*PRIMARY, *TYPES, "full_all", *PANEL, *CROSS, *HASHES)
TIMES = frozenset(
    (
        "primary_cpu",
        "enumeration",
        "directed_cpu",
        "extension_cpu",
        "expanded_cpu",
        "alias_cpu",
        "init_cpu",
        "process_cpu",
        "solver",
        "raw_cpu",
        "contracts",
        "property_cpu",
        "witness_cpu",
        "search",
        "local_cpu",
        "elapsed",
        "commit_cpu",
        "propagate_cpu",
        "local_ms",
    )
)
SCHEDULE = ("quota_seeds", "quota_legacy", "quota_legacy_members")


def integer(raw):
    assert str(int(raw)) == raw
    return int(raw)


def parse(rows):
    def value(k, v):
        if k == "uid":
            return integer(v)
        if k in IDS or v == "":
            return v
        if re.fullmatch(r"-?[0-9]+", v):
            return integer(v)
        assert re.fullmatch(r"\d+(?:\.\d+)?(?:e[-+]?\d+)?", v)
        number = float(v)
        assert math.isfinite(number)
        return number

    return [{k: value(k, v) for k, v in row.items()} for row in rows]


def quantities(row, *, times=(), optional=()):
    """Keep count columns integral even when a fractional edit preserves ratios."""
    for k, v in row.items():
        if k in IDS or (k in optional and v == ""):
            continue
        if k in times:
            assert type(v) in (int, float) and math.isfinite(v) and v >= 0, k
        else:
            assert type(v) is int and v >= 0, k


def fetch(dest):
    bundle = {k: c.read_csv(dest / (k + ".csv")) for k in ALL}
    for k in ALL:
        if k == "fingerprints":
            for row in bundle[k]:
                row["uid"] = integer(row["uid"])
        elif k not in CROSS:
            bundle[k] = parse(bundle[k])
    return bundle


def indexed(bundle):
    tables = {}
    for name in (*PRIMARY, "fingerprints", "full_all"):
        tables[name] = c.index(bundle[name], CELL)
        assert tables[name].keys() == {k for k in c.KEYS if name != "full_all" or k[0] == "full"}
    views = {(m, u, a, v) for m, v in c.VIEWS for u, a in product(c.UIDS, c.ARMS)}
    for name in TYPES:
        tables[name] = c.index(bundle[name], WITH_VIEW)
        assert tables[name].keys() == views
    pairset = {(m, u, a, b) for m, u in product(c.MODES, c.UIDS) for a, b in c.COMPARISONS}
    tables["matches"] = c.index(bundle["matches"], PAIR)
    assert tables["matches"].keys() == pairset
    tables["pairs"] = c.index(bundle["pairs"], (*PAIR, "metric"))
    assert tables["pairs"].keys() == {(*k, g) for k, g in product(pairset, c.METRICS)}
    return tables


def plans(locked):
    data = c.load(c.BASE / "scale3_s6d23_presolve.json")
    assert set(data) == {str(u) for u in c.UIDS}
    result = {}
    for u, builds in data.items():
        assert set(builds) == set(c.MODES)
        for mode, plan in builds.items():
            assert c.digest(plan, ordered=True) == locked["plan_locks"][u][mode]
            assert plan["uid"] == int(u) and plan["mode"] == mode
            assert tuple(plan["plans"]) == c.ARMS
            for arm, spec in plan["plans"].items():
                result[mode, int(u), arm] = spec
    return result


def fingerprint(row, plan):
    a = row["arm"]
    present = {
        "frame": a in c.COVERED,
        "invariance": a in ("L", "OpenScan"),
        "all_retained": a == "OpenScan",
    }
    for field, required in present.items():
        assert bool(row[field]) == required
    for field, v in row.items():
        if field not in CELL and present.get(field, True):
            assert re.fullmatch("[0-9a-f]{64}", v)
    for key, original in (
        ("selection", "seeds"),
        ("roles", "roles"),
        ("queries", "queries"),
        ("expansion", "extra"),
    ):
        assert row[key] == plan[original]


def commitments(by_key):
    locked = c.load(c.BASE / "scale3_s6d23_seal.json", c.SEAL)
    assert locked["engine"] == c.ENGINE and not locked["calls"] and not locked["holdout"]
    assert {(m, u, a) for u, m, a in locked["cells"]} == set(c.KEYS)
    offered = plans(locked)
    assert len({r["record"] for r in by_key.values()}) == 216
    assert len({r["score"] for r in by_key.values()}) == 216
    assert len({r["comparison"] for r in by_key.values()}) == len(c.MODES) * len(c.UIDS)
    for (m, u, a), row in by_key.items():
        fingerprint(row, offered[m, u, a])
        ref = by_key[m, u, "B"]
        assert row["source"] == locked["sources"][str(u)][m]
        assert row["plan"] == locked["plan_locks"][str(u)][m]
        assert row["revision"] == c.ENGINE
        assert row["full_reference"] == by_key["full", u, "B"]["record"]
        assert row["baseline"] == ref["record"]
        assert all(row[k] == ref[k] for k in ("comparison", "roster", "inventory"))
        if a == "OpenScan":
            primary = by_key[m, u, "L"]
            for name in ("invariance", "all_joint", "all_exact", "all_raw"):
                assert primary[name] == row[name]
            assert row["all_retained"] == primary["all_exported"]
    return offered


def pair_invariants(item, left, right):
    metric = item["metric"]
    field = metric + "_hits"
    more, less = item["more"], item["less"]
    assert left["labels"] == right["labels"]
    assert left[field] == item["common"] + item["gain"]
    assert right[field] == item["common"] + item["loss"]
    assert left[metric] - right[metric] == more - less
    assert more == item["gain"] + item["extra_unwitnessed"]
    assert less == item["loss"] + item["fewer_unwitnessed"]
    assert 0 <= item["common"] <= left[metric] - more == right[metric] - less
    assert left[field] + item["loss"] <= left["labels"]
    assert all(
        isinstance(item[k], int) and item[k] >= 0
        for k in (
            "more",
            "less",
            "gain",
            "loss",
            "common",
            "extra_unwitnessed",
            "fewer_unwitnessed",
        )
    )
    for k, v in item.items():
        if k.startswith("receipt_"):
            if metric == "joint":
                assert type(v) is int
                assert 0 <= v <= item["receipt_all"] <= item["gain"]
            else:
                assert v == ""


def verify_pairs(tables):
    rows = tables["counts"]
    for (mode, u, a, b, metric), x in tables["pairs"].items():
        lkey, rkey = (mode, u, a), (mode, u, b)
        pair_invariants(x, rows[lkey], rows[rkey])
        if metric == "joint":
            receipt_gains(x, tables["authority"][lkey])
        if (a, b) == ("L", "OpenScan"):
            if metric == "exported":
                assert x["more"] == 0
            if metric in ("exact", "joint", "raw"):
                assert x["more"] == x["less"] == 0
    for (m, u, a, b), row in tables["matches"].items():
        y, z = (tables["fingerprints"][m, u, arm] for arm in (a, b))
        quantities(row)
        assert all(v in (0, 1) for k, v in row.items() if k not in IDS)
        for field in ("selection", "queries", "roles"):
            assert row[field] == int(y[field] == z[field])
        if (a, b) in (("L", "CL"), ("L", "OpenScan"), ("P0", "C0")):
            assert all(row[k] == 1 for k in ("roles", "queries", "selection"))
        if a == "L" and b in ("-V", "NoV", "ProofScan", "Scan"):
            assert row["roles"] == row["selection"] == 1
        if (a, b) == ("Allocate", "StaticScan"):
            assert row["roles"] == row["selection"] == 1


def receipt_gains(x, authority):
    # A pair can have two different statement receipts, one in each category.
    for k in ("all", "instance", "class", "guided", "independent", "driver", "other"):
        assert x["receipt_" + k] <= authority[k + "_observed"]
    for a, b in (("instance", "class"), ("guided", "independent"), ("driver", "other")):
        assert x["receipt_all"] <= x["receipt_" + a] + x["receipt_" + b]


def work_arithmetic(w):
    quantities(w, times=TIMES)
    assert w["settled"] == 1 and w["exhausted"] == 0
    assert w["property"] == w["primary"] + w["extension"] == w["refusals"] + w["property_accepted"]
    assert w["extension"] == w["directed"] + w["enumerated"]
    assert w["proof_checks"] == w["property"] + w["alias_checks"]
    assert w["alias_checks"] == w["alias_admitted"] + w["alias_refused"]
    assert w["alias_candidates"] == w["alias_checks"]
    assert (
        w["init_checks"]
        == w["init_application_admitted"] + w["init_uninstalled"] + w["init_refused"]
    )
    assert w["offers"] == w["primary_offers"] + w["expanded"]
    assert w["queries_total"] == w["checks"] + w["property"] + w["groups"]
    assert w["offered_total"] == w["checks"] + w["property"] + w["offers"]
    assert w["extended_total"] == (
        w["offered_total"] + w["legacy_nonproperty"] + w["alias_checks"] + w["init_checks"]
    )
    assert w["delivered_groups"] == w["groups"] + w["legacy_delivered"]
    assert w["legacy_nonproperty"] <= w["legacy_delivered"] <= w["quota_legacy"]
    assert w["legacy_members"] <= w["quota_legacy_members"]
    assert w["groups"] <= w["offers"]
    assert w["commits"] <= w["checks"]
    assert w["visited"] + w["deadline"] == w["scheduled"] <= 200
    assert w["eligible"] == w["outside"] + w["scheduled"]
    assert 0 <= w["solver"] <= w["raw_cpu"] <= w["process_cpu"]
    assert w["property_cpu"] <= w["contracts"]
    assert w["extension_cpu"] + w["primary_cpu"] <= w["property_cpu"] + 1e-8
    assert abs(w["extension_cpu"] - w["enumeration"] - w["directed_cpu"]) < 1e-8
    work_visits(w)


def work_visits(w):
    assert w["init_application_candidates"] == (
        w["init_checks"] + w["init_application_unentered"] + w["init_application_deferred"]
    )
    assert w["property_unique_admitted"] <= w["property_unique_candidates"] <= w["property"]
    assert w["property_unique_admitted"] <= w["property_accepted"]
    for tier in ("primary", "directed", "enumerated"):
        assert w[f"visit_{tier}_refused"] <= w[tier]
    assert w["inner_property_primary_refused"] == w["visit_primary_refused"]
    assert w["inner_property_extension_refused"] == (
        w["visit_directed_refused"] + w["visit_enumerated_refused"]
    )
    assert w["refusals"] == (
        w["inner_property_primary_refused"] + w["inner_property_extension_refused"]
    )
    if w["arm"] != "OpenScan":
        assert all(v == 0 for k, v in w.items() if k.startswith("expanded"))
    if w["arm"] in ("ProofScan", "Scan", "StaticScan"):
        assert not w["directed"] and w["alias_enumerated"] == w["alias_checks"]
        assert w["legacy_delivered"] == w["legacy_nonproperty"]
    else:
        assert not w["enumerated"] and not w["alias_enumerated"]
        assert w["legacy_delivered"] == w["quota_legacy"]


def safety(r):
    local = ("local_mro_residual", "local_mro_external")
    quantities(r, optional=local)
    assert all((r[k] == "") == (r["mode"] == "full") for k in local)
    if r["mode"] == "library":
        assert sum(r[k] for k in local) == r["identity_errors"]
    assert r["real_errors"] <= r["real_closed"] <= r["closed"] <= r["covered"] <= r["sites"]
    assert r["real_errors"] <= r["trace_errors"] <= r["closed"]
    assert r["real_closed"] + r["patch_only"] == r["closed"] == r["trace_closed"]
    assert r["identity_errors"] == r["external"] + r["trace_errors"] == r["closed_violations"]
    assert r["trace_errors"] == r["patch_resolved"] + r["real_errors"] == r["residual"]
    assert r["false_silences"] <= min(r["checked"], r["negatives"])
    for kind in ("inclusive", "convention"):
        assert r[kind + "_false_silence_count"] <= min(r[kind + "_retained"], r[kind + "_checked"])


def views(tables):
    for (mode, u, a, view), r in tables["safety"].items():
        key = mode, u, a
        cells = tables["counts" if view == "Production" else "full_all"]
        row = cells[key]
        safety(r)
        quantities(row)
        mono = tables["mono"][(*key, view)]
        quantities(mono)
        assert mono["visible_mono"] == row["singleton"] <= row["closed_sites"] <= row["calls"]
        assert max(mono["direct_mono"], mono["journal_mono"]) <= row["closed_sites"]
        assert (
            mono["visible_mono"]
            == mono["journal_mono"] + mono["mono_restored"] - mono["mono_removed"]
        )
        assert row["exported_hits"] == row["matched1"]
        for metric in c.METRICS:
            assert row[metric + "_hits"] <= min(row["labels"], row[metric])
        assert row["joint_hits"] <= min(row["raw_hits"], row["exact_hits"])
        assert row["joint"] <= min(row["raw"], row["exact"])
        assert row["exact_hits"] <= row["exported_hits"]
        for suffix in ("", "_hits"):
            both = row["joint" + suffix] + row["divergent" + suffix]
            assert row["exact" + suffix] == both + row["client_only" + suffix]
            assert row["raw" + suffix] == both + row["raw_only" + suffix]
            assert row["linked" + suffix] <= row["joint" + suffix]
            assert row["dual" + suffix] <= row["raw" + suffix]
            assert row["exact" + suffix] <= row["exported" + suffix]


def all_files(tables):
    """Cross-check the public counts against properties of the private set join."""
    for key, all_rows in tables["full_all"].items():
        production = tables["counts"][key]
        assert production["labels"] <= all_rows["labels"]
        assert all_rows["labels"] == tables["full_all"]["full", key[1], "B"]["labels"]
        for category in c.METRICS:
            for suffix in ("", "_hits"):
                field = category + suffix
                assert production[field] <= all_rows[field]
    for u in c.UIDS:
        left, right = (tables["full_all"]["full", u, arm] for arm in ("L", "OpenScan"))
        for suffix in ("", "_hits"):
            assert left["exported" + suffix] <= right["exported" + suffix]
            for category in ("exact", "joint", "raw"):
                assert left[category + suffix] == right[category + suffix]


def evidence(tables):
    for key, row in tables["authority"].items():
        work = tables["work"][key]
        lex = tables["lexical"][key]
        quantities(row)
        quantities(lex)
        assert lex["receipt"] + lex["exact"] == work["exact_events"]
        for group in ("receipt", "exact", "weak"):
            assert lex[group + "_flagged"] <= lex[group]
        assert (
            lex["receipt"]
            == row["all_records"]
            == work["instance_receipts"] + work["class_receipts"]
        )
        assert work["requested_receipts"] == row["guided_records"]
        assert work["class_receipts"] == row["class_records"]
        assert work["instance_receipts"] == row["instance_records"]
        for unit in ("records", "both_lines"):
            for a, b in (("instance", "class"), ("guided", "independent"), ("driver", "other")):
                assert row[a + "_" + unit] + row[b + "_" + unit] == row["all_" + unit]
        assert row["all_observed"] <= tables["counts"][key]["joint_hits"]
        for name in ("all", "instance", "class", "guided", "independent", "driver", "other"):
            amounts = [
                row[name + "_" + suffix]
                for suffix in ("records", "both_lines", "production", "observed")
            ]
            assert amounts == sorted(amounts, reverse=True) and min(amounts) >= 0


def budgets(offers, ordinary):
    families = (*SHARED, *INDEPENDENT)
    queues = c.index(offers, ("project", "family"))
    assert set(queues) == {(str(u), f) for u, f in product(c.UIDS, families)}
    for row in offers:
        for arm in ("L", "Allocate", "Scan"):
            queries, units = (integer(row[arm + "_" + k]) for k in ("queries", "units"))
            assert 0 <= queries <= units
        assert row["Allocate_units"] == row["L_units"]
        assert integer(row["L_units"]) <= integer(row["Scan_units"])
        if row["family"] in SHARED:
            for key in ("queries", "units"):
                assert len({row[a + "_" + key] for a in ("L", "Allocate", "Scan")}) == 1
    cases = {}
    for row in ordinary:
        key = row["mode"].lower(), integer(row["project"])
        assert key not in cases
        cases[key] = row
        for name in ("seeds", "queries", "members"):
            assert integer(row["L_" + name]) == integer(row["Allocate_" + name]) >= 0
    assert set(cases) == set(product(c.MODES, c.UIDS))
    return queues, cases


def menu(queues, u, arm):
    if arm in ("B", "NoV"):
        return 0, 0
    key = {"Allocate": "Allocate", "Scan": "Scan", "StaticScan": "Scan"}.get(arm, "L")
    family = SHARED if arm in ("C0", "P0", "-V") else (*SHARED, *INDEPENDENT)
    return tuple(
        sum(integer(queues[str(u), f][key + "_" + field]) for f in family)
        for field in ("units", "queries")
    )


def quotas(tables, offered=None):
    queues, cases = budgets(
        c.read_csv(c.BASE / "scale3_s6d23_offers.csv"),
        c.read_csv(c.BASE / "scale3_s6d23_ordinary.csv"),
    )
    for (m, u, arm), w in tables["work"].items():
        count, groups = menu(queues, u, arm)
        extra, more = menu(queues, u, "Scan") if arm == "OpenScan" else (0, 0)
        assert (w["primary_offers"], w["expanded"], w["groups"]) == (count, extra, groups + more)
        quota = [w[k] for k in SCHEDULE]
        if offered is not None:
            plan = offered[m, u, arm]
            assert (count, extra) == (plan["auxiliary"], plan["expansion"])
            assert quota == (plan["quota"] or [0, 0, 0])
        order = cases[m, u]
        if arm in ("L", "Allocate", "Scan", "OpenScan", "ProofScan", "StaticScan", "CL"):
            assert quota == [integer(order["L_" + n]) for n in ("seeds", "queries", "members")]
        if arm in ("L", "CL", "Scan", "OpenScan", "ProofScan"):
            assert w["legacy_nonproperty"] == integer(order["Scan_queries"])
            assert w["legacy_members"] == integer(order["Scan_members"])
        if arm == "StaticScan":
            for field in ("legacy_nonproperty", "legacy_members"):
                assert w[field] == tables["work"][m, u, "Allocate"][field]


def cross_checks(bundle):
    """Recompute both exact rational tables, including adjusted whole-project swaps."""
    expected = sensitivity.compute(bundle["counts"])
    for name, rows in zip(CROSS, expected, strict=True):
        keys = ("mode", "control", "endpoint")
        if name == "leave_one_out":
            keys = (*keys, "uid")

        def normalized(records, keys=keys):
            return c.index([{k: str(v) for k, v in r.items()} for r in records], keys)

        assert normalized(bundle[name]) == normalized(sensitivity.exact_table(rows)), name


def check(bundle):
    c.checked()
    tables = indexed(bundle)
    offered = commitments(tables["fingerprints"])
    verify_pairs(tables)
    views(tables)
    all_files(tables)
    for row in bundle["work"]:
        work_arithmetic(row)
    evidence(tables)
    quotas(tables, offered)
    cross_checks(bundle)
    return tables
