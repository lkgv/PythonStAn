"""Post-hoc strict display equality sensitivity. No additional provider calls."""
from __future__ import annotations

import json
import sys
from collections import Counter

from pythonstan.untrusted_llm.fixpoint_prompts import decode, digest
from scripts.v31.fp_directory import WORK
from scripts.v31.fp_matrix import calculate
from scripts.v31.fp_micro import MICRO, fresh_output
from scripts.v31.fp_micro_plan import directory, index, inputs, load
from scripts.v31.fp_pairs import check
from scripts.v31.fp_policy import build
from scripts.v31.fp_prepare import PUB, rid, use
from scripts.v31.native import dyn, write

FILE = PUB / "micro_signature_diagnostic.json"
DEST = WORK / "micro_signature"


def mapped(d, row, value):
    item = d.open[row["site"]]
    j = d.opening(item)
    assert rid(j) == row["request"]
    options = json.loads(j["messages"][1]["content"].split("\nCurrent task\n")[-1])["options"]
    matches = [x[0] for x in options if x[1] == value and not value.endswith("...")]
    if len(matches) != 1:
        return None
    envelope = dict(status="ok", finish_reason="stop", content=json.dumps({"target": matches}))
    targets, reason = d.decide(item, envelope)
    return dict(reason=reason, targets=list(targets), identified=matches[0], display=digest(value))


def recover():
    plan, raw = inputs()
    votes = load()
    amendments = {}
    for case in dyn.discover_pydysem_cases():
        key = case.case_id
        rows = plan["projects"][key]["rows"]
        invalid = [r for r in rows if votes[r["request"]]["reason"] == "invalid symbol"]
        if not invalid:
            continue
        with dyn.isolated_case_workspace(case) as root:
            d = directory(root, key, MICRO)
            amendments[key] = {}
            for row in invalid:
                k = row["request"]
                env = raw[k]
                assert digest(env["content"]) == votes[k]["sha256"]
                choice, = decode(env, ["target"])["target"]
                match = mapped(d, row, choice)
                assert match
                amendments[key][k] = match
    use(FILE, amendments)


def rerun():
    plan, votes = index(), load()
    amendments = json.loads(FILE.read_text())
    assert sum(map(len, amendments.values())) == 14
    print("Alternates", Counter(i["reason"] for x in amendments.values() for i in x.values()))
    for case in dyn.discover_pydysem_cases():
        key = case.case_id
        if key not in amendments:
            continue
        base = json.loads((MICRO / "L" / f"{key}.json").read_text())
        check(base)
        dst = DEST / "L" / f"{key}.json"
        spec = plan["projects"][key]
        with dyn.isolated_case_workspace(case) as root:
            d = directory(root, key, MICRO)
            assert all(votes[k]["reason"] == "invalid symbol" for k in amendments[key])
            cfg = build(d, "L", spec["rows"], {**votes, **amendments[key]})
            if dst.exists():
                raw = json.loads(dst.read_text())
                assert raw["selection_sha256"] == cfg[-1]["selection_sha256"]
            else:
                raw = calculate(root, key, "L", cfg, roots=frozenset(base["reach"]["roots"]),
                                project=fresh_output)
                raw["entry"] = base["entry"]
                check(raw)
                write(dst, raw)
        for field in ("source_sha256", "queries_sha256", "roles_sha256", "entry"):
            assert base[field] == raw[field]
        print(key, base["domain"]["inserted"], raw["domain"]["inserted"], flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    if sys.argv[1:] == ["--recover"]:
        recover()
    rerun()
