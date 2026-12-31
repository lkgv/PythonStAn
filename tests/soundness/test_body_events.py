"""Compare read-only body predictions to independent synthetic CPython profiles."""
import sys
from inspect import getsource
from textwrap import dedent

import pytest

from pythonstan.clients_and_eval.body_events_v31 import body_entries


def task_fixture():
    import asyncio as loop
    async def child(): return 3
    async def manager():
        task = loop.create_task(child())
        return await task
    def enter():
        return loop.run(manager())
    return enter


def gather_fixture():
    import asyncio as loop
    async def child(v): return v
    async def manager():
        data = (1, 2)
        return await loop.gather(*(child(n) for n in data))
    def enter():
        return loop.run(manager())
    return enter


def callback_fixture():
    from asyncio import create_task, run
    from functools import partial as bind
    def process(items, future): items.append(future.result())
    async def child(): return 5
    async def manager():
        seen = []
        task = create_task(child())
        task.add_done_callback(bind(process, seen))
        return await task
    def enter():
        return run(manager())
    return enter


def consumption_fixture():
    import asyncio
    async def feed():
        yield 3
    async def manager():
        stream = feed()
        return await anext(stream)
    def enter(): return asyncio.run(manager())
    return enter


def unused_fixture():
    def feed():
        yield 5
    def enter():
        handle = feed()
        return 4
    return enter

def ordinary_fixture():
    import asyncio as loop
    async def child(): return 3
    async def manager():
        task = loop.create_task(child())
        await child()
        return await task
    def enter():
        return loop.run(manager())
    return enter


def source_of(builder):
    return dedent("".join(getsource(builder).splitlines(keepends=True)[1:-1]))


def frames(builder):
    """Only the self-contained test fixture is executed. Libraries are outside the view."""
    enter = builder()
    prefix = builder.__qualname__ + ".<locals>."
    observed = set()

    def inside(frame):
        code = frame.f_code
        return code.co_filename == __file__ and code.co_qualname.startswith(prefix)

    def name(frame):
        return "m." + frame.f_code.co_qualname.removeprefix(prefix)

    def capture(frame, kind, _argument):
        if kind == "call" and inside(frame):
            outer = frame.f_back
            while outer and not inside(outer):
                outer = outer.f_back
            if outer:
                observed.add((name(outer), name(frame)))

    previous = sys.getprofile()
    try:
        sys.setprofile(capture)
        enter()
    finally:
        sys.setprofile(previous)
    return observed


TASK = source_of(task_fixture)
GATHER = source_of(gather_fixture)
CALLBACK = source_of(callback_fixture)
CONSUMPTION = source_of(consumption_fixture)
UNUSED = source_of(unused_fixture)
GEN = "m.manager.<locals>.<genexpr>"
BASE = (("m.enter", "m.manager", 7), ("m.manager", "m.child", 4))
FAN = (BASE[0], ("m.manager", GEN, 5), (GEN, "m.child", 5))
DEAD = (("m.enter", "m.feed", 4),)
POST = """from dataclasses import dataclass as mark
@mark
class Payload:
    def __post_init__(self):
        self.number = 7
"""
POST_EDGE = ("z.Payload", "z.Payload.__post_init__", 0)
POST_FLOW = ("m.enter", POST_EDGE[1], 2)


def estimate(source, sites=BASE, modules=None):
    text = {"m": source, **(modules or {})}
    first = frozenset(e[:2] for e in sites)
    result = body_entries(text, first, sites)
    assert first == result.direct
    assert result == body_entries(text, reversed(sorted(first)), reversed(sites))
    return result


@pytest.mark.parametrize("builder,sites,kinds", [
    (task_fixture, BASE, ("task",)),
    (gather_fixture, FAN, ("gather",)),
    (callback_fixture, (("m.enter", "m.manager", 11), ("m.manager", "m.child", 7),
                ("m.manager", "m.process", 8)), ("done_callback", "task")),
    (consumption_fixture, (("m.enter", "m.manager", 7), ("m.manager", "m.feed", 5)),
     ("generator_shutdown",)),
    (unused_fixture, DEAD, ()),
])
def test_entry_profile(builder, sites, kinds):
    prediction = estimate(source_of(builder), sites)
    assert tuple(sorted(e.kind for e in prediction.scheduled)) == kinds
    assert prediction.pairs == frames(builder)


@pytest.mark.parametrize("before,after", [
    ("manager():", "manager(loop=None):"),
    ("manager():", "manager(child=None):"),
    ("task = loop", "loop.set_task_factory(None)\n    task = loop"),
    ("task = loop", "loop.create_task = lambda x: x\n    task = loop"),
    ("task = loop", "child = other\n    task = loop"),
    ("task = loop", "eval('unrelated')\n    task = loop"),
    ("task = loop", "await child()\n    task = loop"),
    ("return await task", "await child()\n    return await task"),
    ("return await task", "return await child()"),
    ("child())", "child()) or child()"),
    ("async def child", "@wrapper\nasync def child"),
    ("async def child", "def child"),
    ("async def child", "async def child(): return 0\nasync def child"),
    ("enter():", "enter(loop=None):"),
    ("loop.run(manager())", "loop.run(manager(), loop_factory=custom)"),
    ("loop.run(manager())", "manager()"),
])
def test_uncertain_task_preserves_source(before, after):
    result = estimate(TASK.replace(before, after))
    assert result.pairs == result.direct and not result.scheduled


@pytest.mark.parametrize("sites", [
    (), BASE[:1], BASE[1:], (BASE[0], ("m.manager", "m.child", 6)),
    (BASE[1], ("m.enter", "m.manager", 6)), BASE + (("m.manager", "m.child", 2),),
])
def test_schedule_requires_both_locations(sites):
    result = estimate(TASK, sites)
    assert result.pairs == result.direct and not result.secondary


@pytest.mark.parametrize("base", [FAN[:-1], FAN[1:], (FAN[0], FAN[2]), FAN[:1] + (("m.manager", "m.child", 5),)])
def test_generator_needs_its_own_graph_legs(base):
    r = estimate(GATHER, base)
    assert not r.secondary and not r.scheduled


@pytest.mark.parametrize("item", ["if n", "if False"])
def test_no_scheduling_without_generator_yield(item):
    r = estimate(GATHER.replace("in data", "in data " + item), FAN)
    assert r.pairs == r.direct


@pytest.mark.parametrize("last", [
    "return handle", "return next(handle)", "return tuple(handle)", "handle = other",
    "return locals()", "saved.append(handle)", "yield from handle", "feed()",
])
def test_generation_does_not_erase_possible_consumption(last):
    assert estimate(UNUSED.replace("return 4", last), DEAD).pairs == {DEAD[0][:2]}


def test_an_ordinary_await_preserves_a_pair_in_the_profile():
    text = source_of(ordinary_fixture)
    sites = (("m.enter", "m.manager", 8), BASE[1], ("m.manager", "m.child", 5))
    assert set(e[:2] for e in sites) <= frames(ordinary_fixture)
    assert BASE[1][:2] in estimate(text, sites).pairs


def test_discarded_expression_never_runs():
    assert not estimate(UNUSED.replace("handle = ", ""), DEAD).pairs


def test_post_init_keeps_the_invocation_caller_only():
    source = "import z as dep\ndef enter(): return dep.Payload()"
    result = estimate(source, (POST_EDGE, POST_FLOW), {"z": POST})
    assert result.pairs == {POST_FLOW[:2]}
    assert result.secondary[0].kind == "generated_initializer"
    assert not estimate(source, (POST_EDGE,), {"z": POST}).secondary


@pytest.mark.parametrize("body", [
    "def __init__(self): pass", "def __new__(cls): pass", "flag = 1",
    "def __getattribute__(self, name): return None", "def __post_init__(self): pass",
])
def test_user_initializer_or_ambiguous_constructor_preserves_class(body):
    src = "from z import Payload\ndef enter(): return Payload()"
    cls = POST + "    " + body + "\n"
    assert not estimate(src, (POST_EDGE, POST_FLOW), {"z": cls}).secondary


def test_reject_indirect_or_masked_runners():
    for name in ("asyncio", "asyncio.runner", "functools", "dataclasses"):
        assert not estimate(TASK, modules={name: "x = 1"}).scheduled
    assert not estimate("x(").scheduled
    assert not estimate(dedent(TASK).replace("manager()", "other()").replace("manager", "other")).scheduled
