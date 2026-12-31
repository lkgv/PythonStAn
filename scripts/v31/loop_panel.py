"""Compare optional asyncio ancestor edges to the sealed whole-graph reference."""

from __future__ import annotations

from dataclasses import asdict

from scripts.v31.check_public import ledger
from scripts.v31.descriptor_trials import check_prior, classify, retry
from scripts.v31.extended_trials import ARMS, certify
from scripts.v31.native import dyn
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.profile_snapshot import source_digest
from scripts.v31.replay_micro import graphs, read
from scripts.v31.runtime_checks import VERSIONS

from pythonstan.clients_and_eval.asyncio_events_v31 import loop_events
from pythonstan.clients_and_eval.entry_events_v31 import _split


def source(case, expected):
    with dyn.isolated_case_workspace(case) as root:
        assert not any((root / p).exists() for p in ("ground_truth.json", "_spec.json"))
        assert source_digest(root) == expected
        result = {}
        for path in sorted(root.rglob("*.py")):
            name = ".".join(path.relative_to(root).with_suffix("").parts).removesuffix(".__init__")
            assert name not in result
            result[name] = path.read_text(encoding="utf8")
        return result


def controls(case, record, shared):
    first, reason = certify(case)
    check_prior(first, reason, shared["original"][case.case_id])
    extra, why = retry(case) if first is None else (None, None)
    check_prior(extra, why, record)
    invoke = first or (extra.invocation if extra else None)
    base = graphs(case, *shared["graphs"])
    return {a: _split(base[a], invoke).calls for a in ARMS}


def compare(case, table, baseline, record, src):
    assert record["digest"] == fingerprint(sorted(baseline))
    prior = classify(table, case, baseline)
    assert fingerprint(prior["score"]) == fingerprint(record["score"])
    result = loop_events(src, baseline)
    assert result.original == baseline and result.pairs >= baseline
    after = classify(table, case, result.pairs)
    gained = sorted(set(prior["missing"]) - set(after["missing"]))
    extra = sorted(set(after["extra"]) - set(prior["extra"]))
    assert set(prior["extra"]) <= set(after["extra"])
    assert set(after["missing"]) <= set(prior["missing"])
    assert len(gained) + len(extra) <= len(result.added)
    if result.events:
        assert not record.get("lost")
    else:
        assert prior == after
    return dict(
        prior=record["digest"],
        digest=after["digest"],
        score=after["score"],
        gained=gained,
        new_extra=extra,
        added=sorted(result.added),
        events=[asdict(e) for e in result.events],
    )


def dependencies():
    import json

    baseline = json.loads((PUB.parents[1] / "v3/static_controls.json").read_text())
    return dict(
        original=read("extended_entry")["results"],
        graphs=(
            baseline["details"]["H"],
            read("dynamic_dispatch"),
            read("entry_dispatch"),
            read("anchors"),
            read("finite_4096")["results"],
            ledger(),
        ),
    )


def study():
    prev = read("descriptor_entry")
    snapshots = read("cpython_profiles")["runs"]
    shared = dependencies()
    rows = {}
    for case in dyn.discover_pydysem_cases():
        key = case.case_id
        assert key not in rows
        item = prev["results"][key]
        digests = {snapshots[v]["original"]["observations"][key]["source"] for v in VERSIONS}
        (expected,) = digests
        src = source(case, expected)
        baseline = controls(case, item, shared)
        table = dyn.build_case_symbol_table(case.case_dir)
        rows[key] = {a: compare(case, table, baseline[a], item["arms"][a], src) for a in ARMS}
        if item["proof"] or item["certified_earlier"]:
            assert not any(e["events"] for e in rows[key].values())
    assert len(rows) == 160 and set(rows) == set(prev["results"])
    return dict(controls=fingerprint(prev), results=rows)
