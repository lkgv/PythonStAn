"""Public, outcome-only receipts for paired Dev-6 runs. No prompts or private inputs."""
from __future__ import annotations

import json
from collections import Counter
from types import MappingProxyType

from scripts.v31.fp_directory import WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_matrix import BUDGET, LIMIT, MAIN, SENSITIVITY
from scripts.v31.native import DEV, NAMES, ROOT, write

PUBLIC = ROOT / "artifacts/v31/public"
SIX = MAIN[:6]
VIEWS = MappingProxyType({"full": ("Production", "All"), "library": ("Production",)})
COLLAPSE = (("P0", "C0"), ("L", "CL"))


def filtered(row, *omit):
    return {k: v for k, v in row.items() if k not in omit}


def compress_types(x):
    result = filtered(x, "flags", "panel")
    result["flags_digest"] = digest(x["flags"])
    result["panel_digest"] = digest(x["panel"])
    result["panel"] = Counter(
        "/".join([r["original"], r["current"], str(r["open_flag"])]) for r in x["panel"])
    result["failures"] = [r["site"] for r in x["flags"]
                          if (r["state"] == "closed" and r["missed"]) or r["dead"]]
    return result


def compress(r):
    arms = {}
    for a, x in r["arms"].items():
        arms[a] = dict(filtered(x, "types"), types={k: compress_types(t) for k, t in x["types"].items()})
    panel = {a: dict(filtered(d, "sites"), total=len(d["sites"])) for a, d in r["panel"].items()}
    changes = {v: [d for d in rows if d["witnessed"] or d["witnessed_now"]]
               for v, rows in r["changed"].items()}
    return dict(filtered(r, "arms", "panel", "changed"), arms=arms, panel=panel,
                changed=changes, transitions=digest(r["changed"]))


def build(folder, modes=VIEWS):
    return [compress(json.loads((WORK / "scores" / folder / mode / f"{uid}.json").read_text()))
            for mode in modes for uid in DEV]


def direct_checks(result):
    for k, label in (("graph", "support"), ("cpython", "checked")):
        g = result[k]
        assert g["observed"] >= g["hits"] >= g["exact_hits"]
        assert g["exports"] == g["hits"] + g["unsupported"]
        assert g["exact_exports"] == g["exact_hits"] + g["exact_unsupported"]
        assert g["exports"] >= g["exact_exports"] and g["unsupported"] >= g["exact_unsupported"]
        for name, prefix in (("hits", "hits"), ("pairs", "exports")):
            s = {u: v[name] for u, v in result[label].items()}
            assert s["exported"] == g[prefix] and s["exact"] == g["exact_" + prefix]
            assert s["exact"] == s["joint"] + s["divergent"] + s["client_only"]
            assert s["linked"] <= s["joint"] <= s["raw"]
    for p in result["paths"].values():
        assert p["predictions"] == p["matched_endpoints"] + p["unsupported"]
        assert p["matched_endpoints"] == p["supported"] + p["shortcut_only"]
        assert p["exact_supported"] <= p["supported"] <= p["reference"]


def consistency(view, changed):
    ref = view["P0"]
    for r in view.values():
        direct_checks(r)
        assert r["digests"][:2] == ref["digests"][:2]
        for prefix in ("", "exact_"):
            g, e = r["graph"], r["change"]
            assert (g[prefix + "hits"] - ref["graph"][prefix + "hits"]
                    == e[prefix + "new_hits"] - e[prefix + "lost_hits"])
        for k, d in r["movement"].items():
            assert ref["support"][k]["hits"] == d["common"] + d["loss"]
            assert r["support"][k]["hits"] == d["common"] + d["gain"]
    gain = sum(d["witnessed"] and not d["before"] and d["after"] for d in changed)
    loss = sum(d["witnessed"] and d["before"] and not d["after"] for d in changed)
    assert gain == view["L"]["change"]["new_hits"] and loss == view["L"]["change"]["lost_hits"]


def verify_arm(r, a):
    arm = r["arms"][a]
    u = arm["resources"]
    t = u["timing"]
    assert u["treatment"] == a and u["settled"] and u["pair"]["source"] == r["source"]
    assert t["visits"] + t["deferred"] == t["scheduled"] <= LIMIT
    assert not t["exhausted"] and u["cpu_limit_ms"] in (BUDGET, None)
    assert u["applied"] <= u["attempts"] <= LIMIT
    if a not in ("B", "U"):
        panel = r["panel"][a]["stages"]
        assert panel["placed"]["atoms"] == u["placed"]
        for key in ("atoms", "matched", "supported", "sites"):
            counts = [panel[k][key] for k in ("targets", "placed", "admitted")]
            assert counts == sorted(counts, reverse=True)
            assert panel["native"][key] >= panel["exported"][key]
    for label, types in arm["types"].items():
        assert sum(types["states"].values()) == sum(types["panel"].values())
        assert set(types["summary"]) == set(VIEWS[r["mode"]])
        if label == "named_arguments":
            before = arm["types"]["types"]["summary"]["Production"]
            after = types["summary"]["Production"]
            assert before["closed"] >= after["closed"] and before["hits"] == after["hits"]
    verify_reach(arm, a)


def verify_reach(arm, a):
    for score in arm["reach"].values():
        assert score["current"] == ("before" if a in ("CL", "C0") else "after")
        assert score["before"]["negatives"] >= score["after"]["negatives"]
        assert set(score["after"]["failures"]) <= set(score["before"]["failures"])
        for k in ("before", "after"):
            x = score[k]
            assert len(x["failures"]) == x["false_silences"]
            assert x["observed"] == x["checked"] + x["omitted"]


def verify_unit(r, mode, uid, arms):
    assert NAMES[uid] == r["project"] and set(r["direct"]) == set(VIEWS[mode])
    group = tuple(arms[mode]) if arms else SIX
    assert set(r["arms"]) == set(group) and set(r["panel"]) == set(group) - {"B", "U"}
    for a in group:
        verify_arm(r, a)
    for ctrl, collapse in COLLAPSE:
        x, y = (r["arms"][a]["resources"] for a in (ctrl, collapse))
        for k in ("pair", "operator", "received", "attempts", "applied"):
            assert x[k] == y[k], (uid, k)
    for v, table in r["direct"].items():
        assert set(table) == set(group)
        consistency(table, r["changed"][v])


def verify(rows, arms=None, modes=VIEWS):
    expected = {(mode, i) for mode in modes for i in DEV}
    assert len(rows) == len(expected)
    for r in rows:
        mode, uid = r["mode"], r["uid"]
        expected.remove((mode, uid))
        verify_unit(r, mode, uid, arms)
    for mode in modes:
        part = [r for r in rows if r["mode"] == mode]
        assert sum(r["panel"]["L"]["total"] for r in part) == 630
        assert sum(sum(r["arms"]["L"]["types"]["types"]["states"].values()) for r in part) == 60


def study(name, folder=None, *, extended=False):
    path = PUBLIC / (name + ".json")
    data = build(folder) if folder else json.loads(path.read_text())
    arms = dict(full=MAIN + SENSITIVITY, library=MAIN) if extended else None
    verify(data, arms)
    if folder:
        write(path, data)
    return data
