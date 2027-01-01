"""Reproduce exact provenance, marginal recall, matched effects, safety and cost."""

from __future__ import annotations

import sys
from collections import Counter

from scripts.s3 import agile_native as n, agile_positions as a, agile_provenance as origins
from scripts.v31.s3_tables import emit, read


def plus(rows):
    result = Counter()
    for row in rows:
        result.update(row)
    return result


def tally(panels, arm, view):
    return plus(x["treatments"][arm]["views"][view]["stats"] for x in panels)


def effects(panels, arm, view, field="exported"):
    rows = {
        (x["project"], k): z
        for x in panels
        for k, z in x["treatments"][arm]["views"][view]["delta"].items()
        if z[field]
    }
    gain = {k for k, z in rows.items() if z[field] > 0}
    lost = set(rows) - gain
    obs = {k for k, z in rows.items() if z["hit"]}
    exact = {k for k, z in rows.items() if z["positive"]}
    directed = {k for k, z in rows.items() if z["directed"]}
    assert all(not (rows[k]["positive"] and not rows[k]["kinds"]) for k in gain)
    return dict(
        gain=gain,
        loss=lost,
        hits=gain & obs,
        missing=lost & obs,
        anchored=gain & obs & exact,
        directed=gain & obs & directed,
        addition={k for k in gain & obs if rows[k]["exported"] == 1},
    )


def paired(panel, view, field):
    g, m = [effects(panel, arm, view, field) for arm in ("Guided", "Matched")]
    delta = {
        arm: Counter({k: len(x) for k, x in r.items()})
        for arm, r in (("Guided", g), ("Matched", m))
    }
    # Cancel lost baseline hits when comparing final recovered sets.
    head = (g["hits"] - m["hits"]) | (m["missing"] - g["missing"])
    tail = (m["hits"] - g["hits"]) | (g["missing"] - m["missing"])
    assert not head & tail
    key = field + "_hits"
    assert (
        len(head) - len(tail)
        == tally(panel, "Guided", view)[key] - tally(panel, "Matched", view)[key]
    )
    return delta, len(head), len(tail)


def cost(panel, arm):
    def data(t):
        c = t["costs"]
        return {
            **c["pass_counters"],
            "run": c["cpu_ns"],
            "wall": c["wall_s"],
            "solver_limit": int(c["exhausted"]),
            "events": (t["certificate"] or {}).get("events", 0),
        }

    return plus(data(p["treatments"][arm]) for p in panel)


def matrix(panels):
    groups = [("Pool", panels)] + [("p" + str(r["project"]), [r]) for r in panels]
    for name, sub in groups:
        for view in n.VIEWS:
            for field in n.CORE:
                delta, g, minus = paired(sub, view, field)
                for arm in ("Matched", "Guided"):
                    yield dict(
                        scope=name,
                        view=view,
                        metric=field,
                        arm=arm,
                        **delta[arm],
                        guided_only=g,
                        matched_only=minus,
                    )


def row(*items):
    return "| " + " | ".join(map(str, items)) + " |"


def head(*labels):
    return [row(*labels), "|" + "|".join("---" for _ in labels) + "|"]


def share(a, b):
    return f"{100 * a / b:.2f}%" if b else "n/a"


def results(panel, view):
    rows = head(
        "Scope",
        "Policy",
        "Labels",
        "Exports",
        "Observed",
        "Recall",
        "Witnessed share",
        "Exact hits",
        "Joint hits",
    )
    cases = [("All projects", panel)] + [(f"p{x['project']}", [x]) for x in panel]
    for label, cells in cases:
        for arm in n.STUDIES:
            v = tally(cells, arm, view)
            h = v["exported_hits"]
            rows.append(
                row(
                    label,
                    arm,
                    v["labels"],
                    v["exported"],
                    h,
                    share(h, v["labels"]),
                    share(h, v["exported"]),
                    v["exact_hits"],
                    v["joint_hits"],
                )
            )
    return rows


def attribution(panels, which, obs):
    lines = head(
        "Metric",
        "Policy",
        "Added",
        "Removed",
        "New hits",
        "Lost hits",
        "Exact path",
        "New export",
        "Offer match",
        "Full span",
        "Exact line + span",
    )
    for field in n.CORE:
        delta, _, _ = paired(panels, "Production", field)
        for arm, d in delta.items():
            pos = plus(
                {k: x[k] for k in ("gained", "offered", "line_and_span", "exact_line_span")}
                for x in obs
                if x["view"] == "Production" and x["arm"] == arm and x["metric"] == field
            )
            assert pos["gained"] == d["hits"]
            lines.append(
                row(
                    field,
                    arm,
                    d["gain"],
                    d["loss"],
                    d["hits"],
                    d["missing"],
                    d["anchored"],
                    d["addition"],
                    pos["offered"],
                    pos["line_and_span"],
                    pos["exact_line_span"],
                )
            )
    return lines


def safety(panels):
    lines = head(
        "View",
        "Policy",
        "Closed",
        "Open escapes",
        "Raw flags",
        "Residual",
        "Dead",
        "Negatives",
        "False silences",
    )
    for view in n.VIEWS:
        for arm in n.STUDIES:
            v = tally(panels, arm, view)
            lines.append(
                row(
                    view,
                    arm,
                    v["closed"],
                    v["escaped_open"],
                    v["raw_flags"],
                    v["residual"],
                    v["dead"],
                    v["negatives"],
                    v["false_silences"],
                )
            )
    return lines


def timing(panels):
    lines = head(
        "Policy",
        "Directions",
        "Proposals",
        "Checks",
        "Binder",
        "Failed",
        "Events",
        "Updates",
        "Width",
        "Depth",
        "Exhausted",
        "Pass CPU s",
        "Run CPU s",
    )
    for arm in n.STUDIES:
        v = cost(panels, arm)
        lines.append(
            row(
                arm,
                v["directions"],
                v["checks_requested"],
                v["checks"],
                v["argument_checks"],
                v["binding_failed"],
                v["events"],
                v["updates"],
                v["width_limit"],
                v["depth_limit"],
                str(v["exhausted"]) + "/" + str(v["solver_limit"]),
                f"{v['cpu_ns'] / 1e9:.3f}",
                f"{v['run'] / 1e9:.3f}",
            )
        )
    return lines


def compare(panels):
    lines = head("Scope", "Graph", "Guided only", "Matched only", "Net")
    for name, sub in [("Pool", panels)] + [(f"p{r['project']}", [r]) for r in panels]:
        for metric in n.CORE:
            _, wins, loss = paired(sub, "Production", metric)
            lines.append(row(name, metric, wins, loss, wins - loss))
    return lines


def flow_paths(data, which):
    out = origins.audit(data, read(origins.named(which)))
    table = head("View", "Policy", "Gains", "Production allocation", "All steps production")
    for view in n.VIEWS:
        for arm in ("Matched", "Guided"):
            nums = plus(
                {k: z[k] for k in ("gains", "production_root", "production_path")}
                for z in out
                if z["arm"] == arm and z["view"] == view
            )
            table.append(
                row(view, arm, nums["gains"], nums["production_root"], nums["production_path"])
            )
    return table


def report(data, positions):
    which = data["subset"]
    panel = data["panels"]
    p = "Production"
    old, m, g = [tally(panel, k, p) for k in n.STUDIES]
    _, wins, losses = paired(panel, p, "exported")
    _, added, lost = paired(panel, p, "joint")
    base = "scale3_agile_native_" + which
    aux = "scale3_agile_positions_" + which
    unresolved = [
        str(c["project"])
        for c in panel
        if len({t["views"][p]["negative"] for t in c["treatments"].values()}) > 1
    ]
    title = "First three projects" if which == "pilot" else "All nine development projects"
    rows = [
        "# Study D · Native receiver pilot · " + title,
        "",
        f"The guided arm recovered **{g['exported_hits']:,}/{g['labels']:,} "
        "observed production pairs**, a net change of "
        f"**{g['exported_hits'] - old['exported_hits']:+,}** "
        "over Study C. With the same direction count, guidance gained "
        f"{wins} and gave up {losses} witnessed pairs versus the "
        "matched static ordering. The corresponding difference in "
        f"Joint was **{added - lost:+}**, with {added} gains and "
        f"{lost} losses.",
        "",
        f"The two new arms moved Joint from {old['joint_hits']:,} "
        f"to {m['joint_hits']:,} matched and {g['joint_hits']:,} "
        "guided. A model request has no authority to certify a target. "
        "Physical paths are derived first from the same solver state, "
        "so a tie in Joint is expected here. The comparison tests "
        "the use of suggested names in a second pass. Both arms "
        "inherit the same earlier model decisions.",
        "",
        "These fresh development solves use the [pilot design](SCALE3_AGILE_NATIVE_PLAN.md), "
        "separate from the suspended Study D matrix. Tuning preceded "
        "this comparison. It cannot establish out-of-sample superiority "
        "or authorize opening the blind sample.",
        "",
        "## Production graphs",
        "",
        *results(panel, p),
        "",
        "Recall divides observed exports by the observed reference "
        "size. Witnessed share divides the same hits by all exported "
        "edges. Unseen pairs can be valid, so this share is a coverage "
        "proxy. Exact counts the client label. Joint requires the "
        "same exact caller, callee and source line in raw and client "
        "graphs.",
        "",
        "### Guidance at matched width",
        "",
        *compare(panel),
        "",
        "The matched arm takes the original static ordering at precisely "
        "the selected sites and counts. Both arms share Study C's "
        "L inputs. This isolates guidance during the additional "
        "search. It cannot measure a fully model-free system. No "
        "new inference was used.",
        "",
        "### Physical evidence and runtime locations",
        "",
        *attribution(panel, which, positions),
        "",
        "Added and removed count all changed production pairs against "
        "C. New hits and lost hits restrict to the reference. Exact "
        "path counts newly witnessed pairs with an independently "
        "rooted positive witness. New export counts the subset absent "
        "from the entire earlier export. A Joint upgrade may involve "
        "a pair the client had already exported.",
        "",
        "Offer match uses the ordinary explicit-call coverage metric "
        "restricted to added witnesses. The auxiliary Full span "
        "column also checks attribute and subscription operations. "
        "It maps annotation-stripped syntax to the original only "
        "when the full module AST agrees, requires a unique expression, "
        "matches both observers on all four coordinates, and checks "
        "that a corresponding client edge has the recorded line "
        "and provenance. The final column further requires exact "
        "provenance. Dev-6 uses intersections over passing cases. "
        "Scale-3 uses intersections within each common passing case. "
        "These auxiliary counts never change the official score.",
        "",
        "### Where Joint evidence originates",
        "",
        *flow_paths(data, which),
        "",
        "Production filters the caller and callee. Full mode includes "
        "statically analyzed driver code. Production allocation requires a "
        "retained exact witness rooted at a production allocation. All steps "
        "production additionally excludes every listed step in a driver. "
        "A matching path is sufficient for each count. These recorded paths "
        "do not establish that every input survives a separate library build. "
        "Other paths can be absent from the retained witness.",
        "",
        "## Safety and costs",
        "",
        *safety(panel),
        "",
        "All runs match the signed C type, closure and alarm identities "
        "within each project. Escaped inputs stay open. A zero with "
        "no certified negatives provides no evidence about negative "
        "retention. The complete negative diagnostic digests differ "
        "on "
        + (", ".join(unresolved) or "no projects")
        + ". The evidence includes the original negative and false-silence counts separately.",
        "",
        *timing(panel),
        "",
        "The counts cover full-project solves, including test code. "
        "Checks include repeated receiver transfers. Binder counts "
        "unique argument shapes. Failed counts transfer attempts "
        "rejected at argument binding. Width and depth count refused "
        "propagation steps. Exhausted counts the global propagation "
        "and solver stops, in that order. Run CPU includes the extra "
        "pass. Concurrent scheduling makes wall times unsuitable "
        "for ranking.",
        "",
        "## All files",
        "",
        *results(panel, "All"),
        "",
    ]
    if which == "nine":
        losses = [
            [
                r["treatments"][k]["views"][p].get("duplicate_mono", [])
                for k in ("Guided", "Matched")
            ]
            for r in panel
        ]
        assert all(a == b for a, b in losses)
        lost = sum(len(a) for a, _ in losses)
        rows.extend(
            [
                "## Single-target calls",
                "",
                f"Both new arms lost {lost} single-target flags at the same production sites. "
                "Each already had one closed exact callee. A duplicate heuristic record for "
                "that same target disqualified the original Mono classification. The target "
                "sets, closed-call count and closed type coordinates stayed fixed at these "
                "sites. The receipts keep the original loss and include one digest per site. "
                "The change affects the provenance of a target that was already exported.",
                "",
            ]
        )
    if which == "pilot":
        rows.extend(
            [
                "## What changed",
                "",
                "Furl supplied all 42 production Joint gains. Nine were "
                "new exports. The other 33 already had client support. The "
                "expanded coordinate check corroborates all 42. Lektor supplied "
                "263 of the 285 net new observed exports. Its largest improvements "
                "are still conditional.",
                "",
                "Both treatments lost one previously unwitnessed Lektor "
                "client-only pair. A statement with a new receiver hypothesis "
                "had previously exported an unrelated nested function through "
                "client fallback. The original raw graph had no corresponding "
                "exact edge there. This is a real change to total client "
                "coverage. No observed hit or Joint pair disappeared relative "
                "to C. The client can prune earlier candidates at a call with "
                "multiple alternatives and a binding mismatch.",
                "",
                "All-files Lektor retains three pre-existing raw type flags. "
                "There are zero residual flags in the reviewed stratum. "
                "No global expansion of closed types was used. The six-project "
                "extension must be judged separately.",
                "",
            ]
        )
    return "\n".join(
        [
            *rows,
            "## Reproduce the tables",
            "",
            f"Run `python -m scripts.s3.report_agile_native {which}` "
            "at the repository root. This verifies the source commitment, "
            "paired receipts, changed pair IDs, position records and "
            "all published tables offline. Rebuilding raw observations "
            "or redoing the solves requires the private snapshot and "
            "traces.",
            "",
            f"[Receipts]({base}.json) · [Totals]({base}_totals.csv) · "
            f"[Pair changes]({base}_deltas.csv) · [Matched effects]({base}_effects.csv) "
            f"· [Costs]({base}_costs.csv) · [Coordinates]({aux}.csv) "
            f"· [Coordinate record]({aux}.json) · "
            f"[Origin counts](scale3_agile_paths_{which}.csv) · "
            f"[Record](scale3_agile_paths_{which}.json)",
            "",
        ]
    )


def main(which, build):
    data = n.verify(read(n.named(which)))
    n.tables(data, False)
    aux = read(a.named(which))
    positions = a.audit(data, aux)
    emit("agile_positions_" + which, positions, False)
    emit("agile_native_" + which + "_effects", matrix(data["panels"]), build)
    emit("agile_paths_" + which, origins.audit(data, read(origins.named(which))), False)
    text = report(data, positions)
    p = n.snapshot.PUB / ("SCALE3_AGILE_NATIVE_" + which.upper() + ".md")
    if build:
        p.write_text(text)
    assert p.read_text() == text
    print(text.splitlines()[2])


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or not args or args[1:] not in ([], ["--build"]):
        raise SystemExit("Use GROUP [--build]")
    main(args[0], bool(args[1:]))
