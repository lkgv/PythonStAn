"""Paired native method-binding effects. All observations enter only during scoring."""

import json
import sys
from collections import Counter

from scripts.v31.native import DEV, NAMES, canonical, pairs, truth_for, write
from scripts.v31.native_report import DATA, PUB, load, relative, valid
from scripts.v31.profile import csv_rows, metrics, site_widths
from scripts.v31.receiver_trials import experiment
from scripts.v31.replay_receiver import receipts

RULES = ("plain", "seen", "coarse")


def action_report(rec, obs):
    table = rec["receiver"]["items"]
    passed = [x for x in table if x["action"] in ("seen", "coarse")]
    levels = Counter(x["action"] for x in table)
    verify_actions(passed)
    pairs_raw = {(x["scope"], x["callee"]) for x in table if x["raw"]}
    return dict(
        requests=len(table),
        seen=levels["seen"],
        coarse=levels["coarse"],
        plain=levels["plain"],
        refused=len(table) - len(passed) - levels["plain"],
        site_missing_argument=sum("missing_argument" in x["errors"] for x in table),
        direct_raw=sum(bool(x["raw"]) for x in table),
        direct_matched_pairs=len(pairs_raw & obs),
    )


def verify_actions(passed):
    assert all(x["ports"] and not x["anchor_closed"] for x in passed)
    assert all("BoundMethod" in x["kind"] for x in passed)
    for x in passed:
        if not x["raw"] or "HeuristicSeed" not in x["raw"]:
            raise ValueError("installed method not published " + str(x["stmt"]))


def _pairs(r, view):
    return {e for e in pairs(r["edges"]) if valid(view, e)}


def counts(r, obs, h, plain):
    for view in ("Production", "All"):
        m = metrics(r, obs, view == "Production")
        edges = _pairs(r, view)
        prior = _pairs(plain, view)
        baseline = _pairs(h, view)
        yield dict(
            view=view,
            **{k: v for k, v in m.items() if not k.startswith("reach")},
            **{"vs_plain_" + k: v for k, v in relative(edges, prior, obs).items()},
            **{"vs_static_" + k: v for k, v in relative(edges, baseline, obs).items()},
        )


def perf(rec, obs):
    coverage = rec["inclusion"]
    safety = rec["r10"]["after"]
    return dict(
        **action_report(rec, obs),
        solver_s=rec["solver_s"],
        global_exhausted=int(rec["exhausted"]),
        seeds_applied=rec["activation"]["open_seed_accepted"],
        r10_checked=safety["checked"],
        silences=len(safety["false_silences"]),
        negatives=safety["negatives"],
        exit_checks=coverage["normal_exit_checked_funcs"],
        exit_flags=coverage["normal_exit_dead_violations"],
        closed_checked=coverage["certified_closed_sites"],
        closed_errors=coverage["certified_closed_violations"],
    )


def collect(uid, views, checks, digests, widths=False):
    obs, _ = truth_for(uid)
    for arm in ("S2", "O2"):
        plain = load(experiment("plain", 0), arm, uid)
        for rule in RULES:
            rec = load(experiment(rule, 0), arm, uid)
            static = load(experiment(rule, 0), "S2", uid)
            assert rec["accepted"] == plain["accepted"]
            key = f"{uid}.{arm}.{rule}"
            digests[key] = receipts(rec)
            head = dict(project=NAMES[uid], arm=arm, receiver=rule)
            checks.append(dict(**head, **perf(rec, obs)))
            for row in counts(rec, obs, static, plain):
                if widths:
                    kind = row["view"]
                    table = site_widths(rec, lambda pair: valid(kind, pair))
                    row["width_sum"] = sum(map(len, table.values()))
                    assert len(table) == row["sites"]
                views.append(dict(**head, **row))


def single(arm, digests):
    original = load(experiment("coarse", 0), arm, 28)
    new = json.loads((DATA / f"source_replay/28/{arm}_swap-coarse.json").read_text())
    digests[f"28.{arm}_swap.coarse"] = receipts(new)
    diffs = [(a, b) for a, b in zip(original["accepted"], new["accepted"], strict=True) if a != b]
    ((pre, post),) = diffs
    assert pre[:4] == post[:4] and pre[5:] == post[5:] == [True, "source"]
    assert pre[4] != post[4] and pre[2] == 282
    observed, _ = truth_for(28)
    rows = []
    for view in ("Production", "All"):
        opening = _pairs(original, view)
        ending = _pairs(new, view)
        summary = relative(ending, opening, observed)
        downstream = sum(u == canonical(post[4]) for u, v in (ending - opening) & observed)
        rows.append(
            dict(
                arm=arm,
                view=view,
                caller=canonical(pre[0]),
                line=pre[1],
                stmt=pre[2],
                previous=canonical(pre[4]),
                replacement=canonical(post[4]),
                **summary,
                immediate_downstream_hits=downstream,
            )
        )
    return rows


def export(full):
    digests = {}
    views, checks = [], []
    for uid in DEV if full else (28,):
        collect(uid, views, checks, digests, widths=full)
    swaps = single("S2", digests) + single("O2", digests)
    name = "global" if full else "wtforms"
    csv_rows(PUB / f"method_{name}.csv", views)
    csv_rows(PUB / f"method_{name}_checks.csv", checks)
    csv_rows(PUB / "method_swap.csv", swaps)
    target = PUB / "method_replay.json"
    old = json.loads(target.read_text()) if target.is_file() else {}
    if any(k in old and old[k] != v for k, v in digests.items()):
        raise ValueError("snapshot drift")
    write(target, {**old, **digests})
    print(len(views), "view rows", len(checks), "checked runs")
    for row in swaps:
        print(
            row["arm"],
            row["view"],
            row["new_hits"],
            row["lost_hits"],
            row["immediate_downstream_hits"],
        )


if __name__ == "__main__":
    if sys.argv[1:] not in (["dev6"], ["wtforms"]):
        raise SystemExit("wtforms or dev6")
    export(sys.argv[1] == "dev6")
