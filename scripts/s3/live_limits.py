"""Paired diagnostics among the original 6,144-token length stops.

Reads one-way identifiers and metering only. Leave-one-project-out ranges
show dependence on the sampled clusters. They are not confidence intervals.
"""
from collections import Counter

from scripts.s3 import live_outcomes as outcomes


def paired(rows, first, second, hard=False):
    stats = Counter()
    for r in rows:
        a, b = (outcomes.one(r, method) for method in (first, second))
        if not (a["wrong1_in20"] if hard else a["eligible"]):
            continue
        old, new = a["first_in_menu"], b["first_in_menu"]
        stats.update(dict(n=1, a=old, b=new, both=old and new, gained=new and not old,
                          lost=old and not new, neither=not new and not old))
    assert stats["n"] == sum(stats[k] for k in ("gained", "lost", "both", "neither"))
    assert stats["gained"] - stats["lost"] == stats["b"] - stats["a"]
    return stats


def sensitivity(rows, first, second, hard=False):
    cases = {r["uid"] for r in rows if outcomes.one(r,first)["wrong1_in20" if hard else "eligible"]}
    values = []
    for uid in cases:
        stats = paired([r for r in rows if r["uid"] != uid], first, second, hard)
        if stats["n"]:
            values.append(100*(stats["b"] - stats["a"])/stats["n"])
    return len(cases), (f"{min(values):+.1f} to {max(values):+.1f} pp" if values else "—")


def section(table, pct):
    data = outcomes.records()
    cut = [r for r in data if r["failed"]]
    growth = outcomes.transport(cut, "long")
    direct = outcomes.transport(cut, "compact")
    layers = (("6,144",6144), ("8,192",8192), ("16,384",16384), ("24,576",24576), ("32,768",32768))
    costs, steps = [], []
    for label, k in layers:
        fit = [r for r in cut if r["trials"]["long"][0]["finish"] == "stop"
               and int(r["trials"]["long"][0]["output"]) <= k]
        valid = [r for r in fit if r["trials"]["long"][1] in outcomes.DECIDED]
        hit = sum(outcomes.one(r,"long")["first_in_menu"] for r in valid)
        costs.append((label, len(fit),len(valid),hit))
    assert costs[-1][1] == growth["stop"]
    for cohort, proto, subset in (("Cutoffs","compact",cut), ("Cutoffs","Bind1",cut),
                                  ("All menus","Bind1",data), ("All menus","First",data)):
        target = "long" if subset is cut else "Dialogue"
        for hard in (False,True):
            stats = paired(subset,proto,target,hard)
            projects, bounds = sensitivity(subset,proto,target,hard)
            steps.append((cohort + (" · hard" if hard else ""), proto+" → "+target, projects,
                          pct(stats["a"],stats["n"]), pct(stats["b"],stats["n"]),
                          stats["both"], stats["gained"], stats["lost"], stats["neither"], bounds))
    cost_ratio = growth["peak"]/direct["peak"]
    latency_ratio = growth["ms_p50"]/direct["ms_p50"]
    return f"""### How much headroom did the reruns use?

{table(("Output at most", "Completed", "Valid decisions", "Observed first choices"), costs)}

These are cumulative counts of the observed long replies that fit each size. They do not predict the response to a new, lower limit. The compact control was cheaper and faster. Long used {cost_ratio:.1f} times the peak cost and {latency_ratio:.1f} times the median latency. A 32,768 ceiling provides room for the measured tail while charging only for billed tokens. For this experiment a length stop remains an abstention, without automatic retries.

### Which first choices changed?

{table(("Population", "Policy", "Projects", "Before", "After", "Both", "Gains", "Losses", "Neither", "Omit one project"), steps)}

The denominator includes every site with a recorded target in its menu, including abstentions. Hard cases have an unobserved Bind1 first choice and an observed alternative in the first 20. The last column shows how the change in percentage points varies when excluding each contributing project in turn. This is a sensitivity check. Sites may share callers, classes and test fixtures. The small selected cohort cannot establish generalization or a causal effect of thinking. Dialogue also changes the prompt, grammar, filtering and budget."""
