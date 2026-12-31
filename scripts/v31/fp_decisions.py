"""Bind real DeepSeek envelopes to the fixed source panel, independent of evaluation."""

from __future__ import annotations

import json
import sys
from collections import Counter

from pythonstan.tcb_core.options import SemanticRole
from pythonstan.untrusted_llm.fixpoint_prompts import compact, decode, digest
from scripts.v31.fp_directory import DEV, read
from scripts.v31.fp_obligations import Task, answer
from scripts.v31.fp_prepare import PANEL, PUB, collected, index, replies, rid, use

DECISIONS = PUB / "fixpoint_decisions.json"
LOOKUPS = PUB / "fixpoint_lookups.json"


def role_vote(row, envelope):
    allowed = {x.value for x in SemanticRole} | {"KEEP"}
    answer = decode(envelope, row["scopes"])
    if not answer or any(type(v) is not str or v not in allowed for v in answer.values()):
        return dict(reason="schema", votes={})
    votes = {scope: answer[k] for k, scope in row["scopes"].items()}
    return dict(reason="roles", votes=votes)


def _name_or_empty(s):
    return type(s) is str and (not s or (s.isidentifier() and len(s) <= 256))


def sentinel_vote(envelope):
    values = decode(envelope, ["formal", "index", "sentinel", "excluded"])
    if values is None or type(values["excluded"]) is not bool:
        return dict(reason="schema")
    if type(values["index"]) is not int or not -1 <= values["index"] < 16:
        return dict(reason="schema")
    for key in ("formal", "sentinel"):
        s = values[key]
        if not _name_or_empty(s):
            return dict(reason="schema")
    if not (values["excluded"] and values["formal"] and values["sentinel"]):
        return dict(reason="abstain")
    return dict(reason="request", **values)


def seed_vote(d, row, env, second, more):
    t = d.open[row["site"]]
    follow = {}
    if page := second.get(row["request"]):
        decoded = decode(env, ["lookup"])
        query = decoded["lookup"]
        assert page["ticket"] == t.ident and digest(compact(query)) == page["query_hash"]
        key = rid(d.follow_up(t, query))
        assert page["request"] == key
        env = more[key]
        follow = dict(follow=key, lookup=query[0], follow_sha256=digest(env["content"]))
    chosen, reason = d.decision(t, env)
    if env["status"] != "ok":
        reason = "transport"
    return dict(targets=chosen, reason=reason, **follow)


def decide(d, row, env, second, more):
    if row["request"] != env["request_sha256"]:
        raise ValueError("Mismatched receipt")
    if "site" in row:
        return seed_vote(d, row, env, second, more)
    if "scopes" in row:
        return role_vote(row, env)
    task = Task(**row["task"])
    assert row["key"] == task.key
    if task.kind == "sentinel":
        return sentinel_vote(env)
    proposal, reason = answer(task, env)
    return dict(reason=reason, members=proposal.members if proposal else ())


def materialize():
    plan = index()
    data = collected(plan)
    second = json.loads(LOOKUPS.read_text())
    more = replies("fp_follow_dev") if second else {}
    assert set(more) == {p["request"] for p in second.values()}
    votes = {}
    for uid in DEV:
        d = read(uid)
        spec = plan["projects"][str(uid)]
        assert d.index.digest == spec["source"]
        for row in spec["rows"]:
            key = row["request"]
            env = data[key]
            vote = decide(d, row, env, second, more)
            votes[key] = dict(**vote, sha256=digest(env["content"]), status=env["status"])
    assert set(votes) == set(data) and not set(votes).intersection(more)
    obj = dict(panel=digest(compact(plan)), lookups=digest(compact(second)), decisions=votes)
    return json.loads(compact(obj))


def load():
    data = json.loads(DECISIONS.read_text())
    assert data["panel"] == digest(compact(json.loads(PANEL.read_text())))
    assert data["lookups"] == digest(compact(json.loads(LOOKUPS.read_text())))
    return data["decisions"]


def summary(data):
    plan = index()
    assert data.keys() == {r["request"] for p in plan["projects"].values() for r in p["rows"]}
    total = Counter()
    for uid, unit in plan["projects"].items():
        shown = Counter()
        for row in unit["rows"]:
            family = row["label"].split(".")[1]
            cell = data[row["request"]]
            if "site" in row:
                k = len(cell["targets"])
                shown["K" + str(k) if k else cell["reason"]] += 1
                shown["lookup"] += int("follow" in cell)
            elif "scopes" in row:
                shown["roles"] += len(cell["votes"])
                shown["kept"] += sum(x == "KEEP" for x in cell["votes"].values())
            else:
                shown[family + "." + cell["reason"]] += 1
            total[family, cell["reason"]] += 1
        print(uid, dict(shown), flush=True)
    print("by reason", total)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    if sys.argv[1:] == ["--private"]:
        use(DECISIONS, materialize())
    summary(load())
