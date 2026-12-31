"""Render a self-contained M60 progress report from public measurements."""

from __future__ import annotations

import csv
import itertools
import json
import statistics
from collections import Counter
from pathlib import Path
from types import MappingProxyType

PUB = Path(__file__).resolve().parents[2] / "artifacts/v31/public"
OUT = PUB / "PYXIS_V3_1_FIXPOINT_PROGRESS_M60.md"
N = MappingProxyType({15: "PyJWT", 17: "DiskCache", 23: "Arrow", 28: "WTForms", 41: "Furl", 46: "Mezzanine"})
A = MappingProxyType({
    "prior": "M48 · replay",
    "B": "M50 · B",
    "H": "M50 · H",
    "S2": "M50 · S2",
    "O2": "M50 · replay",
    "split": "M57 · split",
})
SNAP = json.loads((PUB / "fixpoint_m60.json").read_text())


def display(x):
    if type(x) is int:
        return f"{x:,}"
    return str(x)


class Document:
    def __init__(self):
        self.parts = []

    def add(self, s):
        self.parts.append(s.strip() + "\n")

    def table(self, cols, rows):
        def line(items):
            return "| " + " | ".join(display(t).replace("|", "\\|") for t in items) + " |"

        cols = cols.split("|")
        lines = [line(cols), line([":---"] + ["---:"] * (len(cols) - 1))]
        for r in rows:
            assert len(cols) == len(r), (cols, r)
            lines.append(line(r))
        self.add("\n".join(lines))


def pct(a, b):
    return f"{100 * a / b:.2f}%" if b else "–"


def pool(kind, ids=N, **kw):
    rows = [r for r in SNAP[kind] if r["uid"] in ids and all(r[k] == v for k, v in kw.items())]
    assert len(rows) == len(ids), (kind, ids, kw, len(rows))
    return Counter(
        {k: sum(x[k] for x in rows) for k, v in rows[0].items() if type(v) in (int, float)}
    )


def cg(arm, ids=N, view="Production"):
    return pool("direct", ids, arm=arm, view=view)


def inc(label, ids=N, view="Production"):
    return pool("audit", ids, label=label + ".O2", view=view)


def select(d, keys):
    return [d[k] for k in keys.split()]


def read(name):
    with (PUB / name).open(newline="") as fp:
        return list(csv.DictReader(fp))


def signflip(values):
    choices = list(itertools.product((-1, 1), repeat=len(values)))
    n = sum(
        abs(sum(x * y for x, y in zip(signs, values, strict=True))) >= abs(sum(values))
        for signs in choices
    )
    return f"{n / len(choices):.4f}"

def headline(doc):
    a, b, c = cg("prior"), cg("split"), cg("O2")
    old, new = inc("Guarded"), inc("Native")
    assert select(b, "hits exact_hits exports n5_unsupported") == [878, 759, 2671, 3648]
    doc.add("""# Pyxis 3.1 research progress through Milestone 60

**31 December 2026 UTC · PythonStAn · Dev-6 · CPython 3.12.14**

**Keep the changes on the research branch and hold the 57-project run.** The new global solver finds 104 more witnessed production calls and 131 more exact-supported calls on the same six projects. The latest pilot also drops four Furl hits relative to the preceding native run. The solver reused the source choices recorded during the earlier DeepSeek campaign. A fresh model advantage under the integrated solver remains unmeasured.

The two most important numbers for the soundness decision are **716** and **10**. The current pilot closes 716 production coordinates, up from 669 after the earlier guard. Of the 60 specific coordinates that the guard reopened, ten have closed again. The difference comes from changes elsewhere in the set of closed predictions. The recovery gate remains open.""")
    stats = []
    for label, k in (
        ("Witnessed production hits", "hits"),
        ("Exact-supported hits", "exact_hits"),
        ("Direct exports", "exports"),
        ("Unwitnessed direct exports", "unsupported"),
        ("Five-hop destinations with witnessed paths", "n5_supported"),
        ("Unwitnessed five-hop destinations", "n5_unsupported"),
    ):
        stats.append(
            [label, a[k], c[k], b[k], f"{b[k] - a[k]:+,}", f"{100 * (b[k] / a[k] - 1):+.2f}%"]
        )
    for label, num, den in (
        ("Direct recall", "hits", "observed"),
        ("Direct witnessed share", "hits", "exports"),
        ("Five-hop endpoint share", "n5_matched_endpoints", "n5_predictions"),
        ("Five-hop witnessed-path share", "n5_supported", "n5_predictions"),
    ):
        rates = [100 * r[num] / r[den] for r in (a, c, b)]
        stats.append([label, *[f"{v:.2f}%" for v in rates], f"{rates[-1] - rates[0]:+.2f} pp", "–"])
    doc.table("Production metric|M48 replay|M50 replay|M57 split|M57 − M48|Relative", stats)
    doc.add("""The denominator is 1,412 unique production caller–callee pairs observed across six repositories. The direct improvement consists of 116 newly recovered pairs and 12 lost pairs. Unwitnessed direct exports grew by 13 even as their fraction fell. The five-hop improvement reflects 911 fewer unwitnessed destinations. Runtime witnesses are incomplete, so an unwitnessed prediction remains unclassified.

The milestone numbers in this document are Git history numbers. The charter’s five work packages begin with the governance changes at M49. M42–48 had already been used for evidence and earlier controls.""")
    assert old["closed"] == 669 and new["closed"] == 716



def comparisons(doc):
    doc.add("""## 1. How to read the experiments

Each project has four M50 runs and one M57 pilot. The 30 current runs have settled global publications, zero global budget exhaustions and zero local slices. The comparison also uses six archived M48 control outputs. The full source trees include tests. The production view removes an edge when either endpoint belongs to test code. The all-files view keeps both endpoints. Neither is an independently rebuilt library-only tree.

- **M48 replay** used the earlier global solver, the receiver-binding intervention and recorded DeepSeek choices. It is the historical point of comparison.
- **M50 B** runs the native global base. **H** adds static routed seeds. **S2** uses the recorded first-ranked static source selection. **M50 replay** uses recorded DeepSeek selections with the same native engine.
- **M57 split** reuses that source policy with the opt-in fixpoint plan, versioned provenance contexts, structural verification and the receiver proof. Each solver determines which open anchors are available. Equal decision tables do not guarantee equal admissions.
- The two M50 selectors are the cleanest available comparison of earlier selection policies. The new Pyxis-0 with inheritance tie resolution, the live Pyxis-LLM and the collapsed controls have a separate evaluation pending.""")
    for view in ("Production", "All"):
        doc.add(
            "### "
            + ("Production endpoints" if view == "Production" else "All files, including tests")
        )
        rows = []
        for arm, name in A.items():
            r = cg(arm, N, view)
            rows.append(
                [
                    name,
                    *select(r, "observed hits exact_hits exports unsupported"),
                    pct(r["hits"], r["observed"]),
                    pct(r["hits"], r["exports"]),
                    f"{r['exports'] / r['hits']:.3f}",
                ]
            )
        doc.table(
            "Run|Observed|Hits|Exact hits|Exports|Unwitnessed|Recall|Witnessed share|Exports per hit",
            rows,
        )
    doc.add("""**What the comparison establishes.** M50 replay beats S2 by 14 witnessed production pairs while exporting 36 fewer pairs. Their exact-supported hits tie at 759. H also reaches 759. The gain from 628 to 759 is shared across these native treatments. It cannot be credited to a new model request or to a fresh verification contract.

M57 versus M50 replay loses four production hits and removes 12 unwitnessed direct exports. Across all files the pilot loses 15 hits and five exact hits. The two changes deserve separate investigation. M50 and M57 differ in several solver features, so the effect of the provenance bit alone still needs an isolated ablation.""")



def production(doc):
    doc.add("## 2. Where production recall moved")
    rows = []
    for uid, name in N.items():
        views = [cg(a, [uid]) for a in A]
        r = views[-1]
        rows.append(
            [
                name,
                r["observed"],
                *[q["hits"] for q in views],
                r["gained"],
                r["lost"],
                f"{r['hits'] - views[0]['hits']:+d}",
                pct(r["hits"], r["observed"]),
            ]
        )
    doc.table("Project|Observed|M48|B|H|S2|M50 replay|M57|New|Lost|Net|M57 recall", rows)
    rows = []
    for uid, name in N.items():
        a, b = cg("prior", [uid]), cg("split", [uid])
        rows.append(
            [
                name,
                a["exact_hits"],
                b["exact_hits"],
                *select(b, "exports unsupported"),
                f"{b['unsupported'] - a['unsupported']:+d}",
                pct(b["hits"], b["exports"]),
                f"{b['exports'] / b['hits']:.3f}",
            ]
        )
    doc.table(
        "Project|Old exact hits|M57 exact hits|M57 exports|Unwitnessed|Δ unwitnessed|Witnessed share|Exports per hit",
        rows,
    )
    doc.add("""**Mezzanine adds 54 net hits**, just over half the aggregate gain. DiskCache adds 25, Arrow 17 and Furl 11. PyJWT is unchanged. WTForms loses three despite gaining one exact-supported hit. In the transition from M50 replay to M57, all four net losses come from Furl.

### Sensitivity to the project mix""")



def cohorts(doc):
    rows = []
    for title, ids in (
        ("All six", list(N)),
        ("Without Arrow", [u for u in N if u != 23]),
        ("Without Mezzanine", [u for u in N if u != 46]),
        ("Original anchors", [23, 41, 46]),
        ("Other three", [15, 17, 28]),
    ):
        a, b = cg("prior", ids), cg("split", ids)
        rows.append(
            [
                title,
                b["observed"],
                a["hits"],
                b["hits"],
                b["hits"] - a["hits"],
                b["exact_hits"] - a["exact_hits"],
                pct(b["hits"], b["observed"]),
                pct(b["hits"], b["exports"]),
                b["n5_unsupported"] - a["n5_unsupported"],
            ]
        )
    doc.table(
        "Subset|Observed|Old hits|M57 hits|Δ hits|Δ exact|M57 recall|Direct share|Δ unwitnessed N5",
        rows,
    )
    delta = [cg("split", [u])["hits"] - cg("prior", [u])["hits"] for u in N]
    macro = lambda arm: statistics.mean(
        100 * cg(arm, [u])["hits"] / cg(arm, [u])["observed"] for u in N
    )
    loo = [sum(delta) - v for v in delta]
    doc.add(
        f"""The equal-project mean recall moves from {macro("prior"):.2f}% to {macro("split"):.2f}%. Four projects improve, one ties and one falls. The median change is {statistics.median(delta):+.1f} hits per project. Leaving out any one project gives a gain of {min(loo)} to {max(loo)} hits. A two-sided exact sign-flip check on the sum of the six paired hit differences gives p = {signflip(delta)} across 64 assignments. This is descriptive, with no adjustment for exploratory comparisons. The six projects are development data. No held-out generalization claim follows."""
    )



def reach(doc):
    doc.add("""## 3. Longer paths and the cost of extra edges

Each observed caller is a starting point. We traverse up to the indicated depth, then exclude the caller itself and its already observed one-hop destinations from both answer sets. Counts are distinct start–destination pairs. A destination match requires an endpoint in the observed graph. A stricter supported path requires that every edge on some predicted path was observed. An exact-supported path additionally requires exact support for each of those edges. These are graph paths assembled from finite traces, without a claim that the entire path ran in one stack.""")
    rows = []
    for depth in (3, 5):
        k = "n" + str(depth) + "_"
        for arm, name in A.items():
            r = cg(arm)
            items = [
                r[k + s]
                for s in (
                    "reference",
                    "predictions",
                    "matched_endpoints",
                    "supported",
                    "exact_supported",
                    "unsupported",
                )
            ]
            ref, n, match, s, _, _ = items
            rows.append([f"{depth} · {name}", *items, pct(match, n), pct(s, n), pct(s, ref)])
    doc.table(
        "Depth · run|Observed|Predicted|Matched|Supported|Exact path|Unwitnessed|Endpoint share|Supported share|Supported recall",
        rows,
    )



def paths(doc):
    rows = []
    for uid, name in N.items():
        a, b, c = [cg(arm, [uid]) for arm in ("prior", "O2", "split")]
        rows.append(
            [
                name,
                a["n5_unsupported"],
                b["n5_unsupported"],
                c["n5_unsupported"],
                f"{c['n5_unsupported'] - a['n5_unsupported']:+d}",
                *select(c, "n5_supported n5_predictions"),
                pct(c["n5_matched_endpoints"], c["n5_predictions"]),
                pct(c["n5_supported"], c["n5_predictions"]),
            ]
        )
    doc.table(
        "Production|Old unwitnessed|M50|M57|Δ vs old|M57 supported|M57 predicted|Endpoint share|Supported share",
        rows,
    )
    doc.add("""The aggregate hides an exception. Mezzanine adds 430 unwitnessed destinations over the historical run. DiskCache removes 668 and Arrow removes 381. Moving from M50 to M57 cuts 83 unwitnessed destinations, 75 of them in Mezzanine, at the cost of three supported destinations. This is a reason to inspect the actual changed paths before attributing the improvement to any one mechanism.

### All-files five-hop comparison""")
    data = []
    for arm, name in A.items():
        r = cg(arm, N, "All")
        data.append(
            [
                name,
                *select(
                    r,
                    "n5_reference n5_predictions n5_matched_endpoints n5_supported n5_exact_supported n5_unsupported",
                ),
                pct(r["n5_supported"], r["n5_predictions"]),
            ]
        )
    doc.table("Run|Observed|Predicted|Matched|Supported|Exact path|Unwitnessed|Supported share", data)
