"""Run the remaining global Furl setter subsets with unchanged proposal gates."""

from __future__ import annotations

import json
import os
import sys
from itertools import product
from pathlib import Path
from unittest.mock import patch

from scripts.v31 import furl_choice as choice
from scripts.v31.furl_bridge import ARMS, STMT, TICKET
from scripts.v31.native import canonical, write
from scripts.v31.replay_receiver import DECISIONS, build

ROUTES = (
    ("Fragment", 997, STMT, TICKET),
    ("Path", 503, 2353, "2d560d9ad48f13"),
    ("Query", 869, 3090, "8b91b99c9c10bd"),
)
EXISTING = ("011", "111")


def patterns():
    return tuple("".join(p) for p in product("01", repeat=3))


def connection(kind):
    return f"furl.furl.{kind}CompositionInterface.__setattr__", f"furl.furl.{kind}.load"


def select(injector, mask):
    if mask not in patterns():
        raise ValueError("Unknown setter mask")
    rows = {r["key"]: r for r in json.loads(DECISIONS.read_text())[str(choice.UID)]["offers"]}
    for bit, (kind, line, _, ticket) in zip(mask, ROUTES, strict=True):
        host, target = connection(kind)
        proof = rows[ticket]
        assert proof["static"] == proof["model"] == target and not proof["protected"]
        (at,) = [k for k in injector.method_sites if k[:2] == (host, line)]
        assert canonical(injector.lookup[at]) == target
        if bit == "0":
            injector.method_sites.remove(at)
    return injector


def configure(reverse, mask):
    factory = choice.alternate if reverse else build

    def adapter(uid, root, arm, rule):
        assert uid == choice.UID and arm in ARMS and rule == "coarse"
        return select(factory(uid, root, arm, rule), mask)

    return adapter


def confirmed(raw, mask):
    table = {i["stmt"]: i for i in raw["receiver"]["items"]}
    for bit, (kind, line, stmt, _) in zip(mask, ROUTES, strict=True):
        row = table[stmt]
        assert (row["scope"], row["callee"]) == connection(kind)
        assert row["line"] == line and row["action"] == ("coarse" if bit == "1" else "plain")


def case(root, path, arm, mask, model, plan):
    with patch.object(choice, "alternate", configure(model ^ (arm == "O2"), mask)):
        raw, out = choice.global_only(root, arm, plan)
    assert raw["settled"] and not raw["exhausted"] and raw["local_budget"] is None
    confirmed(raw, mask)
    raw["verdicts"] = choice.verdicts(out, raw)
    raw["setting"] = dict(arm=arm, model=model, mask=mask)
    write(path, raw)
    print(arm, mask, int(model), len(raw["accepted"]), len(raw["edges"]), flush=True)


def run(root, directory, arm):
    if arm not in ARMS:
        raise ValueError("unknown source background")
    plan = choice.matched.prepare(choice.UID, root)
    for mask in patterns():
        if mask in EXISTING:
            continue
        for model in (False, True):
            path = directory / arm / f"{mask}-{int(model)}.json"
            if not path.exists():
                case(root, path, arm, mask, model, plan)


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) != 4:
        raise SystemExit("Use hash seed 0, masked Furl, empty result folder and S2 or O2")
    run(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
