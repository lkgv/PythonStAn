"""Suppress one optional receiver request. Leave symbol and proof gates unchanged."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

from scripts.v31 import furl_choice as choice
from scripts.v31.native import canonical, write
from scripts.v31.replay_receiver import DECISIONS, build

SETTER = "furl.furl.FragmentCompositionInterface.__setattr__"
TARGET = "furl.furl.Fragment.load"
TICKET = "65325f09312811"
STMT = 3635
ARMS = ("S2", "O2")


def omit(injector):
    (at,) = [key for key in injector.method_sites if key[:2] == (SETTER, 997)]
    assert canonical(injector.lookup[at]) == TARGET
    injector.method_sites.remove(at)
    return injector


def isolate(reverse):
    (row,) = [
        r
        for r in json.loads(DECISIONS.read_text())[str(choice.UID)]["offers"]
        if r["key"] == TICKET
    ]
    assert row["static"] == row["model"] == TARGET and not row["protected"]
    factory = choice.alternate if reverse else build

    def request(uid, root, arm, rule):
        assert uid == choice.UID and rule == "coarse" and arm in ARMS
        return omit(factory(uid, root, arm, rule))

    return request


def case(root, dest, mode, arm, reverse, plan):
    target = dest / mode / f"{arm}-{int(reverse)}.json"
    if target.exists():
        raise FileExistsError(target)
    execute = {"global": choice.global_only, "local": choice.full}[mode]
    with patch.object(choice, "alternate", isolate(reverse)):
        raw, out = execute(root, arm, plan)
    assert raw["settled"] and not raw["exhausted"]
    (item,) = [q for q in raw["receiver"]["items"] if q["stmt"] == STMT]
    assert item["action"] == "plain" and item["callee"] == TARGET and item["scope"] == SETTER
    raw["verdicts"] = choice.verdicts(out, raw)
    raw["bridge"] = dict(arm=arm, mode=mode, reverse=reverse, omitted=TICKET, stmt=STMT)
    write(target, raw)
    print(mode, arm, reverse, len(raw["edges"]), item["action"], item["raw"], flush=True)


def run(root, dest):
    plan = choice.matched.prepare(choice.UID, root)
    for mode in ("global", "local"):
        for arm in ARMS:
            for reverse in (False, True):
                name = dest / mode / f"{arm}-{int(reverse)}.json"
                if not name.exists():
                    case(root, dest, mode, arm, reverse, plan)


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) != 3:
        raise SystemExit("Use hash seed 0. Provide masked Furl and a fresh output folder")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
