"""Public statistical report of the first disjoint routing pilot."""

from __future__ import annotations

import itertools
import sys
from collections import Counter
from statistics import median

from scripts.s3 import agile_frontier_results as score, agile_spending as spending

PUB = score.PUB
REPORT = PUB / "SCALE3_AGILE_FRONTIER_RESULTS.md"
NAMES = dict(
    model="DeepSeek",
    allocate="Allocate",
    static="Static",
    original="Original",
    hash="Hash",
    scatter="Scatter",
    producer="Producer",
    all="All",
    first="First",
)
RANK = ("model", "allocate", "static", "original", "hash", "scatter", "first", "producer", "all")


def pct(n, d):
    return f"{100 * n / d:.2f}%" if d else "—"


def flip(deltas):
    nonzero = [abs(x) for x in deltas if x]
    obs = abs(sum(deltas))
    space = list(itertools.product((-1, 1), repeat=len(nonzero)))
    equally = sum(
        abs(sum(a * b for a, b in zip(signs, nonzero, strict=True))) >= obs for signs in space
    )
    return equally, len(space)


def row(*seq):
    return "| " + " | ".join(map(str, seq)) + " |"


def block(names, items):
    return "\n".join(
        [row(*names.split("|")), row(*(["---"] * len(names.split("|")))), *(row(*r) for r in items)]
    )


def balance(projects, key):
    delta = [t[key]["net"] for t in projects]
    a, b = flip(delta)
    others = [sum(delta) - v for v in delta]
    return [
        NAMES[key],
        sum(v > 0 for v in delta),
        delta.count(0),
        sum(v < 0 for v in delta),
        f"{min(others):+d} to {max(others):+d}",
        f"{a}/{b} ({a / b:.4f})",
    ]


def graph(totals, rows, cost):
    t = {r["panel"]: {z["policy"]: z for z in totals if z["panel"] == r["panel"]} for r in totals}
    all9 = t["All9"]
    g = all9["model"]
    a = all9["allocate"]
    s = all9["static"]
    allopts = all9["all"]
    uids = score.m.bank.UIDS
    projects = [t[f"p{u}"] for u in uids]
    assert len(rows) == len(cost) and sum(r["model"]["picks"] for r in projects) == g["picks"]
    assert sum(r["model"]["observed"] for r in projects) == g["observed"]
    prior = spending.check(3)
    ledger = score.f.meter.read(score.v.SPEC)

    def total(name):
        return sum(int(r[name]) for r in cost)

    completed = sum(c["status"] == "ok" for c in cost)
    valid = total("valid")
    output = sorted(int(c["output"]) for c in cost)
    nonempty = sum(int(c["picked"]) > 0 for c in cost)
    candidates = sum(q["size"] for q in ledger["requests"])
    over = sum(r["bill"]["cpu"] for r in ledger["sources"])
    setup = sum(r["bill"]["setup"] for r in ledger["sources"])
    attempts = Counter()
    for r in ledger["sources"]:
        attempts.update(r["bill"]["search"])
    checks = sum(n for k, n in attempts.items() if k.endswith("_checks"))
    admitted = sum(n for k, n in attempts.items() if k.endswith("_confirmed"))
    main = block(
        "Policy|Sites used|Picks|Pairs|Hits|Aligned|Witnessed share|Model only|Other only|Net",
        (
            (
                NAMES[k],
                p["used"],
                p["picks"],
                p["pairs"],
                p["observed"],
                p["aligned"],
                pct(p["observed"], p["pairs"]),
                p["model_only"],
                p["control_only"],
                f"{p['net']:+d}",
            )
            for k in RANK
            for p in [all9[k]]
        ),
    )
    panels = ["Dev6", "Scale3", *(f"p{u}" for u in uids)]

    def by(which):
        return block(
            "Panel|Menus|Available hits|Model picks|Model hits|Aligned|Allocate "
            "picks|Allocate hits|Static hits|First hits",
            (
                (
                    k,
                    r["menus"],
                    p["all"]["observed"],
                    r["picks"],
                    r["observed"],
                    r["aligned"],
                    p["allocate"]["picks"],
                    p["allocate"]["observed"],
                    p["static"]["observed"],
                    p["first"]["observed"],
                )
                for k in which
                for p in [t[k]]
                for r in [p["model"]]
            ),
        )

    signs = block(
        "Control|Won|Tied|Lost|Net excluding one project|Two-sided fraction",
        (
            balance(projects, k)
            for k in ("allocate", "static", "original", "hash", "scatter", "first")
        ),
    )
    quota = block(
        "Requests|Complete|Valid|Abstained|Input tokens|Output tokens|Reasoning|Median "
        "output|Max output",
        [
            (
                len(rows),
                completed,
                valid,
                valid - nonempty,
                total("input"),
                total("output"),
                total("reasoning"),
                median(output),
                max(output),
            )
        ],
    )
    return (
        "# Study D · Which calls deserve a check?\n"
        "\n"
        f"**DeepSeek nominated {g['observed']} of {allopts['observed']} "
        "observed production pairs.** A static allocation with the "
        f"same {g['picks']} checks in total, matched per project, nominated "
        f"{a['observed']}. Static ranking at the same sites chosen "
        f"by the model nominated {s['observed']}.\n"
        "\n"
        "The main difference comes from deciding where to spend checks. "
        f"On the matched project budgets, DeepSeek gained {a['model_only']} "
        f"observed pairs and gave up {a['control_only']}. When the "
        "static ranker inherited the model's decisions about where "
        "to abstain and how many targets to inspect, the corresponding "
        f"counts were {s['model_only']} and {s['control_only']}.\n"
        "\n"
        "These are **nominations** in a screened development sample. "
        "All options passed an isolated structural check. A fresh "
        "native run is needed to establish export gains. No admission "
        "here establishes a new Exact or Joint result. The experiment "
        "leaves the 48 blind projects untouched.\n"
        "\n"
        "## Matched controls\n"
        "\n"
        f"{main}\n"
        "\n"
        "A pair is a distinct project, caller and destination. A "
        "hit requires an observed production pair outside the prior "
        "coverage. Aligned hits also have the selected expression "
        "in the original-position audit. The witnessed share is a "
        "lower bound on supported use in the available traces. A "
        "missing observation is not evidence that a call is impossible.\n"
        "\n"
        "The [frozen protocol](SCALE3_AGILE_FRONTIER_PLAN.md) defines "
        "nine arms. Allocate and Scatter match the number of nominations "
        "per project and can move them between sites. Static, Original "
        "and Hash inherit the model's decision count at each site. "
        "First spends one check everywhere. The Producer subset uses "
        "only origins the model described as connected. All counts "
        "every eligible alternative.\n"
        "\n"
        "## Project and operation breakdown\n"
        "\n"
        f"{by(panels)}\n"
        "\n"
        f"{by(['method', 'attribute', 'subscript', 'one', 'multi'])}\n"
        "\n"
        "The last two rows divide sites into singleton and multi-option "
        "menus. Summing hits across operation or menu types can double "
        "count destinations. Project totals are disjoint.\n"
        "\n"
        "## Concentration and sensitivity\n"
        "\n"
        f"{signs}\n"
        "\n"
        "Each comparison uses paired project differences in hits. "
        "Wins and losses are from the model's perspective. The two-sided "
        "fraction enumerates every sign assignment on nonzero project "
        "differences and counts absolute sums at least as extreme "
        "as observed. The leave-one-out range removes each of the "
        "nine projects once. These descriptive checks cannot validate "
        "generalization. Several projects offer no observed residual "
        "choices, and these projects informed development.\n"
        "\n"
        "## Coverage, cost and limitations\n"
        "\n"
        f"The full eligibility census made {checks:,} isolated checks "
        f"and confirmed {admitted:,} candidates before deduplication. "
        f"This consumed {over / 1e9:.3f} CPU seconds after {setup / 1e9:.3f} "
        "seconds of snapshot setup. It excludes upstream solves and "
        "earlier receiver replays. A claim of end-to-end speedup "
        "would also require those costs, prompt construction and "
        "fresh solver work.\n"
        "\n"
        f"The sample contained {candidates:,} choices across {len(rows)} "
        f"operations. DeepSeek used {pct(g['picks'], candidates)} "
        f"of the candidate checks and recovered {pct(g['observed'], allopts['observed'])} "
        f"of the available observed pairs. {nonempty} menus received "
        "at least one nomination.\n"
        "\n"
        f"{quota}\n"
        "\n"
        f"The provider charge estimate was ${total('estimate') / 1e9:.6f}. "
        f"The conservative charge was ${total('peak') / 1e9:.6f}. "
        "The reviewed cumulative total including prior reservations "
        f"was ${prior['inclusive']}, leaving ${prior['headroom']} "
        "under the $200 cap. Usage is from real DeepSeek replies. "
        "No output content or reasoning text appears here.\n"
        "\n"
        "## Reproduction\n"
        "\n"
        "The [request commitments](scale3_agile_frontier.json), [paired "
        "choices and outcomes](scale3_agile_frontier_record.json), "
        "[tables](scale3_agile_frontier_totals.csv), "
        "[per-call ledger](scale3_agile_frontier_cost.csv) "
        "and [cost review](scale3_agile_review_3.json) are sufficient "
        "to check these totals. Run `python -m scripts.s3.report_agile_frontier` "
        "in a clean checkout. Rebuilding source eligibility and auditing "
        "provider provenance also require the original private inputs.\n"
    )


def main(save=False):
    totals, cost, rows = score.tables(False)
    text = graph(totals, rows, cost)
    if save and not REPORT.exists():
        REPORT.write_text(text)
    assert REPORT.read_text() == text
    print(len(rows), len(totals), len(cost))


if __name__ == "__main__":
    assert __debug__ and sys.argv[1:] in ([], ["--build"])
    main(len(sys.argv) > 1)
