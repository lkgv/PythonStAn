"""Reproduce S6R against its original locks. Independent native-client and owner audit."""

from __future__ import annotations

import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

from scripts.s3 import (
    agile_outcomes as reference,
    agile_positions as pos,
    agile_signals as a,
    agile_variants as v,
)
from scripts.v31.fp_domain import digest
from scripts.v31.fp_native_support import lines
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.s3_graph import filtered, included, panels
from scripts.v31.s3_tables import emit, read

LOCK = v.P / "scale3_agile_contracts.json"
BRANCHES = ("-V", "L", "Scan")
PROD = "Production"
METRICS = ("exported", "joint", "exact")
SUBJECTS = (23, 39, 41)
TASKS = tuple((i, m, True) for i in SUBJECTS for m in ("full", "library"))


def design():
    data = read(v.SPEC)
    v.restore(data)
    item = data["runs"]["s6r"]
    cells = {(*key[:2], k) for key in TASKS for k in BRANCHES}
    assert len(cells) == 18 and cells == set(map(tuple, item["lock"]["cells"]))
    return item


def sites(stage, base, uid, mode):
    if mode == "full":
        return pos.layout(stage, base, uid)
    tape = read(base / f"pilot_s6r_{uid}_library.json")
    parent = read(stage / f"s6r/library/{uid}/L_200.json")
    assert tape["uid"] == uid and tape["mode"] == mode
    assert tape["source"] == parent["source"]
    assert tape["raw"] == parent["raw"] and tape["edges"] == parent["edges"]
    owners = {i: canonical(k) for i, k, *_ in tape["scopes"]}
    return {int(i): (owners[s], *p) for i, (s, op, p) in tape["stmts"].items()}


def classify(uid, places, owner):
    incoming = owner["more"] + ([owner["header"]] if owner["header"] else [])
    unique = {tuple(r) for r in incoming}
    assert len(unique) == len(incoming)
    client = known = 0
    for target, version, stmt in unique:
        assert type(target) is type(version) is type(stmt) is int
        if stmt in places:
            known += 1
            client += not included(uid, PROD, places[stmt][0])
    return dict(steps=len(unique), clients=client, unmapped=len(unique) - known)


def inspect(uid, row, proof, where, observed, alignment, ids):
    assert row["settled"] and not row["exhausted"]
    assert digest(row) == proof["receipt"]
    assert digest(sorted(ids)) == proof["label_order"]
    obj = proof["views"][PROD]
    for b in row["projection"]["sites"]:
        assert where[b["stmt"]] == (canonical(b["scope"]), *b["span"])
    graph = panels(row, uid, PROD)
    for k in METRICS:
        assert obj["values"][k] == len(graph[k])
        assert sorted(ids[x] for x in graph[k] & observed) == obj["hits"][k]
    raw = lines(row["raw"])
    exported = lines(row["edges"])
    by = defaultdict(list)
    for a0, b0, line in raw & exported:
        by[a0, b0].append(line)
    links = defaultdict(list)
    for kind, site, c, t, line, alive in row["dispatch"]["supported"]:
        if not alive:
            continue
        x, y = canonical(c), canonical(t)
        assert (x, y, line) in raw & exported
        assert where[site][:2] == (x, line)
        links[site].append((kind, x, y))
    features = defaultdict(list)
    kinds = Counter()
    for owner in row["projection"]["supplemental"]["owners"]:
        detail = classify(uid, where, owner)
        kinds[owner["kind"]] += 1
        if not owner["open"]:
            assert not owner["targets"] and owner["kind"] in (
                "ScopedRegistryConstructor",
                "ScopedDirectConstructor",
            )
            continue
        assert owner["targets"]
        for site in owner["targets"]:
            local = [(x, y) for f, x, y in links[site] if f == owner["kind"]]
            assert local
            for x, y in local:
                features[x, y].append(
                    dict(
                        site=site,
                        family=owner["kind"],
                        aligned=(*where[site], y) in alignment,
                        **detail,
                    )
                )
    details = {}
    for x, y in graph["joint"] & observed:
        hosts = features[x, y]
        assert by[x, y]
        details[x, y] = dict(
            owned=hosts,
            lines=sorted(by[x, y]),
            linked=bool((x, y) in graph["linked"]),
            initializer=y.endswith(".__init__"),
        )
        assert not hosts or details[x, y]["linked"]
    audited = {k: digest(sorted(graph[k])) for k in METRICS}
    audited.update(
        closures=digest(obj["closed"]),
        dead=obj["values"]["dead"],
        audit=digest(obj["audit"]),
        refused=digest(obj["negatives"]),
        kinds=dict(kinds),
    )
    return graph, details, audited


def cell(base, folder, work, positions, uid, mode):
    where = sites(base, work, uid, mode)
    alignment, _ = pos.gold(base, positions, uid)
    shape = read(base / f"s6r/{mode}/{uid}/B_200.json")["projection"]["shape"]
    obs = reference.reference(base, uid, mode, shape["mro"], folder)
    ids = reference.identities(obs["trace"]["both"])
    observed = filtered(uid, PROD, ids)
    arms = {}
    for k in BRANCHES:
        file = f"{mode}/{uid}/{k}_200.json"
        row = read(base / "s6r" / file)
        proof = read(base / "s6r_proof" / file)
        arms[k] = inspect(uid, row, proof, where, observed, alignment, ids)
    changed = {}
    for arm in ("-V", "Scan"):
        other = arms[arm][0]
        own = arms["L"][0]
        for sign, gains, win in (
            ("+", own["joint"] - other["joint"], "L"),
            ("-", other["joint"] - own["joint"], arm),
        ):
            for pair in sorted(gains & observed):
                key = digest([uid, *pair])[:32]
                assert key not in changed.setdefault(arm, {})
                changed[arm][key] = dict(
                    sign=sign,
                    before=pair in other["exported"],
                    after=pair in own["exported"],
                    **arms[win][1][pair],
                )
    print(uid, mode, len(observed), {k: len(d) for k, d in changed.items()}, flush=True)
    return dict(
        uid=uid,
        mode=mode,
        arms={k: t[-1] for k, t in arms.items()},
        mapping=digest(sorted(where.items())),
        coordinates=digest(sorted(alignment)),
        changed=changed,
    )


def build(stage, folder, work, positions):
    lock = design()
    assert a.read(stage / "s6r/exploration.json") == (lock["lock"], lock["digest"])
    measures = list(a.coupled(stage, TASKS))
    attempts = list(a.amounts(stage, TASKS))
    cells = [cell(stage, folder, work, positions, u, m) for u, m, _ in TASKS]
    result = dict(ledger=lock["digest"], native=measures, attempts=attempts, cells=cells)
    verify(result, lock)
    use(LOCK, result)


def subset(rows, stem):
    index = {
        (str(r["uid"]), r["mode"], r["policy"]): {k: str(n) for k, n in r.items()} for r in rows
    }
    with (v.P / f"scale3_agile_signals_{stem}.csv").open() as file:
        legacy = list(csv.DictReader(file))
    assert len(legacy) == 10 and len(index) == len(rows) == 18
    for old in legacy:
        assert old == index[old["uid"], old["mode"], old["policy"]]


def verify(data, lock):
    assert data["ledger"] == lock["digest"]
    subset(data["native"], "native")
    subset(data["attempts"], "work")
    assert [(c["uid"], c["mode"], True) for c in data["cells"]] == list(TASKS)
    bundle = []
    for i, cell in enumerate(data["cells"]):
        uid, mode = cell["uid"], cell["mode"]
        assert set(cell["arms"]) == set(BRANCHES)
        same = set()
        for j, k in enumerate(BRANCHES):
            n = 3 * i + j
            primary = data["native"][n]
            work = data["attempts"][n]
            for r in [primary, work]:
                assert (r["uid"], r["mode"], r["policy"]) == (uid, mode, k)
            assert primary["lock"] == data["ledger"]
            assert primary["source"] == lock["lock"]["source"] and primary["run"] == work["run"]
            assert primary["first"] + primary["second"] == work["property_candidates_attempted"]
            assert work["total"] == sum(
                work[f]
                for f in ("property_candidates_attempted", "registry_attempt", "direct_attempts")
            )
            assert primary["owners"] == sum(cell["arms"][k]["kinds"].values())
            same.add((primary["labels"], primary["inputs"]))
            for field in METRICS:
                vals = data["native"][3 * i + 1]
                assert (
                    vals[field + "_hits"]
                    == primary[field + "_hits"]
                    + primary[field + "_guided_only"]
                    - primary[field + "_other_only"]
                )
            count = Counter(item["sign"] for item in cell["changed"].get(k, {}).values())
            assert set(count) <= {"+", "-"} and (count["+"], count["-"]) == (
                primary["joint_guided_only"],
                primary["joint_other_only"],
            )
            bundle.append(
                {**primary, **{key: value for key, value in work.items() if key not in primary}}
            )
        assert len(same) == 1
    return bundle


def changes(data):
    for cell in data["cells"]:
        for policy, delta in cell["changed"].items():
            for pair, row in sorted(delta.items()):
                carriers = row["owned"]
                yield dict(
                    uid=cell["uid"],
                    mode=cell["mode"],
                    control=policy,
                    pair=pair,
                    sign=row["sign"],
                    before=int(row["before"]),
                    after=int(row["after"]),
                    initializer=int(row["initializer"]),
                    linked=int(row["linked"]),
                    owners=len(carriers),
                    families=" ".join(sorted({o["family"] for o in carriers})),
                    exact_aligned=sum(1 for o in carriers if o["aligned"]),
                    client_steps=sum(1 for o in carriers if o["clients"]),
                    unmapped_steps=sum(1 for o in carriers if o["unmapped"]),
                    no_client=sum(1 for o in carriers if not o["unmapped"] and not o["clients"]),
                )


def main(write):
    data = read(LOCK)
    rows = verify(data, design())
    emit("agile_contract_runs", rows, write)
    emit("agile_contract_gains", changes(data), write)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable checks")
    flags = sys.argv[1:]
    if len(flags) == 5 and flags[0] == "--build":
        build(*map(Path, flags[1:]))
    elif flags != ["--check"]:
        raise SystemExit("Use --build STAGE LEXICAL WORK POSITIONS or --check")
    main(flags[0] == "--build")
