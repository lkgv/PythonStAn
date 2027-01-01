"""Render the closed-type audit, including evidence for every patch discount."""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import sys

from scripts.s3 import study_provenance
from scripts.s3.report_primary import index, load, subset, table
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import read

FILE = PUB / "SCALE3_TYPE_FORENSICS.md"
BUILDS = (("full", "Production", "Production"), ("library", "Production", "Library"),
          ("full", "All", "All files"))


def code(x):
    return "`" + x.replace("|", "&#124;") + "`"


def n(row, k):
    return f"{int(row[k]):,}"


def score(row, flag):
    correct, total = (int(row[flag + "_" + k]) for k in ("pass", "closed"))
    assert correct + int(row[flag + "_errors"]) == total
    pct = 100 * correct / total
    assert abs(pct - float(row[flag + "_accuracy"])) < 0.000001
    return f"{correct:,}/{total:,} ({pct:.3f}%)"


def comparison(items, panel):
    order = ("B", "P0", "L") if panel == "All9" else ("B", "P0", "NoV", "-V", "L")
    rows = []
    for m, view, label in BUILDS:
        for arm in order:
            for dataset, note in (("s2r", "Reference"), ("s6a", "A")):
                r = items[dataset, panel, m, view, arm]
                rows.append((label, arm, note, n(r, "raw_flags"), n(r, "identity_errors"), n(r, "ancestry"),
                             n(r, "trace_errors"), n(r, "patch_resolved"), n(r, "real_errors"),
                             score(r, "real"), score(r, "trace")))
    return table(("View", "Arm", "Run", "Before ID", "After ID", "Ancestry", "Raw errors", "Patches",
                  "Real errors", "Real runtime", "Raw trace"), rows)


def link(book, source, item):
    record = book["sources"][str(source)]
    f, lines = item.split(":")
    label = f"{f} · {lines}"
    return f"[{label}]({record['url']}/blob/{record['pin']}/{f}#L{lines.replace('-', '-L')})"


def details(book, cases):
    # Only the two disjoint analysis builds. Production is a subset of full/All.
    state, sites = {}, {}
    for c in cases:
        if c["source"] != "s2r" or c["arm"] != "L":
            continue
        if c["mode"] == "full" and c["view"] != "All":
            continue
        ident = int(c["uid"]), ".".join(json.loads(c["coordinate"]))
        assert (*ident, c["mode"]) not in state
        state[*ident, c["mode"]] = c["status"]
        sites[ident] = json.loads(c["missed_before"] or c["missed_after"])
    entries = {(r["uid"], r["name"]): r for r in book["entries"]}
    assert entries.keys() <= sites.keys()
    lines = []
    for uid, name in sorted(sites, key=lambda k: (entries.get(k, {}).get("category", ""), k)):
        record = entries.get((uid, name))
        category = record["category"] if record else "unresolved"
        full, lib = [state.get((uid, name, m), "—") for m in ("full", "library")]
        evidence = "<br>".join(link(book, uid, p) for p in record["links"]) if record else "—"
        missing = ", ".join(map(code, sites[uid, name]))
        lines.append((code(name), missing, category, full, lib, evidence))
    return table(("Coordinate", "Missing type", "Cause or boundary", "Full → A", "Library → A", "Evidence"), lines)


def mechanisms(book):
    categories = defaultdict(list)
    for r in book["entries"]:
        categories[r["category"]].append(r["explanation"])
    return "\n".join(f"* **{k}** ({len(v)}). " + " ".join(sorted(set(v))) for k, v in sorted(categories.items()))


def patches(book):
    rows = []
    for r in book["entries"]:
        if not r.get("patch"):
            continue
        p = r["patch"]
        events = ", ".join(f"L{line} {phase}" for line, phase in p["observations"])
        rows.append((code(r["name"]), code(p["target"]), code(p["kind"]), events,
                     link(book, r["uid"], p["test"]), link(book, r["uid"], p["definition"])))
    return table(("Consumer", "Patched symbol", "Installer", "Trace location and phase", "Test", "Definition"), rows)


def exceptions(data):
    groups = defaultdict(set)
    for r in data:
        if r["decision"] in ("included", "runtime identity"):
            continue
        k = r["coordinate"], r["decision"], r["missed"], r["external"]
        groups[k].add((r["mode"], r["arm"]))
    lines = []
    for (coordinate, decision, missed, note), cells in sorted(groups.items()):
        reason = json.loads(note)
        if reason:
            assert set(reason) == set(json.loads(missed))
            extra = " · ".join(" → ".join(v["chain"]) for v in reason.values())
        else:
            extra = ", ".join(json.loads(missed))
        lines.append((code(".".join(json.loads(coordinate))), decision, code(extra),
                      ", ".join(" ".join(t) for t in sorted(cells))))
    if not lines:
        return "No exclusions remained after identity checking."
    return table(("Coordinate", "Resolution", "Witness", "Build and arm"), lines)


def status(data):
    summaries = []
    for mode, view, name in BUILDS:
        batch = list(subset(data, mode=mode, view=view))
        def count(key):
            return sum(int(r[key]) for r in batch)
        summaries.append((name, len(batch), count("raw_flags"), count("identity_errors"),
                          count("ancestry"), count("trace_errors"), count("real_errors"),
                          count("false_silences"), count("dead")))
    return table(("View", "Arms × projects", "Before ID", "After ID", "Ancestry", "Raw errors",
                  "Real errors", "False silences", "Dead exits"), summaries)


def movement(cases):
    parts = []
    for m, view, title in BUILDS:
        reports = list(subset(cases, source="s2r", mode=m, view=view, arm="L"))
        c = Counter(r["status"] for r in reports)
        known = sum(r["status"] == "open" and not json.loads(r["missed_after"]) for r in reports)
        parts.append((title, len(reports) - c["added"], c["covered"], c["external"], c["open"], known,
                      c["absent"], c["persistent"], c["added"]))
    return table(("Guided", "Prior errors", "Covered", "Ancestry", "Opened", "Open and contains all",
                  "Absent", "Persistent", "New"), parts)

def report():
    book = study_provenance.check(read(study_provenance.BOOK))
    a = load("s6a_strata")
    issues = load("s6a_flag_details")
    cases = load("s6a_type_incidents")
    totals = index(load("s2r_strata_totals") + load("s6a_strata_totals"),
                   "study", "panel", "mode", "view", "arm")
    assert len(a) == 99
    assert sum(int(r["trace_error"]) for r in issues) == sum(int(r["trace_errors"]) for r in a)
    assert sum(int(r["real_error"]) for r in issues) == sum(int(r["real_errors"]) for r in a)
    after = totals["s6a", "All9", "full", "Production", "L"]
    before = totals["s2r", "All9", "full", "Production", "L"]
    scans = sum(r["scan"]["files"] for r in book["sources"].values())
    return f"""# Study A · Closed-type forensic audit

**On production files, guided real-runtime errors changed from {before['real_errors']} to {after['real_errors']}.** Including test replacements, the count changed from {before['trace_errors']} to {after['trace_errors']}. The number of closed predictions changed from {n(before, 'trace_closed')} to {n(after, 'trace_closed')}. The [coverage report](SCALE3_PROJECTION_REPORT.md) measures how many clean predictions were lost and how many new ones appeared.

## What counts as an error

The unit is a closed coordinate (module, lexical scope, variable or return) with observed values. A coordinate fails if even one observed concrete type is missing. Accuracy counts passing coordinates divided by evaluated closed coordinates. It says nothing about unobserved inputs. Coverage, open misses, absent coordinates and dead exits are separate outcomes.

1. **Before ID** retains mismatches before runtime identity resolution. **After ID** is the stored `closed_violations` count. The registered library-only rule then checks recorded external subclass ancestry against a predicted parent. This check applies to both strata. The original count stays visible.
2. **Raw Trace incl. `unittest.mock` injections** keeps every witnessed type, including temporary test replacements. Raw errors are the registered residual after identity and ancestry checks.
3. **Real Runtime Types** removes only the specific injected type at an independently documented patched symbol. If other values were observed, the coordinate stays in the denominator. A mock-only coordinate leaves the denominator, even if its prediction happened to cover the mock. Unresolved cases, mock-valued callbacks and the stubbed dependency remain in this conservative stratum.

This is an observation-side sensitivity analysis. The two scores use the same solver output. No model calls, trace collection or reruns are needed to change the scoring stratum. Study A had already introduced a client obligation for function-local imports. It can lose precision even where tests make no changes. The solver has no blanket rule opening ordinary functions, imports or class members for these exceptions.

## Every Study A view

{status(a)}

Rows here count arm and project combinations. The views overlap, and repeated appearances of the same coordinate across arms do not represent independent failures. The [flag ledger](scale3_s6a_flag_details.csv) preserves every pre-identity flag, identity witness, residual and ancestry decision. It includes ordinary matches with a recorded mock so the denominator is checkable.

### Cases left after identity checking

{exceptions(issues)}

## All nine projects

The reference uses exactly Study A’s matched arms. B means unassisted analysis, P0 means static selection and L means cached model guidance. Production is scored after solving the full build. Library excludes test files during the solve. All files includes tests during solving and scoring. Patches counts coordinates whose last missing type was a verified injection.

{comparison(totals, 'All9')}

## Scale-3 detail

NoV disables the verifier. The −V arm enables its deterministic stage. P0 and L use different schedules and selections, so they cannot isolate the effect of verification on their own.

{comparison(totals, 'Scale3')}

## What happened to the prior errors?

Only **covered** is a successful retained closure that now contains all the observed values. **Opened** means the published claim was withdrawn. Its subset **Open and contains all** still names each observed type. The remainder require the unknown alternative or lack named coverage.

{movement(cases)}

## Evidence for the five test replacements

{patches(book)}

The pinned test, binding, import or capture, use site and observed mock type agree at each coordinate. Across {scans:,} pinned production files the check found no direct attribute assignments, deletions or literal reflective writes to the four symbol names. It also checked their original undecorated declarations. The package scan cannot exclude every dynamic alias. The captured data retain locations and event phases, without a per-event test identifier. This supports source-level attribution and does not establish which individual test generated each event.

A test patch to a class or function is a different event from a legitimate call that passes a mock as an argument. This distinction accounts for three additional mock-valued callbacks in the strict count. The dynamic class created from a stubbed dependency also stays in that count. There is no rule ignoring a type solely because its name includes `Mock`.

## All residual coordinates in the paired guided runs

The full column includes tests. A dash means no residual at that site in that build, or an inapplicable test-only coordinate. The [arm-level ledger](scale3_s6a_type_incidents.csv) retains individual predictions, observations, before and after missed sets, widths, and dispositions for the comparison arms.

{details(book, cases)}

### Source interpretation

{mechanisms(book)}

## Reproduction

* [Reference flag evidence](scale3_s2r_flag_evidence.json), [Study A flag evidence](scale3_s6a_flag_evidence.json) and [source pins, file hashes and trace evidence](scale3_type_provenance.json)
* [Reference flag ledger](scale3_s2r_flag_details.csv), [Study A flag ledger](scale3_s6a_flag_details.csv), [project denominators](scale3_s6a_strata.csv) and [pooled rates](scale3_s6a_strata_totals.csv)
* Run `python -m scripts.s3.study_provenance`, then `python -m scripts.s3.study_strata s2r`, `python -m scripts.s3.study_strata s6a` and `python -m scripts.s3.report_strata`. The first step validates the released evidence. A source rebuild additionally needs the original pinned trees and capture files. These steps read no holdout projects.
"""


def render(build):
    body = report()
    if build:
        FILE.write_text(body)
    assert FILE.read_text() == body
    print(FILE.name, len(body))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use [--build]")
    render(bool(sys.argv[1:]))
