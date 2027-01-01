"""Reproduce the two inference reports exclusively from immutable receipts."""
from __future__ import annotations

import sys

from scripts.s3 import feedback_ledger, feedback_plan, live_ledger, live_limits
from scripts.s3.report_inference import NAMES, table
from scripts.s3.report_primary import index, load
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import UIDS, read


def dollars(x):
    return f"${int(x)/1e9:.6f}"


def pct(n, d):
    n, d = int(n), int(d)
    assert 0 <= n <= d
    return f"{n:,}/{d:,} ({100*n/d:.2f}%)" if d else "—"


def ratio(r, k, d):
    if r[k] == "":
        return "—"
    return pct(r[k],r[d])


def ms(r, prefix):
    return f"{int(r[prefix])/1000:.2f}"


def usage(data, order):
    headers = ("Condition", "Calls", "Stop", "Length", "Other", "Text", "Valid", "Nominated",
               "Output p50 / p95 / max", "Seconds p50 / p95", "Peak USD")
    lines = []
    for name, r in order:
        value = data[r]
        tokens = " / ".join(f"{int(value[k]):,}" for k in ("out_p50","out_p95","out_p100"))
        elapsed = " / ".join(ms(value,k) for k in ("ms_p50","ms_p95"))
        lines.append((name, *(value[k] for k in (
            "requests","stop","length","other_finish","nonempty","typed","nominated")),
                      tokens, elapsed, dollars(value["peak"])))
    return table(headers, lines)


def matches(data, methods, scope="all"):
    headers = ("Policy", "Submitted", "Names", "Observed submissions", "Matched / observed",
               "Matched / submitted with evidence", "Supported names / assessed", "Top 1 / in menu")
    rows = []
    for method in methods:
        r = data["All",scope,method]
        rows.append((method, r["chosen"], r["nominations"],r["chosen_seen"],
                     ratio(r,"any_hit","witnessed"),ratio(r,"any_hit","chosen_seen"),
                     ratio(r,"target_hits","assessed_nominations"), ratio(r,"first_in_menu","eligible")))
    return table(headers, rows)


def rank(data, methods):
    header = ("Policy · multiple choices", "Starts at index 0", "Agrees with Bind1", "Wrong #1 subset",
              "Attempted", "First hit / all hard cases", "Any hit / all hard cases")
    rows = []
    for method in methods:
        r = data["All","ambiguous",method]
        rows.append((method, ratio(r,"chose_index0","ordered"),ratio(r,"agreement","comparable"),
                     r["wrong1_in20"], r["wrong1_attempted"], ratio(r,"wrong1_first","wrong1_in20"),
                     ratio(r,"wrong1_any","wrong1_in20")))
    return table(header,rows)


def by_project(data, meter, primary, previous):
    head = ("Project", "Menus", "Calls", "Length", "Cost", "Observed", "In list",
            previous, "Bind1", "Bind4", primary, "Top 1", "Any hit / submitted with evidence")
    out = []
    for key in (*map(str, UIDS), "Dev6", "Scale3", "All"):
        if (key,"all",primary) not in data:
            continue
        row = data[key,"all",primary]
        bill = meter.get((key, "all", primary))
        out.append((NAMES[key],row["sites"],bill["requests"] if bill else 0,
                    bill["length"] if bill else 0, dollars(bill["peak"] if bill else 0),
                    row["witnessed"],row["eligible"], *(data[key,"all",k]["any_hit"]
                    for k in (previous, "Bind1", "Bind4", primary)), row["top1_hit"],
                    ratio(row,"any_hit","chosen_seen")))
    return table(head, out)


def differences(data, methods):
    head = ("Scope", "Before → after", "Changed sets", "New", "Withdrawn", "Hits",
            "Retained", "Gained", "Lost", "Net", "New / lost targets")
    rows = []
    for scope, a, b in methods:
        r = data["All", scope, a, b]
        shift = int(r["gain"])-int(r["loss"])
        rows.append((scope, f"{a} → {b}",r["changed"],r["added"],r["withdrawn"],
                     r["before_hit"] + " → " + r["after_hit"], r["both"], r["gain"], r["loss"],
                     f"{shift:+d}", r["gained_targets"]+" / "+r["lost_targets"]))
    return table(head, rows)


def first(choices, changes, costs):
    totals = read(live_ledger.SUMMARY)
    site = choices["All","all","First"]
    bill = costs["All","all","First"]
    cut, seen = costs["All","cut","First"], choices["All","cut","First"]
    old = choices["All","all","S3"]
    assert int(site["sites"]) == int(bill["requests"]) == 1070
    assert int(bill["length"]) == int(cut["requests"])
    assert int(old["any_hit"]) == 268 and int(site["witnessed"]) == 292
    assert int(site["eligible"]) == 279
    methods = ["S3","Menu1","Bind1","Bind4","First"]
    entered = [("all","S3","First"), ("all","Bind1","First"),
               ("ambiguous","Menu1","First"), ("ambiguous","S3","First"), ("cut","S3","First")]
    order = [(a,("All",a,"First")) for a in ("all","singleton","ambiguous","2-4","5-9","10+","cut")]
    return f"""# Study C · First-turn evidence and the 6,144-token ceiling

The original live treatment used DeepSeek Flash with high reasoning effort at all **1,070** frozen property expressions. The model returned {bill['stop']} normal completions. **{bill['length']}** reached the output limit ({100*int(bill['length'])/1070:.2f}%). Of these, {bill['reasoning_only']} used the entire completion on reasoning and returned no text. We counted every cutoff as an abstention and retained the original receipts.

The resulting choices match a witnessed method at **{ratio(site,'any_hit','witnessed')}** expressions, compared with **{ratio(old,'any_hit','witnessed')}** for the earlier S3 suggestions. Of the cutoffs, {seen['witnessed']} had a recorded target and {seen['eligible']} had at least one such method in the offered list. That gives an upper bound of **{seen['eligible']}** extra expression matches from fixing only the truncated calls. Each additional dispatch still requires native proof and comparison with the graph without that proof.

## Why a small JSON object can run out of tokens

Input tokens and output tokens have separate roles. The output allowance covers internal reasoning as well as the final answer. A limit on the size of the requested JSON does not reserve space for it. The provider's finish field and token counters allow this check without collecting hidden reasoning. The cutoffs consumed {int(cut['output']):,} output tokens and {dollars(cut['peak'])} in peak charges including input. This was {100*int(cut['peak'])/int(bill['peak']):.2f}% of the first-turn task cost.

{usage(costs,order)}

Rows overlap. Valid means a parsed, in-grammar response and includes explicit abstentions. Nominated means that a nonempty list survived validation. Latencies are elapsed seconds per attempt, using nearest-rank percentiles. All counts in the table exclude the synthetic smoke check. The 6,144-token ceiling was a study choice. The [separate limit experiment](SCALE3_OUTPUT_LIMIT_AMENDMENT.md) fixes the retry population and message content, tests 32,768 output tokens and a direct-response control, and keeps these results intact.

## What the proposals recover

{matches(choices,methods)}

* **S3** contains the original, unordered proposal sets. The new lists cover {site['eligible']} of {site['witnessed']} observed expressions and {site['eligible_targets']} of {site['targets']} distinct expression–target observations. {old['outside']} prior proposed names fall outside the revised menus. S3 used a different prompt and candidate representation. A difference between S3 and First combines those effects and the new reasoning treatment.
* **Menu1** takes the first method from the fixed hash order. **Bind1** first removes incompatible ordinary calls, prefers compatible over unknown bindings, then favors directly mentioned constructors by frequency and breaks ties by menu order. **Bind4** takes up to four of these. None read an observation. **First** uses only the validated answer, in the returned order.
* A site matches if any submitted name occurs in the passing-phase observations at that exact expression. An unobserved alternative can still be legal. The observed fraction of proposed names is descriptive. The 778 expressions without a recorded method have no correctness label. The 13 observed sites with no offered match remain in the 292-site denominator.
* Top 1 includes abstentions as misses on the in-menu subset. Prior S3 member hashes have no contractual order. The full and library views use the same expression witnesses. We count each question once.

### Agreement and recovery

{rank(choices,["Menu1","Bind1","First"])}

Only menus with at least two candidates enter this table. Agreement counts nonempty first choices when Bind1 also returned a candidate. The hard subset requires a Bind1 first choice that has no observed support and a witnessed alternative among the first 20 presented names. The order is fixed for each host and method. These descriptive counts cannot separate position bias from shared static evidence.

{differences(changes,entered)}

New and withdrawn count transitions between empty and nonempty sets. Gains and losses count matched expressions. A multi-target expression can retain a match while gaining or losing individual targets.

### Development projects

{by_project(choices,costs,'First','S3')}

## Cost and preservation

The [journal](scale3_c_live_cost.csv) includes one synthetic smoke check. Across {totals['attempts']:,} calls there were {totals['input']:,} input tokens, {totals['cached']:,} cache hits and {totals['output']:,} completion tokens, including {totals['reasoning']:,} reasoning tokens. The estimated cost was USD {totals['estimated_usd']} with a conservative peak bound of USD {totals['peak_usd']}. Combining that bound with USD {totals['prior']} for previous calls and reserve leaves **USD {totals['left_usd']}** of the USD 200 cap at this checkpoint. These figures use the [published token prices](https://api-docs.deepseek.com/quick_start/pricing). Provider billing may differ.

[Original live design](SCALE3_LIVE_EXTENSION.md) · [Ordered lists](scale3_c_live_proposals.json) · [Matching counts](scale3_c_live_choices.csv) · [Pairwise changes](scale3_c_live_changes.csv) · [Latency and cost](scale3_c_live_usage.csv) · [Accounting proof](scale3_c_live_accounting.json) · [Second-turn plan](scale3_c_review_plan.json)

This report ends at proposal quality. The same-engine solves measure which verified directions survive, reach export and supply a new observed target. All 48 remaining projects stay outside this evaluation.
"""


def dialogue(choices, changes, costs):
    totals = read(feedback_ledger.SUMMARY)
    initial = costs["All","cut","First"]
    growth = costs["All","cut","long"]
    direct = costs["All","cut","compact"]
    check = costs["All","all","Dialogue"]
    extra = read(feedback_plan.SYNTAX)
    prompts = read(feedback_plan.batch.PLAN)
    cut = choices["All","cut","First"]
    c1, c2 = [choices["All","all",stage] for stage in ("First","Dialogue")]
    assert int(check["requests"]) == totals["reviewed"] == 627
    assert len(prompts["diagnostic"]) == 2*int(initial["requests"])
    assert int(initial["requests"]) == int(growth["requests"]) == int(direct["requests"])
    assert int(growth["peak"]) == totals["diagnostics"]["long_peak"]
    assert int(direct["peak"]) == totals["diagnostics"]["compact_peak"]
    assert not int(direct["reasoning"]) and int(check["peak"]) + int(growth["peak"])+int(direct["peak"]) == (
        totals["peak"] - read(live_ledger.SUMMARY)["peak"])
    methods = ["S3","Menu1","Bind1","Bind4","First","Dialogue"]
    syntax = flag_groups(extra["counts"])
    by_cut = [(method,("All","cut",method)) for method in ("First","long","compact")]
    by_turn = [(name, ("All",scope,method)) for name,scope,method in [
        ("First, all","all","First"),("First, multiple","ambiguous","First"),
        ("Feedback, multiple","ambiguous","Dialogue"),("Feedback, 2–4","2-4","Dialogue"),
        ("Feedback, 5–9","5-9","Dialogue"),("Feedback, 10+","10+","Dialogue")]
        if ("All",scope,method) in costs]
    changes_list = [("all","First","Dialogue"), ("ambiguous","S3","Dialogue"),
                    ("ambiguous","Bind1","Dialogue"), ("ambiguous","Bind4","Dialogue"),
                    ("cut","First","Dialogue"), ("uncut","First","Dialogue")]
    def detail(k):
        return choices["All","cut",k]
    return f"""# Study C · Does more reasoning space help?

DeepSeek Flash stopped normally on **{ratio(growth,"stop","requests")}** of the identical-prompt 32,768-token reruns after the original 6,144-token cutoff. The direct JSON control stopped normally on **{ratio(direct,"stop","requests")}**. Among the {cut['witnessed']} cutoffs with recorded targets, the long condition matched **{ratio(detail('long'),'any_hit','witnessed')}** and the compact condition matched **{ratio(detail('compact'),'any_hit','witnessed')}**. Neither diagnostic replaced any prediction in the solver.

The distinct feedback experiment changed witnessed coverage from **{ratio(c1,'any_hit','witnessed')}** to **{ratio(c2,'any_hit','witnessed')}**. It revised {totals['changed']} of 627 ordered lists. **{ratio(check,'length','requests')}** feedback completions reached the higher limit. These are nomination outcomes. Only the registered solver comparisons can establish marginal verified call support.

## 1 · Isolate truncation on the original questions

{usage(costs,by_cut)}

Each row covers the same {initial['requests']} questions. Inputs, available method names, decoding and zero temperature were fixed. First and long both enabled high-effort reasoning. Compact disabled reasoning with a 512-token output allowance. Of the original cutoffs, {initial['reasoning_only']} returned no answer after spending the entire limit on reasoning. The long run delivered {growth['stop_above6144']} normal completions longer than the previous cap, out of {growth['stop']} normal completions. Its remaining length failures number {growth['length']}. Cold or cached inputs are billed at their respective rates.

{matches(choices,["S3","Menu1","Bind1","Bind4","First","long","compact"],"cut")}

{differences(changes,[("cut","First","long"),("cut","First","compact"),("cut","compact","long")])}

The cohort is deliberately selected on prior failure. A fresh sample may stop earlier even under the old limit. Completions that actually exceeded 6,144 tokens show that the extra room was used. The paired counts describe the hard subset only. At most {cut['eligible']} original failures could produce a witnessed match using the offered names. Empty and malformed answers count as abstentions. A returned list with no observable expression is unassessed.

{live_limits.section(table, pct)}

## 2 · One additional dialogue turn

The [feedback design](SCALE3_DIALOGUE.md) provided a normalized first answer and an index-based grammar. The static checker tested {syntax['total']:,} method signatures. {syntax['compatible']:,} matched ordinary binding, {syntax['reject']:,} contradicted it and {syntax['unknown']:,} remained uncertain because of decorators or argument unpacking. It removed {totals.get('eliminated',0)} proposed branches that contradicted ordinary binding. A bindable signature alone supplies no evidence of data flow.

{usage(costs,by_turn)}

There were **627** new feedback calls. The 443 one-choice sites retained their original decisions and cost nothing on this turn. The first answers could be empty. In that case the second question received an empty normalized hypothesis. The revised policy changes feedback, context, decoding grammar, budget and local filtering together. These effects cannot be separated by this comparison.

{matches(choices, methods)}

{rank(choices,["Menu1","Bind1","First","Dialogue"])}

See the [first-turn report](SCALE3_C_LIVE_FIRST.md) for the controls, ranking and denominators. Agreement uses nonempty ordered choices among multiple-candidate sites. The hard subset requires an observed alternative among the first 20 menu entries and a Bind1 first choice absent from the observations. A miss here does not establish semantic impossibility. There is no deployment claim based on the passing-phase trace.

### Paired changes

{differences(changes,changes_list)}

Set changes ignore ordering. The {totals['changed']} revised ordered lists include order-only changes. The feedback treatment made {totals.get('added',0)} empty lists nonempty and withdrew {totals.get('withdrawn',0)} lists.

### Project breakdown

{by_project(choices,costs,"Dialogue","First")}

The policy columns include all questions. The calls and charges cover only the second turn. The full and library builds use the same list. Each attempt is charged once.

{interpretation(choices, changes, costs)}

## 3 · Inclusive budget and evidence

The cost of the larger-limit diagnostic was {dollars(growth['peak'])}, direct JSON was {dollars(direct['peak'])} and feedback was {dollars(check['peak'])} at peak rates. The cumulative Study C supplement comprises {totals['attempts']:,} attempts including the synthetic smoke check, {totals['input']:,} input tokens and {totals['output']:,} completion tokens. Of the latter, {totals['reasoning']:,} were reasoning tokens. The time-band estimate is USD {totals['estimate_usd']} and the peak bound is USD {totals['peak_usd']}. Including USD {totals['prior']} for past use and the unresolved historical reserve gives **USD {totals['inclusive_usd']}** against the single USD 200 ceiling. Available under that accounting is **USD {totals['left_usd']}**. This is an internal upper bound.

[Limit amendment](SCALE3_OUTPUT_LIMIT_AMENDMENT.md) · [Signed plan](scale3_c_review_plan.json) · [Request costs](scale3_c_review_cost.csv) · [Answer commitments](scale3_c_review_proposals.json) · [Account](scale3_c_review_accounting.json) · [Choices and denominators](scale3_c_dialogue_choices.csv) · [Paired changes](scale3_c_dialogue_changes.csv) · [Transport strata](scale3_c_dialogue_usage.csv)

All evaluation evidence comes from the previously authorized nine projects. No suggestion can override a native safety or promotion condition. The 48 blind projects remain sealed.
"""


def interpretation(choices, changes, costs):
    voted, broad = (choices["All","all",k] for k in ("Dialogue","Bind4"))
    pair = changes["All","all","Bind4","Dialogue"]
    groups = [changes[g,"all","Bind4","Dialogue"] for g in ("Dev6","Scale3")]
    cut, rest = (changes["All",k,"First","Dialogue"] for k in ("cut","uncut"))
    gain = lambda d: int(d["gain"]) - int(d["loss"])
    assert gain(pair) == sum(map(gain,groups))
    saved = 100*(1-int(voted["nominations"])/int(broad["nominations"]))
    check = costs["All","all","Dialogue"]
    missing = int(voted["witnessed"]) - int(voted["eligible"])
    outside = int(voted["eligible"]) - int(voted["any_hit"])
    return f"""### What changed in the comparison?

* **Length.** The original cutoff group accounts for {gain(cut):+d} net matched expressions. On all other questions the second turn gained {rest['gain']} and lost {rest['loss']}. A total of {check['stop_above6144']} feedback replies exceeded the original 6,144-token limit. There is no measured net gain in matched coverage from revising already complete answers.
* **Selection.** Against Bind4, Dialogue gained {pair['gain']} and lost {pair['loss']} expressions. The net differences were {gain(groups[0]):+d} on Dev-6 and {gain(groups[1]):+d} on Scale-3. Across both panels the model nominated {int(voted['nominations']):,} names versus {int(broad['nominations']):,} for Bind4, a reduction of {saved:.2f}%. Native candidate checks, proof work and total solver CPU remain separate measurements.
* **Remaining headroom.** Of the expressions without a match, {missing} lacked any witnessed target in the menu and {outside} had at least one. An observed method name is only a proposal. A valid proof still needs a receiver and a compatible, grounded call path."""


def flag_groups(values):
    return dict(total=sum(values.values()), compatible=values["compatible"],
                reject=sum(n for k,n in values.items() if k.startswith("reject:")),
                unknown=sum(n for k,n in values.items() if k.startswith("unknown:")))


def run(build=False, complete=True):
    prefix = "c_dialogue" if complete else "c_live"
    tables = [index(load(prefix+"_"+name),"panel","scope",*fields)
              for name, fields in (("choices",("method",)),("changes",("before","after")),("usage",("method",)))]
    template = dialogue if complete else first
    dest = PUB/("SCALE3_C_DIALOGUE_RESULTS.md" if complete else "SCALE3_C_LIVE_FIRST.md")
    text = template(*tables)
    if build:
        dest.write_text(text)
    assert dest.read_text() == text
    print(dest.name, len(text))


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or args not in ([],["--build"],["--first"],["--first","--build"]):
        raise ValueError("Use [--first] [--build]")
    run("--build" in args,"--first" not in args)
