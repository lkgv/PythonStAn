"""Publish reproducible pilot contrasts on paired native support and costs."""

from __future__ import annotations

import sys
from collections import Counter

from scripts.s3 import agile_panel as p, report_agile_native as n
from scripts.v31.s3_tables import read

P = p.v.P
OUT = P / "SCALE3_AGILE_INTEGRATION.md"
PROD = "Production"
TAG = {
    "C": "Study C",
    "s6t": "Guided",
    "s6tm": "Matched",
    "s6ta": "Allocate",
    "s6ts": "Source",
    "s6tb": "Earlier",
    "s6vlg": "Split guided",
    "s6vlm": "Split matched",
    "s6vln": "Split skip",
    "s6tlg": "Stack guided",
    "s6tlm": "Stack matched",
    "s6tln": "Stack skip",
    "s6pml": "Pilot matched",
    "s6pl": "Pilot guided",
}
ORDER = ("C", "s6tb", "s6tm", "s6ta", "s6ts", "s6t")
LIB = ("C", "s6pml", "s6pl", "s6tln", "s6tlm", "s6tlg", "s6vln", "s6vlm", "s6vlg")


def names(k):
    return TAG.get(k, k)


def table(headers, rows):
    return "\n".join(
        "| " + " | ".join(map(str, r)) + " |" for r in (headers, ["---"] * len(headers), *rows)
    )


def summary(group, arms, view=PROD):
    for arm in arms:
        r = n.tally(group, arm, view)
        q = r["exported_hits"]
        c = n.cost(group, arm)
        yield (
            names(arm),
            f"{q}/{r['labels']}",
            r["exported"],
            f"{q / r['labels']:.2%}",
            f"{q / r['exported']:.2%}",
            r["exact_hits"],
            r["joint_hits"],
            f"{c['run'] / 1e9:.2f}",
        )


def grades(group, arms, view=PROD):
    cols = ["Arm", "Hits", "Exports", "Recall", "Witnessed share", "Exact", "Joint", "CPU s"]
    return table(cols, summary(group, arms, view))


def contrasts(group, first, second, metric="exported", view=PROD):
    gain = set()
    lost = set()
    for r in group:
        x, y = (r["treatments"][k]["views"][view] for k in (first, second))
        g, misses = p.paired(x, y, metric)
        gain.update((r["project"], i) for i in g)
        lost.update((r["project"], i) for i in misses)
    return gain, lost


def match(group, first, second):
    gain, lost = contrasts(group, first, second)

    def support(selected, k):
        index = {r["project"]: r["treatments"][k]["views"][PROD]["delta"] for r in group}
        return sum("same" in index[u].get(i, {}).get("expression", ()) for u, i in selected)

    joint = contrasts(group, first, second, "joint")
    return (
        names(first),
        names(second),
        len(gain),
        len(lost),
        len(gain) - len(lost),
        support(gain, second),
        support(lost, first),
        len(joint[0]),
        len(joint[1]),
    )


def work(group, arm):
    t = n.cost(group, arm)
    return (
        names(arm),
        sum(g["treatments"][arm]["offers"] and sum(g["treatments"][arm]["offers"]) for g in group),
        t["directions"],
        t["checks_requested"],
        t["checks"],
        t["access_checks"],
        t["binding_failed"],
        t["events"],
        f"{t['cpu_ns'] / 1e9:.3f}",
        t["solver_limit"] + t["exhausted"],
    )


def audit(group, arms):
    for arm in arms:
        r = n.tally(group, arm, PROD)
        assert r["false_silences"] == r["residual"] == r["dead"] == 0
        assert n.cost(group, arm)["solver_limit"] == 0


def repair(lib):
    gap, lost = contrasts(lib, "s6pl", "s6pml")
    assert len(gap) == 17 and not lost
    assert not any(contrasts(lib, "s6vlm", "s6vlg"))
    counts = {}
    for key in ("s6tlg", "s6vln", "s6vlg"):
        gained, _ = contrasts(lib, "s6pl", key)
        rows = lib[0]["treatments"][key]["views"][PROD]["delta"]
        entries = [rows[i] for u, i in gap & gained]
        assert all("same" in v["expression"] for v in entries)
        counts[key] = len(entries)
    assert counts == {"s6tlg": 13, "s6vln": 17, "s6vlg": 17}
    check = lib[0]["treatments"]["s6vlg"]["views"][PROD]["delta"]
    assert sum("lexical" in check[i]["first"] for u, i in gap) == 13
    assert sum("setter_body" in check[i]["first"] for u, i in gap) == 4
    assert sum("getter_body" in check[i]["first"] for u, i in gap) == 3


def report(t, lib, pilot):
    for rows, arms in [(t, ORDER), (lib, LIB), (pilot, ("C", "Guided", "Matched"))]:
        audit(rows, arms)
    repair(lib)
    assert match(t, "s6tm", "s6t")[2:5] == (17, 6, 11)
    assert match(t, "s6ts", "s6t")[2:5] == (4, 2, 2)
    assert len({n.tally(t, a, PROD)["joint_hits"] for a in ORDER}) == 1
    earlier = [(i, "s6t") for i in ORDER[:-1]]

    def totals(project):
        return "/".join(str(n.tally([project], arm, PROD)["exported_hits"]) for arm in ORDER)

    c = Counter(p.v.CASES)
    summary0 = table(
        [
            "From",
            "To",
            "Gained",
            "Lost",
            "Net",
            "Span gained",
            "Span lost",
            "Joint gained",
            "Joint lost",
        ],
        [match(t, *c) for c in earlier],
    )
    summary1 = table(
        [
            "Arm",
            "Offered",
            "Directed",
            "Requested checks",
            "Base checks",
            "Access checks",
            "Base bind failures",
            "Events",
            "Local CPU s",
            "Limits",
        ],
        [work(t, k) for k in ORDER[1:]],
    )
    return f"""# VerifyGate turns more nominations into exported calls on two projects

**Pyxis 3.1 · Study D · S6D14 · Development evidence, 1 January 2027**

Across PyJWT and WTForms, the guided solver matched **268 of 352** witnessed production pairs.
It gained **17 and lost 6** against matched static selection, while exporting four fewer pairs
overall. The strongest alternative, replacing only the final ranker with a source rule, matched
**266**. The narrow difference is consistent across both projects. **All six arms tied at 115
Joint hits.** The gain in coverage came from open evidence.

The independent Furl library experiment also recovered all 17 earlier missing hits. A run
without extra target advice recovered those same 17. This is a solver improvement shared by both
selectors.

## Full build with production-only scoring

{grades(t, ORDER)}

K stays at 200. Every treatment starts with Study C's guided selections, role decisions and
original questions. Matched replaces all three additional routing stages with deterministic
choices. Earlier keeps guided receiver and family decisions and omits the residual stage.
Allocate keeps those two guided decisions and redistributes the residual quota across the
project by source priority. Source uses the same residual sites and widths as Guided, then
chooses by source. Guided adds the model's residual decisions. The controls isolate a marginal
contribution within a shared system. They do not compare two end-to-end systems with and without
any model use.

The row order above gives PyJWT **{totals(t[0])}** hits and WTForms **{totals(t[1])}**. The
final guided ranker gained one net hit per project over Source. With two projects,
leave-one-project-out totals are both +1. The two-sided paired sign-flip tail is 2/4. This
exploratory result offers limited evidence about new projects.

### Exact paired changes

{summary0}

Hits count unique project, caller and target combinations present in the trace reference. The
span columns require an auxiliary witness at the original expression with its source line and
provenance also exported. They count a subset of the corresponding gained or lost endpoints. An
Exact hit has exact client support. Joint further requires the matching raw exact record on the
same line. A model suggestion cannot provide that proof. The fraction of exports witnessed in
the test corpus is a proxy for graph size and precision because the corpus is incomplete.

### Search cost

{summary1}

Offered counts target names across the three extra stages. Counters for the original transfer,
access stage and the retained event table differ after filtering, reuse and repeated visits.
Equal offers can yield different work. Local CPU covers the supplemental pass. Total process CPU
includes the solver. These are single shared-machine runs. The evidence does not support a
speedup claim. No fresh inference cost was incurred by replaying these directions. The
historical requests are costed in their own ledgers.

### Including client and test files

{grades(t, ORDER, "All")}

## Independent library build

The first library pilot used the same three projects as the [full-build
pilot](SCALE3_AGILE_NATIVE_PILOT.md). Removing clients changes solver evidence and eligibility.
The full-build scores and library scores must be compared separately.

{grades(pilot, ("C", "Matched", "Guided"))}

Guided minus Matched was +2 in PyJWT, +18 in Lektor and -17 in Furl. The small net masks a large
project-specific loss. The Furl follow-up below compares additional passes in this same library
mode.

{grades(lib, LIB)}

The shared stack with guided targets restored 13 of the 17 missing pairs via lexical evidence.
Distinguishing getter and setter bodies restored the remaining four. All 17 had
original-expression support and a matching export. Of the last four, three have paths from both
accessor actions and one from the setter alone. Their pair identities are counted once. No
advice was needed to restore these 17. The split guided and matched runs recovered identical
witnessed endpoints, with **323 versus 332** exports. Skipping the extra targets produced 225
hits. The build still had 88 Joint hits under each supplemental policy.

## Soundness, scope and reproduction

All production comparisons retained the same closed type coordinates, closed call sites,
singleton flags and type audit as their Study C control. No new real type violation, dead exit,
budget exhaustion or false silence was found. In library mode each original pilot arm still has
four raw flags in PyJWT. The [type audit](SCALE3_TYPE_FORENSICS.md) distinguishes its external
subclass from mock replacement. These flags remain in the raw totals. No test replacements,
trace clues or outcome-based rankings were used in the solver.

The [variant record](scale3_agile_variants.json) restores four development engines over the
signed Study C and receiver snapshots, their collectors, tests and the resource locks for
**{sum(c.values())} planned solves**. Here we report ten integrated runs, six accessor runs and
the separate six-run library pilot with their existing controls. Other plans remain
independently scored. No holdout project or microbenchmark was tuned.

- [Full-build data](scale3_agile_panel_integrated_totals.csv),
[differences](scale3_agile_panel_integrated_deltas.csv),
[costs](scale3_agile_panel_integrated_costs.csv)
- [Library pilot](scale3_agile_native_pilot_library_totals.csv), [paired accessor
results](scale3_agile_panel_accessors_totals.csv), [accessor
costs](scale3_agile_panel_accessors_costs.csv)
- [Research paths](SCALE3_AGILE_RESEARCH_ROADMAP.md), [scoring and reconstruction
code](../../../scripts/s3/agile_panel.py)

Run the following commands at the repository root. The public checks reconstruct code, verify
identities and reconcile the reported counts. End-to-end replay also needs the private inputs
and original receipts.

```sh
python -m scripts.s3.agile_variants --check
python -m scripts.s3.agile_library
python -m scripts.s3.agile_panel integrated
python -m scripts.s3.agile_panel accessors
python -m scripts.s3.report_agile_panel
```
"""


def main(write):
    pp = p.agile_library.verify()
    p.a.tables(pp, False, library=True)
    rs = []
    for name in ("integrated", "accessors"):
        data = p.verify(read(p.named(name)))
        p.tables(data, False)
        rs.append(data["panels"])
    text = report(*rs, pp["panels"])
    if write:
        OUT.write_text(text)
    assert OUT.read_text() == text
    print(text.splitlines()[4])


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use [--build]")
    main(len(sys.argv) > 1)
