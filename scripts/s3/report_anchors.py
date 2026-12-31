"""Render the complete predeclared protected P0/L comparison, before the other arms."""
from __future__ import annotations

import json
import sys

from scripts.s3.anchors import FILE, SCOPES, UIDS
from scripts.s3.report_inference import NAMES, count, number, read, table
from scripts.v31.native_report import PUB

OUT = PUB / "SCALE3_PAIRED_ANCHORS.md"
POOLS = ("Scale3", "Dev6", "Dev9")
PROJECTS = tuple(map(str, UIDS))
ORDER = PROJECTS + POOLS
TITLES = ("Production in full builds", "All files in full builds", "Production in library builds")


def name(k):
    return "All nine" if k == "Dev9" else NAMES[k]


def pair(r, key, places=None):
    def field(a):
        return number(r, a+"_"+key, places) if places is not None else count(r, a+"_"+key)
    return field("P0") + " → " + field("L")


def outcomes(data, projects):
    header = ("Group", "Observed", "Hits", "Gained / lost", "Recall %", "Exports", "Witnessed %", "Joint", "Mono")
    rows = []
    for p in projects:
        r = data[p]
        gross = count(r, "exported_gained") + " / " + count(r, "exported_lost")
        rows.append((name(p), count(r, "L_labels"), pair(r, "exported_hits"), gross, pair(r, "recall", 2),
                     pair(r, "exported"), pair(r, "share", 2), pair(r, "joint_hits"), pair(r, "singleton")))
    return table(header, rows)


def controls(data, projects):
    header = ("Group", "Closed", "Raw flags", "Residual", "Tested exits", "Dead", "Silent", "D1", "D5")
    rows = []
    for p in projects:
        r = data[p]
        rows.append((name(p), pair(r, "closed"), pair(r, "closed_violations"), pair(r, "residual"),
                     count(r, "L_exits"), pair(r, "dead"), pair(r, "false_silences"),
                     pair(r, "wrong1"), pair(r, "wrong5")))
    return table(header, rows)


def cost(full, library):
    fields = ("Group", "Full solver s", "Full treatment s", "Outside K", "Deferred",
              "Library solver s", "Library treatment s", "Outside K", "Deferred")
    rows = []
    for p in ORDER:
        parts = []
        for panel in (full, library):
            r = panel[p]
            parts.extend([pair(r, "solver_cpu", 2), pair(r, "treatment_cpu", 2), pair(r, "outside"),
                          pair(r, "deadline")])
        rows.append((name(p), *parts))
    return table(fields, rows)


def history(full):
    fields = ("Group", "Archive", "Hits", "Recall %", "Joint hits", "CPython", "CPython hits")
    rows = []
    for p in ORDER:
        r = full[p]
        rows.append((name(p), count(r, "L_archived"), pair(r, "exported_old"), pair(r, "historic_recall", 2),
                     pair(r, "joint_old"), count(r, "L_labels"), pair(r, "exported_hits")))
    return table(fields, rows)


def fraction(r, a, b):
    return count(r, a) + " / " + count(r, b)


def menus():
    data = {r["panel"]: r for r in read("scale3_selection") if r["mode"] == "full"}
    header = ("Group", "Offers", "Seen", "Menu hits", "Site %", "Same head / replies", "Same %",
              "Static misses", "First rescue", "Any rescue", "Lost")
    rows = []
    for p in ORDER:
        r = data[p]
        fields = ("second_chance", "rescued_first", "rescued", "static_ok_lost")
        rows.append((name(p), count(r, "questions"), count(r, "seen_sites"), count(r, "seen_in_menu"),
                     number(r, "site_retrieval_pct"), fraction(r, "shared_head", "model_answers"),
                     number(r, "answered_static_agreement_pct"), *(count(r, k) for k in fields)))
    return table(header, rows)


def nominations():
    data = {str(r["uid"]): r for r in read("scale3_nomination_checks") if r["mode"] == "full"}
    header = ("Project", "Questions", "Nominations", "Witnessed", "Match", "Visited", "Verified", "Live")
    fields = ("questions", "nominated", "witnessed", "matched", "matched_visited", "matched_verified",
              "matched_published")
    return table(header, [(name(p), *(count(data[p], k) for k in fields)) for p in PROJECTS])


def policies():
    header = ("Project", "Convention retained", "Silent", "Inclusive retained", "Silent")
    rows = []
    for g in json.loads(FILE.read_bytes()):
        if g["mode"] != "library":
            continue
        row = [name(str(g["uid"]))]
        for policy in ("convention", "inclusive"):
            details = [s["views"]["Production"]["negatives"][policy+"_policy"] for s in g["arms"]]
            for key in ("retained", "false_silence_count"):
                row.append(" → ".join(str(t[key]) for t in details))
        rows.append(row)
    return table(header, rows)


def report():
    data = read("scale3_anchor_results")
    views = [{r["panel"]: r for r in data if (r["mode"], r["view"]) == keys} for keys in SCOPES]
    assert len(data) == 36 and all(set(v) == set(ORDER) for v in views)
    sections = [INTRO]
    for title, items in zip(TITLES, views, strict=True):
        sections.extend(["## " + title, outcomes(items, ORDER), controls(items, ORDER)])
    sections.extend([SAFETY, policies(), TIMING, cost(views[0], views[2]), HISTORICAL, history(views[0]),
                     SEED, menus(), CLAIMS, nominations(), LINKS])
    return "\n\n".join(sections) + "\n"


INTRO = """# Pyxis 3.1 · S4a · The 36 protected runs

[Registration](SCALE3_S2R_PREFLIGHT.md) · [Reference coverage](SCALE3_CENSUS.md) · [API costs](SCALE3_INFERENCE.md) · [Data](scale3_anchor_results.csv)

**Across the nine development projects, guided analysis recovered 187 additional production call pairs with 33 fewer exports.** Recall increased from 57.21% to 59.99%. The witnessed share of exports increased from 35.10% to 36.92%. L gained 242 pairs and lost 55. Five-hop unwitnessed destinations fell from 22,673 to 19,006. Solver CPU rose from 2,942 to 2,968 seconds.

**The safety criterion fails on the registered engine.** P0 and L exclude observed runtime types at the same 15 production coordinates. Celery accounts for 13 and Lektor for two. The full all-files view includes 30 failures per arm. The library run has 13 residuals after four documented ancestry resolutions. Dev-6 has zero residuals in each scope. No witnessed normal exits were marked dead. Keep all 48 blind projects sealed.

### Where the gain comes from

| Result | Interpretation |
|---|---|
| Scale-3 contributed +136 production hits | Lektor contributed +111, Celery +20 and Supervisor +5. The pooled gain is sensitive to Lektor. |
| Scale-3 stayed at 2,380 joint hits | The two arms recovered exactly the same jointly supported pairs. None of the 123 witness-matching sites with a directed check yielded a verified result. |
| Dev-6 contributed +51 production hits and +10 joint hits | Nine of the new joint pairs have surviving support in Furl. The remaining joint gain is in Arrow. No joint pairs were lost in this scope. |
| Library hits increased by 182 | Joint hits stayed at 2,775, with one gain and one loss. Neither policy retains any negatives under P0 or L. |

### Reading the comparisons

P0 → L compares static selection and roles against the full guided treatment. Both use the protected solver and the same registered refinement limit K = 200. These are all 36 protected P0/L rows across the two builds, a fixed subset of the 286-run matrix. The remaining ablations are needed to isolate individual mechanisms. No additional model calls were required.

Each group pools caller–callee pairs within each project before computing ratios. The first two views use the same solves. The library view removes tests before solving. Do not sum these views. The primary reference is the passing-phase intersection of two CPython 3.12 observers. A missing witness leaves an export unassessed. Witnessed share is a precision proxy.

Joint requires exact native and client support at the same source line. Mono counts sites with one bound, closed exact target and no speculative alternative. D1 and D5 count unwitnessed destinations at observed callers at one and five hops. D5 removes self and direct witnessed neighbors. Residual denotes a closed prediction excluding an observed type after the permitted library ancestry check. Dead counts missed normal exits. Silent counts witnessed functions classified unreachable by the native policy."""

SAFETY = """## Retention under both library policies

Convention allows a private helper to remain outside the externally callable surface in a sealed module. Inclusive opens every addressable named function. Truly nested functions can still retain a negative under either policy. The controlled tests passed for all four dead fixtures. A zero real-world silence count with no retained negatives gives no evidence of useful dead-code detection."""

TIMING = """## Resource use and query budgets

Solver seconds measure process CPU during the native solver. The larger treatment timer also includes preparation, client extraction and measurement. It stops before final validation and persistence. Both include shared work. Outside K counts eligible descriptors excluded by the cap. Deferred counts scheduled descriptors not visited before the deadline. Every anchor finished its scheduled visits. The remaining eligible population is large enough to test scarcity. These are single observations under concurrent load."""

HISTORICAL = """## Comparing the same production graphs against the archive

The archived and passing-phase observations have different coverage. A gain in one reference need not have an equal gain in the other. The previous Dev-6 headline used the 1,412-pair archived denominator. The registered CPython reference has 1,415 production pairs in those six projects."""

SEED = """## First-choice agreement in the full build

The static selector chooses a single target and can break a score tie using inheritance. L may abstain or keep up to three alternatives. A seen site has an aligned runtime expression. A menu hit needs at least one matching target among up to 20 options. Same head divides first-choice agreement by nonempty replies. Static misses condition on the menu containing a witnessed option that the static choice misses. Lost counts witnessed static successes that L misses with every choice.

- On the 1,059 answered multi-option menus, L agreed with the static choice at 704 sites (66.48%). Its first choice matched the first displayed option 29.93% of the time. This does not identify a causal position effect.
- At 208 recoverable static misses, L's first selection matched at 143 (68.75%) and any selection matched at 154 (74.04%). Using the raw first rank before the tie-break changes the denominator to 220, with 154 first-choice and 165 any-choice matches.
- These are decision-level results. A correct nomination can still fail the verifier, lack a unique IR anchor or fall outside the seed budget. An existing edge can also cover the target independently."""

CLAIMS = """## Two-hop proposals and the native gate in the full build

Match requires a nomination overlapping at least one exact expression witness. Visited and verified restrict those matches to a logged directed visit and a successful check in any phase. Live requires a matching surviving dispatch at the same statement. A correct observed target does not establish the complete set or rule out mutation. Dev-6 has only its locked subset of expression observations.

For the three large projects, 184 of 205 witnessed questions had a matching proposal. Only 123 such questions reached a directed gate. In Supervisor, all 27 visited matches stopped at the same repository-wide check on names affecting method resolution order. These are site counts. Repeated visits are metered separately."""

LINKS = """## Reproduction

Run the [offline replay](../../../scripts/replay_v3_1.sh) with Python 3.12. It checks the source manifest, the request lock and published measurements, without calling a provider. The primary scores retain separate observed-pair indices for each project and each view.

- [Paired measurements](scale3_paired_anchors.json) and [pooled counts and denominators](scale3_anchor_results.csv)
- [Selection and retrieval](scale3_selection.csv) and [nomination counts](scale3_nomination_checks.csv)
- [Anonymous nomination comparisons](scale3_nominations.json) and [gate decisions on matching sites](scale3_nomination_verdicts.csv)
- [DynMicro gate](SCALE3_S2R_PREFLIGHT.md) and [research notebook](../../RESEARCH_NOTEBOOK.md)"""


def render(build):
    result = report()
    if build:
        OUT.write_text(result)
    assert result == OUT.read_text()
    print(OUT.name, len(result))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build once, or no arguments for replay")
    render(bool(sys.argv[1:]))
