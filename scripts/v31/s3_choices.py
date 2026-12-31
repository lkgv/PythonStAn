"""Selection agreement and exact expression coverage, after sealed independent runs."""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
import json
import sys

from pythonstan.untrusted_llm.fixpoint_prompts import token_id
from scripts.v31.fp_dev_alignment import native_index
from scripts.v31.fp_domain import digest
from scripts.v31.fp_native_support import lines
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.s3_graph import filtered
from scripts.v31.s3_solve import filename
from scripts.v31.s3_type_scores import reference


def attach(row, physical):
    # A raw unit may be a synthetic child. Map a statement only with checked
    # ownership and its complete span. Keep the original raw graph unchanged.
    sites = {r["stmt"]: r for r in row["projection"]["sites"]}
    mapped = {}
    for key, record in physical["children"].items():
        actual, owner, *span = record
        point = sites[int(key)]
        assert point["scope"] == actual and span == point["span"]
        mapped[int(key)] = owner
    return dict(mapped=mapped, sites=sites, idx=native_index(row),
                published=lines(row["edges"]), strict=lines(row["raw"]) & lines(row["edges"]))


def unique(point, physical_sites):
    if len(point["positions"]) != 1:
        return None
    scope, *span = point["span"]
    ident, = point["positions"]
    stmt = physical_sites["sites"][ident]
    assert span == stmt["span"] and scope == physical_sites["mapped"].get(ident, stmt["scope"])
    return stmt


def track(index, point, key, observed, owner):
    idx = index["idx"]
    submitted, reason = idx["selections"][key]
    proposals = [canonical(t) for t in submitted]
    offered = set(proposals)
    stmt = unique(point, index)
    accepted, raw, exported, exact, joint = set(), set(), set(), set(), set()
    if stmt:
        accepted = set(idx["accepted"][stmt["stmt"]])
        exact = set(stmt["exact"])
        raw = exact | set(stmt["heuristic"])
        line = point["span"][1]
        exported = {q for q in raw if (owner, q, line) in idx["client"]}
        joint = {q for q in exact if (owner, q, line) in index["strict"]}
    return dict(n=len(proposals), reason=reason, selected=bool(offered & observed),
                first=bool(proposals and proposals[0] in observed),
                accepted=bool(offered & observed & accepted), recovered=bool(offered & observed & exported),
                native=bool(raw & observed), exact=bool(exact & observed), joint=bool(joint & observed),
                ordinary=bool(observed & exported), signature=digest(proposals))


def compare(indexes, key, point, observations):
    p0, model = indexes
    correct = observations.get(tuple(point["span"]), set())
    names = list(map(canonical, point["choices"]))
    fixed = canonical(point["static"])
    displayed = canonical(min(point["choices"], key=token_id))
    primary = list(map(canonical, p0["idx"]["selections"][key][0]))
    response = list(map(canonical, model["idx"]["selections"][key][0]))
    first = response[0] if response else None
    return dict(ticket=point["ticket"], kind=point["kind"], size=len(names),
                positions=len(point["positions"]), child=len(point["child"]), labels=len(correct),
                included=len(correct & set(names)), one=fixed in correct, rank1=names[0] in correct,
                display1=displayed in correct, tie=point["weights"].count(point["weights"][0]) > 1,
                corrected=fixed != names[0], static_available=primary == [fixed],
                agrees=first == fixed, contains=fixed in response, display=first == displayed,
                ranked=first == names[0], equal=primary == response, outside=len(set(response)-set(names)),
                static=track(p0, point, key, correct, point["span"][0]),
                model=track(model, point, key, correct, point["span"][0]))


def summarize(rows):
    out = Counter()
    for r in rows:
        a, b = r["static"], r["model"]
        tie = bool(r["included"]) and not r["one"]
        hard = tie and r["size"] > 1
        multiple = r["size"] > 1
        out.update(questions=1, multiple=multiple, ranked_diff=r["corrected"], model_answers=b["n"] > 0,
                   shared_head=r["agrees"], shared_head_multi=r["agrees"] and multiple,
                   ranked_head=r["ranked"], displayed_head=r["display"], exactly_equal=r["equal"],
                   contains=r["contains"], static_seeds=a["n"], model_seeds=b["n"],
                   witnesses=r["labels"], displayed_witnesses=r["included"], seen_sites=r["labels"] > 0,
                   seen_in_menu=r["included"] > 0, rank1_hits=r["rank1"], static_hits=r["one"],
                   model_head_hits=b["first"], model_hits=b["selected"], second_chance=tie,
                   rescued=b["selected"] and tie, rescued_first=b["first"] and tie,
                   multi_opportunities=hard, multi_rescued=b["selected"] and hard,
                   static_ok_lost=r["one"] and not b["selected"], synthetic=bool(r["child"]),
                   unique=r["positions"] == 1, ambiguous=r["positions"] > 1)
        for label, record in (("P0", a), ("L", b)):
            for stage in ("selected", "accepted", "recovered", "ordinary", "native", "exact", "joint"):
                out[label + "_" + stage] += record[stage]
    return out


def audit(base, tag, folder, uid, mode):
    frozen = json.loads((base / "physical" / mode / f"{uid}.json").read_bytes())
    observed = reference(base, uid, mode, {}, folder)
    expressions = filtered(uid, "Production", observed["expression"])
    mapped = defaultdict(set)
    for *point, q in expressions:
        mapped[tuple(point)].add(q)
    indexes = []
    for arm in ("P0", "L"):
        r = json.loads(filename(base, tag, mode, uid, arm, 200).read_bytes())
        assert r["source_sha256"] == frozen["source"]
        index = attach(r, frozen)
        assert set(index["idx"]["selections"]) == frozen["records"].keys()
        indexes.append(index)
    rows = [compare(indexes, k, row, mapped) for k, row in frozen["records"].items()]
    use(base / (tag + "_choices") / mode / f"{uid}.json", dict(uid=uid, mode=mode, rows=rows))
    print(uid, mode, dict(summarize(rows)), flush=True)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 5:
        raise SystemExit("Use STAGING TAG TYPE_FOLDER UID ...")
    for uid in sys.argv[4:]:
        for mode in ("full", "library"):
            audit(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), int(uid), mode)
