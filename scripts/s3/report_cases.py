"""Publish the entire fixed reading sample, including abstentions and ties."""
from __future__ import annotations

from collections import Counter
import sys

from scripts.s3.case_notes import NOTES
from scripts.s3.examples import SAMPLE
from scripts.s3.report_inference import NAMES, table
from scripts.s3.report_primary import index, load
from scripts.v31.native_report import PUB
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import MODES, read

FILE = PUB / "SCALE3_CASES.md"


def intro(rows):
    assert len(rows) == 18 * 2
    a, b = ([v for v in rows if v["mode"] == m] for m in MODES)
    assert [r["request"] for r in a] == [r["request"] for r in b]
    assert len(set(r["request"] for r in rows)) == 18
    assert Counter(r["category"] for r in a) == {"seed": 6, "composite": 6, "role": 3, "other": 3}
    changed = sum(int(r["scope_exports_add"]) + int(r["scope_exports_drop"]) > 0 for r in rows)
    changed_exact = sum(int(r["scope_joint_add"]) + int(r["scope_joint_drop"]) > 0 for r in rows)
    return f"""# Scale-3 · Review of 18 preselected decisions

The [request lock](scale3_request_lock.json) fixed six cases per project before inference. Within each category we took the first request hashes in sorted order. Each project contributed two seed offers, two composite receiver questions, one role batch and one other contract. No case was replaced. These small counts diagnose behavior and cannot estimate prevalence.

I checked each submitted system instruction, shared directory, individual question and raw reply against the request, answer and decoded decision hashes. The system and directory use the registration's canonical JSON hashes. The reply uses a hash of the literal text. The first audit attempt compared the two hash encodings incorrectly. I corrected the checker before extracting the sample and verified all 18 without changing the journal.

For each decision I inspected the associated calls and scope effects in both independent builds. The eight arms are P0, L, NoV, −V, −O, −A, Uniform and Scan at K = 200. **{changed} of 36** case/build comparisons change the set of exported pairs in scope, and **{changed_exact}** change scope pairs with exact support. A changed scope can contain several affected sites. The choice at the highlighted expression cannot take credit for a whole-scope effect.

## Reading the records

Each request prefix identifies a private transcript. The public decision file preserves checked hashes and structured choices without serializing the original prompts or raw replies. The comparator is −O for seeds, −A for roles and −V for contracts. A claim entering the plan does not establish that the solver checked it. Built-ins can receive exact support without earning a project hit.

The table for each project shows the control and L in that order. Visits and eligible descriptors cover the associated scopes. Site hits require an aligned expression and observed target. A dash marks an expression without a project witness or a task without a single call site. Changes in ordinary and joint pairs are additions and losses relative to the named comparator."""


def link(row, field):
    return row["prior_"+field] + " → " + row["guided_"+field]


def delta(row, key):
    return "+" + row[key+"_add"] + " / −" + row[key+"_drop"]


def ledger(uid, data, lookup):
    title = "## " + NAMES[str(uid)]
    rows = []
    body = []
    for i, (record, note) in enumerate(zip(data, NOTES[uid], strict=True)):
        request, label, narrative = note
        assert record["ordinal"] == i and record["key"].startswith(request)
        body.append(f"**{i+1}. {label}** · " + "`" + request + "`" + "\n\n" + narrative)
        for m in MODES:
            r = lookup[str(uid), m, str(i)]
            assert r["request"] == record["key"]
            matched = link(r, "ordinary_matches") if int(r["observations"]) else "–"
            visits = link(r, "visited") + " / " + r["guided_eligible"]
            assert r["guided_eligible"] == r["prior_eligible"]
            state = link(r, "route") if r["category"] == "seed" else r["reason"]
            rows.append([i+1, m, r["base"], state, visits, matched, delta(r, "scope_exports"),
                         delta(r, "scope_joint")])
    head = ("Case", "Build", "Control", "Decision or route", "Visits / eligible", "Site hits", "Pairs", "Joint")
    return "\n\n".join((title, table(head, rows), *body))


def report():
    materials = read(SAMPLE)
    items = load("case_matched")
    lookup = index(items, "uid", "mode", "example")
    assert tuple(g["uid"] for g in materials) == PANEL == tuple(NOTES)
    sections = [intro(items)]
    sections.extend(ledger(g["uid"], g["examples"], lookup) for g in materials)
    sections.append("[Signed sample](scale3_examples.json) · [36 matched comparisons](scale3_case_matched.csv) · "
                    "[288 case and arm combinations](scale3_case_contrasts.csv) · "
                    "[Property verification](SCALE3_VERIFYGATE.md) · [Placement outcomes](SCALE3_OPENSEED.md)")
    return "\n\n".join(sections) + "\n"


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build or no arguments")
    content = report()
    if sys.argv[1:]:
        FILE.write_text(content)
    assert FILE.read_text() == content
    print(FILE.name, len(content))
