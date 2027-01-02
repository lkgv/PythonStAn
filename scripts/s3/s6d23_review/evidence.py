"""Rebuild proof and support diagnostics independently from native signed records.

One receipt can overlap with a second receipt on a pair or line. A material
receipt certifies a supported path. It does not by itself establish an
incremental effect over a different arm.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from scripts.s3.s6d23_review import common as c


def canonical(name):
    return name.replace(":", ".").removesuffix(".<module>").removeprefix("src.")


def lines(edges):
    out = defaultdict(set)
    for source, target, line, status in edges:
        out[status].add((canonical(source), canonical(target), line))
    return out


def pairs(rows):
    # The native bridge canonicalizes both at the line and pair boundaries.
    return {(canonical(x), canonical(y)) for x, y, _ in rows}


def all_pairs(raw):
    """Reconstruct all nine panels before filtering, with an independent line join."""
    client = lines(raw["edges"])
    native = lines(raw["raw"])
    same = client["Exact"] & native["Exact"]
    linked = {
        (canonical(host), canonical(target), line)
        for _, _, host, target, line, live in raw["dispatch"]["supported"]
        if live
    }
    assert linked <= same
    all_exact = pairs(client["Exact"])
    all_native = pairs(native["Exact"])
    all_joint = pairs(same)
    all_exported = pairs(set().union(*client.values()))
    sets = dict(
        exported=all_exported,
        exact=all_exact,
        raw=all_native,
        joint=all_joint,
        linked=pairs(linked),
        dual=pairs(native["Exact"] & native["HeuristicSeed"]),
        client_only=all_exact - all_native,
        raw_only=all_native - all_exact,
        divergent=(all_native & all_exact) - all_joint,
    )
    return same, sets


def confirm(raw, score, *, all_files=None):
    from scripts.v31.s3_graph import filtered

    same, sets = all_pairs(raw)
    if all_files is not None:
        all_files.update({k: sets[k] for k in ("exported", "exact", "joint", "raw")})
    if "All" in score["views"]:
        all_values = score["views"]["All"]["values"]
        assert all(len(bag) == all_values[k] for k, bag in sets.items())
    u = raw["uid"]
    for k, bag in sets.items():
        expected = filtered(u, "Production", bag)
        assert expected == set(map(tuple, score["sets"][k])), (u, raw["label"], k)
    assert raw["support_audit"]["projection_basis"] == "visible"
    return same


def open_retention(left, right):
    """Check all files before discarding identities, including nonproduction sites."""
    assert all(left[k] == right[k] for k in ("exact", "joint", "raw"))
    kept = left["exported"] & right["exported"]
    assert kept == left["exported"]
    return c.digest(sorted(kept))


MONO = (
    "journal_mono",
    "visible_mono",
    "direct_mono",
    "mono_restored",
    "mono_removed",
    "duplicate_sites",
    "nested_sites",
    "changed_sites",
    "visible_closed_mixed",
)


def visible(raw, score, view):
    """Keep journal, visible and direct projections distinct for all call sites."""
    if view != "All":
        from scripts.v31.s3_graph import included

    audit = raw["support_audit"]
    changed = audit["changed"]
    rows = raw["projection"]["sites"]
    seen = set()
    totals = Counter(dict.fromkeys(MONO, 0))
    duplicates, nested = set(audit["duplicate_sites"]), set(audit["nested_sites"])
    for row in rows:
        if view != "All" and not included(raw["uid"], view, row["module"]):
            continue
        stmt = row["stmt"]
        assert stmt not in seen
        seen.add(stmt)
        item = changed.get(str(stmt))
        if item is not None:
            assert all(row[key] == v for key, v in item["visible"].items())
        before, after, direct = (item[k] if item else row for k in ("journal", "visible", "direct"))
        assert row["mono"] == (row["closed"] and len(row["exact"]) == 1 and not row["heuristic"])
        totals.update(
            journal_mono=int(before["mono"]),
            visible_mono=int(after["mono"]),
            direct_mono=int(direct["mono"]),
            mono_restored=int(after["mono"] and not before["mono"]),
            mono_removed=int(before["mono"] and not after["mono"]),
            duplicate_sites=int(stmt in duplicates),
            nested_sites=int(stmt in nested),
            changed_sites=int(item is not None),
            visible_closed_mixed=int(row["closed"] and bool(row["heuristic"])),
        )
    values = score["views"][view]["values"]
    assert len(seen) == values.get("calls", 0)
    assert totals["visible_mono"] == values.get("singleton", 0)
    assert (
        totals["journal_mono"] + totals["mono_restored"] - totals["mono_removed"]
        == totals["visible_mono"]
    )
    return dict(totals)


def receipt_pairs(raw, score, same):
    """'guided' means requested by any policy. 'both_lines' counts matching receipts."""
    rows = raw["support_audit"]["authority"]
    index = {}
    for site, host, target, line, kind, ev in raw["witness_events"]:
        if kind == "Exact":
            key = site, ev["host"], ev["target"]
            assert key not in index
            index[key] = (canonical(host), canonical(target), line, ev)
    gold = set(map(tuple, score["observed"]))
    prod = set(map(tuple, score["sets"]["joint"]))
    out = Counter()
    supported = defaultdict(set)
    for row in rows:
        host, target, line, event = index[row["site"], row["host"], row["target"]]
        assert row["form"] in ("instance", "class")
        assert row["form"] == event["receiver"]["form"]
        instance = row["form"] == "instance"
        assert instance == (row["alloc_stmt_id"] is not None)
        assert row["anchor"] == event["proof"]["anchor"]
        assert row["alloc_stmt_id"] == event["proof"]["allocation"]
        assert row["request"] == event["proof"]["request"]
        assert row["atom"] == event["receiver"]["ident"]
        assert row["watched"] > 0 and row["hashes"] > 0
        if instance:
            assert row["alloc_stmt_id"] in row["creation"]
        else:
            assert row["site"] in row["creation"]
        flags = (
            row["form"],
            "guided" if row["request"] is not None else "independent",
            "driver" if row["driver"] is not None else "other",
            "all",
        )
        for flag in flags:
            out[flag + "_records"] += 1
            if (host, target, line) in same:
                out[flag + "_both_lines"] += 1
                if (host, target) in prod:
                    supported[flag].add((host, target))
    for flag in ("all", "instance", "class", "guided", "independent", "driver", "other"):
        out[flag + "_production"] = len(supported[flag])
        out[flag + "_observed"] = len(supported[flag] & gold)
    result = {
        f"{prefix}_{key}": out[f"{prefix}_{key}"]
        for prefix in ("all", "instance", "class", "guided", "independent", "driver", "other")
        for key in ("records", "both_lines", "production", "observed")
    }
    return result, dict(supported)


def paired(score, ref, comparison, proof):
    gold = set(map(tuple, score["observed"]))
    assert gold == set(map(tuple, ref["observed"]))
    assert comparison["inputs"] == [score["record"], ref["record"]]
    for metric in c.METRICS:
        a, b = (set(map(tuple, s["sets"][metric])) for s in (score, ref))
        diff = comparison["delta"][metric]
        add, drop = a - b, b - a
        assert diff["more"] == len(add) and diff["less"] == len(drop)
        assert diff["common"] == len(a & b & gold)
        assert {tuple(r) for r in diff["gain"]} == add & gold
        assert {tuple(r) for r in diff["loss"]} == drop & gold
        proven = proof[score["arm"]]
        flags = {
            "receipt_" + k: len(proven[k] & add & gold) if metric == "joint" else ""
            for k in ("all", "instance", "class", "guided", "independent", "driver", "other")
        }
        yield dict(
            metric=metric,
            common=diff["common"],
            gain=len(add & gold),
            loss=len(drop & gold),
            more=len(add),
            less=len(drop),
            extra_unwitnessed=len(add - gold),
            fewer_unwitnessed=len(drop - gold),
            **flags,
        )
