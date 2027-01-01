"""Report the completed three-project contract comparison without any solver or keys."""

from __future__ import annotations

import sys
from collections import Counter

from scripts.s3 import agile_contracts as a
from scripts.s3.report_agile_routed import PROJECT, block, fmt
from scripts.v31.s3_tables import emit, read

P = a.v.P
OUT = P / "SCALE3_AGILE_CONTRACT_RESULTS.md"
FIELDS = (
    "labels",
    "exported",
    "exported_hits",
    "joint",
    "joint_hits",
    "exact_hits",
    "closed",
    "raw_flags",
    "residual",
    "false_silences",
    "dead",
    "first",
    "second",
    "total",
    "physical_nested",
    "refused",
    "accepted",
    "property_candidates_attempted",
    "registry_attempt",
    "direct_attempts",
    "registry_derived",
    "registry_refused",
    "physical_chain_attempt",
    "contract_ns",
    "registry_ns",
    "solver_ns",
    "cpu_ns",
    "property_ns",
    "physical_ns",
    "direct_ns",
    "owners",
    *(f"{k}_{side}_only" for k in a.METRICS for side in ("guided", "other")),
)


def combine(rows):
    for mode in ("full", "library"):
        for arm in a.BRANCHES:
            series = [r for r in rows if r["mode"] == mode and r["policy"] == arm]
            assert [r["uid"] for r in series] == list(a.SUBJECTS)
            yield dict(mode=mode, policy=arm, **{k: sum(r[k] for r in series) for k in FIELDS})


def cpu(row, name):
    return f"{row[name + '_ns'] / 1e9:,.3f}"


def observed(r):
    return (
        r["mode"],
        r["policy"],
        r["labels"],
        r["exported"],
        r["exported_hits"],
        fmt(r["exported_hits"], r["labels"]),
        fmt(r["exported_hits"], r["exported"]),
        r["exact_hits"],
        r["joint_hits"],
        r["joint"],
        r["closed"],
        r["raw_flags"],
        r["residual"],
        r["false_silences"],
        r["dead"],
    )


def expenses(r):
    return (
        r["mode"],
        r["policy"],
        r["first"],
        r["second"],
        r["physical_nested"],
        r["registry_attempt"],
        r["direct_attempts"],
        r["total"],
        r["owners"],
        *(cpu(r, n) for n in ("property", "registry", "contract", "solver", "cpu")),
    )


def comparison(r):
    return (
        r["mode"],
        r["policy"],
        *(r[key] for k in ("exported", "joint") for key in (k + "_guided_only", k + "_other_only")),
        r["total"],
        cpu(r, "contract"),
        cpu(r, "solver"),
    )


def safety(cells):
    out = []
    for row in cells:
        cases = row["arms"]
        for key in ("-V", "Scan"):
            out.append(
                (
                    PROJECT[row["uid"]],
                    row["mode"],
                    key,
                    *(
                        "same" if cases[key][test] == cases["L"][test] else "changed"
                        for test in ("exported", "joint", "exact", "closures", "audit", "refused")
                    ),
                )
            )
    return out


def owner_records(data):
    changes = list(a.changes(data))
    assert len(changes) == 19
    assert all(r["control"] == "-V" and r["mode"] == "full" and r["sign"] == "+" for r in changes)
    assert all(r["after"] for r in changes)
    assert len({(r["uid"], r["pair"]) for r in changes}) == len(changes)
    assert all(r["owners"] == r["exact_aligned"] for r in changes)
    return changes


def provenance(data):
    seen = owner_records(data)
    rows = []
    for project in sorted({r["uid"] for r in seen}):
        found = [r for r in seen if r["uid"] == project]
        for family in sorted({r["families"] for r in found}):
            t = [r for r in found if r["families"] == family]
            cnt = Counter()
            for r in t:
                for k in (
                    "owners",
                    "exact_aligned",
                    "client_steps",
                    "no_client",
                    "unmapped_steps",
                    "before",
                    "initializer",
                ):
                    cnt[k] += r[k]
            rows.append(
                (
                    PROJECT[project],
                    family or "No direct owner",
                    len(t),
                    cnt["before"],
                    cnt["initializer"],
                    cnt["owners"],
                    cnt["exact_aligned"],
                    cnt["client_steps"],
                    cnt["no_client"],
                    cnt["unmapped_steps"],
                )
            )
    return rows


def tradeoffs(panels):
    d = {(r["mode"], r["policy"]): r for r in panels}
    for m in ("full", "library"):
        x, y = d[m, "L"], d[m, "Scan"]
        assert all(x[k] == y[k] for k in ("exported_hits", "joint_hits", "exact_hits"))
        assert all(y[f"{k}_{side}_only"] == 0 for k in a.METRICS for side in ("guided", "other"))
        yield (
            m,
            y["total"] - x["total"],
            fmt(y["total"] - x["total"], y["total"]),
            *(f"{(x[k + '_ns'] - y[k + '_ns']) / 1e9:+.3f}" for k in ("contract", "solver", "cpu")),
        )


def text(data, rows, panels):
    changes = owner_records(data)
    n = sum(r["owners"] > 0 for r in changes)
    clients = sum(r["client_steps"] > 0 for r in changes)
    clean = sum(r["no_client"] > 0 for r in changes)
    both = sum(bool(r["client_steps"] and r["no_client"]) for r in changes)
    against = [r for r in panels if r["policy"] == "-V"]
    assert [
        (
            r["exported_guided_only"],
            r["exported_other_only"],
            r["joint_guided_only"],
            r["joint_other_only"],
        )
        for r in against
    ] == [(2, 0, 19, 0), (0, 0, 0, 0)]
    assert all(r[k] == 0 for r in rows for k in ("false_silences", "raw_flags", "residual", "dead"))
    return (
        "\n\n".join(
            [
                "# VerifyGate · Which native proofs survive without clients?",
                "**Study D · Completed S6R comparison on Arrow, Lektor and Furl**",
                "Both directed verification and static enumeration added "
                "**19 observed Joint pairs and two observed exports** over "
                "the shared control in full builds. Neither lost an observed "
                "pair. Both methods produced the same witnessed sets across "
                "all six comparisons. In the three library-only builds neither "
                "found a further observed pair. The measurable benefit of "
                "direction in this experiment is the reduction in checks.",
                "The complete 18 solves extend the [previous 10-cell "
                "checkpoint](SCALE3_AGILE_RESEARCH_ROADMAP.md). "
                "All ten original receipts and cost records have been checked "
                "again. All projects were previously used during development. "
                "These three contain 1,786 observed production pairs. Solver "
                "budgets, role assignments, seed choices and the supplemental "
                "receiver questions were held fixed within each build. No "
                "new inference was used.",
                "## Observed production calls",
                block(
                    "Build|Arm|Labels|Exports|Hits|Recall|Witnessed share|Exact "
                    "hits|Joint hits|Joint total|Closed|Raw flags|Residual|False silences|Dead",
                    [observed(r) for r in panels],
                ),
                "The control -V keeps the shared positive receiver pass, "
                "deterministic Stage 1 and direct constructor check. L adds "
                "directed field and registry checks. Scan replaces directed "
                "search with static enumeration in the same verifier. The "
                "[engine and launcher](scale3_agile_variants.json) fix the "
                "treatment definitions. L and Scan share the upstream decisions. "
                "This comparison isolates search in the contract stage.",
                "An observed export needs a matching caller and target. "
                "Exact requires a native Exact export. Joint requires matching "
                "raw and exported Exact records on the same line. One pair "
                "is counted once within each project. Witnessed share divides "
                "observed hits by all production exports. Incomplete traces "
                "prevent a true precision estimate.",
                "### Paired changes",
                block(
                    "Project|Build|Control|Export gain|Loss|Joint gain|Loss|"
                    "Control checks|Contract s|Solver s",
                    [(PROJECT[r["uid"]], *comparison(r)) for r in rows if r["policy"] != "L"],
                ),
                "Gains and losses compare L with the named control. CPU "
                "columns in this table describe that control. The library "
                "runs exclude the test clients from the solver. They retain "
                "the same observed production targets for evaluation.",
                "## What supported the new Joint pairs?",
                block(
                    "Project|Family|Pairs|Already exported|Initializer|Owners|"
                    "Matched spans|Client step|Production steps|Unmapped",
                    provenance(data),
                ),
                f"Of the 19 Joint gains, {n} have a direct verifier owner. "
                f"{clients} have an owned proof with at least one client-side "
                f"prerequisite and {clean} have a proof whose recorded prerequisite "
                f"statements are all in production. The overlap is {both}. "
                "An owner can support several expressions for one pair. "
                "The table counts owners in its final five columns. Unmapped "
                "counts owners with at least one prerequisite lacking a "
                "source position.",
                "A direct owner connects a current verified dispatch to "
                "its concrete statement and target. Matched spans further "
                "require the independent trace to agree on all four coordinates. "
                "The other gains are downstream changes without a direct "
                "terminal owner. They are credited in the native totals "
                "only. Recorded production steps do not establish that an "
                "input allocation exists in a library-only build. A change "
                "between builds may also reflect a change in reachability "
                "or inputs.",
                "## Search and CPU",
                block(
                    "Build|Arm|Stage 1|Extension|Physical within extension|"
                    "Registry|Direct|Checks|Owners|Property s|Registry s|"
                    "Contract s|Solver s|Process s",
                    [expenses(r) for r in panels],
                ),
                "Checks count outer property, registry and direct attempts. "
                "Stage 1 and Extension partition property attempts. The "
                "nested physical check can occur inside an earlier check "
                "and is shown separately. All times are process CPU seconds. "
                "The component timings overlap their parents. The number "
                "of visits can vary after a new proof. Each arm used the "
                "deterministic limit on each visit.",
                block(
                    "Build|Checks saved by L|Fraction saved|Δ contract s|Δ solver s|Δ process s",
                    list(tradeoffs(panels)),
                ),
                "Each time difference is L minus Scan. These are single "
                "runs, with other analyses sharing the machine. A reduction "
                "in contract work alone cannot establish end-to-end acceleration.",
                "## Safety and set identity",
                block(
                    "Project|Build|Control|Exports|Joint|Exact|Closed coordinates|"
                    "Type audit|Negative record",
                    safety(data["cells"]),
                ),
                "Comparisons in this table include unobserved production "
                "pairs. Negative record denotes the complete recorded exclusion "
                "structure. The false-silence count is checked separately. "
                "The full and library groups each have zero raw closed-type "
                "flags, residual violations, false silences and dead exits. "
                "Blind-48 remains sealed.",
                "## Reproduction",
                "[All cells](scale3_agile_contract_runs.csv) · "
                "[Aggregates](scale3_agile_contract_groups.csv) "
                "· [Native gains](scale3_agile_contract_gains.csv) · [Anonymized "
                "records](scale3_agile_contracts.json)",
                "The public checks replay commitments, cost accounting and "
                "arithmetic. Fresh raw and expression joins require the "
                "original private solver inputs and receipts.",
                "```sh\npython -m scripts.s3.agile_contracts --check\npython "
                "-m scripts.s3.report_agile_contracts --check\n```",
            ]
        )
        + "\n"
    )


def build(write):
    data = read(a.LOCK)
    rows = a.verify(data, a.design())
    results = list(combine(rows))
    emit("agile_contract_groups", results, write)
    report = text(data, rows, results)
    if write:
        OUT.write_text(report)
    assert report == OUT.read_text()
    print(report.splitlines()[4])


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in (["--build"], ["--check"]):
        raise SystemExit("Use --build or --check")
    build(sys.argv[1] == "--build")
