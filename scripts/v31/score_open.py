"""Verify provider receipts before computing paired diagnostic and observational metrics."""

import hashlib
import json
from types import MappingProxyType

from scripts.v31.native import ART, DEV, NAMES, canonical, pairs, truth_for, write
from scripts.v31.profile import csv_rows, metrics
from scripts.v31.provider import MODEL, PRIVATE, canonical as encoded
from scripts.v31.tickets import materialize

PUB = ART / "public"
BASE = ART / "stage2/tickets"
VARIANTS = MappingProxyType(
    {
        "canonical.1": "model",
        "native.1": "forward",
        "reverse.1": "reverse",
        "canonical.0": "no_tools",
    }
)


def responses(dataset):
    jobs = json.loads((PRIVATE / (dataset + ".json")).read_text())
    answers = json.loads((PRIVATE / (dataset + ".responses.json")).read_text())
    result = {}
    for j, r in zip(jobs, answers, strict=True):
        if r.get("request_sha256") != hashlib.sha256(
            (MODEL + encoded(j)).encode()
        ).hexdigest() or not r.get("from_real_api"):
            raise ValueError("Receipt digest mismatch")
        if j["label"] in result:
            raise ValueError("Duplicate label")
        result[j["label"]] = (j, r)
    return result


def decode(uid, answers):
    raw, chooser, index, sched, panel = materialize(uid)
    protected = {(canonical(u), line) for u, v, line, tag in raw["edges"] if tag == "Exact"}
    rows = []
    for key in sorted(set(sched + panel)):
        t = index[key]
        c = t.site
        info = dict(
            uid=uid,
            key=key,
            panel=key in panel,
            scheduled=key in sched,
            scope=c.host.name,
            line=c.node.lineno,
            column=c.node.col_offset,
            requested=c.requested,
            candidates=t.choices,
            allowed=chooser.allowed(t),
            weights=t.weights,
            static=t.choices[0],
            protected=c.location in protected,
            decisions={},
        )
        for opt, arm in VARIANTS.items():
            if arm != "model" and not info["panel"]:
                continue
            label = f"lens.{uid}.{key}.{opt}"
            job, ans = answers.pop(label)
            order, tools = opt.split(".")
            if encoded(chooser.prompt(t, order, bool(int(tools)))) != encoded(job["messages"]):
                raise ValueError("Changed prompt " + label)
            target, reason = (
                chooser.choose(t, ans.get("content", ""), bool(int(tools)))
                if ans["status"] == "ok"
                else (None, ans["status"])
            )
            info["decisions"][arm] = dict(
                target=target, reason=reason, request=ans["request_sha256"]
            )
            info[arm] = target
        rows.append(info)
    write(BASE / f"{uid}.decisions.json", rows)
    return rows, raw


def label(rows, obs, known):
    for row in rows:
        caller = row["scope"]
        row["verified_menu"] = sorted(v for v in row["allowed"] if (caller, v) in obs - known)
        row["inside"] = bool(set(row["candidates"]) & set(row["verified_menu"]))
        for arm in ("static", *VARIANTS.values()):
            if arm in row:
                row[arm + "_hit"] = int(row[arm] in row["verified_menu"])


def stats(rows, arm):
    answers = [r for r in rows if r[arm]]
    hits = sum(r[arm + "_hit"] for r in answers)
    return dict(
        arm=arm,
        n=len(rows),
        selected=len(answers),
        hits=hits,
        hit_share=round(hits / len(answers), 6) if answers else None,
        **agreement(rows, arm),
        lost=sum(r["static_hit"] and not r[arm + "_hit"] for r in rows),
        off_menu=sum(r[arm] not in r["candidates"] for r in answers),
        protected=sum(r["protected"] for r in answers),
    )


def agreement(rows, arm):
    tough = [r for r in rows if r["inside"] and not r["static_hit"]]
    multi = [r for r in rows if len(r["candidates"]) > 1]
    return dict(
        agreement=sum(r[arm] == r["static"] for r in rows),
        multi=len(multi),
        agreed_multi=sum(r[arm] == r["static"] for r in multi),
        in_menu=sum(r["inside"] for r in rows),
        wrong_first=len(tough),
        rescued=sum(r[arm + "_hit"] for r in tough),
    )


def overlay(uid, raw, schedule, obs):
    roots = sorted(set(map(canonical, raw["unified_roots"])))
    for arm in ("base", "static", "model", "all"):
        additions = []
        for r in schedule:
            if arm == "base" or r["protected"]:
                continue
            names = r["candidates"] if arm == "all" else [r[arm]]
            additions.extend((r["scope"], q, r["line"], "Heuristic") for q in names if q)
        trial = {**raw, "edges": [*raw["edges"], *additions]}
        net = pairs(trial["edges"]) - pairs(raw["edges"])
        for production in (True, False):
            m = metrics(trial, obs, production, roots)
            yield dict(
                project=NAMES[uid],
                view="Production" if production else "All",
                arm=arm,
                scheduled=len(schedule),
                seeds=len(additions),
                unique_new=len(net),
                new_hits=len(net & obs),
                solver_s=raw["solver_s"],
                exhausted=raw["exhausted"],
                **m,
            )


def summaries(allrows):
    out = []
    for labelname in ("scheduled", "panel"):
        for project in [None, *DEV]:
            subset = [
                r for r in allrows if r[labelname] and (project is None or r["uid"] == project)
            ]
            for arm in (
                ["static", "model"] if labelname == "scheduled" else ["static", *VARIANTS.values()]
            ):
                result = dict(
                    cohort=labelname, project=NAMES.get(project, "Total"), **stats(subset, arm)
                )
                if project is None:
                    print(result)
                out.append(result)
    return out


def main():
    answers = responses("lens")
    decoded = {uid: decode(uid, answers) for uid in DEV}
    if answers:
        raise ValueError("Unconsumed decisions")
    allrows = []
    overlays = []
    for uid, (rows, raw) in decoded.items():
        obs, _ = truth_for(uid)
        label(rows, obs, pairs(raw["edges"]))
        allrows.extend(rows)
        overlays.extend(overlay(uid, raw, [r for r in rows if r["scheduled"]], obs))
    out = summaries(allrows)
    PUB.mkdir(exist_ok=True)
    csv_rows(PUB / "selector.csv", out)
    csv_rows(PUB / "open_overlay.csv", overlays)
    write(PUB / "selector_receipts.json", allrows)
    write(BASE / "scored.json", allrows)


if __name__ == "__main__":
    main()
