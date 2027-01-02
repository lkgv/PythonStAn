"""Conservative line and pair sensitivities for conditional positive receipts.

No deleted event is fed back to the solver. A deletion can remove native
support that has an additional source at the same line. Each scenario is
evaluated independently with the same rule on both arms.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import product

from scripts.s3.s6d23_review import common as c, evidence as e

PLAN = "72703d7d847dfdd11a8a3b29d2d52d4bc9c3ca4e735c37db2faa15c7952c0bab"
GROUPS = (
    "bound_module_alias",
    "driver_application",
    "self_call",
    "prior_allocation",
    "all_driver",
    "all_receipt",
    "all_events",
)
FORMS = ("line", "pair")
COUNTS = (
    "events",
    "requests",
    "drivers",
    "class_target",
    "prior_steps",
    "recorded_prior",
    "located_prior",
    "init_at_prior",
    "unique_init_at_prior",
    "same_events",
)


def plan():
    doc = c.load(c.BASE / "scale3_s6d23_allocation_plan.json", PLAN)
    assert doc["base"] == c.SEAL and tuple(doc["scenarios"]) == GROUPS


def subject(row):
    family = row["family"]
    if family == "bound_module_alias":
        return GROUPS[0]
    if family == "class_application" and row["driver"] is not None:
        return GROUPS[1]
    if family == "ClosedSelfCall":
        return GROUPS[2]
    return None


def roles(row, path, sites):
    """A final class application marks entry only. Enumerate prerequisites separately."""
    kind = subject(row)
    if kind is None:
        return []
    expected = {
        GROUPS[0]: ["driver_allocation", "module_allocation"],
        GROUPS[1]: ["driver_allocation"],
        GROUPS[2]: ["allocation"],
    }[kind]
    result = []
    for operation in expected:
        matches = [s for s in path if s["operation"] == operation]
        assert len(matches) == 1
        step = matches[0]
        ident = step["site"]
        assert isinstance(ident, int) and ident >= 0
        cell = sites.get(ident)
        targets = sorted(x for x in (cell["exact"] if cell else ()) if x.endswith(".__init__"))
        result.append(
            dict(
                role=operation,
                statement=ident,
                receiver=step["symbol"],
                recorded=ident in row["creation"],
                located=bool(cell),
                scope=cell["scope"] if cell else "",
                span=cell["span"] if cell else [],
                initializers=targets,
            )
        )
    return result


def remove(same, lines, prod, gold):
    """Intersect at line granularity, then project, retaining alternate lines."""
    touched = lines & same
    possible = e.pairs(touched) & prod
    surviving = e.pairs(same - touched) & prod
    assert surviving | possible == prod
    masked = {"line": surviving, "pair": prod - possible}
    stats = dict(
        touched_lines=len(touched), production=len(possible), observed=len(possible & gold)
    )
    for name, subset in masked.items():
        stats[name + "_remaining"] = len(subset)
        stats[name + "_hits"] = len(subset & gold)
    return stats, masked


def analyze(raw, score, same):
    meta = dict(mode=raw["mode"], uid=raw["uid"], arm=raw["label"])
    prod = set(map(tuple, score["sets"]["joint"]))
    gold = set(map(tuple, score["observed"]))
    sites = {s["stmt"]: s for s in raw["projection"]["sites"]}
    assert len(sites) == len(raw["projection"]["sites"])
    rows = raw["support_audit"]["authority"]
    auth = {(r["site"], r["host"], r["target"]): r for r in rows}
    assert len(auth) == len(rows)
    counters = defaultdict(Counter)
    lines = defaultdict(set)
    detail = []
    for site, source, target, line, tag, event in raw["witness_events"]:
        if tag != "Exact":
            continue
        key = (site, event["host"], event["target"])
        proof = event["proof"]
        point = e.canonical(source), e.canonical(target), line
        matched = point in same
        entry = auth.pop(key, None)
        prior = []
        flags = ["all_events"]
        driver = False
        final = False
        if entry is not None:
            flags.append("all_receipt")
            final = entry["family"] == "class_application"
            driver = entry["driver"] is not None
            if driver:
                flags.append("all_driver")
            if kind := subject(entry):
                flags.extend((kind, "prior_allocation"))
                prior = roles(entry, proof["path"], sites)
                detail.append(
                    dict(
                        key=key,
                        point=point,
                        family=kind,
                        prior=prior,
                        matched=matched,
                        production=point[:2] in prod,
                        observed=point[:2] in gold,
                    )
                )
        stats = dict(
            events=1,
            requests=int(proof["request"] is not None),
            drivers=int(driver),
            class_target=int(final),
            prior_steps=len(prior),
            recorded_prior=sum(t["recorded"] for t in prior),
            located_prior=sum(t["located"] for t in prior),
            init_at_prior=sum(bool(t["initializers"]) for t in prior),
            unique_init_at_prior=sum(len(t["initializers"]) == 1 for t in prior),
            same_events=int(matched),
        )
        for g in flags:
            counters[g].update(stats)
            lines[g].add(point)
    assert not auth
    out = []
    masks = {}
    for g in GROUPS:
        support, masks[g] = remove(same, lines[g], prod, gold)
        out.append(dict(meta, scenario=g, **{k: counters[g][k] for k in COUNTS}, **support))
    return out, masks, detail


def paired(mode, u, arms, gold):
    for group, form in product(GROUPS, FORMS):
        a, b = [arms[arm][group][form] for arm in ("L", "-V")]
        yield dict(
            mode=mode,
            uid=u,
            scenario=group,
            unit=form,
            common=len(a & b & gold),
            gain=len((a - b) & gold),
            loss=len((b - a) & gold),
            more=len(a - b),
            less=len(b - a),
        )


def parse(path):
    def number(v):
        assert str(int(v)) == v and int(v) >= 0
        return int(v)

    return [
        {k: v if k in ("mode", "arm", "unit", "scenario") else number(v) for k, v in r.items()}
        for r in c.read_csv(path)
    ]


def check(dest, main):
    plan()
    rows = parse(dest / "allocation.csv")
    contrasts = parse(dest / "allocation_pairs.csv")
    by = c.index(rows, ("mode", "uid", "arm", "scenario"))
    lookup = c.index(contrasts, ("mode", "uid", "scenario", "unit"))
    assert set(by) == {(*k, g) for k in c.KEYS for g in GROUPS}
    assert set(lookup) == set(product(c.MODES, c.UIDS, GROUPS, FORMS))
    for key in c.KEYS:
        owner = main["authority"][key]
        bounds = main["counts"][key]
        views = {g: by[*key, g] for g in GROUPS}
        check_cell(views, owner, bounds, main["lexical"][key])
    for (m, u, g, f), r in lookup.items():
        a, b = [by[m, u, arm, g] for arm in ("L", "-V")]
        assert r["gain"] + r["common"] == a[f + "_hits"]
        assert r["loss"] + r["common"] == b[f + "_hits"]
        assert r["gain"] <= r["more"] <= a[f + "_remaining"]
        assert r["loss"] <= r["less"] <= b[f + "_remaining"]
        assert r["more"] - r["less"] == a[f + "_remaining"] - b[f + "_remaining"]
        assert r["common"] + r["gain"] + r["loss"] <= main["counts"][m, u, "L"]["labels"]
    return by, lookup


def check_cell(views, owner, bounds, lex):
    for g, view in views.items():
        n = view["events"]
        assert max(view[k] for k in ("requests", "drivers", "class_target", "same_events")) <= n
        assert (
            view["unique_init_at_prior"]
            <= view["init_at_prior"]
            <= view["located_prior"]
            <= view["prior_steps"]
        )
        assert view["recorded_prior"] <= view["prior_steps"]
        assert view["touched_lines"] <= view["same_events"]
        assert view["observed"] <= view["production"] <= view["touched_lines"]
        assert view["production"] + view["pair_remaining"] == bounds["joint"]
        assert view["observed"] + view["pair_hits"] == bounds["joint_hits"]
        assert view["pair_remaining"] <= view["line_remaining"] <= bounds["joint"]
        assert view["pair_hits"] <= view["line_hits"] <= bounds["joint_hits"]
        assert (
            view["line_hits"] - view["pair_hits"] <= view["line_remaining"] - view["pair_remaining"]
        )
        for form in FORMS:
            assert view[form + "_hits"] <= view[form + "_remaining"]
        if g in ("all_receipt", "all_driver"):
            prefix = "all" if g == "all_receipt" else "driver"
            for field, source in (
                ("events", "records"),
                ("same_events", "both_lines"),
                ("production", "production"),
                ("observed", "observed"),
            ):
                assert view[field] == owner[prefix + "_" + source]
    for k in COUNTS:
        assert views["prior_allocation"][k] == sum(views[g][k] for g in GROUPS[:3])
    for g, mul in zip(GROUPS[:3], (2, 1, 1), strict=True):
        assert views[g]["prior_steps"] == mul * views[g]["events"]
    assert views["all_events"]["events"] == lex["receipt"] + lex["exact"]
    for small, big in [
        *((g, "prior_allocation") for g in GROUPS[:3]),
        ("prior_allocation", "all_receipt"),
        ("all_driver", "all_receipt"),
        ("all_receipt", "all_events"),
    ]:
        assert all(
            views[small][k] <= views[big][k]
            for k in (*COUNTS, "observed", "production", "touched_lines")
        )
        assert all(
            views[small][f + "_" + k] >= views[big][f + "_" + k]
            for f in FORMS
            for k in ("hits", "remaining")
        )
