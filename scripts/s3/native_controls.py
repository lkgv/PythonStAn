"""Cross domain collapse and native negative withdrawal on the same four graphs.

The preregistered scores compare two interventions together. Reuse the two
classifier outputs computed by every treatment to reveal their separate effects.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys

from scripts.s3.report_inference import read as report_rows, table
from scripts.v31.fp_dev_inclusion import executed
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.fp_silence import join
from scripts.v31.native_report import PUB
from scripts.v31.s3_graph import included
from scripts.v31.s3_solve import filename
from scripts.v31.s3_tables import collect, emit, read
from scripts.v31.s3_type_scores import reference

ARMS = ("P0", "C0", "L", "CL")
PHASES = ("before", "after")
FILE = PUB / "scale3_native_controls.json"


def record(raw, observed, view):
    uid = raw["uid"]
    reach = raw["reach"]
    names = {q for q in observed if included(uid, view, q)}
    tables = {phase: {q: flag for q, flag in reach[phase].items() if included(uid, view, q)}
              for phase in PHASES}
    data = join(dict(tables, withdrawn=reach["withdrawn"]), names)
    result = {}
    for phase in PHASES:
        summary = data[phase]
        missing = summary.pop("unclassified")
        result[phase] = dict(summary, missing=digest(missing), omitted=len(missing))
    return result


def acquire(g, base, folder):
    uid, mode = g["uid"], g["mode"]
    obs = reference(base, uid, mode, {}, folder)
    names = executed(obs, obs["archive"], mode)["combined"]
    for r in g["arms"]:
        if r["label"] in ARMS and r["k"] == 200:
            v = read(filename(base, "s2r", mode, uid, r["label"], 200))
            assert digest(v) == r["receipt"]
            assert v["reach"]["after"] == v["projection"]["policies"]["closed"]
            yield r["receipt"], {view: record(v, names, view) for view in r["views"]}


def verify(r, view, data):
    before, after = (data[p] for p in PHASES)
    scored = r["views"][view]["negatives"]
    which = "before" if r["label"] in ("C0", "CL") else "after"
    assert data[which] == scored["native"]["combined"]
    checked = scored["closed_policy"]
    assert after["failures"] == checked["missed"]
    assert after["negatives"] == checked["retained"] and after["checked"] == checked["checked"]
    assert all(before[k] == after[k] for k in ("checked", "targets", "observed", "omitted", "missing"))
    assert set(after["failures"]) <= set(before["failures"])
    assert after["negatives"] <= before["negatives"]
    for x in data.values():
        assert x["observed"] == x["checked"] + x["omitted"]
        assert x["failures"] == sorted(set(x["failures"]))
        assert len(x["failures"]) == x["false_silences"] <= x["negatives"]
    return data


def compare(arms, ledger, view, label, kind):
    rows = []
    for r in arms:
        item = verify(r, view, ledger[r["receipt"]][view])
        rows.extend(item[phase] for phase in PHASES)
    assert len({v["observed"] for v in rows}) == 1
    a, b, c, d = [v[kind] for v in rows]
    return dict(uid=arms[0]["uid"], mode=arms[0]["mode"], view=view, policy=label,
                collapsed=arms[1]["label"], metric=kind, protected_before=a, protected_after=b,
                merged_before=c, merged_after=d, registered_gap=c-b,
                gap_before=c-a, gap_after=d-b, protected_removed=a-b, merged_removed=c-d,
                protected_checked=rows[0]["checked"], merged_checked=rows[2]["checked"],
                observed=rows[0]["observed"], protected_receipt=arms[0]["receipt"], merged_receipt=arms[1]["receipt"])


def crossed(groups, ledger):
    selected = {r["receipt"] for g in groups for r in g["arms"] if r["label"] in ARMS and r["k"] == 200}
    assert selected == ledger.keys() and len(selected) == 72
    for g in groups:
        by_label = {r["label"]: r for r in g["arms"] if r["k"] == 200}
        for l, c in (("P0", "C0"), ("L", "CL")):
            for v in by_label[l]["views"]:
                for k in ("negatives", "false_silences"):
                    yield compare((by_label[l], by_label[c]), ledger, v, l, k)


def aggregate():
    columns = ("Build", "Reference", "Arms", "Protected raw", "Protected final", "Merged raw",
               "Merged final", "Registered gap", "Raw gap", "Final gap")
    data = report_rows("scale3_native_contrasts")
    fields = ("protected_before", "protected_after", "merged_before", "merged_after", "registered_gap",
              "gap_before", "gap_after")
    rows = []
    for m, v in (("full", "Production"), ("full", "All"), ("library", "Production")):
        for a in ("P0", "L"):
            batch = [r for r in data if (r["mode"], r["view"], r["policy"], r["metric"]) ==
                     (m, v, a, "false_silences")]
            assert len(batch) == 9
            s = Counter()
            for r in batch:
                s.update({k: int(r[k]) for k in fields})
            rows.append([m, v, a+" / "+batch[0]["collapsed"], *(s[k] for k in fields)])
    return """### How many false silences come from each comparison?

The registered comparison changes both the provenance domain and the native check that withdraws unsafe negatives. It scores the protected arms after withdrawal and the merged controls before withdrawal. A false silence is an observed execution that receives a certified negative. Each raw and final pair below uses the same graph and observed names.

The registered gap subtracts the protected final count from the merged raw count. Raw gap and final gap instead hold the stage of the negative check constant. A small final gap means withdrawal explains much of the registered contrast. Different graphs can still change which functions get checked. This analysis leaves the registered scores and type comparisons unchanged.

[Per-project counts, denominators and gaps](scale3_native_contrasts.csv) · [Paired negative evidence](scale3_native_controls.json)

""" + table(columns, rows)


def release(*args):
    groups = collect()
    if args:
        use(FILE, dict(pair for group in groups for pair in acquire(group, *args)))
    emit("native_contrasts", crossed(groups, read(FILE)), bool(args))


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 4 or sys.argv[1] != "--build")):
        raise ValueError("Use --build STAGING TYPE_DIRECTORY or no arguments")
    release(*map(Path, sys.argv[2:]))
