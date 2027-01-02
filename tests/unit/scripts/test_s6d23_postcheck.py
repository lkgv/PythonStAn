"""Only synthetic post-solve records. No engine, source or observation inputs."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from itertools import product

import pytest
from scripts.s3.s6d23_review import (
    aggregate,
    collect,
    common as c,
    evidence,
    matrix,
    sensitivity,
    work,
)


def test_boundary_replay_includes_repeated_submissions_and_group_members():
    asks = [["u", "method", "site", ["x", "y"]], ["u", "route", "site", ["x", "y"]]]
    raw = dict(
        attempts=["z", "a", "a"],
        admissions=["z", "a"],
        queries=asks,
        expanded_queries=[],
        auxiliary={"mix06": [1, 2], "fallback07": [1, 1]},
        expanded={},
        witness_offers=3,
        expanded_offers=0,
        solver_cpu_ns=20,
        cpu_ns=30,
        process_ns=40,
    )
    raw["domain"] = dict(
        attempts=3,
        inserted=2,
        incoming=c.digest(raw["attempts"]),
        support=c.digest(raw["admissions"]),
    )
    w = dict(
        checks=3,
        commits=2,
        groups=2,
        primary_offers=3,
        expanded=0,
        solver=20 / 1e9,
        raw_cpu=30 / 1e9,
        process_cpu=40 * 1e-9,
    )
    work.raw_work(raw, w)
    with pytest.raises(AssertionError):
        work.raw_work(raw, dict(w, commits=1))
    with pytest.raises(AssertionError):
        work.raw_work(dict(raw, attempts=["z", "b", "b"]), w)
    with pytest.raises(AssertionError):
        work.raw_work(dict(raw, queries=[[*asks[0][:-1], ["x"]], asks[1]]), w)


def test_repeated_property_tiers():
    visits = [[2, "primary", "refused", 3], [2, "directed", "guard", 2]]
    raw = dict(property_visits=visits, property_unique_candidates=1, property_unique_admitted=1)
    row = dict(primary=3, directed=2, enumerated=0, property=5, refusals=3)
    assert work.visits(raw, row)["visit_primary_refused"] == 3
    with pytest.raises(AssertionError):
        work.visits(raw, dict(row, enumerated=1))
    with pytest.raises(AssertionError):
        work.visits(dict(raw, property_unique_admitted=0), row)


def test_empty_projection_and_sparse_counters():
    audit = dict(changed={}, duplicate_sites=[], nested_sites=[])
    raw = dict(support_audit=audit, projection=dict(sites=[]))
    result = evidence.visible(raw, dict(views={"All": dict(values={})}), "All")
    assert set(result) == set(evidence.MONO) and not any(result.values())
    graph = dict.fromkeys(collect.PAIR_COUNTS, 0)
    assert collect.graph_counts(graph) == dict.fromkeys(collect.COUNTS, 0)
    with pytest.raises(KeyError):
        collect.graph_counts(dict(graph, labels=1))
    with pytest.raises(KeyError):
        collect.graph_counts({})


def test_line_intersection_and_open_isolation():
    a = ("src.m:call", "m.f", 9, "Exact")
    b = ("m.call", "m.g", 11, "Exact")
    raw = dict(raw=[a, b], edges=[a, (*b[:2], 10, b[-1])], dispatch=dict(supported=[]))
    same, left = evidence.all_pairs(raw)
    assert same == {("m.call", "m.f", 9)}
    assert left["divergent"] == {("m.call", "m.g")}
    extra = left["exported"] | {("driver", "helper")}
    assert evidence.open_retention(left, dict(left, exported=extra)) == c.digest(
        sorted(left["exported"])
    )
    for field in ("exported", "joint", "raw", "exact"):
        with pytest.raises(AssertionError):
            evidence.open_retention(left, dict(left, **{field: {("other", "target")}}))
    raw["dispatch"]["supported"] = [("family", 12, "m.call", "m.g", 11, True)]
    with pytest.raises(AssertionError):
        evidence.all_pairs(raw)


def test_class_and_instance_receipts_do_not_add_joint_pairs():
    raw = dict(witness_events=[], support_audit=dict(authority=[]))
    for site, form in enumerate(("instance", "class"), 1):
        allocation = 9 if form == "instance" else None
        proof = dict(anchor=12, allocation=allocation, request=None)
        evt = dict(host=3, target=4, proof=proof, receiver=dict(form=form, ident=6))
        raw["witness_events"].append((site, "src.m.g", "m.f", 9, "Exact", evt))
        raw["support_audit"]["authority"].append(
            dict(
                site=site,
                host=3,
                target=4,
                form=form,
                atom=6,
                alloc_stmt_id=allocation,
                anchor=12,
                watched=2,
                hashes=1,
                creation=[allocation or site],
                request=None,
                driver=None,
            )
        )
    score = dict(observed=[["m.g", "m.f"]], sets=dict(joint=[["m.g", "m.f"]]))
    stats, _ = evidence.receipt_pairs(raw, score, {("m.g", "m.f", 9)})
    assert stats["all_records"] == stats["all_both_lines"] == 2
    assert stats["instance_observed"] == stats["class_observed"] == stats["all_observed"] == 1
    assert collect.lexical_input(raw)["witness_events"][0][1] == "m.g"
    assert raw["witness_events"][0][1] == "src.m.g"
    raw["support_audit"]["authority"][1]["creation"] = [9]
    with pytest.raises(AssertionError):
        evidence.receipt_pairs(raw, score, {("m.g", "m.f", 9)})


def test_undefined_gates_do_not_abort_or_pass():
    counts = {a: dict(exported_hits=0, exported=0, labels=0, joint_hits=0) for a in c.ARMS}
    safety = dict(real_closed=0, checked=0, false_silences=0, real_errors=0)
    answer = aggregate.verdict(counts, safety, {a: dict(offered_total=0) for a in c.ARMS})
    assert answer["closure"] == answer["silence"] == answer["work"] == answer["recall_P0"] == ""
    assert answer["passed"] == answer["all_pass"] == 0


def _offers():
    offers = []
    for uid, family in product(c.UIDS, (*matrix.SHARED, *matrix.INDEPENDENT)):
        n = int(family == "E05")
        offers.append(
            dict(
                project=str(uid),
                family=family,
                L_units=str(2 * n),
                Allocate_units=str(2 * n),
                L_queries=str(n),
                Allocate_queries=str(n),
                Scan_units=str(3 * n),
                Scan_queries=str(2 * n),
            )
        )
    ordinary = [
        dict(
            project=str(uid),
            mode=m,
            L_seeds="1",
            L_queries="1",
            L_members="1",
            Allocate_seeds="1",
            Allocate_queries="1",
            Allocate_members="1",
            Scan_queries="0",
            Scan_members="0",
        )
        for uid, m in product(c.UIDS, c.MODES)
    ]
    return offers, ordinary


def test_reject_omitted_or_duplicate_quota_rows_and_different_widths():
    offers, ordinary = _offers()
    matrix.budgets(offers, ordinary)
    for rows in ([], ordinary[:-1], ordinary + ordinary[:1]):
        with pytest.raises(AssertionError):
            matrix.budgets(offers, rows)
    for rows in (offers[:-1], offers + offers[:1], [dict(offers[0], L_units="1"), *offers[1:]]):
        with pytest.raises(AssertionError):
            matrix.budgets(rows, ordinary)


def _work(arm):
    empty = arm in ("B", "P0", "-V", "NoV", "C0")
    sweep = arm in ("Scan", "StaticScan")
    count = 0 if empty else 3 if sweep else 2
    groups = 0 if empty else 2 if sweep else 1
    expanded = arm == "OpenScan"
    scheduled = int(not empty)
    w = dict.fromkeys(
        [
            "exhausted",
            "checks",
            "commits",
            "property",
            "primary",
            "extension",
            "refusals",
            "property_accepted",
            "directed",
            "enumerated",
            "proof_checks",
            "alias_checks",
            "alias_admitted",
            "alias_refused",
            "alias_candidates",
            "alias_enumerated",
            "init_checks",
            "init_application_admitted",
            "init_uninstalled",
            "init_refused",
            "init_application_candidates",
            "init_application_unentered",
            "init_application_deferred",
            "legacy_nonproperty",
            "legacy_members",
            "property_unique_admitted",
            "property_unique_candidates",
            "inner_property_primary_refused",
            "inner_property_extension_refused",
            "visit_primary_refused",
            "visit_directed_refused",
            "visit_enumerated_refused",
            "scheduled",
            "eligible",
            "outside",
            "visited",
            "deadline",
            "instance_receipts",
            "class_receipts",
            "requested_receipts",
            "exact_events",
        ],
        0,
    )
    w.update(dict.fromkeys(matrix.TIMES, 0.0))
    w.update(dict.fromkeys(matrix.SCHEDULE, scheduled))
    w.update(
        primary_offers=count,
        groups=groups + 2 * expanded,
        expanded=3 * expanded,
        offers=count + 3 * expanded,
        legacy_delivered=int(not empty and not sweep and arm != "ProofScan"),
        settled=1,
    )
    w["delivered_groups"] = w["groups"] + w["legacy_delivered"]
    w["offered_total"] = w["extended_total"] = w["offers"]
    w["queries_total"] = w["groups"]
    return w


def _view(bundle, meta, counts):
    for mode, view in sorted(c.VIEWS):
        if meta["mode"] != mode:
            continue
        if view == "All":
            bundle["full_all"].append(counts)
        bundle["mono"].append(dict(meta, view=view, **dict.fromkeys(evidence.MONO, 0)))
        local = 0 if mode == "library" else ""
        safe = dict.fromkeys(collect.SAFETY, 0)
        safe.update(
            sites=1,
            covered=1,
            closed=1,
            checked=1,
            real_closed=1,
            trace_closed=1,
            local_mro_residual=local,
            local_mro_external=local,
            raw_flags=0,
            real_errors=0,
            trace_errors=0,
            identity_errors=0,
            patch_only=0,
            patch_resolved=0,
            external=0,
        )
        bundle["safety"].append(dict(meta, view=view, **safe))


def _build(bundle, mode, uid):
    entries = {}
    group = (mode, uid)
    fixed = c.digest([])
    source = c.digest(group)
    record = {a: c.digest((*group, a)) for a in c.ARMS}
    authority, _ = evidence.receipt_pairs(
        dict(support_audit=dict(authority=[]), witness_events=[]),
        dict(sets=dict(joint=[]), observed=[]),
        set(),
    )
    fingerprints = []
    for arm in c.ARMS:
        meta = dict(mode=mode, uid=uid, arm=arm)
        counts = dict(meta, **dict.fromkeys(collect.COUNTS, 0))
        counts.update(labels=5, exported=4, exported_hits=1, matched1=1)
        bundle["counts"].append(counts)
        _view(bundle, meta, counts)
        bundle["authority"].append(dict(meta, **authority))
        bundle["lexical"].append(
            dict(
                meta, receipt=0, exact=0, weak=0, receipt_flagged=0, exact_flagged=0, weak_flagged=0
            )
        )
        w = _work(arm)
        bundle["work"].append(dict(meta, **w))
        entries[arm] = dict(
            seeds=fixed,
            roles=fixed,
            queries=fixed,
            extra=fixed,
            auxiliary=w["primary_offers"],
            expansion=w["expanded"],
            quota=[w[x] for x in matrix.SCHEDULE],
        )
        fingerprints.append(
            dict(
                meta,
                record=record[arm],
                score=c.digest((record[arm], "score")),
                frame=fixed if arm in c.COVERED else "",
                source=source,
                inventory=fixed,
                roster=fixed,
                selection=fixed,
                roles=fixed,
                queries=fixed,
                expansion=fixed,
                revision=c.ENGINE,
                baseline=record["B"],
                full_reference=c.digest(("full", uid, "B")),
                comparison=source,
                invariance=fixed if arm in ("L", "OpenScan") else "",
                all_exported=fixed,
                all_retained=fixed if arm == "OpenScan" else "",
                all_raw=fixed,
                all_exact=fixed,
                all_joint=fixed,
            )
        )
    for a, b in c.COMPARISONS:
        meta = dict(mode=mode, uid=uid, arm=a, control=b)
        bundle["matches"].append(dict(meta, selection=True, roles=True, queries=True))
        for metric in c.METRICS:
            bundle["pairs"].append(
                dict(
                    meta,
                    metric=metric,
                    more=0,
                    less=0,
                    gain=0,
                    loss=0,
                    common=int(metric == "exported"),
                    extra_unwitnessed=0,
                    fewer_unwitnessed=0,
                    **{
                        "receipt_" + k: 0 if metric == "joint" else ""
                        for k in (
                            "all",
                            "instance",
                            "class",
                            "guided",
                            "independent",
                            "driver",
                            "other",
                        )
                    },
                )
            )
    plan = dict(uid=uid, mode=mode, plans=entries)
    stamp = c.digest(plan, ordered=True)
    bundle["fingerprints"].extend(dict(f, plan=stamp) for f in fingerprints)
    return plan, stamp, source


def _replay(monkeypatch):
    data = defaultdict(list)
    seal = dict(
        calls=0,
        holdout=0,
        engine=c.ENGINE,
        cells=[[u, m, a] for m, u, a in c.KEYS],
        plan_locks={},
        sources={},
    )
    plans = {}
    for u in c.UIDS:
        key = str(u)
        plans[key], seal["sources"][key], seal["plan_locks"][key] = {}, {}, {}
        for m in c.MODES:
            plan, stamp, source = _build(data, m, u)
            plans[key][m] = plan
            seal["sources"][key][m] = source
            seal["plan_locks"][key][m] = stamp
    for k, v in zip(matrix.CROSS, sensitivity.compute(data["counts"]), strict=True):
        data[k] = sensitivity.exact_table(v)
    data["scale3_s6d23_offers"], data["scale3_s6d23_ordinary"] = _offers()

    def fake_load(path, stamp=None):
        if path.name == "scale3_s6d23_seal.json":
            assert stamp == c.SEAL
            return seal
        assert path.name == "scale3_s6d23_presolve.json"
        return plans

    def fake_csv(path):
        return list(csv.DictReader(io.StringIO(c.csv_data(data[path.stem]).decode())))

    monkeypatch.setattr(c, "load", fake_load)
    monkeypatch.setattr(c, "read_csv", fake_csv)
    return matrix.fetch(c.BASE)


def test_synthetic_public_panel_replay(monkeypatch):
    bundle = _replay(monkeypatch)
    tables = matrix.check(bundle)
    result = aggregate.outputs(tables)
    assert len(tables["work"]) == 216
    assert len(result["gates"]) == 2
    assert len(result["turnover"]) == len(c.MODES) * len(c.COMPARISONS) * len(c.METRICS)
    assert all(r["joint"] == r["all_pass"] == 0 for r in result["gates"])
    for name, field in (("sensitivity", "holm_count"), ("leave_one_out", "mix_pp")):
        row = bundle[name][0]
        original = row[field]
        row[field] = "altered"
        with pytest.raises(AssertionError):
            matrix.cross_checks(bundle)
        row[field] = original
    costs = tables["work"]["full", c.UIDS[0], "L"]
    for update in (dict(checks=-1), dict(commits=0.0), dict(queries_total=0), dict(expanded_cpu=1)):
        with pytest.raises(AssertionError):
            matrix.work_arithmetic(dict(costs, **update))
    scan = tables["fingerprints"]["full", c.UIDS[0], "OpenScan"]
    for key in ("roles", "invariance", "all_retained", "all_joint"):
        original, scan[key] = scan[key], "0" * 64
        with pytest.raises(AssertionError):
            matrix.commitments(tables["fingerprints"])
        scan[key] = original
    expanded = tables["full_all"]["full", c.UIDS[0], "OpenScan"]
    expanded["joint"] += 1
    with pytest.raises(AssertionError):
        matrix.all_files(tables)
    expanded["joint"] -= 1
    tables["safety"]["full", c.UIDS[0], "L", "Production"]["real_closed"] = 2
    with pytest.raises(AssertionError):
        matrix.views(tables)
