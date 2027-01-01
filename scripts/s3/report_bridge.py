"""Render the matched verification ladder, proof bookkeeping and Scan costs."""
from __future__ import annotations

from collections import Counter
import sys

from scripts.s3.report_inference import NAMES, count, number, table
from scripts.s3.report_primary import SCOPES, index, load, portion, subset
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import UIDS
from scripts.v31.s3_sources import PANEL

FILE = PUB / "SCALE3_VERIFYGATE.md"
TIERS = ("NoV", "-V", "L")
PAIRS = (("NoV", "-V"), ("-V", "L"))


def entries(data, uids, mode, view):
    rows = []
    for uid in map(str, uids):
        for arm in TIERS:
            r = data[uid, mode, view, arm]
            rows.append((NAMES[uid], arm, count(r, "proof_writes"), count(r, "published_links"),
                         count(r, "property_links"), count(r, "expression_linked"), count(r, "linked_hits"),
                         count(r, "joint_hits"), portion(r, "singleton", "calls"), number(r, "mono_pct"),
                         portion(r, "guards", "branch_checks"), count(r, "closed"), count(r, "residual")))
    header = ("Project", "Arm", "Writes", "Published", "2-hop", "Span hits", "Linked pairs",
              "Joint", "Mono / calls", "Mono %", "Pruned / checked", "Closed", "Flags")
    return table(header, rows)


def support(data, controls, mode, view):
    rows = []
    for uid in map(str, UIDS):
        for left, right in PAIRS:
            k = (uid, mode, view, left, right)
            r, cmp = data[k], controls[k]
            assert int(r["joint_delta"]) == int(cmp["joint_net"])
            assert int(r["mono_delta"]) == int(cmp["mono_net"])
            assert int(r["new_joint_with_support"]) == int(cmp["proof_backed_joint_gain"])
            rows.append((NAMES[uid], left + " → " + right, count(r, "writes_delta"),
                         count(r, "property_writes_delta"), portion(r, "joint_gained", "joint_lost"),
                         count(r, "new_joint_with_support"), count(r, "mono_delta"),
                         count(r, "new_mono_with_property"), count(cmp, "certified_narrow"),
                         count(r, "guards_delta"), count(r, "closed_delta")))
    return table(("Project", "Comparison", "Δ writes", "Δ 2-hop", "Joint + / −", "Backed +", "Δ mono",
                  "Mono + with proof", "Closed narrow", "Δ pruned", "Δ types"), rows)


def seconds(r, field):
    return f"{int(r[field])/1e9:,.5f}"


def cost_table(data, mode):
    header = ("Project", "Arm", "Examined", "Shape rejects", "Attempts", "Refused", "Admitted",
              "Distinct", "Directed sites", "2-hop writes", "Property s", "Contract s", "Solver s")
    entries = []
    for uid in map(str, PANEL):
        for arm in ("P0", *TIERS, "Scan"):
            r = data[uid, mode, arm]
            assert int(r["candidates"]) == int(r["refused"]) + int(r["admitted"])
            if arm in ("P0", "NoV", "-V", "Scan"):
                assert int(r["directed_sites"]) == 0
            if arm in ("P0", "NoV", "-V"):
                assert int(r["enumerated_writes"]) == 0
            assert int(r["requested_writes"]) + int(r["structural_writes"]) + int(
                r["enumerated_writes"]) == int(r["property_writes"])
            cols = ("examined", "shape_refused", "candidates", "refused", "admitted", "unique_candidates",
                    "directed_sites", "property_writes")
            entries.append((NAMES[uid], arm, *(count(r, k) for k in cols), seconds(r, "property_cpu_ns"),
                            seconds(r, "contracts_cpu_ns"), number(r, "solver_cpu_s", 2)))
    return table(header, entries)


def scans(controls):
    header = ("Project", "Build", "Control", "Δ attempts", "Δ refused", "Δ admitted", "Δ writes",
              "Δ joint", "Δ mono", "Δ property s", "Δ contract s", "Δ solver s")
    entries = []
    for uid in map(str, PANEL):
        for mode in ("full", "library"):
            for alternative in ("-V", "L"):
                r = controls[uid, mode, "Production", alternative, "Scan"]
                keys = ("candidates_delta", "refused_delta", "admitted_delta", "property_writes_delta",
                        "joint_delta", "mono_delta")
                entries.append((NAMES[uid], mode, alternative, *(count(r, k) for k in keys),
                                seconds(r, "property_cpu_ns_delta"), seconds(r, "contracts_cpu_ns_delta"),
                                number(r, "solver_cpu_s_delta", 2)))
    return table(header, entries)


def refusals(data):
    entries = []
    for u in map(str, UIDS):
        for mode in ("full", "library"):
            batch = list(subset(data, uid=u, mode=mode))
            totals, reasons = Counter(), Counter()
            for r in batch:
                totals[r["outcome"]] += int(r["visits"])
                if r["outcome"] == "refused":
                    reasons[r["location"]] += int(r["visits"])
            head = ", ".join(f"{k} ({v})" for k, v in reasons.most_common(3)) or "—"
            entries.append((NAMES[u], mode, totals["verified"], totals["refused"], head))
    return table(("Project", "Build", "Verified visits", "Refused visits", "Most frequent final refusal locations"),
                 entries)


def dispatch(data):
    header = ("Project", "Build", "Owner", "Statement", "Line", "Caller → target",
              "Observed pair", "Span match", "Closed", "Mono")
    rows = []
    for item in subset(data, arm="L"):
        relation = item["caller"] + " → " + item["target"]
        rows.append((NAMES[item["uid"]], item["mode"], item["owner"], item["stmt"], item["line"],
                     "`" + relation + "`", "yes" if item["pair"] else "—", item["expression"],
                     item["closed"], item["mono"]))
    return table(header, rows)


def nominations(mode):
    header = ("Project", "Asked", "Proposed", "Witnessed", "Answered", "Matched", "No site",
              "Skipped", "Refused", "Verified", "Live match")
    fields = ("questions", "nominated", "witnessed", "witnessed_nominated", "matched", "matched_no_direct",
              "matched_not_visited", "matched_refused", "matched_verified", "matched_published")
    data = subset(load("nomination_checks"), mode=mode)
    return table(header, [(NAMES[r["uid"]], *(count(r, k) for k in fields)) for r in data])


NOMINATED = """## From a plausible proposal to a verified dispatch

Each build reuses the same 1,070 property questions. Witnessed requires a matching caller and exact expression coordinates. Answered restricts those witnessed questions to nonempty contract nominations. Matched requires at least one nominated target to agree with a witness. A match cannot establish all possible targets, rule out mutation or discharge a verifier obligation. Unwitnessed expressions receive no accuracy judgment.

The next four columns partition matches. No site means no direct lexical IR coordinate. Skipped means the direct site exists but no directed decision was logged. Refused means all logged checks failed. Verified includes transient successes. A live match requires a nominated and witnessed target on a surviving proof-linked dispatch at that site. Separate builds share the questions and must never be summed. Dev-6 uses only the historical expression subset.

[All counts and coverage](scale3_nomination_checks.csv) · [Matched visits by gate](scale3_nomination_verdicts.csv) · [Anonymous name intersections and statement IDs](scale3_nominations.json)"""


def order_guard():
    data = load("order_incidence")
    header = ("Project", "Build", "Directed checks", "Guard refusals", "Sites", "Stores", "Names")
    rows = [(NAMES[r["uid"]], r["mode"], r["visits"], r["affected_checks"], r["affected_sites"],
             r["syntactic_writes"], r["names"] or "—") for r in data]
    return """### Repository-wide MRO hook check

The order check considers writes to a set of names that can affect class lookup. This is a distinct check from the family-scoped final method test. Stores count direct syntactic assignments and deletions to these spellings in the masked sources, including unreachable code. They give possible explanations for a veto. Establishing receiver identity and actual impacts requires a separate test.

[File and line index with ambiguous matches preserved](scale3_gate_locations.csv) · [Incidence](scale3_order_incidence.csv) · [Store coordinates](scale3_order_stores.json)

""" + table(header, rows)


def equal_outputs(data):
    equality = load("scan_equality")
    assert len(equality) == 6
    keys = ("raw", "edges", "types", "attempts", "admissions", "identical_views")
    n = sum(all(int(r[k]) for k in keys) for r in equality)
    totals = []
    for mode in ("full", "library"):
        for a in ("L", "Scan"):
            rows = [data[str(u), mode, a] for u in PANEL]
            values = [sum(int(r[k]) for r in rows) for k in ("candidates", "refused", "unique_candidates",
                      "directed_refused", "admitted", "property_cpu_ns", "contracts_cpu_ns")]
            totals.append((mode, a, *values[:5], *(f"{v/1e9:.4f}" for v in values[5:])))
    header = ("Build", "Arm", "Attempts", "Refused", "Distinct", "Directed refusals", "Admitted",
              "Property s", "Contract s")
    return f"""### Do the actual outputs agree?

In **{n} of 6** L/Scan comparisons the native edge, exported edge, type, seed attempt and admission signatures all agree, as do the complete scored views. The role and seed plans and the scheduled descriptors match in every pair. The [signature comparisons](scale3_scan_equality.csv) use one for equal and zero for different.

Even Stage 1 visits sites that match the shape filter. Enumeration broadens the set of proof paths it can try at a site. It can change cost while leaving the candidate count unchanged. An attempt can stop before final method lookup.

""" + table(header, totals)


def report():
    arms = index(load("ladder"), "uid", "mode", "view", "arm")
    keys = ("uid", "mode", "view", "control", "arm")
    changes = index(load("property_contrasts"), *keys)
    paired = index(load("paired"), *keys)
    visited = index(load("property_costs"), "uid", "mode", "arm")
    sections = [INTRO]
    for mode, view, title in SCOPES:
        sections.extend(("## " + title, entries(arms, UIDS, mode, view),
                         "### Increment at each verification step", support(changes, paired, mode, view)))
    sections.extend((NOMINATED, "### Full build nominations", nominations("full"),
                     "### Library build nominations", nominations("library"),
                     COST, equal_outputs(visited), "### Full build", cost_table(visited, "full"),
                     "### Library build", cost_table(visited, "library"),
                     "### Scan minus each control", scans(changes), DENIAL,
                     refusals(load("property_verdicts")), order_guard(), PROOF, dispatch(load("dispatch_sites")), LINKS))
    return "\n\n".join(sections) + "\n"


INTRO = """# Pyxis 3.1 · Track B · VerifyGate

[Registration](SCALE3_REGISTRATION.md) · [Treatment scores](SCALE3_PRIMARY_REPORT.md) · [Three levels and Scan](scale3_ladder.csv)

**NoV → −V → L** holds the project, build, seed selection, ordered eligibility list, semantic roles and scheduling prefix fixed at K = 200. NoV disables both verification stages. −V enables the deterministic Stage 1 rules. L adds the directed proposals. The last step measures all added contract families together. Ownership of each new call is a separate check. P0 also uses Stage 1, with its own static selection and roles.

## Reading the proof counts

- Writes count active proof assignments, including class and non-call facts. Published counts surviving proof-owned dispatches with a native statement and matching exact client line. The two-hop column restricts publication to field, property and cached-property invocations.
- Span hits require a matching physical caller, expression coordinates and target. Linked pairs count distinct observed caller–callee pairs with a published proof, and joint counts all observed pairs with a common exact native and client source line. Multiple expressions can support the same pair. The large projects use aligned passing-phase spans. Dev-6 span coverage uses its locked offer subset.
- Mono counts singleton sites with closed, correctly bound callee evidence. A positive target can be supported while the site remains open. Closed counts type coordinates and flags count residual exclusions.
- Pruned counts branch prunings attributed to SMT. The denominator is the recorded branch checks. These counts describe the solve, so the full and production views of that solve share them.
- At each comparison, joint gains and losses use pair membership. Backed gains intersect new joint hits with surviving proof support. Mono gains with proof require a new certified singleton at a current two-hop proof site. Closed narrow requires a strict, nonempty target subset with a closed final site."""

COST = """## Directed checks and exhaustive enumeration

Scan preserves L's seeds, scheduler and non-property directions. It substitutes exhaustive static property enumeration for directed property requests. It has no additional provider charge. Its CPU remains part of the measured treatment. A comparison with −V also includes differences in the non-property directions.

Examined counts call visits before the shape filter. Attempts count candidate checks after it. Each attempt ends in admission or refusal. Distinct counts physical candidate statements across phases, including deterministic Stage 1 sites. Directed sites counts just the subset with a matching request. Admission can be followed by retraction or fail to reach final publication.

Property time is inside contract time. The latter excludes timed commits. The solver includes propagation, verification, commit and local work. The clocks overlap and should never be added. Differences are signed Scan minus control. An individual negative time difference can reflect normal run variation."""

DENIAL = """## Directed verification decisions

These are visits across all phases including revisits. Locations identify the rejecting check in the frozen source. They describe where the attempted verification ended. An alternative proof path can have failed earlier. A proof surviving the last phase still needs an export and a matching observation for credit."""

PROOF = """## Guided dispatch ledger

Each row below has a current proof owner, an exact native statement target and a matching exact client export on the same line at K = 200. The lines are in the annotation-stripped analysis source. Each build has its own statement numbering. An observed pair may have run at another site, so the expression match is shown independently. The separate tables include other arms, all spans, known alternatives, admission history and newly supported pair indices."""

LINKS = """## Reproduction data

- [All candidate and CPU meters](scale3_property_costs.csv), [verification contrasts](scale3_property_contrasts.csv) and [final refusal counts](scale3_property_verdicts.csv)
- [Dispatch records](scale3_dispatch_sites.csv), [site and pair changes](scale3_dispatch_deltas.csv), [matched site changes](scale3_paired.csv) and [proof cancellations](scale3_runtime.csv)
- [Coverage and safety](scale3_views.csv) and [identity-checked exceptions](scale3_flags.json)"""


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
