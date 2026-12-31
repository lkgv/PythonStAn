"""An additional static control restricted to displays directly in return statements.

Designed after seeing the all-display baseline fail, before requesting repairs.
"""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.replay_micro import read
from scripts.v31.sentinel_jobs import NAME, check
from scripts.v31.trial_tables import store
from scripts.v31.tuple_inventory import identifier, inputs

from pythonstan.untrusted_llm.fallback_proposals_v31 import direct_widths, options


def gather(plan, folder):
    needed = {x["cell"]["subject"] for x in plan["requests"].values()}
    data = {}
    for b, f, prod, text in inputs(folder, 17):
        label = identifier(17, b)
        if label in needed:
            assert prod
            data[label] = dict(
                receipt=fingerprint(text),
                choices=[list(x) for x in options(f)],
                direct=list(direct_widths(f)),
            )
    return dict(plan=fingerprint(plan), data=data)


def predict(raw):
    if not raw["choices"] or not raw["direct"]:
        return None
    return [raw["choices"][0][0], raw["direct"][0]]


def accepted(record, choice, when):
    if not choice or choice not in record["choices"]:
        return False
    [spec] = [x for x in record["refusals"] if x["when"] == when]
    return record["choices"].index(choice) in {q["choice"] for q in spec["passed"]}


def valid_widths(widths):
    return widths == sorted(set(widths)) and all(type(w) is int and 1 <= w <= 32 for w in widths)


def scores(plan, rules, proofs):
    assert rules["plan"] == fingerprint(plan)
    assert set(rules["data"]) == {e["cell"]["subject"] for e in plan["requests"].values()}
    indexed = {r["label"]: r for r in read("tuple_schedule")["inventory"]}
    for digest, item in sorted(plan["requests"].items()):
        c = item["cell"]
        name = c["subject"]
        info = rules["data"][name]
        proof = proofs["records"][name]
        assert info["choices"] == proof["choices"] and len(bytes.fromhex(info["receipt"])) == 32
        widths = info["direct"]
        assert valid_widths(widths)
        cheap = info["choices"][0] if info["choices"] else None
        direct = predict(info)
        [refusal] = [r for r in proof["refusals"] if c["when"] == r["when"]]
        yield dict(
            body=indexed[name]["body"]["name"],
            request=digest,
            first_formal=cheap[0] if cheap else None,
            all_width=cheap[1] if cheap else None,
            cheap=int(accepted(proof, cheap, c["when"])),
            direct_width=direct[1] if direct else None,
            direct=int(accepted(proof, direct, c["when"])),
            exhaustive=len(refusal["passed"]),
        )


def run(folder=None):
    plan = read(NAME)
    check(plan)
    data = gather(plan, folder) if folder else read("sentinel_rules")
    proofs = read("sentinel_proofs")
    rows = list(scores(plan, data, proofs))
    if folder:
        store("sentinel_rules", data)
    verify_file(PUB / "sentinel_rules.csv", rows, bool(folder))
    for r in rows:
        print(r["body"], r["cheap"], r["direct"], r["exhaustive"])


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use assertions and optional masked root")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
