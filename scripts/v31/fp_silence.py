"""Post-solve observation join. No observed name participates in verdict construction."""
from __future__ import annotations

from collections import defaultdict

from scripts.v31.native import canonical

NEG = "CERTIFIED_UNREACHABLE"
UNKNOWN = "OPEN_GUARDED_UNKNOWN"


def join(reach, executed, decoys=()):
    exec_names = {canonical(q) for q in executed}
    inactive = {canonical(q) for q in decoys} - exec_names
    rows = {}
    for mode in ("before", "after"):
        table = defaultdict(set)
        for q, label in reach[mode].items():
            table[canonical(q)].add(label)
        checked = exec_names & table.keys()
        # Even one certified negative among aliases warrants investigation.
        negative = {q for q, flags in table.items() if NEG in flags}
        bad = sorted(negative & checked)
        rows[mode] = dict(
            targets=len(table), checked=len(checked), observed=len(exec_names),
            unclassified=sorted(exec_names - checked), conflicts=sum(len(v) > 1 for v in table.values()),
            negatives=len(negative), unknown=sum(UNKNOWN in flags for flags in table.values()),
            decoys=len(inactive), checked_decoys=len(inactive & table.keys()),
            retained_decoys=len(inactive & negative), false_silences=len(bad), failures=bad,
        )
    assert rows["before"]["negatives"] >= rows["after"]["negatives"]
    rows["withdrawals"] = len(reach["withdrawn"])
    return rows


def summarise(row, executed, decoys=()):
    result = join(row["reach"], executed, decoys)
    result["current"] = "after" if row["verify_negatives"] else "before"
    return result
