"""Small, standard-library-only probes for scheduler caller attribution."""

from __future__ import annotations

from textwrap import indent

WORK = """async def fetch(n=4):
    return n + 1

async def scale(n=7):
    return n * 2

def save(task):
    return task.done()

def log(label, task):
    return label, task.done()

async def stream():
    yield 13
    yield 17
"""

PATTERNS = (
    ("inline", "return await w.fetch()"),
    ("coroutine", "item = w.fetch()\nreturn await item"),
    ("task", "item = a.create_task(w.fetch())\nreturn await item"),
    ("task_return", "return await a.create_task(w.scale())"),
    ("task_keyword", "item = a.create_task(w.fetch(), name='sample')\nreturn await item"),
    (
        "two_tasks",
        "x = a.create_task(w.scale())\ny = a.create_task(w.fetch())\nreturn await x + await y",
    ),
    ("task_alias", "make = a.create_task\nreturn await make(w.fetch())"),
    ("task_prepared", "x = w.fetch()\nreturn await a.create_task(x)"),
    ("other_api", "return await a.ensure_future(w.scale())"),
    ("timer", "return await a.wait_for(w.fetch(), 10)"),
    ("gather", "x = await a.gather(w.fetch(), w.scale())\nreturn sum(x)"),
    ("gather_single", "return (await a.gather(w.scale()))[0]"),
    ("gather_empty", "return len(await a.gather())"),
    ("generator", "keys = (3,4)\nreturn sum(await a.gather(*(w.fetch(k) for k in keys)))"),
    ("generator_empty", "keys = ()\nreturn len(await a.gather(*(w.fetch(k) for k in keys)))"),
    (
        "generator_filter",
        "keys = (2,4)\nreturn len(await a.gather(*(w.scale(k) for k in keys if k < 0)))",
    ),
    ("generator_literal", "return sum(await a.gather(*(w.scale(k) for k in [1,2])))"),
    ("generator_local", "keys = range(2)\nreturn sum(await a.gather(*(w.scale(k) for k in keys)))"),
    ("list_tasks", "return sum(await a.gather(*[w.fetch(k) for k in [3,4]]))"),
    ("done", "job = a.create_task(w.fetch())\njob.add_done_callback(w.save)\nreturn await job"),
    (
        "done_partial",
        "job = a.create_task(w.scale())\n"
        "job.add_done_callback(f.partial(w.log, 'a'))\nreturn await job",
    ),
    (
        "done_removed",
        "job = a.create_task(w.fetch())\n"
        "job.add_done_callback(w.save)\njob.remove_done_callback(w.save)\nreturn await job",
    ),
    (
        "done_alias",
        "job = a.create_task(w.scale())\n"
        "notify = w.save\njob.add_done_callback(notify)\nreturn await job",
    ),
    (
        "cancelled",
        "job = a.create_task(w.fetch())\n"
        "job.cancel()\ntry:\n    return await job\nexcept a.CancelledError:\n    return 77",
    ),
    (
        "conditional",
        "switch = False\nif switch:\n    return await a.create_task(w.scale())\nreturn 0",
    ),
    (
        "conditional_on",
        "switch = True\nif switch:\n    return await a.create_task(w.fetch())\nreturn 1",
    ),
    ("both", "x = await w.fetch()\nreturn x + await a.create_task(w.fetch())"),
    ("once", "g = w.stream()\nfirst = await anext(g)\nreturn first"),
    ("twice", "g = w.stream()\nfirst = await anext(g)\nreturn first + await anext(g)"),
    ("explicit_close", "g = w.stream()\nfirst = await anext(g)\nawait g.aclose()\nreturn first"),
    ("consumed", "return sum([v async for v in w.stream()])"),
    ("never_entered", "g = w.stream()\nreturn 0"),
    ("direct_stream", "return await anext(w.stream())"),
    ("shared", "g = w.stream()\nh = g\nreturn await anext(h)"),
    ("shadow", "def spawn(coro):\n    return coro\nreturn await spawn(w.fetch())"),
)

ALIASES = (
    ("a.run", "run_loop"),
    ("a.gather", "join"),
    ("a.create_task", "submit"),
    ("a.ensure_future", "ensure_future"),
    ("a.wait_for", "wait_for"),
    ("a.CancelledError", "CancelledError"),
    ("w.fetch", "load"),
    ("w.scale", "scale"),
    ("w.save", "save"),
    ("w.log", "log"),
    ("w.stream", "stream"),
    ("f.partial", "bind"),
)


def sources(body, style):
    parts = ["import asyncio as a", "import work as w", "import functools as f"]
    program = (
        "\n\nasync def coordinate():\n"
        + indent(body, "    ")
        + "\n\ndef start():\n    return a.run(coordinate())\n"
    )
    if style == "members":
        parts = []
        scopes = {"a": "asyncio", "w": "work", "f": "functools"}
        for name, local in ALIASES:
            module, attr = name.split(".")
            if name in program:
                program = program.replace(name, local)
                parts.append(f"from {scopes[module]} import {attr} as {local}")
    else:
        assert style == "modules"
    return {"app": "\n".join(parts) + program, "work": WORK}


def panels():
    for label, body in PATTERNS:
        for style in ("modules", "members"):
            yield label + "." + style, sources(body, style)
