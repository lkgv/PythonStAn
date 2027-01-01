"""Separate the selector's addressable pairs from the verifier's realized effect."""
import sys

from scripts.s3.report_inference import table, NAMES
from scripts.s3.report_live import pct
from scripts.s3.report_primary import index, load
from scripts.s3.trial_opportunity import METHODS
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import UIDS

FILE = PUB/"SCALE3_PAIR_OPPORTUNITIES.md"


def main_table(data, mode, panel="All9"):
    rows = []
    for method in METHODS:
        if method in ("First","Dialogue"):
            choices = ("top1","all")
        else:
            choices = ("all",)
        for stage in choices:
            r = data[mode,panel,method,stage]
            e, j = int(r["missing_export"]), int(r["missing_joint"])
            for name in ("missing_export","missing_joint"):
                assert int(r[name+"_known"]) <= int(r[name+"_with_site"]) <= int(r[name])
            assert e <= j <= int(r["distinct"]) <= int(r["matched_targets"])
            density = "—" if method in ("Available","Observed") else f"{100*e/int(r['names']):.2f}"
            rows.append((method + (" · #1" if stage == "top1" else ""),
                         *(r[k] for k in ("names","matched_expressions","matched_targets","distinct")),
                         e, int(r["missing_export_known"]), j, int(r["missing_joint_known"]), density))
    return table(("Choice","Names","Expressions","Targets","Unique pairs","Export gaps",
                  "Known site","Joint gaps","Known site","Export gaps / 100 names"), rows)


def cuts(data, changes, mode):
    out = []
    for key in (*("p"+str(uid) for uid in UIDS),"Scale3","Dev6","All9"):
        name = NAMES[key.removeprefix("p")] if key != "All9" else "All-9"
        r = data[mode,key,"Dialogue","all"]
        shown = ("Observed","Available","Bind1","Bind4","S3","First","Dialogue")
        vals = [int(data[mode,key,m,"all"]["missing_export"]) for m in shown]
        both, menu, _, four, original, _, result = vals
        assert result <= menu <= both and results_ok(r)
        a = changes[mode,key,"S3","all"]
        b = changes[mode,key,"Bind4","all"]
        def pair(c,ref):
            gain, loss = (int(c["missing_export_"+kind]) for kind in ("gains","losses"))
            assert gain - loss == int(c["missing_export_net"]) == result - ref
            return f"+{gain} / −{loss}"
        out.append((name,*vals,pair(a,original),pair(b,four),r["missing_joint"]))
    return table(("Panel","Observed","Menu","Bind1","Bind4","S3","First","Dialogue",
                  "vs S3","vs Bind4","Joint · Dialogue"), out)


def results_ok(row):
    return all(int(row[k]) == int(row[k+"_with_site"]) for k in ("missing_export","missing_joint"))


def render():
    data = index(load("live_opportunities"),"mode","panel","method","scope")
    shifts = index(load("live_opportunity_changes"),"mode","panel","before","scope")
    assert len(data) == 288 and len(shifts) == 168
    def counts(m):
        return {k:int(v) for k,v in data["full","All9",m,"all"].items() if v.isdigit()}
    old, now, static, menu, ceiling = map(counts, ("S3","Dialogue","Bind4","Available","Observed"))
    e = now["missing_export"]
    known = now["missing_export_known"]
    remaining = ceiling["missing_export"] - e
    absent = ceiling["missing_export"] - menu["missing_export"]
    missed = menu["missing_export"] - e
    gain = e - static["missing_export"]
    savings = 100*(1-now["names"]/static["names"])
    assert old["missing_export"] == 91 and old["missing_joint"] == 184
    return f"""# Which missing pairs did DeepSeek actually identify?

**Dialogue nominated a trace-supported target for {pct(e,menu['missing_export'])} of the distinct missing exports available in the production menus.** The cached S3 suggestions covered {old['missing_export']} and Bind4 covered {static['missing_export']}. Dialogue identified {gain} more missing pairs than Bind4 with {savings:.2f}% fewer names. This is a property of the selector. The native verifier can still reject any of these paths.

The reference here is the **original S2R −V** run at K = 200. The analysis is retrospective, after sealing all new votes. A gap means that a recorded caller–callee pair is absent in that reference. The columns count opportunities for direct recovery. They give no credit for an emitted edge, a solver speedup or a closed prediction. The Study C and D evaluations have their own within-study controls.

## 1 · Production observations, full build

{main_table(data,"full")}

**Where the signal goes.** Dialogue named {now['names']:,} targets across all inputs. The passing traces confirm at least one name at {now['matched_expressions']} expressions and confirm {now['matched_targets']} individual expression–target associations. Deduplicating caller–callee pairs within each project leaves {now['distinct']} pairs. Of those, {now['distinct']-e} are already in the export and {e} are missing. Of the {e} missing pairs, only {known} have any exact or heuristic candidate at an aligned statement in −V. The other {e-known} need a producer or call target to be established. A known site may have an entirely unrelated candidate. Unknown sites are not necessarily unreachable.

Of the {remaining} missing observed pairs Dialogue did not identify, **{absent} had no target available in the new menus** and {missed} were available. More reasoning on identical menus has limited remaining headroom. Missing source paths, candidate construction and native verification warrant separate measurements.

{cuts(data,shifts,"full")}

The two comparison columns give gross new and lost export opportunities relative to each named selector, recomputed at the level of pairs. An expression-level increase can revisit the same caller–callee pair. The final column uses a stricter target and overlaps the export gaps.

## 2 · Production observations, library build

{main_table(data,"library")}

{cuts(data,shifts,"library")}

The two builds reuse the same trace labels, menus, votes and pair order. Each has its own −V reference. Do not sum the builds or charge a second inference.

## 3 · Denominators and reproducibility

* **Observed** includes every witnessed expression–target association, even if the menu lacked that target. **Available** allows every menu option. Both are diagnostic bounds. They are not executable policies.
* **Bind1** selects the first entry after ordinary arity filtering. **Bind4** keeps up to four. S3 is an unordered set from an earlier vocabulary. Only the live policies have a scored model first choice. See the [paired study](SCALE3_C_DIALOGUE_RESULTS.md) for agreement, abstentions, costs and the 32,768-token results.
* **Expressions** requires at least one matching target. **Targets** counts all witnessed choices at those expressions. **Unique pairs** deduplicates by project and caller–callee identity, including repeats on different lines. Empty menus and abstentions cannot supply a positive. Unwitnessed targets are unassessed.
* **Export gaps** test absence from exported pairs. **Joint gaps** test absence from simultaneous support in native storage and exact export. A gap may count in both. Each **Known site** column counts pairs in the preceding gap column for which at least one matching statement already had a candidate.
* The [expression-to-pair mapping](scale3_expression_pairs.json) uses salted target commitments. It agrees with every pair in the [earlier S3 audit](scale3_demand_headroom.json). Pair ordinals always refer to the full observation order, including in a library build. The solver and inference client do not load this mapping.

[All denominators](scale3_live_opportunities.csv) · [Matched changes](scale3_live_opportunity_changes.csv) · [Property votes](scale3_c_review_proposals.json) · [Original method evidence](scale3_nominations.json)

Only the nine approved development projects are represented. The blind evaluation has not been opened.
"""


def run(build=False):
    text = render()
    if build:
        FILE.write_text(text)
    assert FILE.read_text() == text
    print(FILE.name,len(text))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([],["--build"]):
        raise ValueError("Use [--build]")
    run("--build" in sys.argv)
