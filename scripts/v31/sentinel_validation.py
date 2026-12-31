"""Independent normal and exceptional outcomes under deliberate premise changes."""

from __future__ import annotations

from itertools import product

from scripts.v31.native_report import fingerprint
from scripts.v31.runtime_checks import VERSIONS, seal
from scripts.v31.sentinel_observe import CLIENT, CORE, METHODS


def receipt(folder):
    data = {}
    for v in VERSIONS:
        a, b = [seal(folder / k / f"deque-{v}.json") for k in ("one", "two")]
        assert a == b and a["source"] == [CORE, CLIENT] and a["version"] == v
        data[v] = dict(rows=a["rows"], repeats=[fingerprint(r) for r in (a, b)])
    return data


def bindings(panel):
    matched = {}
    for row in panel["records"].values():
        for q in row["refusals"]:
            for proof in q["passed"]:
                for u in proof["uses"]:
                    if u["body"]["source"] != CLIENT:
                        continue
                    for p in u["positions"]:
                        if p["origin"]:
                            method = u["body"]["name"].removeprefix("Deque.")
                            assert method not in matched
                            assert p["origin"]["omitted"] == [
                                ["expire_time", False],
                                ["tag", False],
                            ]
                            matched[method] = (u["call"][0], {c[0] for c in p["origin"]["calls"]})
    assert set(matched) == set(METHODS)
    return matched


def validate_case(row, assumptions, signature):
    method, hit, expire, tag, replace = signature
    assert row["method"] == method
    assert row["hit"] is hit
    assert row["changed_sentinel"] is replace
    assert row["expire_time"] is expire and row["tag"] is tag
    assert row["producer"] == ("peek" if method.startswith("peek") else "pull")
    call, possible = assumptions[method]
    assert row["call"] == call and (("fetch" in row) == hit)
    if hit:
        assert row["fetch"] in possible
    assert row["unchanged"] is (not hit and not (expire or tag))
    assert row["width"] == 2 + int(expire and tag)
    return outcome(row, hit, expire, tag, replace)


def outcome(row, hit, expire, tag, replace):
    if expire and tag:
        assert row["error"] == "ValueError" and not row["normal"]
        return "unpack error"
    if expire or tag:
        assert row["normal"] and row["kind"] == "NoneType" and not row["from_fetch"]
        return "metadata"
    return standard(row, hit, replace)


def standard(row, hit, replace):
    if hit:
        assert (
            row["normal"]
            and row["kind"] == "dict"
            and row["from_fetch"]
            and not row["old_sentinel"]
        )
        return "fetch"
    if replace:
        assert row["normal"] and not row["from_fetch"] and row["old_sentinel"]
        return "prior sentinel"
    assert row["error"] == "IndexError" and not row["normal"]
    return "guard raised"


def validate(data, panel):
    link = bindings(panel)
    assert set(data) == set(VERSIONS)
    for v in VERSIONS:
        rows = data[v]["rows"]
        assert rows == data[VERSIONS[0]]["rows"]
        report = dict(version=v, source=[CORE, CLIENT], rows=rows)
        assert data[v]["repeats"] == [fingerprint(report)] * 2
        design = product(METHODS, *[(False, True)] * 4)
        for row, key in zip(rows, design, strict=True):
            event = validate_case(row, link, key)
            qualified = not any(key[2:])
            assert not qualified or (event == "fetch" if key[1] else event == "guard raised")
            yield dict(
                version=v,
                method=row["method"],
                producer=row["producer"],
                call=row["call"],
                hit=int(row["hit"]),
                expire_time=int(row["expire_time"]),
                tag=int(row["tag"]),
                changed_sentinel=int(row["changed_sentinel"]),
                premises=int(qualified),
                width=row["width"],
                normal=int(row["normal"]),
                outcome=event,
                fetch=row.get("fetch"),
            )
