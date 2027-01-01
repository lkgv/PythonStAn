"""Count observed closed predictions under two explicit, nested trace policies."""
from __future__ import annotations

from collections import Counter
import sys
import json

from scripts.s3 import risks, study_provenance as sources, study_raw as raw, study_types
from scripts.v31.fp_domain import digest
from scripts.v31.native_report import PUB
from scripts.v31.s3_results import compact
from scripts.v31.s3_tables import DEV, MODES, PANEL, UIDS, emit, read, receipt


def catalog(book):
    return {(r["uid"], r["name"]): r for r in sources.check(book)["entries"]}


def provenance(uid, record, book):
    site = record["site"]
    details = book.get((uid, ".".join(site)), {})
    proof = details.get("patch", {})
    evidence = set()
    if proof and record["production"]:
        # Keep mixed coordinates whenever even one real value was recorded.
        # A type's spelling alone can never qualify it for a discount.
        symbol = site[0].replace(".", "/") + ".py"
        if proof["consumer"] == symbol and proof["observations"]:
            evidence = {proof["observed"]} & set(record["seen"])
    return details, evidence


def status(uid, record, resolved, sources):
    details, injected = provenance(uid, record, sources)
    key = tuple(record["site"])
    observed = set(record["seen"])
    failed = set(record["missed"])
    assert observed and not (injected and key in resolved)
    if key in resolved:
        reason = "external subclass"
    elif failed and failed <= injected:
        reason = "test patch"
    elif failed:
        reason = "real or unresolved"
    elif record["raw"]:
        reason = "runtime identity"
    else:
        reason = "included"
    return dict(decision=reason, mechanism=details.get("category", ""),
                injected=compact(sorted(injected)), real_support=int(bool(observed - injected)),
                trace_error=int(bool(failed) and key not in resolved),
                real_error=int(bool(failed - injected) and key not in resolved),
                external=compact(resolved.get(key, {})))


def score(ident, rows, view, sources):
    name, uid = ident["view"], ident["uid"]
    sample = [r for r in rows if name == "All" or r["production"]]
    resolved = raw.verify_sample(sample, view)
    flags, amounts = [], Counter()
    errors = risks.defects(view)["type"]
    for row in sample:
        outcome = status(uid, row, resolved, sources)
        assert outcome["trace_error"] == int(tuple(row["site"]) in errors)
        assert outcome["real_error"] <= outcome["trace_error"]
        amounts["residual"] += outcome["trace_error"]
        amounts["real"] += outcome["real_error"]
        amounts["patched"] += outcome["injected"] != "[]"
        amounts["excluded"] += 1 - outcome["real_support"]
        flags.append(dict(ident, ordinal=row["ordinal"], coordinate=compact(row["site"]),
                          production=int(row["production"]), predicted=compact(row["predicted"]),
                          seen=compact(row["seen"]), before_identity=compact(row["raw"]),
                          missed=compact(row["missed"]), identity=compact(row["proof"]), **outcome))
    v = view["values"]
    n = v["closed"]
    assert n == len(view["closed"]) and v["residual"] == amounts["residual"]
    assert v["closed_violations"] == v["external"] + v["residual"]
    den = n - amounts["excluded"]
    assert 0 <= amounts["real"] <= den <= n
    totals = dict(ident, sites=v["sites"], covered=v["covered"], raw_flags=v["raw_flags"],
                  identity_errors=v["closed_violations"], ancestry=v["external"],
                  trace_closed=n, trace_errors=v["residual"], trace_pass=n-v["residual"],
                  patch_coordinates=amounts["patched"], patch_only=amounts["excluded"],
                  patch_resolved=v["residual"]-amounts["real"], real_closed=den,
                  real_errors=amounts["real"], real_pass=den-amounts["real"],
                  dead=v["dead"], checked=v["checked"], false_silences=v["false_silences"])
    return totals, flags


def compare(row, arm, states, pool):
    item = states["outputs"][arm]
    assert item["receipt"] == row["receipt"]
    for r in row["rows"]:
        ordinal = r["ordinal"]
        assert (ordinal in states["production"]) == r["production"]
        index = item["states"][ordinal]
        assert index > 0 and pool[index] == {digest(t) for t in r["predicted"]}
        if r["missed"]:
            assert states["issues"][digest(r["site"])] == ordinal


def group(tag, uid, mode):
    if tag == "s2r":
        return read(receipt(uid, mode))
    if tag == "s6b" and uid in DEV:
        tag = "s6bx"
    return read(PUB / f"scale3_{tag}_{mode}_{uid}.json")


def evidence(tag, book):
    sheet = read(raw.path(tag))
    for uid in UIDS:
        for mode in MODES:
            bundle = group(tag, uid, mode)
            entries = {r["label"]: r for r in bundle["arms"] if r["k"] == 200}
            assert len(entries) == sum(r["k"] == 200 for r in bundle["arms"])
            if tag in ("s2r", "s6a"):
                codes = read(study_types.path(tag, uid, mode))
                pool = study_types.pool(codes)
            for label in raw.arms(tag, uid, mode):
                item = sheet.pop(f"{uid}:{mode}:{label}")
                entry = entries[label]
                assert (entry["uid"], entry["mode"], entry["receipt"]) == (uid, mode, item["receipt"])
                if tag in ("s2r", "s6a"):
                    compare(item, label, codes, pool)
                for view, data in sorted(entry["views"].items()):
                    identity = dict(study=tag, uid=uid, mode=mode, arm=label, view=view)
                    yield score(identity, item["rows"], data, book)
    assert not sheet


def rate(x, y):
    return round(100*x/y, 6) if y else ""


def pool(rows):
    identifiers = ["study", "mode", "view", "arm"]
    keys = sorted({tuple(row[k] for k in identifiers) for row in rows})
    for key in keys:
        for name, uids in (("All9", UIDS), ("Dev6", DEV), ("Scale3", PANEL)):
            chosen = [r for r in rows if r["uid"] in uids and tuple(r[k] for k in identifiers) == key]
            if len(chosen) != len(uids):
                continue
            assert {r["uid"] for r in chosen} == set(uids)
            totals = {k: sum(r[k] for r in chosen) for k in rows[0] if k not in identifiers + ["uid"]}
            result = dict(zip(identifiers, key, strict=True), panel=name, **totals)
            for prefix in ("real", "trace"):
                result[prefix + "_accuracy"] = rate(totals[prefix + "_pass"], totals[prefix + "_closed"])
            result["closed_coverage"] = rate(totals["trace_closed"], totals["sites"])
            yield result


def release(tag, build):
    book = catalog(read(sources.BOOK))
    bodies, rows = [], []
    for totals, sites in evidence(tag, book):
        bodies.append(totals)
        rows.extend(sites)
    if tag == "s2r":
        keys = {(r["uid"], ".".join(json.loads(r["coordinate"]))) for r in rows if r["trace_error"]}
        assert keys == book.keys()
    assert len(bodies) == (99 if tag in ("s2r", "s6a") else 162)
    emit(tag + "_flag_details", rows, build)
    emit(tag + "_strata", bodies, build)
    emit(tag + "_strata_totals", pool(bodies), build)


if __name__ == "__main__":
    a = sys.argv[1:]
    if not __debug__ or not a or a[0] not in raw.TAGS or a[1:] not in ([], ["--build"]):
        raise ValueError("Use STUDY [--build]")
    release(a[0], len(a) == 2)
