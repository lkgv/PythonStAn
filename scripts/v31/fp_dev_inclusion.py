"""Post-solve observer join on fixed type coordinates and function identities."""
from __future__ import annotations

import json
from collections import Counter

from pythonstan.clients_and_eval import state_inclusion_auditor as sia
from pythonstan.clients_and_eval.library_types_v31 import exposed_formals, open_formals
from scripts.v31.check_identity_all import evidence
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_inclusion import audit, classification, counts, inventory, structure
from scripts.v31.fp_library import library
from scripts.v31.fp_micro_scores import frontend
from scripts.v31.fp_silence import summarise
from scripts.v31.identity_audit import erase
from scripts.v31.native import canonical, is_test
from scripts.v31.native_report import fingerprint
from scripts.v31.runtime_inclusion import exit_sites, records_for
from scripts.v31.runtime_witness import by_site, calls, captures_for, labels, merge, summary


def _chains(capture, mro):
    index = {}
    for chain in capture["hierarchy"]:
        if chain and is_test(chain[0]) and chain[0] in mro:
            index.setdefault(chain[0], set()).add(tuple(chain))
    return index


def _observers(captures):
    return len(captures) == 2 and {c["kind"] for c in captures} == {"monitor", "profile"}


def external_bases(captures, mro):
    """Require a full-tree subtype witness and two matching runtime chains.

    Keep these post-solve facts separate from the library's class hierarchy.
    Only the one-way child-to-parent inclusion can be corroborated this way.
    """
    if not _observers(captures):
        return {}
    left, right = (_chains(c, mro) for c in captures)
    result = {}
    for child, chains in left.items():
        if len(chains) != 1 or right.get(child) != chains:
            continue
        chain, = chains
        if len(set(chain)) != len(chain):
            continue
        for parent in chain[1:]:
            if parent in mro and parent in mro[child] and not is_test(parent):
                result.setdefault(child, {})[parent] = chain
    return result


def classify_external(rows, external, shape):
    """Adjudicate only named project parent types. Preserve every raw failure."""
    resolved = []
    for r in rows:
        if r["state"] != "closed" or not r["missed"] or r["dead"]:
            continue
        reasons = {}
        for concrete in r["missed"]:
            if concrete in shape["mro"]:
                continue
            parents = external.get(concrete, {})
            for t in r["predicted"]:
                if t in shape["mro"] and t in parents:
                    reasons[concrete] = dict(parent=t, chain=parents[t])
                    break
        if set(reasons) == set(r["missed"]):
            resolved.append(dict(site=r["site"], proof=reasons))
    return resolved


def old(uid):
    return json.loads((WORK / "p57" / f"analysis-identity-{uid}.json").read_text())


def observations(folder, uid):
    captures = captures_for(folder, uid)
    original = old(uid)
    metadata = []
    for c, prior in zip(captures, original["captures"], strict=True):
        info = summary(erase(c))
        assert info["digest"] == prior["digest"], (uid, c["kind"])
        for k in ("kind", "uid", "revision", "pytest", "collected", "outcomes", "events", "call_lines"):
            assert info[k] == prior[k], (uid, k)
        metadata.append(dict(
            kind=c["kind"], collected=c["collected"], outcomes=c["outcomes"],
            revision=c["revision"], pytest=c["pytest"], digest=info["digest"],
            previous=prior["digest"], historical=prior["old_digest"], enriched=fingerprint(c), event_counts=info["events"],
            call_lines=info["call_lines"],
        ))
    typed = merge(*(labels(erase(r), "passed") for r in captures))
    trace = merge(*(calls(r, "passed") for r in captures))
    seen = by_site(typed["both"])
    panel = [r for r in original["withdrawn"] if r["production"]]
    assert all(tuple(r["site"]) in seen for r in panel)
    return dict(metadata=metadata, trace=trace, types=seen, evidence=evidence(captures, "passed"),
                panel=panel, all_sites=len(by_site(typed["either"])),
                external=external_bases(captures, structure(uid)["mro"]))


def model_shape(uid, mode):
    if mode == "full":
        return structure(uid)
    project = frontend(library(uid, MASK / str(uid)))
    mro = {q: sorted(v) for q, v in sia.build_project_mro_map(project).items()}
    checks = [[*k, sia._cfg_reaches_normal_exit(project.sym_index.get_cfg(sid))]
              for k, sid in sorted(exit_sites(project).items())]
    return dict(uid=uid, mro=mro, exits=checks, external=sorted(exposed_formals(project.sym_index)))


def residual(r):
    return bool(r["state"] == "closed" and r["missed"]) or r["dead"]


def findings(rows):
    return [r for r in rows if residual(r) or (r["state"] == "closed" and r["raw"])]


def audit_projection(shape, obs, pred, mode):
    rows = audit(shape, obs["types"], obs["evidence"], pred)
    if mode == "library":
        rows = [r for r in rows if r["production"]]
    summary_rows = dict(Production=counts(rows, True))
    if mode == "full":
        summary_rows["All"] = counts(rows, False)
    panel = []
    for r in obs["panel"]:
        key = tuple(r["site"])
        state = classification(pred.get(key))
        panel.append(dict(
            site=key, original=r["states"]["Native.O2"][0], current=state,
            candidates=pred[key][0] if key in pred else (),
            open_flag=pred[key][1] if key in pred else None,
        ))
    external = classify_external(rows, obs["external"], shape) if mode == "library" else []
    return dict(summary=summary_rows, flags=findings(rows), external=external,
                states=Counter(r["current"] for r in panel), panel=panel, digest=digest(rows))


def type_safety(row, shape, obs, mode):
    # Exposure from a removed test tree must never enter the production-only hierarchy.
    result = {}
    for key in ("types", "legacy"):
        verdict = audit_projection(shape, obs, inventory(row, key), mode)
        verdict.update(publication=digest(row[key]), projection=key)
        result[key] = verdict
    if mode == "library":
        surface = frozenset(map(tuple, shape["external"]))
        wider = open_formals(records_for(row), surface)
        expanded = [(r.module, r.lexical_scope, r.var_location, r.inferred_types, r.has_open_boundary)
                    for r in wider.records]
        projected = audit_projection(shape, obs, inventory(dict(types=expanded)), mode)
        projected.update(publication=digest(expanded), projection="named_arguments",
                         addressable=len(surface), withdrawals=len(wider.withdrawn))
        for r in projected["panel"]:
            if tuple(r["site"]) in surface and r["open_flag"] is not None:
                assert r["open_flag"]
        result["named_arguments"] = projected
    return result


def functions_in(edges):
    return {v for pair in edges for v in pair}


def executed(obs, truth, mode):
    named = {canonical(m + "." + q) for m, q, _ in obs["types"]}
    active = functions_in(obs["trace"]["both"]) | named
    choices = dict(archived=functions_in(truth), cpython=active,
                   combined=active | functions_in(truth),
                   sensitivity=functions_in(obs["trace"]["either"]) | active | functions_in(truth))
    if mode == "library":
        return {k: {q for q in names if not is_test(q)} for k, names in choices.items()}
    return choices


def negative_safety(row, programs):
    # The published classifier's default scope is common across modes. Explicitly list omissions.
    results = {}
    for name, executed_names in programs.items():
        report = summarise(row, executed_names)
        left, right = report["before"], report["after"]
        assert left["unclassified"] == right["unclassified"]
        omissions = left["unclassified"]
        for rec in (left, right):
            del rec["unclassified"]
            rec.update(omitted=len(omissions), drivers=sum(is_test(q) for q in omissions),
                       missing_digest=digest(omissions))
        results[name] = report
    return results
