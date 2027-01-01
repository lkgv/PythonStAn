"""Pool the two precommitted receiver-family waves without exposing code or replies."""

from __future__ import annotations

import sys
from collections import Counter
from itertools import product

from scripts.s3 import agile_family_results as r
from scripts.v31.s3_tables import emit, read

OUT = r.m.PUB / "SCALE3_AGILE_FAMILY_RESULTS.md"


def pool():
    sites, source, calls = {}, {}, []
    stamps = []
    for name in ("family", "familytail"):
        d = r.check(read(r.output(name)))
        spec = read(r.spec(name))
        assert {x["uid"] for x in spec["sources"]} == set(r.q.PANEL[name])
        assert not sites.keys() & d["groups"].keys()
        assert not source.keys() & set(r.q.PANEL[name])
        sites.update(d["groups"])
        source.update({s["uid"]: s for s in spec["sources"]})
        calls.extend(d["costs"])
        stamps.append(d["inclusive"])
        assert len(sites) == sum(s["screen"].get("retained", 0) for s in source.values())
    assert len({x["request"] for x in calls}) == len({x["attempt"] for x in calls}) == len(calls)
    assert stamps[1] - stamps[0] == sum(
        int(x["peak"]) for x in calls if int(x["uid"]) in r.q.PANEL["familytail"]
    )
    return sites, source, calls, stamps[-1]


def margin(sites, arm="native", first=False):
    a, pa, xa = r.panel(sites, "primary", first)
    b, pb, xb = r.panel(sites, arm, first)
    return dict(
        sites=len(sites),
        picks=a["picks"],
        primary=len(pa),
        other=len(pb),
        change=len(pa) - len(pb),
        plus=len(pa - pb),
        minus=len(pb - pa),
        fresh_primary=len(xa),
        fresh_other=len(xb),
        fresh_change=len(xa) - len(xb),
        available=a["new"],
        available_other=b["new"],
        align=a["aligned"] - b["aligned"],
    )


def strata(sites, source):
    per = {u: {k: x for k, x in sites.items() if x["uid"] == u} for u in sorted(source)}
    out = {
        "pool": sites,
        **{f"p{u}": s for u, s in per.items()},
        **{f"except_{u}": {k: v for k, v in sites.items() if v["uid"] != u} for u in per},
        "binary": {k: x for k, x in sites.items() if len(x["options"]) == 2},
        "larger": {k: x for k, x in sites.items() if len(x["options"]) > 2},
    }
    return [
        dict(scope=k, first=int(first), arm=arm, **margin(d, arm, first))
        for k, d in out.items()
        for first in (False, True)
        for arm in r.CONTROLS
    ]


def flip(effects):
    data = [x for x in effects if x]
    observed = abs(sum(data))
    n = sum(
        abs(sum(x * s for x, s in zip(data, signs, strict=True))) >= observed
        for signs in product((1, -1), repeat=len(data))
    )
    return n, 2 ** len(data)


def strength(rows, metric):
    margins = [
        x[metric]
        for x in rows
        if x["scope"].startswith("p")
        and x["scope"] != "pool"
        and not x["first"]
        and x["arm"] == "native"
    ]
    return "/".join(map(str, flip(margins)))


def audit(sites):
    t = Counter()
    for x in sites.values():
        a = x["primary"][:1]
        b = x["ranks"]["native"][:1] if a else []
        opts = x["options"]
        has = any(y["observed"] for y in opts)
        correct = any(opts[k]["observed"] for k in a)
        other = any(opts[k]["observed"] for k in b)
        t["available"] += has
        t["rescued"] += correct and not other
        t["given_up"] += other and not correct
        t["both_hit"] += correct and other
        t["first"] += bool(a)
        t["rows"] += len(opts)
        t["new"] += sum(not y["earlier"] for y in opts)
        t["agree"] += bool(a and a == b)
    return t


def residual(sites):
    # Counterfactual rerank after the same earlier replay. Preserve each observed selection width.
    answer = {}
    for arm in r.CONTROLS:
        picks = {}
        for k, x in sites.items():
            rank = x["ranks"][arm]
            ordered = sorted(rank, key=lambda i: x["options"][i]["earlier"])
            picks[k] = {**x, "ranks": {**x["ranks"], arm: ordered}}
        answer[arm] = r.panel(picks, arm)[0]
    return answer


def header(row):
    return ["| " + " | ".join(row) + " |", "|" + "|".join(["---"] * len(row)) + "|"]


def table(d, first):
    lines = header(
        [
            "Policy",
            "Picks",
            "Distinct",
            "Witnessed",
            "Aligned",
            "New",
            "New hits",
            "Primary only",
            "Other only",
            "New +/-",
        ]
    )
    for z in r.summarize(d):
        if z["scope"] == "pooled" and z["first"] == int(first):
            line = [
                z[k]
                for k in (
                    "arm",
                    "picks",
                    "pairs",
                    "observed",
                    "aligned",
                    "new",
                    "new_hits",
                    "only_primary",
                    "only_other",
                )
            ]
            lines.append(
                "| "
                + " | ".join(map(str, line))
                + f" | {z['incremental_only_primary']}/{z['incremental_only_other']} |"
            )
    return lines


def write_report(data):
    sites, source, calls, money = data
    u = r.sensitivity(sites)
    a = audit(sites)
    rows = strata(sites, source)
    s = Counter()
    for z in source.values():
        s.update(z["enumeration"])

    def cpu(k):
        return sum(x[k + "_cpu_ns"] for x in source.values()) / 1e9

    def cost(k):
        return sum(int(x[k]) for x in calls)

    def first(name, subset):
        v = r.sensitivity(subset)
        z = audit(subset)
        return (
            f"| {name} | {len(subset)} | {z['available']} | {z['both_hit'] + z['rescued']} "
            f"| {z['both_hit'] + z['given_up']} | {z['rescued']}/{v.get('available_wrong', 0)} "
            f"| {z['given_up']} | {z['agree']} | {v['stable_sets']} | "
            f"{v['stable_first']} |"
        )

    y = margin(sites)

    def rate(x, n):
        return f"{100 * x / n:.2f}%"

    controls = residual(sites)
    cost_peak = r.p.money(cost("peak"))
    out = [
        "# Study D · Which receiver should the solver check?",
        "",
        f"DeepSeek proposed **{y['primary']} distinct witnessed pairs** "
        f"and the matched native ranker proposed **{y['other']}** "
        f"at {y['picks']} selections each. After subtracting coverage "
        f"from the same cached pilot replay, the counts were **{y['fresh_primary']} "
        f"and {y['fresh_other']}**. Both figures describe proposed "
        "production pairs absent from Study C. This experiment grants "
        "no native export, Exact or Joint credit.",
        "",
        "The apparent win in the first eight projects shrank when "
        "Celery entered. Results give no compelling evidence of "
        "general superiority. Three of nine projects supplied no "
        "eligible ambiguous site. The next test needs to rank the "
        "remaining uncovered targets and to verify the proposals "
        "independently.",
        "",
        "## Locked selection results",
        "",
        "Primary uses the original presentation. Native, source, "
        "original and hash take the same count at every site. Mirror "
        "reverses and relabels the menu. Agree intersects both answers. "
        "Exhaustive checks every option. The [plan](SCALE3_AGILE_FAMILY_PLAN.md) "
        "sets the rules for both waves.",
        "",
        *table(sites, False),
        "",
        "Each pair includes the project, caller and callee. Aligned "
        "also requires the recorded expression span. New removes "
        "any pair already delivered by the earlier guided pilot "
        "replay. The final three columns compare sets of witnessed "
        "pairs against the primary, including incremental gains "
        "and losses. A pair unseen in a trace may still be feasible.",
        "",
        "The primary witnessed share was "
        f"{rate(y['primary'], r.panel(sites, 'primary')[0]['pairs'])}. "
        f"The native share was {rate(y['other'], r.panel(sites, 'native')[0]['pairs'])}. "
        "Among new proposals the corresponding shares were "
        f"{rate(y['fresh_primary'], y['available'])} "
        f"and {rate(y['fresh_other'], y['available_other'])}. Uniform "
        "independent sampling of the same counts per site has an "
        f"expected {r.chance(sites)['observed']:.2f} witnessed pairs, "
        "accounting for duplicate destinations.",
        "",
        "## First pick and order sensitivity",
        "",
        *header(
            [
                "Wave",
                "Sites",
                "Any hit available",
                "Model hits",
                "Native hits",
                "Rescued / possible",
                "Lost",
                "Same as native",
                "Stable sets",
                "Stable first",
            ]
        ),
        *[
            first(k, {g: x for g, x in sites.items() if x["uid"] in r.q.PANEL[w]})
            for k, w in (("Initial eight", "family"), ("Celery", "familytail"))
        ],
        first("Combined", sites),
        "",
        "At a site, a hit means the proposed pair occurs somewhere "
        "in that caller. Rescued counts native misses where some "
        "menu member was observed. Model agreement with the native "
        f"first choice was {rate(a['agree'], a['first'])}. The first "
        f"displayed choice was selected first in {u['chose_first']} "
        f"primary and {u['chose_first_reverse']} reversed menus. "
        f"{u['stable_first']} first choices survived reversal. No "
        "best-of-two selection is used.",
        "",
        "The following table deduplicates those first picks within projects.",
        "",
        *table(sites, True),
        "",
        "## Project concentration and diagnostics",
        "",
        *header(
            [
                "Scope",
                "Sites",
                "Picks",
                "Model",
                "Native",
                "Δ",
                "New model",
                "New native",
                "Δ new",
                "Δ aligned",
            ]
        ),
    ]
    for x in rows:
        key = x["scope"]
        if x["first"] or x["arm"] != "native" or key.startswith("except_"):
            continue
        out.append(
            "| "
            + " | ".join(
                str(x[k])
                for k in (
                    "scope",
                    "sites",
                    "picks",
                    "primary",
                    "other",
                    "change",
                    "fresh_primary",
                    "fresh_other",
                    "fresh_change",
                    "align",
                )
            )
            + " |"
        )
    leave = [
        x["change"]
        for x in rows
        if x["scope"].startswith("except_") and not x["first"] and x["arm"] == "native"
    ]
    out.extend(
        [
            "",
            f"The observed-pair difference ranges from {min(leave):+} "
            f"to {max(leave):+} when one project is removed. A descriptive "
            "two-sided sign-flip reference swaps the two methods together "
            f"within each project and discards zero differences. {strength(rows, 'change')} "
            f"assignments were at least as extreme on total hits, {strength(rows, 'fresh_change')} "
            "on incremental hits. Shared menus and site budgets make "
            "the comparison paired. The panels were chosen for development. "
            "These reference counts carry no generalization guarantee.",
            "",
            "### Post-hoc saturation check",
            "",
            "For each static control, rank options already present in "
            "the earlier guided replay last at the same width. This "
            "gives a static selector access to upstream model decisions "
            "and measures the value of removing redundancy. It is an "
            "exploratory diagnostic outside the locked comparison.",
            "",
            *header(["Ranker", "New pairs", "Witnessed new pairs"]),
        ]
    )
    for arm, b in controls.items():
        out.append(f"| {arm} | {b['new']} | {b['new_hits']} |")
    out.extend(
        [
            "",
            "## Search and cost",
            "",
            "Across nine projects the static source enumerator visited "
            f"{s['sites']:,} sites. Of {s['class_attempts']:,} class "
            f"checks, {s['rejected']:,} failed. It made {s['binder_attempts']:,} "
            f"binder checks with {s['binder_rejected']} rejection. Recorded "
            f"CPU was {cpu('load'):.3f} s loading inputs, {cpu('enumeration'):.3f} "
            f"s enumerating and {cpu('validation'):.3f} s validating. "
            f"The reduced menus contained {a['rows']} options, of which "
            f"{a['new']} were absent from the earlier guided replay. "
            "These are separate costs from Stage 1 and native solving.",
            "",
            "Both displays used deepseek-flash with a 32,768 token output "
            f"cap. {cost('valid')}/{len(calls)} responses parsed successfully. "
            f"{sum(x['finish'] == 'length' for x in calls)} ended at "
            f"the output limit. There were {cost('input'):,} input tokens "
            f"({cost('hit'):,} cached), {cost('output'):,} output tokens, "
            f"including {cost('reasoning'):,} reasoning tokens. The two "
            f"waves together cost an estimated ${r.p.money(cost('estimate'))} "
            f"with a conservative bound of ${cost_peak}. The cumulative "
            f"upper estimate through attempt {max(int(x['attempt']) for x in calls)} "
            f"including prior work and reserves is ${r.p.money(money)}, "
            f"leaving ${r.p.money(r.m.bank.LIMIT - money)} under the "
            "$200 cap.",
            "",
            "## Reproduction",
            "",
            "Run `python -m scripts.s3.report_agile_family` from the "
            "project root. This verifies both sealed plans against the "
            "public decision records, recomputes the "
            "[combined table](scale3_agile_family_combined.csv) "
            "and the [project, leave-one-out and width breakdown](scale3_agile_family_detail.csv), "
            "and checks the report byte for byte. It uses no API or "
            "blind sample.",
            "",
            "[First decisions](scale3_agile_family_record.json) · [First "
            "costs](scale3_agile_family_cost.csv) · "
            "[Celery decisions](scale3_agile_familytail_record.json) "
            "· [Celery costs](scale3_agile_familytail_cost.csv)",
            "",
        ]
    )
    return "\n".join(out)


def main(build):
    data = pool()
    sites, source = data[:2]
    emit("agile_family_combined", r.summarize(sites), build)
    emit("agile_family_detail", strata(sites, source), build)
    text = write_report(data)
    if build:
        OUT.write_text(text)
    assert text == OUT.read_text()
    print(text.splitlines()[2])


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use [--build]")
    main(bool(sys.argv[1:]))
