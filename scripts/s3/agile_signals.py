"""Exploratory snapshot at S6D12. Independent of all proposal construction."""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from scripts.s3.agile_matrix import PROJECTS, PUBLIC, encode
from scripts.v31.fp_domain import digest
from scripts.v31.s3_graph import filtered

REPLAYS = ("skip", "single", "first", "matched", "before", "static", "allocate", "guided")
PILOT = ((41, "full", True), (23, "full", False), (39, "full", False), (41, "library", True))
NATIVE = ("exported", "exact", "joint")


def read(p):
    raw = p.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def store(rows, name, build):
    p = PUBLIC / f"scale3_agile_signals_{name}.csv"
    raw = encode(rows)
    if build and not p.exists():
        p.write_bytes(raw)
    assert p.read_bytes() == raw
    print(name, len(rows), hashlib.sha256(raw).hexdigest())


def compare(m, c):
    return len(m - c), len(c - m)


def replays(base, folder):
    for uid in PROJECTS:
        sets, origin = read(folder / f"eval627_{uid}.json")
        g, e, j = ({(c, t) for u, c, t in z if u == uid} for z in sets)
        assert list(map(len, sets)) == [len(g), len(e), len(j)]
        assert g == filtered(uid, "Production", g)
        e, j = (filtered(uid, "Production", items) for items in (e, j))
        score, ref = read(base / f"s6c_proof/full/{uid}/L_200.json")
        p = score["views"]["Production"]["values"]
        assert (len(g), len(e), len(e & g), len(j & g)) == (
            p["labels"],
            p["exported"],
            p["exported_hits"],
            p["joint_hits"],
        )
        proof = None
        rows = {}
        evidence = {}
        for name in REPLAYS:
            r, h = read(folder / f"probe_t809_{uid}_{name}.json")
            assert (r["uid"], r["method"]) == (uid, name)
            exact = {tuple(item[:5]) for item in r["rows"] if item[4]}
            if proof is None:
                proof = exact
            assert exact == proof
            events = {(a[1], a[2]) for a in r["rows"]}
            fresh = filtered(uid, "Production", events) - e
            hits = fresh & g
            evidence[name] = hits
            rows[name] = dict(
                uid=uid,
                policy=name,
                base=len(e & g),
                denominator=len(g),
                offers=sum(r["offers"]),
                primary_checks=r["stats"]["checks"],
                cpu_s=r["cpu"],
                extra=len(fresh),
                hits=len(hits),
                links=len(exact),
                baseline=ref,
                scoring=origin,
                receipt=h,
                set_hash=digest(sorted(hits)),
            )
        for policy, row in rows.items():
            if policy in ("allocate", "static", "matched"):
                assert row["offers"] == rows["guided"]["offers"]
            plus, minus = compare(evidence["guided"], evidence[policy])
            yield dict(**row, guided_only=plus, control_only=minus)


def coupled(base, pilot=PILOT):
    lock, seal = read(base / "s6r/exploration.json")
    for uid, mode, scan in pilot:
        histories = []
        evidence = {}
        common = None
        for label in ("-V", "L", "Scan") if scan else ("-V", "L"):
            item = f"{mode}/{uid}/{label}_200.json"
            x, s = read(base / "s6r" / item)
            p, r = read(base / "s6r_proof" / item)
            assert [uid, mode, label] in lock["cells"]
            assert x["source"] == lock["source"] and digest(x) == p["receipt"]
            assert (x["uid"], x["label"], x["k"], x["mode"]) == (uid, label, 200, mode)
            aligned = [
                x[k] for k in ("source_sha256", "selection_sha256", "roles_sha256", "new_queries")
            ]
            aligned += [p["label_order"], p["coordinate_order"]]
            if common is None:
                common = aligned
            assert common == aligned
            view = p["views"]["Production"]
            values = view["values"]
            hits = {k: set(view["hits"][k]) for k in NATIVE}
            assert all(len(v) == values[k + "_hits"] for k, v in hits.items())
            assert hits["joint"] <= hits["exact"] <= hits["exported"]
            evidence[label] = hits
            stats = x["projection"]["supplemental"]
            totals = stats["all_counters"]
            work = stats["checks"]
            main = work.get("old_stage1_check", 0)
            extension = work.get("old_directed_check", 0) + work.get("old_scan_check", 0)
            assert main + extension == totals["property_candidates_attempted"]
            count = {
                k: values[k]
                for k in (
                    "labels",
                    "exported",
                    "exact",
                    "joint",
                    "closed",
                    "raw_flags",
                    "residual",
                    "dead",
                    "false_silences",
                )
            }
            histories.append(
                dict(
                    uid=uid,
                    mode=mode,
                    policy=label,
                    **count,
                    owners=len(stats["owners"]),
                    first=main,
                    second=extension,
                    physical_nested=work.get("physical_check", 0),
                    refused=totals["property_candidates_refused"],
                    accepted=totals.get("property_candidates_admitted", 0),
                    contract_ns=x["contracts_cpu_ns"],
                    property_ns=x["property_cpu_ns"],
                    solver_ns=x["solver_cpu_ns"],
                    cpu_ns=x["cpu_ns"],
                    source=lock["source"],
                    inputs=digest(common),
                    lock=seal,
                    run=s,
                    scoring=r,
                )
            )
        for row in histories:
            for k in NATIVE:
                a = evidence[row["policy"]][k]
                plus, minus = compare(evidence["L"][k], a)
                row[k + "_hits"] = len(a)
                row[k + "_guided_only"] = plus
                row[k + "_other_only"] = minus
                row[k + "_ids"] = digest(sorted(a))
            yield row


def amounts(base, pilot=PILOT):
    for uid, mode, scan in pilot:
        for label in ("-V", "L", "Scan") if scan else ("-V", "L"):
            x, s = read(base / "s6r" / f"{mode}/{uid}/{label}_200.json")
            info = x["projection"]["supplemental"]
            a = info["all_counters"]
            w = info["checks"]
            kinds = Counter(r["kind"] for r in info["owners"])
            values = {
                k: a.get(k, 0)
                for k in (
                    "property_candidates_attempted",
                    "registry_attempt",
                    "direct_attempts",
                    "registry_refused",
                    "registry_derived",
                    "registry_relay",
                    "registry_coalesced",
                    "registry_scheduled",
                    "direct_refused",
                    "direct_derived",
                    "direct_declarations_examined",
                    "physical_site_attempt",
                    "physical_chain_attempt",
                    "physical_chain_refused",
                )
            }
            assert w.get("registry_yield", 0) == values["registry_scheduled"]
            total = sum(
                values[k]
                for k in ("property_candidates_attempted", "registry_attempt", "direct_attempts")
            )
            yield dict(
                uid=uid,
                mode=mode,
                policy=label,
                run=s,
                total=total,
                **values,
                registry_ns=w["registry_ns"],
                direct_ns=w["direct_ns"],
                physical_ns=w.get("physical_ns", 0),
                owners=json.dumps(kinds, sort_keys=True, separators=(",", ":")),
            )


def main(base, folder, build):
    store(list(amounts(base)), "work", build)
    for name, records in [("native", coupled(base)), ("replay", replays(base, folder))]:
        store(list(records), name, build)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 4 and sys.argv[1] in ("--build", "--verify")
    main(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[1] == "--build")
