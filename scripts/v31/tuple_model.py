"""Reconcile the fixed arity jobs, checked proposals and independent concrete observations."""

from __future__ import annotations

from hashlib import sha256
from itertools import product

from scripts.v31.native_report import fingerprint
from scripts.v31.provider import MODEL, canonical
from scripts.v31.runtime_checks import VERSIONS, seal
from scripts.v31.tuple_inventory import identifier, inputs, schedule
from scripts.v31.tuple_metrics import novel, selector, specific
from scripts.v31.tuple_observe import DEFAULTS, SOURCE, TARGETS
from scripts.v31.tuple_validation import compare

from pythonstan.tcb_core.gates.tuple_results_v31 import admit
from pythonstan.untrusted_llm.tuple_proposals_v31 import parse


def checked(raw, names):
    answer = parse(raw, tuple(names))
    if answer is None:
        return dict(pair=[], widths=[])
    pair, widths = answer
    return dict(pair=list(pair), widths=list(widths))


def keys(pair):
    for values in product((False, True), repeat=2):
        yield tuple(sorted(zip(pair, values, strict=True)))


def acceptances(body, source, record):
    if not record["pair"]:
        return []
    return [
        admit(source, body, key, w) is not None if w is not None else False
        for key, w in zip(keys(record["pair"]), record["widths"], strict=True)
    ]


def collect(folder, plan):
    repeated, jobs = schedule(folder / "masked")
    assert canonical(repeated) == canonical(plan)
    private = folder / "private"
    assert canonical(jobs) == canonical(seal(private / "arity.json"))
    replies = seal(private / "arity.responses.json")
    bodies = {
        identifier(17, b): (b, source)
        for b, _, prod, source in inputs(folder / "masked", 17)
        if prod
    }
    entries = {m["label"]: m for m in plan["inventory"] if m["request"]}
    result = {}
    for job, response in zip(jobs, replies, strict=True):
        label = job["label"]
        meta = entries[label]
        digest = sha256((MODEL + canonical(job)).encode()).hexdigest()
        assert digest == meta["request"] == response["request_sha256"]
        assert response["from_real_api"] == 1 and label not in result
        ans = (
            checked(response["content"], meta["parameters"])
            if response["status"] == "ok"
            else dict(pair=[], widths=[])
        )
        body, text = bodies[label]
        result[label] = dict(
            request=digest, status=response["status"], **ans, accepted=acceptances(body, text, ans)
        )
    assert result.keys() == entries.keys()
    return dict(schedule=fingerprint(plan), answers=result)


def model_cases(meta, table, answer):
    pair = answer["pair"]
    view = {k: answer[k] for k in ("pair", "widths")}
    assert checked(canonical(view), meta["parameters"]) == view
    assert pair or not answer["accepted"]
    if not pair:
        return
    for k, w, ok in zip(keys(pair), answer["widths"], answer["accepted"], strict=True):
        result = table[k]
        proved = result.get("width")
        assert ok is (w is not None and w == proved)
        yield dict(
            name=meta["body"]["name"].removeprefix("Cache."),
            first=k[0][0],
            a=int(k[0][1]),
            second=k[1][0],
            b=int(k[1][1]),
            guess=w,
            width=proved,
            accepted=int(ok),
            abstained=int(w is None),
            novel=int(ok and novel(table, k)),
            isolated=int(ok and specific(table, k)),
            refusal=result["refusal"],
        )


def compare_selectors(meta, table, answer, account):
    label = meta["label"]
    req = meta["request"]
    assert account["experiment"] == label and answer["request"] == req == account["request_sha256"]
    assert answer["status"] == account["status"]
    assert answer["status"] == "ok" or not answer["pair"]
    rows = list(model_cases(meta, table, answer))
    baseline = selector(table, meta["static"])
    proposal = selector(table, answer["pair"])
    name = meta["body"]["name"].removeprefix("Cache.")
    report = dict(
        name=name,
        request=req,
        status=answer["status"],
        pair=" ".join(answer["pair"]),
        static_pair=" ".join(meta["static"]),
        agreement=int(answer["pair"] == meta["static"]),
        static=baseline["proofs"],
        recomputed=proposal["proofs"],
        proposed=sum(r["guess"] is not None for r in rows),
        accepted=sum(r["accepted"] for r in rows),
        novel=sum(r["novel"] for r in rows),
        isolated=sum(r["isolated"] for r in rows),
        input_tokens=int(account["input_tokens"]),
        cached=int(account["cache_hit_tokens"]),
        output_tokens=int(account["completion_tokens"]),
        estimated_usd=account["estimated_usd"],
    )
    return report, rows


def capture(folder):
    out = {}
    for version in VERSIONS:
        path = f"disk-{version}.json"
        one, two = [seal(folder / ("after-" + name) / path) for name in ("challenge", "challenge2")]
        assert one == two and one["version"] == version and one["source"] == SOURCE
        out[version] = dict(rows=one["rows"], hashes=[fingerprint(p) for p in (one, two)])
    return dict(source=SOURCE, defaults=list(DEFAULTS), repeats=out)


def challenges(data, version):
    assert data["source"] == SOURCE and canonical(data["defaults"]) == canonical(DEFAULTS)
    assert set(data["repeats"]) == set(VERSIONS)
    section = data["repeats"][version]
    received = dict(version=version, source=SOURCE, rows=section["rows"])
    assert section["hashes"] == [fingerprint(received)] * 2
    cases = product(TARGETS[:-1], range(len(DEFAULTS)), (False, True), (False, True))
    for (name, idx, a, b), item in zip(cases, section["rows"], strict=True):
        assert item["name"] == name and type(item["variant"]) is int and item["variant"] == idx
        assert item["expire_time"] is a and item["tag"] is b and item["normal"] is True
        if not a and not b:
            expected = DEFAULTS[idx]
            assert item["kind"] == type(expected).__name__
            assert item["width"] == (len(expected) if type(expected) is tuple else None)
        yield item


def observe(item, lookup, guesses, version):
    name = item["name"]
    a, b = item["expire_time"], item["tag"]
    table, detail = lookup[name]
    k = (("expire_time", a), ("tag", b))
    result = table[k]
    vote = guesses.get((name, k))
    claim = vote["guess"] if vote else None
    ok = bool(vote and vote["accepted"])
    width = item.get("width")
    line = compare(item, result, detail["rows"]) if item["normal"] else None
    if ok and item["normal"]:
        assert line is not None and claim == width
    tested = item["normal"] and claim is not None
    example = "explicit" if "variant" in item else "standard"
    return dict(
        version=version,
        mode=example,
        name=name,
        hit=int(item.get("hit", False)),
        variant=item.get("variant"),
        expire_time=int(a),
        tag=int(b),
        kind=item.get("kind", item.get("exception")),
        normal=int(item["normal"]),
        width=width,
        claim=claim,
        tested=int(tested),
        admitted=int(ok),
        verified=int(line is not None),
        contradiction=int(tested and claim != width),
        return_line=line,
    )


def validation(observations, extra, materials, cases):
    lookup = {
        m["body"]["name"].removeprefix("Cache."): (t, d) for m, t, d in materials if m["request"]
    }
    guesses = {
        (r["name"], ((r["first"], bool(r["a"])), (r["second"], bool(r["b"])))): r for r in cases
    }
    assert len(guesses) == len(cases)
    source = [list(challenges(extra, v)) for v in VERSIONS]
    assert all(rows == source[0] for rows in source)
    for v, alternate in zip(VERSIONS, source, strict=True):
        for item in observations["repeats"][v]["rows"] + alternate:
            yield observe(item, lookup, guesses, v)
