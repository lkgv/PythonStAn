import os

import pytest

from pythonstan.tcb_core.gates.finite_domain_v31 import Unknown
from pythonstan.tcb_core.gates.finite_extended_v31 import prove_extended, scalar_digest
from pythonstan.tcb_core.gates.finite_inputs_v31 import Inputs

CONFIG = """from pathlib import Path
import importlib
import json
def entry():
    src = Path(__file__).with_name("pick.json").read_text(encoding="utf-8")
    module, name = json.loads(src)["use"].split(":")
    choice = getattr(importlib.import_module(module), name)
    return choice().send()
"""
DRIVERS = """class Blue:
    def send(self):
        return 1

class Gold:
    def send(self):
        return 2
"""


def check(root, source=CONFIG):
    (root / "main.py").write_text(source)
    return prove_extended(root, "main", "entry")


def data(root, cue="drivers:Blue"):
    (root / "drivers.py").write_text(DRIVERS)
    (root / "pick.json").write_text('{"use":"' + cue + '"}')


def test_snapshot_rebind_and_invalidate(tmp_path):
    data(tmp_path)
    a, err = check(tmp_path)
    assert err is None and a.result_digest == scalar_digest(1)
    assert a.calls[0][1] == "drivers.Blue.send"
    assert check(tmp_path) == (a, None)
    assert [n for n, _ in a.data_digests] == ["pick.json"]
    data(tmp_path, "drivers:Gold")
    b, err = check(tmp_path)
    assert err is None and b.result_digest == scalar_digest(2)
    assert b.digest != a.digest and b.calls[0][1] == "drivers.Gold.send"
    assert prove_extended(tmp_path, "main", "entry", fuel=1)[0] is None


@pytest.mark.parametrize(
    "path", ["../x.json", "/etc/passwd", "pick.txt", "ground_truth.json", ".data.json", "d/a.json"]
)
def test_reject_untrusted_paths(tmp_path, path):
    data(tmp_path)
    proof, _ = check(tmp_path, CONFIG.replace("pick.json", path))
    assert proof is None


@pytest.mark.parametrize(
    "cue", ["os:write", "drivers._:Blue", "drivers:__dict__", "foreign:Gold", "drivers:Missing"]
)
def test_no_implicit_import_or_unsafe_attribute(tmp_path, cue):
    data(tmp_path, cue)
    assert check(tmp_path)[0] is None


def test_reject_file_alias_and_content_change(tmp_path):
    data(tmp_path)
    p = tmp_path / "pick.json"
    real = tmp_path / "alias.json"
    p.rename(real)
    p.symlink_to(real)
    assert check(tmp_path)[0] is None
    p.unlink()
    os.link(real, p)
    assert check(tmp_path)[0] is None
    real.unlink()
    locked = Inputs(tmp_path)
    locked.read(p.name)
    p.write_text("{}")
    with pytest.raises(Unknown, match="changed input"):
        locked.seal("ab" * 32)


def test_refuse_duplicates_shadowing_and_invalid_data(tmp_path):
    data(tmp_path)
    (tmp_path / "pick.json").write_text('{"use":"drivers:Blue","use":"drivers:Gold"}')
    assert check(tmp_path)[0] is None
    data(tmp_path)
    assert check(tmp_path, CONFIG.replace("    src =", "    Path = 5\n    src ="))[0] is None
    assert check(tmp_path, CONFIG.replace('"utf-8"', '"latin-1"'))[0] is None
    (tmp_path / "json.py").write_text("raise RuntimeError()")
    assert check(tmp_path)[0] is None


def test_descriptor_and_method_resolution(tmp_path):
    src = """from operator import methodcaller
class Empty:
    pass

def take(self, n):
    return 2*n

def entry():
    target = type("New", (Empty,), {"send":take})
    item = target()
    op = "se" + "nd"
    if hasattr(item, op):
        return methodcaller(op, 3)(item)
    return 0
"""
    proof, err = check(tmp_path, src)
    assert err is None and proof.result_digest == scalar_digest(6)
    assert proof.calls[0][1] == "main.take"
    assert check(tmp_path, src.replace('{"send":take}', '{"__getattr__":take}'))[0] is None
    assert (
        check(
            tmp_path,
            src.replace(
                "class Empty:", "class Empty:\n    def __getattr__(self,k):\n        return take"
            ),
        )[0]
        is None
    )


def test_unknowns_are_not_python_exceptions(tmp_path):
    src = """class Special(Exception):
    pass
def entry():
    try:
        raise Special("x")
    except ValueError:
        return 2
    except Exception:
        return 3
"""
    assert check(tmp_path, src)[0].result_digest == scalar_digest(3)
    for alternate in ("missing()", "raise ValueError(missing())", "1/0", "[1][5]"):
        assert check(tmp_path, src.replace('raise Special("x")', alternate))[0] is None


def test_async_handler_injection_and_refusals(tmp_path):
    source = """from contextlib import asynccontextmanager
import asyncio

@asynccontextmanager
async def manage(out):
    try:
        yield 3
    except RuntimeError:
        out.append(8)

async def job():
    out = []
    async with manage(out):
        raise RuntimeError()
    return out[0]

def entry():
    return asyncio.run(job())
"""
    proof, why = check(tmp_path, source)
    assert why is None and proof.result_digest == scalar_digest(8)
    assert {x[1] for x in proof.calls} == {"main.manage", "main.job"}
    for altered in (
        source.replace("yield 3", "yield 3\n        yield 4"),
        source.replace("except RuntimeError", "except ValueError"),
        source.replace("raise RuntimeError()", "pass"),
        source.replace("manage(out):\n        raise", "manage(out) as x:\n        raise"),
        source.replace("asyncio.run(job())", "job()"),
    ):
        assert check(tmp_path, altered)[0] is None


def test_allocations_preserved_and_initializer_is_a_call(tmp_path):
    from pythonstan.clients_and_eval.entry_events_v31 import invocation_events

    src = """class Base:
    def __init__(self):
        self.value = 4

def display(self):
    return self.value

def make():
    return type("Dynamic", (Base,), {"show":display})

def entry():
    obj = make()()
    return obj.show()
"""
    cert, err = check(tmp_path, src)
    assert err is None and cert.result_digest == scalar_digest(4)
    original = {("main.entry", "main.make.Dynamic"), ("elsewhere", "main.make.Dynamic")}
    marked, why = invocation_events(tmp_path, "main", "entry", original)
    assert why is None and marked.allocations == (("main.entry", "main.make.Dynamic", 12),)
    assert marked.calls == {
        ("elsewhere", "main.make.Dynamic"),
        ("main.entry", "main.Base.__init__"),
        ("main.entry", "main.make"),
        ("main.entry", "main.display"),
    }
    fallback, why = invocation_events(tmp_path, "main", "entry", original, fuel=1)
    assert why and fallback.calls == original and not fallback.allocations


def test_refuse_on_changed_config_alias(tmp_path):
    from pythonstan.clients_and_eval.entry_events_v31 import invocation_events

    data(tmp_path)
    ok, err = check(tmp_path)
    assert ok and not err
    (tmp_path / "pick.json").write_text('{"use":"missing:Red"}')
    raw = {("main.entry", "drivers.Gold.send"), ("main.entry", "drivers.Blue.send")}
    events, err = invocation_events(tmp_path, "main", "entry", raw)
    assert err and events.calls == raw and not events.allocations
