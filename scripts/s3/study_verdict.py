"""Public, read-only evaluation of the four conditions for an unseen-cohort run."""
from __future__ import annotations

import sys

from scripts.s3.report_primary import index, load, subset
from scripts.s3.report_projection import add, SCOPES
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import PANEL, read

PATH = PUB / "scale3_promotion_evidence.json"
PANELS = ("Scale3", "Dev6", "Dev9")
SAFETY = ("closed", "residual", "external", "dead", "exits", "checked", "false_silences",
          "inclusive_retained", "inclusive_false_silence_count",
          "convention_retained", "convention_false_silence_count")
WINS = ("labels", "exported_hits", "exported", "joint_hits", "wrong1", "wrong5")
SPLIT = ("origins", "matched1", "joint_hits", "wrong1", "wrong5", "mixed_frames", "admissions")
CAP_FIELDS = ("exported_hits", "exported", "joint_hits", "wrong1", "wrong5", "visited", "deadline")
COVERAGE = ("proof_writes", "property_candidates_admitted", "published_links",
            "property_links", "joint_hits", "singleton", "closed", "guards")
OWNED = ("support_records", "statements", "pairs", "witnessed", "preexisting_hits",
         "gained_from_family", "gained_with_expression", "expression_hits",
         "joint_net", "mono_net", "new_mono")


def take(row, fields):
    return {k: int(row[k]) for k in fields}


def safer(a, b):
    return (a["residual"] < b["residual"] and a["exits"] > 0 and a["checked"] > 0 and
            a["closed"] > 0 and a["residual"] == a["false_silences"] == a["dead"] == 0)


def safety(data, panel, mode, view):
    controls = {k: take(data[panel, mode, view, k], SAFETY) for k in ("P0", "L", "C0", "CL")}
    counts = [controls[label] for label in ("P0", "L")]
    safe = all(x["dead"] == x["residual"] == x["false_silences"] == 0 for x in counts)
    if mode == "library":
        safe &= all(x["convention_false_silence_count"] == x["inclusive_false_silence_count"] == 0 for x in counts)
    return dict(panel=panel, mode=mode, view=view, arms=controls, zero=safe,
                separated=all(safer(controls[k], controls[v]) for k, v in (("P0", "C0"), ("L", "CL"))))


def recovery(data, panel, mode, view):
    a, b = (take(data[panel, mode, view, arm], WINS) for arm in ("P0", "L"))
    assert a["labels"] == b["labels"] > 0 and min(a["exported"], b["exported"]) > 0
    return dict(panel=panel, mode=mode, view=view, P0=a, L=b,
                recall=b["exported_hits"] > a["exported_hits"],
                share=b["exported_hits"] * a["exported"] > a["exported_hits"] * b["exported"])


def split(rows):
    subset_rows = list(subset(rows, view="Production"))
    assert {int(r["uid"]) for r in subset_rows} == {46, *PANEL} and len(subset_rows) == 4
    assert all(r["same_plan"] == "True" for r in subset_rows)
    matched = [r for r in subset_rows if r["same_admissions"] == r["same_attempts"] == "True"]
    for category, items in (("large", [r for r in subset_rows if int(r["uid"]) in PANEL]),
                            ("realized_match", [r for r in matched if int(r["uid"]) in PANEL]),
                            ("mezzanine", [r for r in subset_rows if r["uid"] == "46"])):
        arms = {name: {k: add(items, k + "_" + name) for k in SPLIT} for name in ("shared", "split")}
        old, new = arms.values()
        assert old["origins"] == new["origins"]
        yield dict(category=category, projects=sorted(int(r["uid"]) for r in items), arms=arms,
                   fewer_five=old["origins"] > 0 and old["wrong5"] > new["wrong5"])


def schedules(items):
    """Identify tight caps with quality improvements over *both* controls at the same cap."""
    tab = index(items, "arm", "k", mode="full", view="Production")
    assert len(tab) == 18
    for k in ("16", "32", "64"):
        rows = {a: take(tab[a, k], CAP_FIELDS) for a in ("L", "-A", "Uniform")}
        better_than = []
        b = rows["L"]
        for arm in ("-A", "Uniform"):
            a = rows[arm]
            margins = (b["exported_hits"] - a["exported_hits"], b["joint_hits"] - a["joint_hits"],
                       b["exported_hits"] * a["exported"] - a["exported_hits"] * b["exported"],
                       a["wrong1"] - b["wrong1"], a["wrong5"] - b["wrong5"])
            if min(margins) >= 0 and max(margins) > 0:
                better_than.append(arm)
        yield dict(k=int(k), arms=rows, better_than=better_than)


def support(data, owned, costs, mode, view):
    arms = {name: take(data["Scale3", mode, view, name], COVERAGE) for name in ("NoV", "-V", "L")}
    pairs = []
    for control, arm in (("NoV", "-V"), ("-V", "L"), ("NoV", "L")):
        batch = list(subset(owned, panel="Scale3", mode=mode, view=view, control=control,
                            arm=arm, family="two_hop"))
        assert len(batch) == len(PANEL) and {int(r["uid"]) for r in batch} == set(PANEL)
        values = {k: add(batch, k) for k in OWNED}
        assert values["joint_net"] == arms[arm]["joint_hits"] - arms[control]["joint_hits"]
        assert values["mono_net"] == arms[arm]["singleton"] - arms[control]["singleton"]
        assert values["support_records"] == arms[arm]["property_links"]
        for label in (control, arm):
            selection = [r for r in subset(costs, mode=mode, arm=label) if int(r["uid"]) in PANEL]
            assert len(selection) == len(PANEL)
            arms[label]["property_writes"] = add(selection, "property_writes")
        gain = ((values["gained_from_family"] > 0 and values["joint_net"] > 0) or
                (values["new_mono"] > 0 and values["mono_net"] > 0))
        pairs.append(dict(control=control, arm=arm, **values,
                          lift=gain and arms[arm]["property_writes"] > 0))
    return dict(mode=mode, view=view, arms=arms, comparisons=pairs)


def evaluate(tag):
    assert tag in ("s2r", "s6b")
    p = "" if tag == "s2r" else tag + "_"
    data = index(load(p + "summary"), "panel", "mode", "view", "arm")
    comparisons = [(panel, mode, view) for panel in PANELS for mode, view, _ in SCOPES]
    safety_rows = [safety(data, *key) for key in comparisons]
    lifts = [recovery(data, *key) for key in comparisons]
    quarantine = list(split(load(p + "quarantine")))
    scarcity = list(schedules(load(p + "pooled_schedule")))
    owned, costs = load(tag + "_owned_gains"), load(p + "property_costs")
    verification = [support(data, owned, costs, m, v) for m, v, _ in SCOPES]
    assert (verification[0]["mode"], verification[0]["view"]) == ("full", "Production")
    production = [r for r in lifts if (r["mode"], r["view"]) == ("full", "Production")]
    assert len(production) == 3
    results = dict(
        safety=all(row["zero"] for row in safety_rows) and
               all(row["separated"] for row in safety_rows if row["panel"] == "Dev9"),
        adaptation=quarantine[0]["fewer_five"] or any(len(r["better_than"]) == 2 for r in scarcity),
        two_hop=any(item["lift"] for item in verification[0]["comparisons"]),
        recovery=all(r["recall"] and r["share"] for r in production),
    )
    return dict(study=tag, conditions=results, all_met=all(results.values()),
                safety=safety_rows, recovery=lifts, verification=verification,
                split=quarantine, tight=scarcity)


def release(build):
    results = [evaluate(tag) for tag in ("s2r", "s6b")]
    if build:
        use(PATH, results)
    assert read(PATH) == results
    for r in results:
        print(r["study"], r["conditions"])


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build or no arguments")
    release(bool(sys.argv[1:]))
