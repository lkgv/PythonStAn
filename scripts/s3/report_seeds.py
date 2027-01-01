"""Separate model menu quality from native placement and graph coverage."""
from __future__ import annotations

import sys

from scripts.s3.report_inference import NAMES, count, number, table
from scripts.s3.report_primary import index, load, portion
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import UIDS

FILE = PUB / "SCALE3_OPENSEED.md"
ORDER = (*map(str, UIDS), "Scale3", "Dev6", "Dev9")


def fmt(r, key, n=2):
    return number(r, key, n) if r[key] else "—"


def titles(uid):
    return "All nine" if uid == "Dev9" else NAMES[uid]


def retrieval(data):
    heads = ("Group", "Offers", "IR-unique", "Child", "Seen sites", "Site matches", "Site %",
             "Targets found / seen", "Target %", "Static picks", "Guided picks", "Static mean", "Guided mean")
    rows = []
    for uid in ORDER:
        r = data[uid,]
        rows.append((titles(uid), count(r, "questions"), count(r, "unique"), count(r, "synthetic"),
                     count(r, "seen_sites"), count(r, "seen_in_menu"), fmt(r, "site_retrieval_pct"),
                     portion(r, "displayed_witnesses", "witnesses"), fmt(r, "target_retrieval_pct"),
                     count(r, "static_seeds"), count(r, "model_seeds"), fmt(r, "static_per_offer", 3),
                     fmt(r, "model_per_offer", 3)))
    return table(heads, rows)


def agreement(data):
    heads = ("Group", "Tie changes", "Nonempty", "Same head", "% of all", "% of answers", "Multi answers",
             "Multi static %", "Multi rank %", "Multi display %")
    rows = []
    for uid in ORDER:
        r = data[uid,]
        rows.append((titles(uid), count(r, "ranked_diff"), count(r, "model_answers"),
                     count(r, "shared_head"), fmt(r, "all_static_agreement_pct"),
                     fmt(r, "answered_static_agreement_pct"), count(r, "multi_answered"),
                     fmt(r, "multi_answered_static_pct"), fmt(r, "multi_rank_agreement_pct"),
                     fmt(r, "multi_display_agreement_pct")))
    return table(heads, rows)


def rescues(data, paths):
    heads = ("Group", "Static hits", "L first", "L any", "Static misses", "First", "Any", "Lost", "Beyond",
             "Rank misses", "First / misses", "First %", "Any %")
    rows = []
    for uid in ORDER:
        r = data[uid,]
        extra = int(paths[uid, "L"]["beyond_menu"])
        assert int(r["static_hits"]) + int(r["rescued"]) + extra - int(r["static_ok_lost"]) == int(r["model_hits"])
        fields = ("static_hits", "model_head_hits", "model_hits", "second_chance", "rescued_first", "rescued",
                  "static_ok_lost", "rank_wrong_in_menu")
        rows.append((titles(uid), *(count(r, k) for k in fields[:-1]), extra, count(r, fields[-1]),
                     portion(r, "rank_wrong_first", "rank_wrong_in_menu"),
                     fmt(r, "rank_wrong_first_pct"), fmt(r, "rank_wrong_any_pct")))
    return table(heads, rows)


def gaps(data):
    header = ("Group", "Arm", "Seen", "Matched", "Other", "Miss", "Menu", "Abstain", "Choice",
              "Placement", "Cap", "Admission", "Export", "Gained", "Lost")
    fields = ("observed", "matching_export", "other_export", "uncovered", "menu", "abstained", "wrong")
    tail = ("cap", "not_admitted", "admitted_no_export", "new_coverage", "lost_to_miss")
    rows = []
    for uid in ("6", "39", "40", "Scale3", "Dev6", "Dev9"):
        for label in ("P0", "L"):
            r = data[uid, label]
            other = sum(int(r[k]) for k in ("no_ir", "source_veto", "no_unique_open", "native_group"))
            rows.append((titles(uid), label, *(count(r, k) for k in fields), other, *(count(r, k) for k in tail)))
    return table(header, rows)


def placements(data):
    head = ("Project", "Arm", "Placed / picks", "Matches", "No IR", "No anchor", "Veto", "Cap",
            "Cap unexported", "Group", "Admitted", "Exported", "Both", "Audit s")
    rows = []
    for uid in map(str, UIDS):
        for arm in ("P0", "L"):
            r = data[uid, arm]
            assert int(r["matched_cap"]) == int(r["cap_already_recovered"]) + int(r["cap_without_matching_export"])
            fields = ("selected", "matched_no_ir", "matched_no_unique_open", "matched_source_veto",
                      "matched_cap", "cap_without_matching_export", "matched_native_group",
                      "observed_admission", "observed_export", "placed_admitted_and_exported")
            rows.append((NAMES[uid], arm, portion(r, "atoms_placed", "targets"),
                         *(count(r, k) for k in fields), f"{int(r['diagnostic_cpu_ns'])/1e9:.3f}"))
    return table(head, rows)


def moved(mode):
    header = ("Fixed comparison", "Group", "Direction", "Changed", "Other", "New match",
              "Both, changed", "Same, cap → placed", "Same, other")
    rows = []
    for title, key in (("P0 → L", "seed_changes"), ("−O → L", "seed_control_changes")):
        data = index(load(key), "uid", "direction", mode=mode)
        fields = ("changes", "other_export", "match_change", "both_match_different",
                  "same_cap_to_placed", "same_other")
        for group, ids in (("Scale-3", ("6", "39", "40")), ("Dev-6", ("15", "17", "23", "28", "41", "46"))):
            for direction in ("gain", "loss"):
                totals = [sum(int(data[u, direction][k]) for u in ids) for k in fields]
                assert totals[0] == sum(totals[1:])
                rows.append([title, group, direction, *totals])
    return table(header, rows)


def control_work():
    data = load("seed_control_work")
    assert len(data) == 18
    def total(col):
        return sum(int(r[col]) for r in data)
    return f"""## Checking the static-selector control

Each −O solve used the P0 seed plan and L's non-seed plans and scheduling prefix. We separately verified the −O placements on all {total("offers"):,} offers across both builds. Of these, {total("identical_prefix_and_route"):,} had both the same preceding atom count and the same placement outcome as P0. Admissions and exports were evaluated afresh. The placement checks used {total("cpu_ns")/1e9:,.3f} CPU seconds, with {total("candidates"):,} auxiliary candidate checks, {total("refused"):,} refusals and {total("contracts_ns")/1e9:.3f} seconds inside contract verification. The timing excludes the later join to observed expressions.

[Static-selector costs](scale3_seed_control_work.csv) · [Control coverage](scale3_seed_control_paths.csv) · [Control changes](scale3_seed_control_changes.csv) · [P0 versus L changes](scale3_seed_changes.csv)"""


def causal(data):
    header = ("Group", "Δ hits", "Δ exports", "Δ W pp", "Δ joint", "Δ mono", "Δ D1", "Δ D5", "Δ flags")
    rows = []
    fields = ("exported_hits", "exported", "fraction_observed", "joint_hits", "singleton",
              "wrong1", "wrong5", "residual")
    for uid in ORDER:
        a, b = data[uid, "-O"], data[uid, "L"]
        terms = [f"{float(b[k])-float(a[k]):+.3f}" if k == "fraction_observed"
                 else f"{int(b[k])-int(a[k]):+,}" for k in fields]
        rows.append((titles(uid), *terms))
    return table(header, rows)


def report():
    data, placement = load("selection"), load("placement")
    primary, summary = load("primary"), load("summary")
    lines = [INTRO]
    for mode in ("full", "library"):
        a = index(data, "panel", mode=mode)
        b = index(placement, "uid", "arm", mode=mode)
        paths = index(load("seed_paths"), "panel", "arm", mode=mode)
        rows = index(primary, "uid", "arm", mode=mode, view="Production")
        rows.update(index(summary, "panel", "arm", mode=mode, view="Production"))
        assert len(a) == 12 and len(b) == 18 and len(rows) == 9*9 + 3*10
        lines.extend(("## " + mode.title() + " build", "### Retrieval and selected seeds", retrieval(a),
                      "### Top-1 agreement", agreement(a), "### Recovery on missed sites", rescues(a, paths),
                      "### Observed expressions and remaining gaps", gaps(paths),
                      "### What changed at newly covered or lost expressions?", moved(mode),
                      "### Placement of witness-matching choices", placements(b),
                      "### Guided minus static selection with the remaining components fixed", causal(rows)))
    lines.append(control_work())
    return "\n\n".join(lines) + "\n\n" + LINKS + "\n"


INTRO = """# Pyxis 3.1 · OpenSeed selection and capacity

[Primary comparison](SCALE3_PRIMARY_REPORT.md) · [Provider costs](SCALE3_INFERENCE.md) · [Source binding](SCALE3_ALIGNMENT.md)

The panel has 3,937 new seed offers and Dev-6 has 630 previously locked offers. P0 takes a single statically selected target per available offer. Production inheritance counts can break a top-score tie. L can abstain or return up to three targets. The unchanged production menus are bound separately to both builds. Each build reuses the same decisions.

## Denominators

- Retrieval requires an exact observed expression. A site matches if its menu contains any witnessed target. Target recall counts every witnessed target separately. All means divide selected symbols by all offers, including abstentions.
- The first static choice can differ from the raw first rank when a tie is resolved. Display order follows candidate tokens. Multi percentages restrict comparisons to nonempty answers with at least two options. Agreement is descriptive. Position bias would require a controlled change of order.
- The missed-site table conditions on having a correct option in the menu. Static misses use the actual static selector, and rank misses use the uncorrected first rank. First and any count successful recoveries in that subset. Lost counts correct static choices missed by L. Beyond counts correct guided selections when the initial menu lacked a witnessed option. This accounts for two Furl offers using historical decisions in each build. An empty denominator has no percentage.
- The gaps table counts offers at witnessed expressions. Matched requires an observed selected target with an export at the aligned statement and call line. Other means another witnessed target is exported without such a match. Miss means neither event happened. Gained and lost compare any such coverage against the opposite policy. Two expressions can support the same graph pair.
- The seven columns after Miss partition those misses. Check whether the selection matched any witness first. For an unmatched selection, record an absent menu option, an abstention or a different choice. For a match, record an unavailable placement, atom cap, absent admission or absent export after admission. Placement combines missing IR, source veto, anchor ambiguity and incomplete groups. The buckets describe the evidence and do not predict the effect of changing a budget.
- In the table of changes, read every gain toward L and every loss in reverse toward its comparator. Other means the covering arm exported only a different witnessed symbol. New match means only the covering arm chose a witnessed symbol and also exported it. The other three columns separate different choices where both arms matched, identical choices that moved from a cap refusal to placement, and other identical choices. The two policies act across the repository. A local decision can be identical while earlier choices change the remaining capacity.
- The placement limit of 200 atoms is separate from the local refinement cap K. Placed / picks counts symbols. The remaining counts are offers with a matching selected symbol. No anchor covers the absence of a unique open placement. Group identifies an incomplete native group.
- An offer can have a matching export without a corresponding admitted seed. Cap unexported is the subset of matching cap exclusions with no matching export. It bounds the observed opportunity at those sites. It cannot predict recovery under a larger cap. Both requires a placed offer with an observed admission and witnessed export. A multi-symbol offer can satisfy those tests with different symbols.
- Audit seconds cover the separate placement diagnostic. For capacity exclusions or incomplete groups it reconstructs the prefix up to the proposal boundary and checks it against the frozen decision and placement evidence. This diagnostic contributes no new score.
- The final comparison uses L minus −O in production. The seed selector changes while the contract and scheduling inputs remain fixed. D1 and D5 count unwitnessed destinations at one and five hops. W is witnessed share in percentage points. A full-tree L versus P0 comparison includes other changes."""

LINKS = """[Exact denominators and top-1 rates](scale3_selection.csv) · [Placement reasons and audit CPU](scale3_placement.csv) · [Paired differences](scale3_paired.csv) · [All scored offers](scale3_placement.json) · [Expression outcomes](scale3_seed_paths.csv)"""


def render(build):
    content = report()
    if build:
        FILE.write_text(content)
    assert FILE.read_text() == content
    print(FILE.name, len(content))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build once, or no arguments for replay")
    render(bool(sys.argv[1:]))
