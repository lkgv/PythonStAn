"""Compare R10 decisions on one frozen solver state. Both verdicts are computed without labels."""

import sys

from scripts.v31.native import ART, ROOT, canonical, dyn, pairs, solve, truth_for, write

from pythonstan.clients_and_eval.three_valued_reachability_client import (
    classify_three_valued_reachability,
    discover_unified_entry_roots,
)


def audited(output, edges, roots, executed, scope=None):
    reasons = {}
    kwargs = dict(eval_universe=scope)
    _, old = classify_three_valued_reachability(
        output, edges, roots, frozenset(), verify_negatives=False, **kwargs
    )
    _, new = classify_three_valued_reachability(
        output, edges, roots, frozenset(), withdrawn=reasons, **kwargs
    )
    assert old.keys() == new.keys()
    changes = {k for k in old if old[k] != new[k]}
    assert changes == reasons.keys()
    assert all(
        old[k].name == "CERTIFIED_UNREACHABLE" and new[k].name == "OPEN_GUARDED_UNKNOWN"
        for k in changes
    )
    result = {}
    for label, table in (("before", old), ("after", new)):
        names = {canonical(q): v.name for q, v in table.items()}
        checked = set(names) & executed
        false = sorted(q for q in checked if names[q] == "CERTIFIED_UNREACHABLE")
        result[label] = dict(
            checked=len(checked),
            false_silences=false,
            universe=len(names),
            negatives=sum(v == "CERTIFIED_UNREACHABLE" for v in names.values()),
            unknown=sum(v == "OPEN_GUARDED_UNKNOWN" for v in names.values()),
        )
    result["withdrawals"] = reasons
    return result


def micro():
    dest = ART / "stage2/guard/micro"
    allrows = {}
    for case in dyn.discover_pydysem_cases():
        with dyn.isolated_case_workspace(case) as root:
            r, out, edges, _ = solve(root, "Target-1B")
            roots = frozenset([case.entry_module, case.entry_module + "." + case.entry_func])
            executed = {v for _, v in pairs(case.exact_call_edges)}
            decoys = {v for _, v in pairs(case.decoy_edges)} - executed
            rec = audited(out, edges, roots, executed, frozenset(executed | decoys))
            rec["decoys"] = len(decoys)
            rec["graph_score"] = dict(
                tp=dyn.score_callgraph_predictions(case, pairs(r["edges"])).tp
            )
            write(dest / (case.case_id + ".json"), rec)
            allrows[case.case_id] = rec
    report(allrows)


def macro(uid):
    root = ROOT / f"runs/v31/masked/{uid}"
    r, out, edges, _ = solve(root, "Target-1B")
    roots = discover_unified_entry_roots(out)
    truth, _ = truth_for(uid)
    rec = audited(out, edges, roots, {s for p in truth for s in p})
    rec["seconds"] = r["solver_s"]
    rec["exhausted"] = r["exhausted"]
    write(ART / f"stage2/guard/macro/{uid}.json", rec)
    report({uid: rec})


def report(rows):
    for arm in ("before", "after"):
        print(
            arm,
            len(rows),
            {
                k: sum(r[arm][k] for r in rows.values())
                for k in ("checked", "negatives", "unknown", "universe")
            },
            sum(len(r[arm]["false_silences"]) for r in rows.values()),
            flush=True,
        )
    print(
        "residual",
        [
            (n, r["after"]["false_silences"])
            for n, r in rows.items()
            if r["after"]["false_silences"]
        ],
        flush=True,
    )


if __name__ == "__main__":
    if sys.argv[1] == "micro":
        micro()
    else:
        macro(int(sys.argv[1]))
