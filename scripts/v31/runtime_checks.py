"""Check repeated CPython observations against public synthetic benchmark inputs."""

from __future__ import annotations

import json
from pathlib import Path

from benchmark.pydysem import evaluate_pydysem as dyn
from scripts.v31.descriptor_trials import normalized
from scripts.v31.profile_context import focus, instrumented
from scripts.v31.profile_snapshot import digest, source_digest

VERSIONS = ("3.12.14", "3.13.5")


def seal(path):
    body = path.read_bytes()
    parsed = json.loads(body)
    canonical = json.dumps(parsed, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    assert canonical.encode() == body
    return parsed


def load_experiment(folder):
    runs = {}
    for v in VERSIONS:
        key = "cpython-" + v + ".json"
        a, b = (seal(folder / p / key) for p in ["one", "two"])
        assert a == b and a["version"] == v
        runs[v] = dict(
            original=a, repeats=[digest(a), digest(b)], contexts=seal(folder / "detail" / key)
        )
    return dict(runs=runs, observer=digest(instrumented(dyn._PROFILE_RUNNER)))


def scope(root, filename, qualname):
    assert not Path(filename).is_absolute() and ".." not in Path(filename).parts
    full = root / filename
    assert full.is_file()
    result = dyn.normalize_runtime_frame_scope(str(root), str(full), qualname)
    return dyn._format_frame_qualname(*result) if result else None


def caller_evidence(case, table, rows, supplied):
    pairs = set()
    evidence = []
    for source, aname, line, dest, bname, first, active, stack in rows:
        assert line > 0 and first > 0 and active >= first
        assert len(stack) < 12 and all(isinstance(s, str) for s in stack)
        a = scope(case.case_dir, source, aname)
        b = scope(case.case_dir, dest, bname)
        pair = dyn.normalize_case_edge(table, a, b) if a and b else None
        if pair is None or pair[0] == pair[1]:
            continue
        pairs.add(pair)
        evidence.append(
            dict(
                case=case.case_id,
                caller=pair[0],
                source_line=line,
                callee=pair[1],
                definition_line=first,
                active_line=active,
                skipped_frames=len(stack),
                nearest_external=stack[0] if stack else "",
            )
        )
    assert pairs == supplied
    return evidence


def validate_case(case, table, observation):
    assert observation["source"] == source_digest(case.case_dir)
    assert observation["returns"][0] == digest(case.expected_return)
    assert len(observation["returns"]) == len(case.feasible_triggers)
    measured = set(map(tuple, observation["pairs"]))
    assert len(measured) == len(observation["pairs"])
    assert measured == normalized(table, case.exact_call_edges), case.case_id
    assert measured.isdisjoint(normalized(table, case.decoy_edges))
    assert observation["sites"] >= observation["checked"] == len(case.sidecar_ground_truth)
    assert not observation["discrepancies"]
    assert len(bytes.fromhex(observation["types"])) == 32
    return measured


def inventories(detail, observation):
    rows = detail["types"]
    assert observation["types"] == digest(rows)
    values = {(m, f, k): tuple(v) for m, f, k, v in rows}
    assert len(rows) == len(values) == observation["sites"]
    return values


def field(rows, coord, labels):
    assert coord[-1] == "v"
    [(name, key, identity, has_key, agrees, raw_type)] = rows
    assert name == coord[1] and identity and agrees
    assert (dyn.canonical_runtime_type_name(raw_type),) == labels
    return dict(key=key, iteration="items" if has_key else "values", raw_type=raw_type)


def type_changes(case, reports, contexts):
    a, b = (inventories(c, r) for c, r in zip(contexts, reports, strict=True))
    assert a.keys() == b.keys()
    for k in sorted(a):
        if a[k] == b[k]:
            continue
        earlier, later = (
            field(c["last_fields"], k, t[k]) for c, t in zip(contexts, (a, b), strict=True)
        )
        assert earlier["iteration"] == later["iteration"]
        yield dict(
            case=case.case_id,
            module=k[0],
            function=k[1],
            variable=k[2],
            in_sidecar=int(k in case.sidecar_ground_truth),
            iteration=earlier["iteration"],
            prior_key=earlier["key"],
            prior_type=earlier["raw_type"],
            later_key=later["key"],
            later_type=later["raw_type"],
        )


def select_experiment(rows, controls, previous):
    assert set(rows["runs"]) == set(VERSIONS)
    assert rows["observer"] == digest(instrumented(dyn._PROFILE_RUNNER))
    records, contexts = [], []
    for version in VERSIONS:
        item = rows["runs"][version]
        base = item["original"]
        assert base["version"] == version and base["profiler"] == digest(dyn._PROFILE_RUNNER)
        assert item["repeats"] == [digest(base)] * 2
        assert set(base["observations"]) == set(controls)
        records.append(base["observations"])
        contexts.append(item["contexts"])
    selected = focus(*records, previous)
    assert all(set(c) == selected for c in contexts)
    return records, contexts, selected


def reconcile(row, previous):
    result, changes, frames = [], [], []
    cases = {c.case_id: c for c in dyn.discover_pydysem_cases()}
    assert len(cases) == 160 and set(cases) == set(previous)
    records, contexts, selected = select_experiment(row, cases, previous)
    for name, c in cases.items():
        table = dyn.build_case_symbol_table(c.case_dir)
        left, right = reports = [r[name] for r in records]
        a, b = (validate_case(c, table, r) for r in reports)
        assert a == b and left["returns"] == right["returns"]
        assert left["sites"] == right["sites"]
        if name in selected:
            details = [d[name] for d in contexts]
            assert details[0]["visits"] == details[1]["visits"]
            frames.extend(caller_evidence(c, table, details[0]["visits"], a))
            changes.extend(type_changes(c, reports, details))
        result.append(
            dict(
                case=name,
                triggers=len(left["returns"]),
                pairs=len(a),
                recorded_sites=left["sites"],
                sidecar_sites=left["checked"],
                same_type_map=int(left["types"] == right["types"]),
                context=int(name in selected),
            )
        )
    return result, changes, frames
