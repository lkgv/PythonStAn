"""Expression corroboration, abstention and project-level paired contrasts."""

from __future__ import annotations

from collections import Counter
from itertools import product

from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import ratio
from scripts.v31.order_report import PAIRS, flip
from scripts.v31.position_evidence import LEVELS, VARIANTS
from scripts.v31.runtime_witness import MODES, PHASES

COHORTS = ("scheduled", "multi", "singleton")


def panel(rows, cohort):
    assert cohort in COHORTS
    if cohort == "scheduled":
        return rows
    return [r for r in rows if (len(r["candidates"]) > 1) == (cohort == "multi")]


def event(row, rec, arm, phase, mode):
    obs = rec[phase][mode]
    picked = row["arms"][arm]
    rank1 = row["static"]
    exact = obs["exact"]
    same = exact["menu"]
    old = picked in row["verified_menu"]
    hit = picked in same
    wrong = bool(same) and rank1 not in same
    return dict(
        tickets=1,
        selected=picked is not None,
        abstained=picked is None,
        agreement=picked == rank1,
        mapped=rec["bounds"] is not None,
        observed=exact["count"] > 0,
        retrieved=bool(same),
        out_of_menu=exact["count"] > 0 and not same,
        several_targets=len(same) > 1,
        one_target=len(same) == 1,
        old_pair=old,
        old_exact=old and hit,
        additional=hit and not old,
        old_unconfirmed=old and not hit,
        pair=picked in obs["pair"]["menu"],
        line=picked in obs["line"]["menu"],
        exact=hit,
        other_only=picked in obs["other"]["menu"] and not hit,
        rank1_wrong=wrong,
        rescued=wrong and hit,
        lost=rank1 in same and not hit,
        missed_on_abstention=bool(same) and picked is None,
        old_rank1_wrong=bool(row["verified_menu"]) and rank1 not in row["verified_menu"],
        old_rescued=old and rank1 not in row["verified_menu"],
    )


def measure(rows, proofs, arm, phase, mode):
    tally = Counter()
    for row in rows:
        receipt = proofs[row["uid"]]["sites"][row["key"]]
        tally.update({k: int(v) for k, v in event(row, receipt, arm, phase, mode).items()})
    if not tally:
        return None
    c = tally
    assert c["tickets"] == c["abstained"] + c["selected"]
    assert c["tickets"] >= c["mapped"] >= c["observed"] == c["retrieved"] + c["out_of_menu"]
    assert c["retrieved"] == c["one_target"] + c["several_targets"]
    assert c["old_pair"] == c["old_exact"] + c["old_unconfirmed"]
    assert c["exact"] == c["old_exact"] + c["additional"]
    assert c["exact"] + c["other_only"] <= c["line"] <= c["pair"] <= c["selected"]
    assert c["rescued"] <= c["rank1_wrong"] <= c["retrieved"]
    assert c["exact"] == c["retrieved"] - c["rank1_wrong"] - c["lost"] + c["rescued"]
    return dict(
        **c,
        agreement_all=ratio(c["agreement"], c["tickets"], 100),
        agreement_selected=ratio(c["agreement"], c["selected"], 100),
        rescue_pct=ratio(c["rescued"], c["rank1_wrong"], 100),
        observed_share=ratio(c["exact"], c["selected"], 100),
    )


def groups(all_rows, cohort):
    subset = panel(all_rows, cohort)
    yield "Dev-6", subset
    for uid in DEV:
        items = [r for r in subset if r["uid"] == uid]
        if items:
            yield NAMES[uid], items


def statistics(all_rows, proofs):
    for cohort, phase, mode in product(COHORTS, PHASES, MODES):
        arms = VARIANTS if cohort == "multi" else VARIANTS[:2]
        for project, items in groups(all_rows, cohort):
            if project != "Dev-6" and (phase, mode) != ("passed", "both"):
                continue
            for arm in arms:
                counts = measure(items, proofs, arm, phase, mode)
                yield dict(
                    cohort=cohort, project=project, arm=arm, phase=phase, mode=mode, **counts
                )


def change(row, proofs, level, a, b):
    choice = row["arms"]
    left, right = choice[a], choice[b]
    obs = proofs[row["uid"]]["sites"][row["key"]]["passed"]["both"]
    targets = row["verified_menu"] if level == "archived" else obs[level]["menu"]
    win, lose = left in targets, right in targets
    return dict(
        n=1,
        same=left == right,
        different=left != right,
        changed_target=left != right and None not in (left, right),
        gained=win and not lose,
        lost=lose and not win,
        both=win and lose,
        delta=int(win) - int(lose),
    )


def compare(rows, proofs, level, a, b):
    summary = Counter()
    effects = []
    for project in DEV:
        group = Counter()
        for r in rows:
            if r["uid"] == project:
                group.update(change(r, proofs, level, a, b))
        summary.update(group)
        effects.append(group["delta"])
    c = summary
    assert c["same"] + c["different"] == c["n"]
    assert c["delta"] == sum(effects) == c["gained"] - c["lost"]
    assert c["different"] >= c["gained"] + c["lost"]
    return dict(
        level=level,
        left=a,
        right=b,
        **summary,
        hit_left=c["both"] + c["gained"],
        hit_right=c["both"] + c["lost"],
        p_flip=flip(effects),
        **{
            "without_" + NAMES[u]: c["delta"] - effect
            for u, effect in zip(DEV, effects, strict=True)
        },
    )


def paired(all_rows, proofs):
    for cohort in ("multi", "scheduled"):
        rows = panel(all_rows, cohort)
        arms = PAIRS if cohort == "multi" else (("model", "static"),)
        for level, (a, b) in product(("archived", *LEVELS), arms):
            yield dict(cohort=cohort, **compare(rows, proofs, level, a, b))
