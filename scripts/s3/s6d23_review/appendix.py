"""Reproduce the full S6D23 statistical supplement from validated local tables."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from scripts.s3.s6d23_review import (
    account,
    common as c,
    performance,
    review,
    sensitivity,
    support,
    tally as t,
)

INTRO = """# VerifyGate on All-9 · Statistical supplement

**Pyxis v3.1 · S6D23 · 2 January 2027 UTC**

This comparison covers nine previously used development projects. Each build has 12 arms and
108 cells. The verified release contains 216 solves, 90 private lineage digests and 342
matched arm comparisons. The blind projects were kept separate. The registered matrix used
cached proposals and required zero new model calls.

Full analyzes the source with its tests. Library uses external entry points without the test
tree. Both main views score production pairs. The final diagnostic includes test code in Full.
Never add the build totals together.

A hit is a distinct exported caller and target pair seen in the recorded executions. Recall
divides hits by observed pairs. Witnessed Share divides hits by all exports. Trace coverage
affects both measures. Unwitnessed exports are not necessarily errors. Exact in the tables
denotes client Exact unless specified. Joint requires matching native and client Exact
provenance at the same caller, target and line before projection to pairs.

## Arms

| Arm | Role in the comparison |
| --- | --- |
| B | Unassisted native baseline and shared roster |
| P0 | Deterministic Pyxis-0 on the shared engine |
| NoV | Guided seeds and scheduling, verification disabled |
| -V | Guided seeds and scheduling, deterministic verification |
| Allocate | Independent mask-free static allocation at the same nominal family budgets as L |
| L | Guided allocation and verification using cached proposals |
| ProofScan | L with exhaustive registered property and module-alias proof search |
| OpenScan | L with an additional isolated exhaustive open sweep |
| Scan | Coupled exhaustive proof and open search under guided seeds and scheduling |
| StaticScan | Exhaustive control with Allocate seeds and scheduling |
| C0, CL | Single-layer safety controls matched to P0 and L |

All percentages use ratios of summed counts within a build unless specified. Differences in
rates use percentage points (pp). The dash indicates an undefined rate. Differences are
computed before rounding."""


def render(bundle, tables, stress, outputs, stamp):
    assert re.fullmatch("[0-9a-f]{64}", stamp)
    stats, _ = sensitivity.compute(bundle["counts"])
    builds = [t.Build(m, tables, outputs, stats, stress) for m in c.MODES]
    full = builds[0]
    sections = [INTRO, performance.gates(builds)]
    for b in builds:
        sections.extend(performance.section(b))
        sections.extend(support.panels(b))
        sections.extend(account.workload(b))
        sections.extend(account.risks(b))
    sections.extend(
        [
            "## Full including tests",
            f"This diagnostic uses {t.number(full.summary(view='All')['labels'])} observed "
            "pairs. Test drivers may supply the path to a production pair. "
            "These counts do not replace the production denominators.",
            performance.outcomes(full, "All"),
            account.safety(full, "All"),
            account.silence(full, "All"),
            "## Verification",
            "The public replay checks counts, recorded hashes for matched inputs, "
            "budget identities, sensitivity arithmetic and the manifest. The private collection "
            "step checks raw pair identities. Replaying solves requires development sources "
            "and private selections.",
            "From the published repository root, use Python 3.12 with assertions enabled.",
            "```sh\npython -Bm scripts.s3.s6d23_review.review\n"
            "python -Bm scripts.s3.s6d23_review.appendix report.md\n"
            "python -Bm scripts.s3.s6d23_review.dashboard dashboard.html\n```",
            f"Matrix seal `{c.SEAL}`\n\nEngine digest `{c.ENGINE}`\n\nManifest digest `{stamp}`",
        ]
    )
    data = "\n\n".join(sections) + "\n"
    assert not any(z in data for z in ("None", "NaN", "nan%", "-0.00%"))
    return data.encode("utf-8")


def build(folder):
    records = review.results(folder)
    return render(*records, c.sha(folder / "manifest.json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=review.DIRECTORY)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    c.write_once(args.output, build(args.directory))
    print(args.output, c.sha(args.output))


if __name__ == "__main__":
    main()
