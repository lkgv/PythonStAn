"""A supplemental, fail-closed interpretation of the ten class-object discrepancies."""

from __future__ import annotations

from collections import defaultdict

from scripts.v31.native_report import fingerprint, load
from scripts.v31.replay_type_witness import expand
from scripts.v31.runtime_witness import BACKENDS, captures_for, summary

from pythonstan.clients_and_eval.dynamic_truth_tracer import _lexical_scope


def erase(raw):
    """Remove additional details, recovering the original distinct type events."""
    projected = {}
    for phase, events in raw["types"].items():
        projected[phase] = sorted({(m, q, l, n, v[0], a) for m, q, l, n, v, a in events})
    return dict(raw, types=projected)


def events(raw, sites):
    out = set()
    for group, observed in raw["types"].items():
        for mod, scope, line, var, info, op in observed:
            site = mod, _lexical_scope(scope), var
            if site in sites:
                out.add((*site, group, line, op, *info))
    return [list(t) for t in sorted(out)]


def capture(folder, original):
    result = []
    sites = {tuple(e["site"]) for e in expand(original["errors"]) if e["kind"] == "inclusion"}
    for raw in captures_for(folder, 46):
        result.append(
            dict(
                kind=raw["kind"],
                capture=fingerprint(raw),
                projection=summary(erase(raw)),
                at_sites=events(raw, sites),
            )
        )
    return result


def predictions(original):
    out = []
    keys = {tuple(e["site"]) for e in expand(original["errors"])}
    for a in original["prior"]:
        fam, arm = a["family"], a["arm"]
        table = load(fam, arm, 46)["types"]
        assert fingerprint(table) == a["types"]
        out.append(
            dict(
                family=fam,
                arm=arm,
                types=a["types"],
                rows=[r for r in table if tuple(r[:3]) in keys],
            )
        )
    return out


def evidence_level(expected, is_class, name, how):
    if is_class is not True or not name or expected != ["builtins.type[" + name + "]"]:
        return "unresolved"
    local = "<locals>" in name.split(".")
    if how == "local" and local:
        return "local_name"
    if how == "identical" and not local:
        return "module_identity"
    return "unresolved"


def class_check(expected, truth, missed, values):
    """Every binding at the coordinate must support the unerased singleton target."""
    if not values or not expected or not missed or set(missed) != set(truth):
        return "unresolved"
    if {t for t, *_ in values} != set(missed):
        return "unresolved"
    outcomes = {evidence_level(expected, flag, name, how) for _, flag, name, how in values}
    return next(iter(outcomes)) if len(outcomes) == 1 else "unresolved"


def decide(event, matches, first, second):
    if event["closed_pred"] != ["builtins.type"] or first != second:
        return "unresolved"
    if len(matches) != 1 or matches[0][-1] is not False:
        return "unresolved"
    return class_check(matches[0][3], event["truth"], event["missed"], first)


def observations(data, original):
    assert len(data) == len(BACKENDS) == len(original["captures"])
    indices = []
    for raw, prior, kind in zip(data, original["captures"], BACKENDS, strict=True):
        assert raw["kind"] == prior["kind"] == kind
        # A rerun whose projection differs must be reported separately.
        assert raw["projection"] == prior, "Changed observation corpus"
        assert len(raw["capture"]) == 64 and int(raw["capture"], 16) >= 0
        idx = defaultdict(set)
        seen = set()
        for m, q, n, phase, line, op, t, v, name, how in raw["at_sites"]:
            assert line >= 1 and op in ("start", "return", "suspend")
            assert type(v) is bool and how in ("other", "unresolved", "local", "identical")
            assert phase in ("passed", "failed", "skipped")
            event = m, q, n, phase, line, op, t, v, name, how
            assert event not in seen
            seen.add(event)
            idx["all", m, q, n].add((t, v, name, how))
            if phase == "passed":
                idx[phase, m, q, n].add((t, v, name, how))
        indices.append(idx)
    return indices


def prediction_index(data, original):
    assert len(data) == len(original["prior"])
    idx = defaultdict(list)
    known = {tuple(r["site"]) for r in expand(original["errors"])}
    for old, arm in zip(original["prior"], data, strict=True):
        assert all(arm[k] == old[k] for k in ("family", "arm", "types"))
        for row in arm["rows"]:
            site = tuple(row[:3])
            assert site in known and len(row) == 5
            idx[arm["family"], arm["arm"], *site].append(row)
    return idx


def adjudicate(evidence, original):
    assert original["uid"] == 46 and original["matched"] is False
    first, second = observations(evidence["observers"], original)
    lookup = prediction_index(evidence["snapshots"], original)
    for row in expand(original["errors"]):
        if row["source"] != "both" or row["kind"] != "inclusion":
            continue
        mod, scope, var = row["site"]
        key = row["phase"], mod, scope, var
        choices = lookup[row["family"], row["arm"], mod, scope, var]
        verdict = decide(row, choices, first[key], second[key])
        yield dict(
            phase=key[0],
            family=row["family"],
            arm=row["arm"],
            production=int(row["production"]),
            module=mod,
            scope=scope,
            binding=var,
            observed=" ".join(row["truth"]),
            missed=" ".join(row["missed"]),
            predicted=" ".join(t for r in choices for t in r[3]),
            distinct_profile=len(first[key]),
            distinct_monitor=len(second[key]),
            original_flag=1,
            interpretation=verdict,
        )
