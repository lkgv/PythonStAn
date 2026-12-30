"""Reconcile the PyJWT client observations with the two registered effect paths."""

from __future__ import annotations

import json
from collections import Counter

from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.registry_counts import canonical_fields

FUNCTION = "jwt.algorithms.get_default_algorithms"
FILE = "jwt/algorithms.py"
EDITIONS = ("original", "masked")
MODES = ("base", "extra")


def upstream(root):
    raw = json.loads((root / "tests/observation.json").read_text())
    results = raw["outcomes"]
    assert raw["status"] == 0
    labels = Counter(results.values())
    assert set(labels) <= {"passed", "skipped", "xfail"}
    return dict(**labels, total=len(results), digest=fingerprint(results))


def read(directory):
    data = {}
    for edition in EDITIONS:
        root = directory / edition
        rows = {m: json.loads((root / m / "observation.json").read_text()) for m in MODES}
        data[edition] = dict(tests=upstream(root), maps=rows)
    return data


def check_path(raw, fields, mode, digest, masked):
    assert raw["mode"] == mode and raw["digest"] == digest
    assert raw["python"].startswith("3.12.")
    values = raw["entries"]
    assert set(values) == set(fields) == set(raw["ordinary_names"])
    assert raw["independent"] and raw["removed"] in values
    assert raw["mutated"] + 1 == raw["untouched"] == len(fields)
    for key, row in values.items():
        site = row["site"]
        assert not row["conflict"] and row["matched"] is (site is not None)
        assert row["name"].isidentifier()
        if site is not None:
            assert len(site) == 4 and all(type(n) is int and n >= 0 for n in site)
            if masked:
                assert ".".join(map(str, site)) == fields[key]
    return {key: row["name"] for key, row in values.items()}


def check_tests(results):
    assert set(results) == set(EDITIONS)
    a, b = (results[k]["tests"] for k in EDITIONS)
    assert a == b
    assert len(bytes.fromhex(a["digest"])) == 32
    assert a["total"] == sum(a.get(k, 0) for k in ("passed", "skipped", "xfail"))
    assert a["passed"] > 0


def compare(results, proof):
    check_tests(results)
    src = json.loads((PUB / "pilot_sources.json").read_text())
    (pilot,) = [x for x in src if x["uid"] == 15]
    masked = json.loads((PUB / "masked_inputs.json").read_text())["15"]
    names = {}
    data = []
    for edition, source in zip(EDITIONS, (pilot, masked), strict=True):
        for mode, case in zip(MODES, proof["cases"], strict=True):
            (branch,) = case["when"]
            assert branch.endswith("-" if mode == "base" else "+")
            fields = canonical_fields(case)
            raw = results[edition]["maps"][mode]
            expected = check_path(raw, fields, mode, source["files"][FILE], edition == "masked")
            assert names.setdefault(mode, expected) == expected
            matched = sum(e["matched"] for e in raw["entries"].values())
            data.append(
                dict(
                    edition=edition,
                    mode=mode,
                    keys=len(fields),
                    identified=matched,
                    unobserved=len(fields) - matched,
                    conflicts=0,
                    after_delete=raw["mutated"],
                )
            )
    assert set(names["base"].items()) < set(names["extra"].items())
    return data
