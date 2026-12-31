"""Link stripped-tree summaries to the frozen inventory and the repeat controls."""

from __future__ import annotations

from scripts.v31.complete_effect import PAIRINGS
from scripts.v31.complete_trial import ARMS
from scripts.v31.indirect import VIEWS
from scripts.v31.isolate_decisions import key, options
from scripts.v31.isolate_receipts import check_lock, digest, guard
from scripts.v31.native import NAMES
from scripts.v31.replay_isolate import arm_summary, negative_report
from scripts.v31.replay_library import audit, counts


def verify_choice(r, old, saved):
    assert r["available"] is True and saved["fresh"] is (not old["available"])
    assert r["static"] == r["candidates"][0] and r["static"] in r["allowed"]
    assert r["model"] is None or r["model"] in r["allowed"]
    assert r["model"] is not None or r["reason"]
    assert r["key"] == saved["key"] and r["request"] == saved["request"]
    assert r["protected"] == saved["protected"] and len(r["candidates"]) == saved["alternatives"]
    if old["available"]:
        assert old == r
    else:
        assert old == dict(r, model=None, available=False, reason="not covered")


def schedule(uid, plan, original, saved):
    table = plan["choices"]
    previous = original["plan"]["choices"]
    check_lock(uid, original["inputs"], table)
    assert table["source"] == saved["source"] == previous["source"]
    assert table["lock"] == saved["lock"] == previous["lock"]
    assert plan["design"] == {a: key(table, a) for a in ARMS}
    rows = table["offers"]
    new = []
    for r, before, expected in zip(rows, previous["offers"], saved["items"], strict=True):
        verify_choice(r, before, expected)
        if expected["fresh"]:
            new.append(r)
    return dict(
        project=NAMES[uid],
        tickets=len(rows),
        earlier=len(rows) - len(new),
        added=len(new),
        selected=sum(r["model"] is not None for r in rows),
        added_selected=sum(r["model"] is not None for r in new),
        added_agreed=sum(r["model"] == r["static"] for r in new),
        added_disagreed=sum(r["model"] is not None and r["model"] != r["static"] for r in new),
        added_declined=sum(r["model"] is None for r in new),
    )


def extraction(effects, reports, pairs=PAIRINGS):
    assert set(effects) == {a + "." + b for a, b in pairs}
    seen = {}
    for a, b in pairs:
        item = effects[a + "." + b]
        assert reports[b]["published"] == item["proof"]
        for i, name in enumerate((a, b)):
            row = arm_summary(item, i)
            assert item["emissions"][i] == reports[name]["emissions"]
            assert row["safety"]["false_silences"] == len(reports[name]["negatives"])
            assert seen.setdefault(name, row) == row
    assert set(seen) == set(reports)
    return seen


def reconcile(item, original, details):
    reports = item["reports"]
    reference = original["reports"]["full"]
    assert reports["S2"]["emissions"] == reference["emissions"]
    for field in ("guard", "negatives"):
        assert reports["S2"][field] == reference[field]
    expected = arm_summary(original["effects"]["H.full"], 1)
    actual = details["S2"]
    assert dict(expected, timing=actual["timing"]) == actual
    assert set(item["repeat"]) == {"seeds", "r10", "inclusion"}
    for first, last in item["repeat"].values():
        digest(first)
        assert first == last
    assert item["effects"]["limited_S2.limited_O2"] == original["effects"]["S2.O2"]
    for arm in ARMS:
        assert reports["limited_" + arm] == original["reports"][arm]
        t = reports[arm]
        digest(t["seal"])
        guard(arm, t, options(item["plan"]["choices"], arm))
        negative_report(t["negatives"])


def external(uid, item, old, control, details):
    library = item["library"]
    assert set(library) == set(ARMS)
    base = control[old["plan"]["design"]["full"]]
    for k, v in base.items():
        if k not in ("publication", "seal"):
            assert v == library["S2"][k], k
    for a in ARMS:
        row = library[a]
        assert row["surface_hash"] == base["surface_hash"]
        assert row["seal"] == item["reports"][a]["seal"]
        check = details[a]["safety"]
        audit(row, item["reports"][a], check)
        for name in ("closed", "convention", "inclusive"):
            x = counts(row["events"], name)
            yield dict(
                project=NAMES[uid],
                arm=a,
                policy=name,
                universe=row["universe"],
                checked=check["checked"],
                positive=row["positive"],
                unknown=row["unknown"] + x["withdrawn"],
                **x,
            )


def coverage(uid, measure, site):
    assert site.keys() == measure.keys()
    for view in VIEWS:
        obs = {s[view]["observed"] for s in site.values()}
        assert len(obs) == 1
        for arm, item in measure.items():
            index = site[arm][view]
            x = item["views"][view]
            assert index["sites"] == x["sites"] <= index["width_sum"]
            assert round(index["width_sum"] / max(index["sites"], 1), 4) == x["mean_width"]
            assert 0 <= x["hits"] <= index["observed"]
            values = {k: v for k, v in x.items() if k not in ("mean_width", "sites")}
            yield dict(
                project=NAMES[uid],
                arm=arm,
                view=view,
                **values,
                **index,
                unwitnessed=x["exports"] - x["hits"],
            )
