"""The optional scheduler projection preserves all input pairs and cites two existing legs."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from textwrap import indent

import pytest

from pythonstan.clients_and_eval.asyncio_events_v31 import loop_events

FIRST = ("kit.entry", "kit.service")
SECOND = ("kit.service", "domain.calc")
LAST = ("kit.entry", "domain.calc")
PRIOR = (FIRST, SECOND, ("kit.service", "domain.notify"), ("kit.service", "domain.feed"))
HELPERS = """async def calc(arg=42):
    return arg

def notify(task):
    return task.done()

async def feed():
    yield 42
"""


def panel(body="return await run(domain.calc())"):
    program = """from asyncio import create_task as run
import asyncio as api
import domain

def entry():
    return api.run(service())

async def service():
"""
    return {"domain": HELPERS, "kit": program + indent(body, "    ") + "\n"}


def test_provenance_location_and_duplicate_invariance():
    src = panel()
    view = loop_events(src, [*PRIOR, *PRIOR])
    assert view.added == {LAST}
    assert view.pairs == set(PRIOR) | {LAST}
    assert view.original == set(PRIOR)
    (e,) = view.events
    assert e.kind == "task" and (e.run_line, e.schedule_line) == (6, 9)
    assert view == loop_events(dict(reversed(list(src.items()))), reversed(PRIOR))
    with pytest.raises(FrozenInstanceError):
        e.target = "other"
    duplicate = loop_events(src, view.pairs)
    assert duplicate.events == view.events
    assert not duplicate.added and duplicate.pairs == view.pairs


@pytest.mark.parametrize("missing", [FIRST, SECOND])
def test_both_legs_are_required(missing):
    before = set(PRIOR) - {missing}
    got = loop_events(panel(), before)
    assert not got.events and got.pairs == before


@pytest.mark.parametrize(
    "change",
    [
        "run = lambda value: value",
        "domain = None",
        "from elsewhere import *",
        "from asyncio import create_task as run",
        "del api",
        "service = None",
        "def entry(): pass",
    ],
)
def test_ambiguous_import_runner_and_coordinator_declined(change):
    src = panel()
    src["kit"] += change + "\n"
    assert not loop_events(src, PRIOR).events


@pytest.mark.parametrize(
    "service",
    [
        "run = other\nreturn await run(domain.calc())",
        "global run\nreturn await run(domain.calc())",
        "return await domain.calc()",
        "return await api.gather(*(domain.calc(k) for k in []))",
        "return await api.gather(*(domain.calc(k) for k in [1] if False))",
        "g = domain.feed()\nreturn g",
        "g = domain.feed()\nx = await anext(g)\nawait g.aclose()\nreturn x",
        "g = domain.feed()\ng = domain.feed()\nreturn await anext(g)",
        "return 1\nreturn await run(domain.calc())",
        "await api.create_task(*args)",
        "job = domain.calc()\njob.add_done_callback(domain.notify)\nreturn await job",
        "return (await run(domain.calc())) if enabled else 0",
        "async def nested():\n    return await run(domain.calc())\nreturn 42",
    ],
)
def test_insufficient_or_conflicting_body_evidence(service):
    out = loop_events(panel(service), PRIOR)
    assert out.pairs == set(PRIOR) and not out.events


@pytest.mark.parametrize("name", ["asyncio", "asyncio.base_events", "functools", "builtins"])
def test_shadowed_standard_library(name):
    src = panel()
    src[name] = "pass"
    assert not loop_events(src, PRIOR).events


@pytest.mark.parametrize(
    "replacement",
    [
        "def calc(): pass",
        "async def calc(): yield 1",
        "@tag\nasync def calc(): return 3",
        "async def calc(): pass\ncalc=proxy",
        "bad(",
    ],
)
def test_body_kind_and_parsing(replacement):
    src = panel()
    src["domain"] = replacement
    assert not loop_events(src, PRIOR).events


@pytest.mark.parametrize(
    "dispatch",
    [
        "await api.gather(domain.calc())",
        "await api.gather(*[domain.calc(1),domain.calc(2)])",
        "payloads = [1,2]\nawait api.gather(*(domain.calc(k) for k in payloads))",
        "await api.gather(*[domain.calc(k) for k in (1,2)])",
    ],
)
def test_eager_and_expanded_gather(dispatch):
    out = loop_events(panel(dispatch), PRIOR)
    (event,) = out.events
    assert out.added == {LAST} and event.kind == "gather"


def test_task_and_bound_callback_are_distinct():
    example = "job = run(domain.calc())\njob.add_done_callback(domain.notify)\nreturn await job"
    src = panel(example)
    view = loop_events(src, PRIOR)
    assert view.added == {LAST, ("kit.entry", "domain.notify")}
    assert {r.kind for r in view.events} == {"done_callback", "task"}
    remove = example.replace(
        "return await job", "job.remove_done_callback(domain.notify)\nreturn await job"
    )
    assert loop_events(panel(remove), PRIOR).added == {LAST}


def test_shutdown_does_not_erase_direct_observation():
    prior = {("kit.service", "domain.feed"), FIRST}
    out = loop_events(panel("g = domain.feed()\nreturn await anext(g)"), prior)
    assert out.added == {("kit.entry", "domain.feed")}
    (event,) = out.events
    assert event.kind == "generator_shutdown" and event.schedule_line == 10
    assert out.original == prior
