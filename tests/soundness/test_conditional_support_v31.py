"""Physical dispatch needs a feasible prefix and a stable binding at use."""

from __future__ import annotations

import pytest
from tests.soundness import test_initializer_driver as init
from tests.soundness import test_verified_alias as alias
from tests.soundness.test_replacement_guard_v31 import context, verify

from pythonstan.tcb_core.gates.recent_object_v31 import Refused

PREPARE = """from unittest.mock import patch
from pkg import backend
def substitute(data, option=False):
    return 'alternate'
"""
PATCH = "edit = patch.object(backend, 'process', substitute)"
OTHER = "edit = patch('os.path.abspath', substitute)"


@pytest.mark.parametrize(
    "statement",
    [
        f"{PATCH}\nwhile False:\n    {OTHER}\nedit.start()",
        f"{PATCH}\nfor x in ():\n    {OTHER}\nedit.start()",
        f"try:\n    {PATCH}\nexcept LookupError:\n    {OTHER}\nedit.start()",
        f"def apply():\n    edit.start()\n{PATCH}\napply()",
        f"from contextlib import ExitStack\nstack = ExitStack()\n{PATCH}\nstack.enter_context(edit)",
        "edit, _ = patch.object(backend, 'process', substitute), 0\nedit.start()",
        "key = 'process'\nfor _ in ():\n    key = 'other'\npatch.object(backend,key,substitute).start()",
        "from functools import partial\nedit = partial(patch.object,backend,'process',substitute)\nedit().start()",
        "def apply():\n    patch.object(backend, key, substitute).start()\nkey = 'process'\napply()",
    ],
)
def test_captured_member_replacement(tmp_path, statement):
    output = alias.invoke(tmp_path, driver=alias.DRIVER + PREPARE + statement + "\n")
    assert not alias.receipts(output)
    assert alias.PAIR not in alias.exact(output.pt_solver.call_edges())


@pytest.mark.parametrize(
    "suffix",
    [
        "while False:\n    p = patch('os.path.abspath')\np.start()",
        "from contextlib import ExitStack\nstack=ExitStack()\nstack.enter_context(p)",
        "def install():\n    p.start()\ninstall()",
    ],
)
def test_delayed_ctor_replacement(tmp_path, suffix):
    program = (
        init.DRIVER + "from unittest.mock import patch\np=patch('app.Failure')\n" + suffix + "\n"
    )
    out = init.run(tmp_path, driver=program)
    assert not init.own(out)
    assert init.PAIR not in alias.exact(out.pt_solver.call_edges())


@pytest.mark.parametrize(
    "source,driver",
    [
        (init.SOURCE, init.DRIVER.replace("flag=True", "flag=None")),
        (init.SOURCE, init.DRIVER.replace("source = {}", "source = {'item': 10}")),
        (init.SOURCE.replace("self.ensure", "if flag: return\n        self.ensure"), init.DRIVER),
        (
            init.SOURCE.replace("self.ensure", "if not flag: return\n        self.ensure"),
            init.DRIVER.replace("flag=True", "flag=False"),
        ),
        (init.SOURCE.replace("values=dict(data)", "values = external(data)"), init.DRIVER),
    ],
)
def test_driver_must_reach_the_raise_statement(tmp_path, source, driver):
    out = init.run(tmp_path, source=source, driver=driver)
    assert not init.own(out)
    assert init.PAIR not in alias.exact(out.pt_solver.call_edges())


def test_driver_takes_the_fallthrough(tmp_path):
    source = init.SOURCE.replace("self.ensure", "if not flag: return\n        self.ensure")
    out = init.run(tmp_path, source=source)
    assert len(init.own(out)) == 1
    assert init.PAIR in alias.exact(out.pt_solver.call_edges())


@pytest.mark.parametrize(
    "statement",
    [
        "key='process'\nwhile False:key='other'\nswap.object(api,key).start()",
        "key, unused='process',0\nswap.object(api,key).start()",
        "from contextlib import ExitStack\nExitStack().enter_context(swap('pkg.backend.process'))",
        "edit = swap.object(api,'process')\nentries=[edit]\nentries[0].start()",
        "from functools import partial\nf=partial(swap.object,api,'process')\nf().start()",
        "edit=swap.object(api,'process')\nmatch flag:\n    case 2:edit=swap('pkg.other.process')\nedit.start()",
    ],
)
def test_alternative_control_flows(statement):
    with pytest.raises(Refused):
        verify(context(statement))
