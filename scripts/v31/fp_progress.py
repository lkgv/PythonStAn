"""Generate the M60 evidence snapshot from already published native solver outputs.

Run before any paired live study. Observations are joined here, outside the planning
process. The public aggregate can be checked without native inputs or network access.
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from decimal import Decimal

from scripts.v31.fp_directory import LOCK, WORK
from scripts.v31.fp_inclusion import classification, inventory
from scripts.v31.indirect import evaluate, single_view
from scripts.v31.native import DEV, NAMES, ROOT, truth_for, write
from scripts.v31.native_report import PUB, fingerprint, load

SNAP = PUB / "fixpoint_m60.json"
VIEWS = ("Production", "All")
ARMS = ("prior", "B", "H", "S2", "O2", "split")


def get(path):
    return json.loads(path.read_text())


def states(uid):
    data = dict(prior=load("method_coarse_0", "O2", uid))
    for a in ("B", "H", "S2", "O2"):
        data[a] = get(WORK / f"native-b/{a}/{uid}.json")
    data["split"] = get(WORK / f"p57/O2/{uid}.json")
    for arm, r in data.items():
        assert r["uid"] == uid and r["settled"] and not r["exhausted"]
        assert r["activation"]["local_slices_executed"] == 0
        assert r["arm"] == ("O2" if arm in ("prior", "split") else arm)
    return data


def per_view(uid, data, obs, view):
    truth, graphs = single_view(data, view, obs)
    paths = evaluate(truth, graphs)
    base = graphs["prior"][0]
    for arm, (g, exact) in graphs.items():
        hits = g & truth
        assert exact <= g
        row = dict(
            uid=uid,
            arm=arm,
            view=view,
            observed=len(truth),
            hits=len(hits),
            exports=len(g),
            unsupported=len(g - truth),
            exact_hits=len(exact & truth),
            exact_exports=len(exact),
            gained=len(hits - base),
            lost=len((base & truth) - hits),
            added_uw=len((g - base) - truth),
            removed_uw=len((base - g) - truth),
            incoming=fingerprint(sorted(g)),
            exact=fingerprint(sorted(exact)),
            reference=fingerprint(sorted(truth)),
        )
        for hops in (3, 5):
            p = paths[arm, hops]
            for k in (
                "predictions",
                "reference",
                "matched_endpoints",
                "supported",
                "unsupported",
                "exact_supported",
                "shortcut_only",
                "starts",
            ):
                row[f"n{hops}_{k}"] = p[k]
        yield row


def timing(uid, arm, raw):
    x = raw["activation"]
    source = raw["receiver"]["items"]
    return dict(
        uid=uid,
        arm=arm,
        cpu_s=round(raw.get("cpu_ns", 0) / 1e9, 6),
        wall_s=raw["solver_s"],
        accepted=x["open_seed_accepted"],
        attempted=len(raw["accepted"]),
        files=x["syntax_valid_files_loaded"],
        stmts=x["project_stmts_total"],
        methods=len(source),
        published=sum(bool(r["raw"]) for r in source),
        source_exact=sum("Exact" in r["raw"] for r in source),
        nonempty=len({tuple(r[:3]) for r in raw["types"] if r[3]}),
        **raw.get("frames", {}),
        **raw.get("verified", {}),
        proved=sum(v == "receiver only" for v in raw.get("formals", {}).values()),
        signature=fingerprint({k: raw[k] for k in ("edges", "types", "activation", "accepted")}),
    )


def _cases(old, new, mode):
    wanted = ("Earlier.O2", "Guarded.O2", "Native.O2", "Counterfactual.O2")
    cases = []
    for label, source in [(k, new) for k in wanted] + [("Native.O2", old)]:
        for r in source["summary"]:
            if r["label"] == label and r["phase"] == "passed" and r["observers"] == "both":
                arm = label if source is new else "Native50.O2"
                cases.append(dict(r, label=arm, mode=mode))
    return cases


def _examples(uid, data, prior):
    index = inventory(data["split"])
    examples = []
    for r in prior:
        if not r["production"] or not r["missed"]:
            continue
        k = tuple(r["site"])
        pred = index.get(k)
        examples.append(
            dict(
                uid=uid,
                site=list(k),
                old=r["predicted"],
                state=classification(pred),
                now=list(pred[0]) if pred else [],
                seen=r["seen"],
            )
        )
    return examples


def audit_rows(uid, data):
    mode = "identity"
    old = get(WORK / f"native-b/analysis-{mode}-{uid}.json")
    new = get(WORK / f"p57/analysis-{mode}-{uid}.json")
    assert old["captures"] == new["captures"]
    assert old["structure"] == new["structure"]
    assert new["predictions"]["Native.O2"] == fingerprint(data["split"]["types"])
    cases = _cases(old, new, mode)
    bridge = []
    for v in VIEWS:
        filtered = [r for r in new["withdrawn"] if v == "All" or r["production"]]
        cnt = Counter(r["states"]["Native.O2"][0] for r in filtered)
        bridge.append(
            dict(
                uid=uid,
                view=v,
                withdrawn=len(filtered),
                closed=cnt["closed"],
                absent=cnt["absent"],
                open=cnt["open"],
            )
        )
    prior = new["failed"]["passed.both.Earlier.O2"]
    errors = new["failed"]["passed.both.Native.O2"]
    examples = _examples(uid, data, prior)
    c1, c2 = new["captures"]
    assert c1["outcomes"] == c2["outcomes"] and c1["collected"] == c2["collected"]
    cap = dict(
        uid=uid,
        mode=mode,
        collected=c1["collected"],
        passed=c1["outcomes"]["call.passed"],
        failed=c1["outcomes"].get("call.failed", 0),
        same_flags=prior == errors,
        original_match=sum(c["digest"] == c["old_digest"] for c in new["captures"]),
    )
    return cases, bridge, cap, examples


def collect():
    result = dict(direct=[], audit=[], bridge=[], work=[], captures=[], examples=[])
    for uid in DEV:
        d = states(uid)
        obs, _ = truth_for(uid)
        for view in VIEWS:
            result["direct"] += list(per_view(uid, d, obs, view))
        for arm in ARMS[1:]:
            result["work"].append(timing(uid, arm, d[arm]))
        cases, bridge, cap, examples = audit_rows(uid, d)
        result["audit"] += cases
        result["bridge"] += bridge
        result["captures"].append(cap)
        result["examples"] += examples
        print(uid, NAMES[uid], cap["mode"], flush=True)
    return result


def costs():
    with (ROOT / "artifacts/api_cost_ledger.csv").open(newline="") as fp:
        reserve, *records = list(csv.DictReader(fp))
    rows = records[:1500]
    assert len(rows) == 1500 and [int(t["attempt"]) for t in rows] == list(range(1, 1501))
    upper = sum(Decimal(t["peak_usd"] or t["reserved_usd"]) for t in rows)
    assert upper + Decimal(reserve["reserved_usd"]) == Decimal(
        rows[-1]["cumulative_upper_usd_incl_prior_reserve"]
    )
    return dict(
        status=dict(Counter(t["status"] for t in rows)),
        prior=reserve["reserved_usd"],
        upper=str(upper),
        estimate=str(sum(Decimal(t["estimated_usd"] or "0") for t in rows)),
        **{
            k: sum(int(t[k] or "0") for t in rows)
            for k in ("input_tokens", "cache_hit_tokens", "completion_tokens")
        },
    )


def check(result):
    assert [r["uid"] for r in result["captures"]] == list(DEV)
    assert len(result["direct"]) == len(DEV) * len(ARMS) * 2
    for r in result["direct"]:
        assert 0 <= r["exact_hits"] <= r["hits"] <= r["observed"]
        assert r["exports"] == r["hits"] + r["unsupported"]
        for k in ("n3_", "n5_"):
            assert r[k + "predictions"] == r[k + "matched_endpoints"] + r[k + "unsupported"]
            assert r[k + "matched_endpoints"] == r[k + "supported"] + r[k + "shortcut_only"]
            assert (
                r[k + "reference"]
                >= r[k + "matched_endpoints"]
                >= r[k + "supported"]
                >= r[k + "exact_supported"]
            )
    for r in result["bridge"]:
        assert r["closed"] + r["open"] + r["absent"] == r["withdrawn"]
    assert len(result["audit"]) == 60 and len(result["work"]) == 30
    assert sum(r["withdrawn"] for r in result["bridge"] if r["view"] == "Production") == 60
    assert sum(len(d["directory"]["rows"]) for d in get(LOCK).values()) == 630
    _compare_previous(result)


def _compare_previous(result):
    with (PUB / "inheritance_direct.csv").open(newline="") as fp:
        old = {(r["project"], r["view"]): r for r in csv.DictReader(fp) if r["arm"] == "O2"}
    for r in result["direct"]:
        if r["arm"] == "prior":
            row = old[NAMES[r["uid"]], r["view"]]
            assert all(int(row[k]) == r[k] for k in ("observed", "hits", "exports", "exact_hits"))
    print("M60 counts verified", costs(), flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Requires assertions")
    if sys.argv[1:] == ["record"]:
        report = collect()
        check(report)
        if SNAP.exists() and get(SNAP) != report:
            raise ValueError("Existing snapshot is immutable")
        write(SNAP, report)
    elif not sys.argv[1:]:
        check(get(SNAP))
    else:
        raise SystemExit(
            "Run without arguments to verify public counts, or use record with solver outputs."
        )
