"""Build a self-contained offline instrument panel from verified public counts."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from scripts.s3.s6d23_review import aggregate as a, common as c, derive, review

MEASURES = (
    "exported_hits",
    "labels",
    "exported",
    "raw_hits",
    "exact_hits",
    "joint_hits",
    "singleton",
    "recall_pct",
    "witnessed_pct",
)
SAFETY = (
    "real_errors",
    "real_closed",
    "trace_errors",
    "trace_closed",
    "dead",
    "negatives",
    "checked",
    "false_silences",
    "omitted",
    "patch_resolved",
)
WORK = (
    "offered_total",
    "extended_total",
    "proof_checks",
    "primary_offers",
    "solver",
    "raw_cpu",
    "alias_checks",
    "property",
    "exhausted",
    "process_cpu",
    "contracts",
    "expanded_cpu",
)
PAIRS = (
    "joint_gain",
    "joint_loss",
    "exported_gain",
    "exported_loss",
    "exact_gain",
    "exact_loss",
    "exported_more",
    "exported_less",
)


def fixed(r, keys):
    return {k: r[k] for k in keys}


def cell(tables, mode, arm, uid):
    n, w, safety = derive.computed_totals(tables, mode, arm, uid)
    return {
        **fixed(a.display_metrics(n), MEASURES),
        **fixed(w, WORK),
        **fixed(safety, SAFETY),
    }


def one_mode(tables, outputs, mode):
    def rows(key):
        return [r for r in outputs[key] if r["mode"] == mode]

    (gates,) = rows("gates")
    (scans,) = [r for r in rows("scans") if r["uid"] == "pooled"]
    pairs = c.index(rows("contrasts"), ("arm", "control", "uid"))
    sides = {}
    for uid in (None, *c.UIDS):
        key = uid or "pooled"
        arms = {name: cell(tables, mode, name, uid) for name in c.ARMS}
        for name in c.ARMS:
            if name == "L":
                continue
            relation = pairs["L", name, key]
            row = {**arms[name], **fixed(relation, PAIRS)}
            for metric in ("exported", "exact", "joint"):
                x, y = row[metric + "_gain"], row[metric + "_loss"]
                assert x - y == arms["L"][metric + "_hits"] - row[metric + "_hits"]
            arms[name] = row
        sides[key] = arms
    return dict(
        gates=gates,
        scans=scans,
        stress=rows("stress"),
        cells=sides,
        all_files={
            r["arm"]: fixed(
                r,
                (
                    *MEASURES,
                    "dead",
                    "real_closed",
                    "real_errors",
                    "checked",
                    "false_silences",
                    "negatives",
                ),
            )
            for r in rows("summary")
            if r["view"] == "All"
        },
    )


def payload(tables, outputs, manifest):
    assert re.fullmatch("[0-9a-f]{64}", manifest)
    return dict(
        projects=[dict(uid=uid, name=derive.NAMES[uid]) for uid in c.UIDS],
        arms=list(c.ARMS),
        modes={m: one_mode(tables, outputs, m) for m in c.MODES},
        seal=c.SEAL,
        engine=c.ENGINE,
        manifest=manifest,
    )


def render(tables, outputs, manifest):
    data = payload(tables, outputs, manifest)
    html = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    assert html.count("@@DATA@@") == 1
    blob = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    # This block is inert JSON. Escape markup boundaries even for a project name.
    clean = blob.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    assert json.loads(clean) == json.loads(blob)
    return html.replace("@@DATA@@", clean).encode("utf-8")


def build(folder):
    _, tables, _, outputs = review.results(folder)
    return render(tables, outputs, c.sha(folder / "manifest.json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=review.DIRECTORY)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    c.write_once(args.output, build(args.directory))
    print(args.output, c.sha(args.output))


if __name__ == "__main__":
    main()
