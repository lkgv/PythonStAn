"""Tables for direct, joint, invocation and profiler views. No analysis or API access."""
from __future__ import annotations

import csv
import io
import json
import sys
from collections import Counter
from statistics import median

from scripts.v31.fp_body_panel import MAIN, NEG, RECIPES, REPAIRED, RESULT, TARGET, TYPES, VIEWS, pairs, table
from scripts.v31.fp_micro_tables import metrics


def states(rows, arm, display):
    return [r["display"].get(arm, r["arms"][arm]) if display else r["arms"][arm] for r in rows]


def kind(rows, arm):
    for repair in (False, True) if arm in REPAIRED else (False,):
        yield ("decoder" if repair else "locked"), states(rows, arm, repair)


def count(data, samples, view):
    counts = Counter({key: 0 for key in TARGET})
    for r, state in zip(data, samples, strict=True):
        proposed = pairs(state["graph"][view])
        reference = pairs(r["truth"])
        counts.update(dict(zip(TARGET, state["task"][view], strict=True)))
        counts.update(whole_tp=len(proposed & reference), whole_fp=len(proposed - reference),
                      whole_fn=len(reference - proposed), perfect=int(proposed == reference))
    return metrics(counts)


def safety(seq):
    totals = Counter()
    for r in seq:
        totals.update(dict(zip(TYPES, r["types"], strict=True)))
        totals.update(dict(zip(NEG, r["negative"], strict=True)))
        totals.update(attempted=r["attempted"], admitted=r["count"], linked_hits=r["linked"],
                      withdrawn=r["removed"], resumed=len(r["rules"]["consumed"]),
                      generators=len(r["rules"]["generators"]), matched=r["rules"]["operators"],
                      operator_sites=len(r["rules"]["invocations"]),
                      operator_calls=sum(map(len, r["rules"]["invocations"].values())))
        totals.update({k: v for k, v in r["time"].items() if k not in ("cpu_ns", "wall_s")})
    times = sorted(r["time"]["wall_s"] for r in seq)
    return dict(totals, cpu_s=round(sum(r["time"]["cpu_ns"] for r in seq) * 1e-9, 6),
                wall_s=round(sum(times), 6), median_s=round(median(times), 6),
                p95_s=times[(95 * len(seq) + 99) // 100 - 1], max_s=times[-1])


def groups(rows):
    yield "all", rows
    for key in ("category", "tier"):
        for value in sorted({r[key] for r in rows}):
            yield value, [r for r in rows if r[key] == value]


def numbers(panel, arms=MAIN):
    for recipe, rows in panel.items():
        for group, data in groups(rows):
            for a in arms:
                for plan, samples in kind(data, a):
                    for v in VIEWS:
                        yield dict(rule=recipe, group=group, cases=len(data), policy=plan, arm=a,
                                   view=v, **count(data, samples, v))


def safe_rows(panel, arms=MAIN):
    for recipe, rows in panel.items():
        for a in arms:
            for plan, seq in kind(rows, a):
                yield dict(rule=recipe, policy=plan, arm=a, **safety(seq))


def edges(r, source):
    a, b, label = source
    for v in VIEWS:
        before, after = pairs(a["graph"][v]), pairs(b["graph"][v])
        for delta, group in (("added", after - before), ("removed", before - after)):
            for u, w in sorted(group):
                yield dict(change=label, case=r["uid"], view=v, side=delta,
                           hit=int((u, w) in pairs(r["truth"])), caller=u, callee=w)


def paired(old, new, arm, label):
    for left, right in zip(old, new, strict=True):
        assert left["uid"] == right["uid"]
        assert left["truth"] == right["truth"] and left["source"] == right["source"]
        x, y = left["arms"][arm], right["arms"][arm]
        yield from edges(right, (x, y, label))


def contrasts(panel, arms=MAIN):
    before, after = (panel[name] for name in RECIPES)
    for a in arms:
        yield from paired(before, after, a, a + " switches")
    for r in after:
        for a in r["display"]:
            yield from edges(r, (r["arms"][a], r["display"][a], a + " decoder"))
        for a, b in (("P0", "L"), ("-A", "L"), ("-V", "L"), ("-O", "L"), ("P0", "C0"), ("L", "CL")):
            if a in arms and b in arms:
                yield from edges(r, (r["arms"][a], r["arms"][b], f"{a} to {b}"))


def observation_changes(after, arms=MAIN):
    for r in after:
        gold = pairs(r["truth"])
        for a in arms:
            for plan, seq in kind([r], a):
                x = seq[0]
                graphs = x["graph"]
                body = pairs(graphs["bodies"])
                even = pairs(graphs["events"])
                for side, scope in (("added", body - even), ("removed", even - body)):
                    for u, v in sorted(scope):
                        yield dict(case=r["uid"], arm=a, policy=plan, side=side, caller=u, callee=v,
                                   hit=int((u, v) in gold))


def historical(rows, arms=MAIN):
    prior = json.loads(RESULT.read_text())
    for r, base in zip(rows, prior, strict=True):
        assert base["uid"] == r["uid"]
        for a in arms:
            now = r["arms"][a]
            for view in ("native", "entry", "events"):
                current = pairs(now["graph"][view])
                old = base["arms"][a]["views"][view]
                past = (pairs(r["truth"]) - pairs(old["missing"])) | pairs(old["extra"])
                for side, delta in (("added", current - past), ("removed", past - current)):
                    for u, v in sorted(delta):
                        yield dict(case=r["uid"], arm=a, view=view, side=side,
                                   hit=int((u, v) in pairs(r["truth"])), caller=u, callee=v)


def emit(name, data, record, *, fields=()):
    data = list(data)
    dest = RESULT.with_name(f"body_{name}.csv")
    buffer = io.StringIO()
    schema = list(data[0]) if data else list(fields)
    if not schema or (fields and list(fields) != schema):
        raise ValueError(f"Missing or inconsistent schema in {name}")
    writer = csv.DictWriter(buffer, schema, lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)
    if record:
        dest.write_text(buffer.getvalue())
    assert dest.read_text() == buffer.getvalue()
    print(name, len(data))


def check(record):
    panel = {k: table(k, record) for k in RECIPES}
    emit("graphs", numbers(panel), record)
    emit("safety", safe_rows(panel), record)
    emit("changes", contrasts(panel), record)
    emit("attribution", observation_changes(panel["both"]), record)
    emit("historical", historical(panel["corrected"]), record)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use assertions and no arguments to verify existing data")
    check(bool(sys.argv[1:]))
