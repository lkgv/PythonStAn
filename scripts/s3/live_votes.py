"""Narrow untrusted live replies before any solver sees them. No observation inputs."""
from __future__ import annotations

from pythonstan.untrusted_llm.fixpoint_prompts import compact, decode
from scripts.s3.live_plan import KINDS
from scripts.v31.fp_obligations import Task
from scripts.v31.fp_questions import answer


def valid(xs, options):
    return (type(xs) is list and len(xs) <= 4
            and all(type(x) is str and x in options for x in xs)
            and len(set(xs)) == len(xs))


def interpret(task, envelope, menu):
    if task.kind != "PropertyInvocation" or not menu or len(set(menu)) != len(menu):
        raise ValueError("Expected a property question with a nonempty, distinct menu")
    data = decode(envelope, ["members", "via"])
    if data is None:
        return dict(reason="schema", members=[], via=[])
    if not valid(data["members"], menu):
        return dict(reason="menu", members=[], via=[])
    if not valid(data["via"], KINDS):
        return dict(reason="mechanism", members=[], via=[])
    # Run the original ContractQuery constructor and cardinality checks on the
    # same task and names. No mapping, aliasing or suffix correction here.
    restricted = dict(envelope, content=compact({"members": data["members"]}))
    q, why = answer(task, restricted)
    if q is None:
        return dict(reason=why, members=[], via=[])
    assert why == "request" and tuple(data["members"]) == q.members
    return dict(reason=why, members=list(q.members), via=data["via"])


def decisions(rows, offers, records):
    """Coverage is one-to-one. A missing transport has no alternative default."""
    expected = [r for r in rows if r.get("task", {}).get("kind") == "PropertyInvocation"]
    selected = {}
    for prev, row in zip(expected, offers, strict=True):
        info, menu = row["info"], row["menu"]
        key, request = info["original"], info["request"]
        assert prev["request"] == key and key not in selected
        env = records.get(request)
        if env is None:
            selected[key] = dict(reason="transport", members=[], via=[])
        else:
            assert env["request_sha256"] == request and env["from_real_api"] == 1
            selected[key] = interpret(Task(**prev["task"]), env, menu)
    return selected
