"""Score the controlled reversal after the solver finished both publications."""

from __future__ import annotations

import json

from scripts.v31.furl_choice import CHILD, CHOICE, HOST, SITE, SUPPORTED, UID
from scripts.v31.intervention import diff, study
from scripts.v31.matched import check
from scripts.v31.native import canonical, pairs, truth_for
from scripts.v31.native_report import fingerprint, load
from scripts.v31.replay_receiver import receipts


def setting(arm):
    return (HOST, CHILD) if arm.endswith("S2") else (CHILD, HOST)


def safety(verdicts, observed):
    live = {x for pair in observed for x in pair}
    checked = live & verdicts.keys()
    negatives = {x for x, v in verdicts.items() if v == "CERTIFIED_UNREACHABLE"}
    return dict(
        checked=len(checked),
        negatives=len(negatives),
        universe=len(verdicts),
        unknown=sum(x == "OPEN_GUARDED_UNKNOWN" for x in verdicts.values()),
        false_silences=sorted(checked & negatives),
    )


def accepted_changes(before, after):
    (delta,) = [(a, b) for a, b in zip(before, after, strict=True) if a != b]
    a, b = delta
    assert a[:4] == b[:4] and a[5:] == b[5:] == [True, "source"]
    assert a[:3] == [HOST, 1402, SITE] and a[4] != b[4]
    return canonical(a[4]), canonical(b[4])


def evidence(raw, target):
    (item,) = [x for x in raw["receiver"]["items"] if x["stmt"] == SITE]
    assert (item["scope"], item["callee"], item["line"]) == (HOST, target, 1402)
    assert item["raw"] and "HeuristicSeed" in item["raw"]

    def tags(section):
        return sorted(
            {
                tag
                for a, b, line, tag in raw[section]
                if (canonical(a), canonical(b), line) == (HOST, target, 1402)
            }
        )

    return dict(
        target=target,
        action=item["action"],
        kind=item["kind"],
        ports=item["ports"],
        anchor_closed=item["anchor_closed"],
        target_closed=item["target_closed"],
        errors=item["errors"],
        raw=tags("raw"),
        export=tags("edges"),
        other_lines=sorted(
            {
                n
                for a, b, n, _ in raw["edges"]
                if canonical(a) == HOST and canonical(b) == target and n != 1402
            }
        ),
    )


def budget(raw):
    q = raw["local_budget"] or {}
    return {
        k: q.get(k, 0) for k in ("scheduled", "visited", "deferred", "cpu_limit_ms", "cpu_used_ms")
    }


def publications(directory, mode, arm):
    original = load("matched" if mode == "local" else "method_coarse_0", arm, UID)
    changed = json.loads((directory / mode / f"{arm}.json").read_text())
    assert changed["intervention"] == dict(arm=arm, stage=mode, ticket=CHOICE)
    assert changed["uid"] == UID and changed["arm"] == arm
    before, after = setting(arm)
    assert accepted_changes(original["accepted"], changed["accepted"]) == (before, after)
    if mode == "local":
        check(original)
        check(changed)
        assert original["design"] == changed["design"]
    assert original["seeds"] == changed["seeds"]
    assert all(v["settled"] and not v["exhausted"] for v in (original, changed))
    return original, changed


def arm_effect(directory, mode, arm, observed):
    original, changed = publications(directory, mode, arm)
    before, after = setting(arm)
    uses = [x for x in original["accepted"] if x[5]]
    others = [x for x in original["accepted"] if x[2] != SITE]
    assert others == [x for x in changed["accepted"] if x[2] != SITE]
    selected = sum(x[6:] == ["source"] for x in uses)
    return dict(
        source=selected,
        fallback=len(uses) - selected,
        other_decisions=fingerprint(others),
        input=receipts(original),
        output=receipts(changed),
        old=evidence(original, before),
        new=evidence(changed, after),
        changes={k: diff(original, changed, k) for k in ("raw", "edges", "types")},
        effects=study(original, changed, observed),
        budget=[budget(r) for r in (original, changed)],
        child_pair=[(HOST, CHILD) in pairs(r["edges"]) for r in (original, changed)],
        safety=[original["r10"]["after"], safety(changed["verdicts"], observed)],
    )


def summarize(directory, mode):
    observed, _ = truth_for(UID)
    assert (HOST, CHILD) in observed and (HOST, HOST) not in observed
    arms = SUPPORTED if mode == "local" else SUPPORTED[:2]
    return {a: arm_effect(directory, mode, a, observed) for a in arms}
